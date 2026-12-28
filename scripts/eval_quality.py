#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fixed-set quality evaluation for the local IndexTTS Studio API.

The runner has two stages:

* ``generate`` calls the running local Studio HTTP API for each fixed case and
  stores WAV files plus request metadata in ``evals/quality/runs/<run>/``.
* ``score`` runs lightweight automatic proxies on those files: Whisper ASR
  error rate, WavLM speaker similarity and basic signal-health metrics.  It
  also writes a sheet for the human blind-listening pass, which the automatic
  proxies cannot replace.

No generated audio is committed; the fixed cases in ``cases.jsonl`` are.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
import time
import unicodedata
import wave
from collections import defaultdict
from pathlib import Path
from typing import Any

try:
    from zhconv import convert as _zhconv
except Exception:  # optional: only improves ZH traditional/simplified normalisation
    _zhconv = None

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / 'evals' / 'quality' / 'cases.jsonl'
DEFAULT_RUNS = ROOT / 'evals' / 'quality' / 'runs'
LANG_CODES = ('ZH', 'EN', 'JA', 'ES', 'AR')
EMO_NAMES = ('happy', 'angry', 'sad', 'afraid', 'disgusted', 'melancholic', 'surprised', 'calm')


def load_cases(path: str | Path | None = None) -> list[dict]:
    """Load and validate the fixed case list."""
    cases_path = Path(path) if path else DEFAULT_CASES
    cases: list[dict] = []
    ids: set[str] = set()
    for line_no, line in enumerate(cases_path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        case = json.loads(line)
        cid = str(case.get('id') or '')
        if not cid or cid in ids:
            raise ValueError(f'{cases_path}:{line_no}: missing or duplicate id')
        ids.add(cid)
        if case.get('lang') not in LANG_CODES:
            raise ValueError(f'{cases_path}:{line_no}: unsupported lang {case.get("lang")!r}')
        if not str(case.get('text') or '').strip():
            raise ValueError(f'{cases_path}:{line_no}: empty text')
        mode = case.get('emotion_mode', 'same')
        if mode not in ('same', 'vector', 'reference'):
            raise ValueError(f'{cases_path}:{line_no}: bad emotion_mode {mode!r}')
        if not str(case.get('prompt') or '').strip():
            raise ValueError(f'{cases_path}:{line_no}: missing prompt path')
        if mode == 'vector':
            vector = case.get('emo_vector')
            if not isinstance(vector, dict) or not vector:
                raise ValueError(f'{cases_path}:{line_no}: vector case needs emo_vector')
            unknown = set(vector) - set(EMO_NAMES)
            if unknown:
                raise ValueError(f'{cases_path}:{line_no}: unknown emotions {sorted(unknown)}')
            if any((not isinstance(v, (int, float))) or not math.isfinite(float(v)) or not 0 <= float(v) <= 1 for v in vector.values()):
                raise ValueError(f'{cases_path}:{line_no}: emotion values must be 0..1')
        if mode == 'reference':
            if not str(case.get('emo_audio') or '').strip():
                raise ValueError(f'{cases_path}:{line_no}: reference case needs emo_audio')
        cases.append(case)
    if not cases:
        raise ValueError(f'{cases_path}: no cases')
    return cases


def case_to_form(case: dict) -> dict[str, str]:
    """Translate one evaluation case to fields accepted by POST /api/v1/tts."""
    mode = case.get('emotion_mode', 'same')
    form: dict[str, str] = {
        'text': str(case['text']),
        'lang': str(case['lang']),
        'emotion_mode': mode,
        'prompt_audio_path': str(case['prompt']),
    }
    if mode == 'vector':
        form['emo_vector'] = json.dumps(case['emo_vector'], ensure_ascii=False, separators=(',', ':'))
    elif mode == 'reference':
        form['emo_audio_path'] = str(case['emo_audio'])
        if 'emo_alpha' in case:
            form['emo_alpha'] = str(case['emo_alpha'])
    for key in ('duration_factor', 'max_text_tokens_per_segment', 'top_p', 'top_k',
                'temperature', 'length_penalty', 'num_beams', 'repetition_penalty',
                'max_mel_tokens', 'do_sample'):
        if key in case:
            form[key] = str(case[key])
    return form


def normalize_text(text: str, lang: str) -> str:
    """Normalise punctuation/width/diacritics before a text error-rate proxy."""
    s = unicodedata.normalize('NFKC', str(text)).casefold()
    s = s.replace('’', "'").replace('‘', "'").replace('`', "'")
    s = re.sub(r'[\u064B-\u065F\u0670\u0640]', '', s)  # Arabic harakat/tatweel
    if lang in ('ZH', 'JA'):
        if lang == 'ZH' and _zhconv is not None:
            # Whisper may emit Traditional Chinese for a Simplified input; convert
            # the spelling system before counting character edits.
            s = _zhconv(s, 'zh-cn')
        # Characters, not words: Chinese/Japanese do not delimit words with spaces.
        return ''.join(ch for ch in s if ch.isalnum())
    if lang in ('EN', 'ES'):
        s = ''.join(ch for ch in unicodedata.normalize('NFKD', s) if not unicodedata.combining(ch))
    s = re.sub(r'[^\w]+', ' ', s, flags=re.UNICODE).replace('_', ' ')
    return ' '.join(s.split())


def error_units(text: str, lang: str) -> list[str]:
    norm = normalize_text(text, lang)
    if lang in ('ZH', 'JA'):
        return list(norm)
    return norm.split()


def edit_distance(a: list[str], b: list[str]) -> int:
    """Levenshtein distance (insert/delete/substitute) over token lists."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        current = [i]
        for j, right in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (left != right)))
        previous = current
    return previous[-1]


def text_error_rate(reference: str, hypothesis: str, lang: str) -> dict[str, Any]:
    """Return CER (ZH/JA) or WER (other languages); lower is better."""
    ref = error_units(reference, lang)
    hyp = error_units(hypothesis, lang)
    if not ref:
        raise ValueError('reference has no scorable units')
    distance = edit_distance(ref, hyp)
    return {
        'kind': 'cer' if lang in ('ZH', 'JA') else 'wer',
        'error_rate': round(distance / len(ref), 4),
        'errors': distance,
        'units': len(ref),
        'reference_normalized': ' '.join(ref) if lang not in ('ZH', 'JA') else ''.join(ref),
        'hypothesis_normalized': ' '.join(hyp) if lang not in ('ZH', 'JA') else ''.join(hyp),
    }


def audio_metrics(path: str | Path) -> dict[str, Any]:
    """Basic PCM signal health, matching the real-model acceptance test."""
    import numpy as np
    with wave.open(str(path), 'rb') as wf:
        channels, width, rate = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if channels != 1 or width != 2:
        raise ValueError(f'expected mono 16-bit WAV, got channels={channels}, width={width}')
    samples = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768.0
    if samples.size == 0:
        raise ValueError('empty audio')
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(np.square(samples))))
    frame = max(1, rate // 10)
    usable = samples[: (samples.size // frame) * frame].reshape(-1, frame)
    frame_rms = np.sqrt(np.mean(np.square(usable), axis=1)) if usable.size else np.array([0.0])
    return {
        'channels': channels,
        'sample_width': width,
        'sample_rate': rate,
        'frames': int(nframes),
        'duration_s': round(nframes / float(rate), 3),
        'rms_dbfs': round(20.0 * math.log10(max(rms, 1e-9)), 2),
        'peak_dbfs': round(20.0 * math.log10(max(peak, 1e-9)), 2),
        'active_fraction': round(float(np.mean(frame_rms > 0.001)), 3),
        'clipping_fraction': round(float(np.mean(np.abs(samples) >= 0.999)), 5),
        'dc_offset': round(float(abs(np.mean(samples))), 5),
    }


def _as_list(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [item.strip() for item in value.split(',') if item.strip()]


def _run_dir_from_args(args: argparse.Namespace) -> Path:
    if getattr(args, 'run_dir', None):
        return Path(args.run_dir).expanduser().resolve()
    if getattr(args, 'run', None):
        return (DEFAULT_RUNS / args.run).resolve()
    raise SystemExit('Specify a run id or --run-dir.')


def _git_commit() -> str | None:
    try:
        return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None


def _studio_version() -> str | None:
    try:
        from studio import __version__
        return __version__
    except Exception:
        return None


def _write_json(path: Path, value: Any) -> None:
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


def command_generate(args: argparse.Namespace) -> int:
    import requests
    cases = load_cases(args.cases)
    if args.ids:
        wanted = set(_as_list(args.ids) or [])
        missing = wanted - {c['id'] for c in cases}
        if missing:
            raise SystemExit('Unknown case id(s): ' + ', '.join(sorted(missing)))
        cases = [c for c in cases if c['id'] in wanted]
    if args.limit:
        cases = cases[: args.limit]
    if not cases:
        raise SystemExit('No cases selected.')
    missing_audio = sorted({
        path for case in cases for key in ('prompt', 'emo_audio') if case.get(key)
        for path in [str(case[key])] if not (ROOT / path).is_file()
    })
    if missing_audio:
        raise SystemExit('Missing example audio (start the Studio once so the upstream examples downloader can fetch it): ' + ', '.join(missing_audio))
    run_dir = _run_dir_from_args(args)
    manifest_path = run_dir / 'manifest.json'
    audio_dir = run_dir / 'audio'
    if run_dir.exists():
        if not args.resume:
            raise SystemExit(f'Run directory already exists: {run_dir} (use --resume or a new --run)')
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        results = {item['id']: item for item in manifest.get('results', [])}
    else:
        audio_dir.mkdir(parents=True)
        manifest = {
            'schema': 1,
            'run': args.run if hasattr(args, 'run') else run_dir.name,
            'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'base_url': args.base_url.rstrip('/'),
            'code_commit': _git_commit(),
            'studio_version': _studio_version(),
            'cases': cases,
            'results': [],
        }
        results = {}
    try:
        health = requests.get(args.base_url.rstrip('/') + '/api/v1/health', timeout=20)
        health.raise_for_status()
        manifest['health'] = health.json()
    except Exception as exc:
        raise SystemExit(f'Studio API health check failed at {args.base_url}: {exc}')
    if manifest['health'].get('status') != 'ok':
        raise SystemExit('Studio API health is not ok: ' + str(manifest['health']))
    if any(item.get('status') == 'ok' for item in results.values()) and not args.resume:
        raise SystemExit('Refusing to overwrite results; pass --resume to continue.')
    manifest['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    _write_json(manifest_path, manifest)
    print(f'Generating {len(cases)} case(s) via {args.base_url} -> {run_dir}', flush=True)
    ok = failed = 0
    for index, case in enumerate(cases, 1):
        cid = case['id']
        previous = results.get(cid)
        if args.resume and previous and previous.get('status') == 'ok' and (run_dir / previous['audio']).is_file():
            print(f'[{index}/{len(cases)}] {cid}: already ok, skip', flush=True)
            ok += 1
            continue
        started = time.perf_counter()
        try:
            response = requests.post(args.base_url.rstrip('/') + '/api/v1/tts', data=case_to_form(case), timeout=args.timeout)
            wall = time.perf_counter() - started
            if response.status_code != 200:
                raise RuntimeError(f'HTTP {response.status_code}: {response.text[:500]}')
            if response.content[:4] != b'RIFF':
                raise RuntimeError('response is not RIFF/WAV')
            out = audio_dir / (cid + '.wav')
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(response.content)
            rec = {
                'id': cid, 'status': 'ok', 'audio': f'audio/{cid}.wav',
                'http_seconds': round(float(response.headers.get('X-Indextts-Elapsed', 'nan')), 3),
                'wall_seconds': round(wall, 3), 'bytes': len(response.content),
                'audio_seconds': round(float(response.headers.get('X-Indextts-Seconds', 'nan')), 3),
            }
            print(f'[{index}/{len(cases)}] {cid}: ok audio={out.name} {rec["audio_seconds"]:.2f}s wall={wall:.2f}s', flush=True)
            ok += 1
        except Exception as exc:
            rec = {'id': cid, 'status': 'error', 'error': str(exc)[:800]}
            failed += 1
            print(f'[{index}/{len(cases)}] {cid}: FAILED: {exc}', flush=True)
        results[cid] = rec
        manifest['results'] = [results[c['id']] for c in manifest['cases'] if c['id'] in results]
        manifest['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        _write_json(manifest_path, manifest)
    print(f'Done: {ok} ok, {failed} failed; manifest: {manifest_path}', flush=True)
    return 1 if failed else 0

def _load_asr(model_name: str, device: str):
    import whisper
    print(f'Loading Whisper {model_name!r} on {device} ...', flush=True)
    return whisper.load_model(model_name, device=device)


def _transcribe(model, path: Path, lang: str, device: str) -> str:
    result = model.transcribe(
        str(path), language=lang.lower(), fp16=(device != 'cpu'), temperature=0.0,
        beam_size=5, condition_on_previous_text=False, verbose=False,
    )
    return str(result.get('text', '')).strip()


def _load_speaker_model(name: str, device: str):
    from transformers import AutoFeatureExtractor, WavLMForXVector
    print(f'Loading speaker model {name!r} on {device} ...', flush=True)
    extractor = AutoFeatureExtractor.from_pretrained(name)
    model = WavLMForXVector.from_pretrained(name).to(device).eval()
    return extractor, model


def _embed_audio(path: Path, extractor, model, device: str):
    import librosa
    import torch
    speech, _ = librosa.load(str(path), sr=16000, mono=True)
    inputs = extractor(speech, sampling_rate=16000, return_tensors='pt')
    inputs = {key: value.to(device) for key, value in inputs.items()}
    with torch.inference_mode():
        embeddings = model(**inputs).embeddings
    return torch.nn.functional.normalize(embeddings, dim=-1)[0].cpu()


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


def _write_ratings_sheet(path: Path, cases: list[dict]) -> None:
    if path.exists():
        return
    fields = ['id', 'audio', 'lang', 'text', 'clarity_1to5', 'naturalness_1to5',
              'similarity_1to5', 'emotion_1to5', 'stability_1to5', 'notes']
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for case in cases:
            writer.writerow({'id': case['id'], 'audio': 'audio/' + case['id'] + '.wav',
                             'lang': case['lang'], 'text': case['text'],
                             'clarity_1to5': '', 'naturalness_1to5': '', 'similarity_1to5': '',
                             'emotion_1to5': '', 'stability_1to5': '', 'notes': ''})


def _write_blind_order(run_dir: Path, ok_results: list[dict]) -> dict[str, str]:
    """Copy successful renders to numbered names so a listener is not cued by ids."""
    ordered = sorted(ok_results, key=lambda rec: hashlib.sha256((run_dir.name + ':' + rec['id']).encode('utf-8')).hexdigest())
    blind_dir = run_dir / 'blind'
    blind_dir.mkdir(exist_ok=True)
    mapping: dict[str, str] = {}
    for index, rec in enumerate(ordered, 1):
        target_name = f'blind/{index:03d}.wav'
        target = run_dir / target_name
        if not target.exists():
            shutil.copyfile(run_dir / rec['audio'], target)
        mapping[target_name] = rec['id']
    _write_json(run_dir / 'blind_key.json', mapping)
    return mapping


def _summary(scores: list[dict]) -> dict:
    ok = [rec for rec in scores if rec.get('status') == 'ok']
    by_lang: dict[str, dict] = {}
    for lang in LANG_CODES:
        rows = [rec for rec in ok if rec.get('lang') == lang]
        if not rows:
            continue
        errs = [rec['asr']['error_rate'] for rec in rows if rec.get('asr')]
        sims = [rec['speaker_similarity'] for rec in rows if rec.get('speaker_similarity') is not None]
        by_lang[lang] = {'n': len(rows), 'mean_error_rate': _mean(errs), 'mean_speaker_similarity': _mean(sims)}
    errs = [rec['asr']['error_rate'] for rec in ok if rec.get('asr')]
    sims = [rec['speaker_similarity'] for rec in ok if rec.get('speaker_similarity') is not None]
    audio_fields = ('duration_s', 'rms_dbfs', 'peak_dbfs', 'active_fraction', 'clipping_fraction', 'dc_offset')
    audio = {key: _mean([rec['audio_metrics'][key] for rec in ok if rec.get('audio_metrics')]) for key in audio_fields}
    worst = [{'id': rec['id'], 'lang': rec.get('lang'), 'error_rate': rec['asr']['error_rate'],
              'hypothesis': rec['asr'].get('text', '')}
             for rec in ok if rec.get('asr')]
    worst.sort(key=lambda item: item['error_rate'], reverse=True)
    flagged = [rec for rec in ok if rec.get('asr') and rec['asr']['error_rate'] > 0.10]
    return {
        'n_cases': len(scores), 'n_ok': len(ok), 'n_flagged_asr_gt_10pct': len(flagged),
        'mean_error_rate': _mean(errs), 'mean_speaker_similarity': _mean(sims),
        'by_lang': by_lang, 'audio_mean': audio, 'worst_asr': worst[:8],
    }


def _write_report(path: Path, summary: dict, scores: list[dict], run_name: str) -> None:
    out = ['# IndexTTS Studio fixed-set automatic proxy report', '',
           f'- Run: `{run_name}`', f'- Cases: {summary["n_cases"]} (render ok: {summary["n_ok"]})',
           f'- Mean text error rate: {summary["mean_error_rate"]}',
           f'- Mean speaker similarity: {summary["mean_speaker_similarity"]}',
           f'- ASR-flagged >10%: {summary["n_flagged_asr_gt_10pct"]}', '',
           '## By language', '',
           '| Lang | n | mean text error rate | mean speaker sim |', '|---|---:|---:|---:|']
    for lang, item in summary['by_lang'].items():
        out.append(f'| {lang} | {item["n"]} | {item["mean_error_rate"]} | {item["mean_speaker_similarity"]} |')
    out += ['', '## Per case', '', '| ID | Lang | ASR error rate | Speaker sim | Duration s | RMS dBFS | Clipping |', '|---|---|---:|---:|---:|---:|---:|']
    for rec in scores:
        error = rec.get('asr', {}).get('error_rate') if rec.get('asr') else None
        sim = rec.get('speaker_similarity')
        metrics = rec.get('audio_metrics') or {}
        out.append(f'| {rec["id"]} | {rec.get("lang", "")} | {error} | {sim} | {metrics.get("duration_s")} | {metrics.get("rms_dbfs")} | {metrics.get("clipping_fraction")} |')
    out += ['', 'ASR is a proxy, not a verdict: number/name normalisation and near-homophones can cause edits. Manual blind ratings are in `ratings.csv` (fill it while listening to `blind/*.wav`; do not open `blind_key.json` first).', '']
    path.write_text('\n'.join(out), encoding='utf-8')


def command_score(args: argparse.Namespace) -> int:
    import torch
    run_dir = _run_dir_from_args(args)
    manifest_path = run_dir / 'manifest.json'
    if not manifest_path.is_file():
        raise SystemExit(f'Missing manifest: {manifest_path}')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    cases = {case['id']: case for case in manifest['cases']}
    results = {item['id']: item for item in manifest['results']}
    asr = None if args.skip_asr else _load_asr(args.asr_model, args.asr_device)
    speaker = None if args.skip_speaker else _load_speaker_model(args.speaker_model, args.speaker_device)
    prompt_embeddings: dict[str, Any] = {}
    scores: list[dict] = []
    for index, case in enumerate(manifest['cases'], 1):
        cid = case['id']
        rec = dict(results.get(cid) or {'id': cid, 'status': 'error', 'error': 'not generated'})
        rec['lang'] = case['lang']
        if rec.get('status') == 'ok':
            wav_path = run_dir / rec['audio']
            try:
                rec['audio_metrics'] = audio_metrics(wav_path)
                if asr is not None:
                    hypothesis = _transcribe(asr, wav_path, case['lang'], args.asr_device)
                    rec['asr'] = {'model': args.asr_model, 'device': args.asr_device, 'text': hypothesis,
                                  **text_error_rate(case['text'], hypothesis, case['lang'])}
                if speaker is not None:
                    extractor, model = speaker
                    prompt_path = str(ROOT / case['prompt'])
                    if prompt_path not in prompt_embeddings:
                        prompt_embeddings[prompt_path] = _embed_audio(ROOT / case['prompt'], extractor, model, args.speaker_device)
                    generated = _embed_audio(wav_path, extractor, model, args.speaker_device)
                    sim = torch.nn.functional.cosine_similarity(
                        prompt_embeddings[prompt_path].unsqueeze(0), generated.unsqueeze(0))
                    rec['speaker_similarity'] = round(float(sim.item()), 4)
                print(f'[{index}/{len(manifest["cases"])}] {cid}: scored', flush=True)
            except Exception as exc:
                rec['score_error'] = str(exc)[:800]
                print(f'[{index}/{len(manifest["cases"])}] {cid}: SCORE FAILED: {exc}', flush=True)
        scores.append(rec)
    _write_json(run_dir / 'scores.json', {
        'scored_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'run': run_dir.name,
        'asr_model': None if args.skip_asr else args.asr_model,
        'speaker_model': None if args.skip_speaker else args.speaker_model,
        'scores': scores,
    })
    summary = _summary(scores)
    _write_json(run_dir / 'summary.json', summary)
    _write_report(run_dir / 'report.md', summary, scores, run_dir.name)
    _write_ratings_sheet(run_dir / 'ratings.csv', manifest['cases'])
    ok_results = [rec for rec in scores if rec.get('status') == 'ok' and (run_dir / rec['audio']).is_file()]
    _write_blind_order(run_dir, ok_results)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    print(f'Wrote {run_dir / "report.md"}, {run_dir / "summary.json"} and {run_dir / "ratings.csv"}', flush=True)
    return 0 if all(rec.get('status') == 'ok' and 'score_error' not in rec for rec in scores) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    generate = sub.add_parser('generate', help='send the fixed cases to a running Studio API')
    generate.add_argument('--run', default='eval-' + time.strftime('%Y%m%d-%H%M%S'), help='run id under evals/quality/runs/')
    generate.add_argument('--run-dir', help='explicit run directory (overrides --run path)')
    generate.add_argument('--base-url', default='http://127.0.0.1:7860')
    generate.add_argument('--cases', default=str(DEFAULT_CASES))
    generate.add_argument('--ids', help='comma-separated case ids')
    generate.add_argument('--limit', type=int, help='first N selected cases')
    generate.add_argument('--timeout', type=int, default=300)
    generate.add_argument('--resume', action='store_true', help='continue an interrupted run, skipping ok renders')
    generate.set_defaults(func=command_generate)
    score = sub.add_parser('score', help='automatic proxies and manual rating sheet for a generated run')
    score.add_argument('run', nargs='?', help='run id under evals/quality/runs/')
    score.add_argument('--run-dir', help='explicit run directory')
    score.add_argument('--asr-model', default='small', help='Whisper model name (default: small); needs a one-time download')
    score.add_argument('--asr-device', default='cpu', choices=('cpu', 'cuda'))
    score.add_argument('--speaker-model', default='microsoft/wavlm-base-plus-sv')
    score.add_argument('--speaker-device', default='cpu', choices=('cpu', 'cuda'))
    score.add_argument('--skip-asr', action='store_true')
    score.add_argument('--skip-speaker', action='store_true')
    score.set_defaults(func=command_score)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print('Interrupted.', file=sys.stderr)
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
