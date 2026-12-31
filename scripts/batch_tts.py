# -*- coding: utf-8 -*-
r"""Submit a text file or a multi-role Studio CSV through the async job API.

Usage (after the Studio window/server is running):
    .venv\Scripts\python.exe scripts\batch_tts.py lines.txt --prompt examples\voice_03.wav
    ... --lang ZH --output-format mp3 --download-dir batch-out --api-key sk-...

The CLI keeps at most one active job in flight (the model itself is serial),
prints progress and reports a non-zero exit code if any line fails.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.batch import read_script

TERMINAL = {"succeeded", "failed", "canceled"}


def _default_base() -> str:
    return os.environ.get("INDEXTTS_BASE_URL", "http://127.0.0.1:7860").rstrip("/")


def _wait_job(session, base, job_id, headers, timeout):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = session.get(base + "/api/v1/jobs/" + job_id, headers=headers, timeout=30)
        response.raise_for_status()
        job = response.json()
        if job.get("status") != last:
            last = job.get("status")
            print("  status=" + str(last) + " stage=" + str(job.get("stage", "")), flush=True)
        if job.get("status") in TERMINAL:
            return job
        time.sleep(0.5)
    raise TimeoutError("job did not finish in " + str(timeout) + " seconds: " + job_id)


def _role_mappings(values, option, convert):
    roles = {}
    for item in values:
        role, separator, value = item.partition("=")
        role, value = role.strip(), value.strip()
        if not separator or not role or not value or role in roles:
            raise ValueError(f"{option} expects a unique ROLE=VALUE for each role: {item}")
        roles[role] = convert(value)
    return roles


def _audio_path(value):
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"Audio file not found: {path}")
    return str(path)


def _input_rows(args):
    path = Path(args.text_file)
    if path.suffix.lower() == ".csv":
        return read_script(path), True
    rows = [{"text": line.strip()} for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not rows:
        raise ValueError(f"No non-empty lines in {path}")
    return rows, False


def _payloads(args):
    rows, script = _input_rows(args)
    prompts = _role_mappings(args.role_prompt, "--role-prompt", _audio_path)
    voices = _role_mappings(args.role_voice, "--role-voice", str)
    if prompts.keys() & voices.keys():
        raise ValueError("A role must use either --role-prompt or --role-voice.")
    if not script and (prompts or voices):
        raise ValueError("Role mappings require a CSV input.")
    if args.prompt and args.voice:
        raise ValueError("Use --prompt for a reference recording or --voice for a built-in voice.")
    prompt = _audio_path(args.prompt) if args.prompt else None
    emotion_path = _audio_path(args.emo_audio) if args.emo_audio else None
    if args.emotion_mode == "reference" and not emotion_path:
        raise ValueError("--emotion-mode reference requires --emo-audio.")
    if args.emotion_mode == "vector" and not args.emo_vector:
        raise ValueError("--emotion-mode vector requires --emo-vector.")
    if emotion_path and args.emotion_mode != "reference":
        raise ValueError("--emo-audio requires --emotion-mode reference.")
    project = args.project if args.project is not None else (Path(args.text_file).stem if script else "")
    shared = {"emotion_mode": args.emotion_mode, "output_format": args.output_format,
              "duration_factor": args.duration_factor}
    for key, value in (("emo_vector", args.emo_vector), ("emo_audio_path", emotion_path),
                       ("output_dir", args.output_dir), ("project", project)):
        if value:
            shared[key] = value
    payloads = []
    for row in rows:
        role = row.get("role")
        payload = {**shared, "text": row["text"]}
        lang = row.get("lang") or args.lang
        if lang:
            payload["lang"] = lang.upper()
        if role in prompts:
            payload["prompt_audio_path"] = prompts[role]
        elif role in voices:
            payload["voice"] = voices[role]
        elif prompt:
            payload["prompt_audio_path"] = prompt
        elif args.voice:
            payload["voice"] = args.voice
        else:
            raise ValueError(f"No voice mapping for role {role}." if role else "Provide --prompt or --voice.")
        if script:
            payload.update(role=role, row_id=row["id"])
        payloads.append(payload)
    return payloads


def _download_path(directory, result, payload, job_id):
    row_id = payload.get("row_id")
    format_name = payload["output_format"]
    if not row_id:
        return directory / Path(result.get("filename") or f"{job_id}.{format_name}").name
    base = f"台词_{row_id}"
    target = directory / f"{base}.{format_name}"
    take = 1
    while target.exists():
        take += 1
        target = directory / f"{base}.v{take}.{format_name}"
    return target


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Batch text-to-speech through IndexTTS Studio jobs API")
    parser.add_argument("text_file", help="UTF-8 line list or CSV with id,role,text and optional lang")
    parser.add_argument("--prompt", help="default reference voice audio path")
    parser.add_argument("--voice", help="default built-in voice code")
    parser.add_argument("--role-prompt", action="append", default=[], metavar="ROLE=PATH")
    parser.add_argument("--role-voice", action="append", default=[], metavar="ROLE=CODE")
    parser.add_argument("--project", help="history project name; defaults to the CSV filename")
    parser.add_argument("--lang", help="language code supported by the current model")
    parser.add_argument("--emotion-mode", default="same", choices=["same", "vector", "reference"])
    parser.add_argument("--emo-vector", default="", help='e.g. {"happy":0.8} (for vector mode)')
    parser.add_argument("--emo-audio", help="emotion reference audio path (for reference mode)")
    parser.add_argument("--output-format", default="wav", choices=["wav", "mp3", "flac"])
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--duration-factor", default="1.0")
    parser.add_argument("--base-url", default=_default_base())
    parser.add_argument("--api-key", default=os.environ.get("INDEXTTS_API_KEY", ""))
    parser.add_argument("--download-dir", default="", help="optional local folder to copy the returned audio into")
    parser.add_argument("--timeout", type=float, default=600.0)
    args = parser.parse_args(argv)

    try:
        payloads = _payloads(args)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    base = args.base_url.rstrip("/")
    headers = {"X-API-Key": args.api_key} if args.api_key else {}
    download_dir = Path(args.download_dir) if args.download_dir else None
    if download_dir is not None:
        download_dir.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    failed = 0
    for idx, payload in enumerate(payloads, 1):
        prefix = f"{payload['row_id']} · {payload['role']} · " if "row_id" in payload else ""
        preview = payload["text"][:60].replace("\n", " ")
        print(f"[{idx}/{len(payloads)}] {prefix}{preview}", flush=True)
        response = session.post(base + "/api/v1/jobs", data=payload, headers=headers, timeout=60)
        if response.status_code == 429:
            print("  queue full, waiting 10s and retrying...", flush=True)
            time.sleep(10)
            response = session.post(base + "/api/v1/jobs", data=payload, headers=headers, timeout=60)
        if response.status_code != 202:
            print("  submit failed: HTTP " + str(response.status_code) + " " + response.text[:300])
            failed += 1
            continue
        job = response.json()
        job_id = job["id"]
        try:
            final = _wait_job(session, base, job_id, headers, args.timeout)
        except Exception as exc:
            print("  FAILED: " + str(exc))
            failed += 1
            continue
        if final.get("status") != "succeeded":
            print("  FAILED: " + str(final.get("error") or final.get("status")))
            failed += 1
            continue
        result = final.get("result") or {}
        print("  OK: " + str(result.get("filename", "")) + " (" + str(result.get("audio_seconds", "?")) + "s audio)", flush=True)
        if download_dir is not None:
            audio = session.get(base + str(result.get("audio_url", "")), headers=headers, timeout=120)
            if audio.status_code == 200:
                target = _download_path(download_dir, result, payload, job_id)
                target.write_bytes(audio.content)
                print("  saved: " + str(target))
            else:
                print("  download failed: HTTP " + str(audio.status_code))
                failed += 1
    print(f"Done: {len(payloads) - failed}/{len(payloads)} jobs succeeded.")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
