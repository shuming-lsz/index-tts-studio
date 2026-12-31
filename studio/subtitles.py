# -*- coding: utf-8 -*-
"""Whisper-based SRT subtitle export for generated audio (CPU, on demand)."""
from __future__ import annotations

import re
import threading
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "small"
LANGS = {"ZH": "zh", "EN": "en", "JA": "ja", "AR": "ar", "ES": "es"}

_MODEL_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, Any] = {}
_TRANSCRIBE_LOCK = threading.Lock()


def srt_timestamp(seconds: float) -> str:
    """Format seconds as an SRT timestamp (HH:MM:SS,mmm)."""
    ms = max(0, int(round(float(seconds) * 1000)))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return "%02d:%02d:%02d,%03d" % (hours, minutes, secs, millis)


def segments_to_srt(segments: list[dict]) -> str:
    """Convert Whisper-like segment dicts (start/end/text) to SRT text."""
    blocks = []
    index = 1
    for seg in segments or []:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        try:
            start = float(seg.get("start", 0.0))
            end = float(seg.get("end", start))
        except (TypeError, ValueError):
            continue
        if end < start:
            end = start
        blocks.append("%d\n%s --> %s\n%s\n" % (index, srt_timestamp(start), srt_timestamp(end), text))
        index += 1
    return "\n".join(blocks)


def _load_model(model_name: str = DEFAULT_MODEL):
    """Load (and cache) the Whisper model on CPU.  Lazy: only on first use."""
    with _MODEL_LOCK:
        model = _MODEL_CACHE.get(model_name)
        if model is None:
            import whisper

            model = whisper.load_model(model_name, device="cpu")
            _MODEL_CACHE[model_name] = model
        return model


def _load_audio_16k(path: Path):
    """Read a WAV/FLAC etc. as 16 kHz mono float32 (no ffmpeg subprocess)."""
    import numpy as np
    import soundfile as sf

    data, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1)
    if int(sample_rate) != 16000:
        import librosa

        mono = librosa.resample(mono, orig_sr=int(sample_rate), target_sr=16000)
    return np.ascontiguousarray(mono, dtype=np.float32)


def _alignment_text(text):
    return "".join(char for char in unicodedata.normalize("NFKD", text).casefold() if char.isalnum())


def align_script(transcript, segments, duration):
    """Map the written cues to Whisper's word times without changing their wording."""
    import numpy as np

    cues = [cue.strip() for cue in re.split(r"[\r\n]+|(?<=[。！？；])|(?<=[.!?;])(?=\s|$)", transcript)
            if cue.strip()]
    normalized = [_alignment_text(cue) for cue in cues]
    script = "".join(normalized)
    word_text, start_times, end_times = [], [], []
    for segment in segments:
        words = segment.get("words") or [segment]
        for word in words:
            letters = _alignment_text(str(word.get("word") or word.get("text") or ""))
            if not letters:
                continue
            start = min(duration, max(0.0, float(word["start"])))
            end = min(duration, max(start, float(word["end"])))
            edges = np.linspace(start, end, len(letters) + 1)
            word_text.append(letters)
            start_times.extend(edges[:-1])
            end_times.extend(edges[1:])
    recognized = "".join(word_text)
    matcher = SequenceMatcher(None, script, recognized, autojunk=max(len(script), len(recognized)) > 8000)
    anchors = [(i + offset, j + offset) for i, j, length in matcher.get_matching_blocks()
               for offset in range(length)]
    coverage = len(anchors) / max(1, len(script))
    aligned = coverage >= 0.25
    if aligned:
        script_points, word_points = zip(*anchors)
        points = (-1, *script_points, len(script))
        starts = np.interp(range(len(script)), points, [0.0, *(start_times[i] for i in word_points), duration])
        ends = np.interp(range(len(script)), points, [0.0, *(end_times[i] for i in word_points), duration])
    else:
        edges = np.linspace(0.0, duration, max(1, len(script)) + 1)
        starts, ends = edges[:-1], edges[1:]

    results, position, previous_end = [], 0, 0.0
    for cue, letters in zip(cues, normalized):
        count = len(letters)
        if not count and results:
            results[-1]["text"] += "\n" + cue
            continue
        if not count and script:
            results.append({"start": 0.0, "end": 0.0, "text": cue})
            continue
        start = max(previous_end, float(starts[position]))
        end = max(start, float(ends[position + max(1, count) - 1]))
        if results and results[-1]["start"] == results[-1]["end"]:
            cue = results.pop()["text"] + "\n" + cue
        results.append({"start": start, "end": end, "text": cue})
        position += count
        previous_end = end
    return results, "script_aligned" if aligned else "script_estimated", round(coverage, 3)


def normalize_language(language):
    code = (language or "").strip().lower()
    if code in ("", "auto"):
        return None
    if code.upper() in LANGS:
        return LANGS[code.upper()]
    from whisper.tokenizer import LANGUAGES

    if code not in LANGUAGES:
        raise ValueError(f"Whisper 不支持字幕语言「{language}」。")
    return code


def generate_srt(audio_path: str | Path, *, language: str | None = None,
                 model_name: str = DEFAULT_MODEL, model: Any = None, transcript: str | None = None) -> dict:
    """Use Whisper for speech timing and optionally preserve a supplied script."""
    path = Path(audio_path)
    if not path.is_file():
        raise FileNotFoundError("音频文件不存在：" + str(path))
    whisper_model = model if model is not None else _load_model(model_name)
    audio = _load_audio_16k(path)
    kwargs: dict[str, Any] = {"fp16": False}
    if code := normalize_language(language):
        kwargs["language"] = code
    if transcript and transcript.strip():
        kwargs["word_timestamps"] = True
    with _TRANSCRIBE_LOCK:
        result = whisper_model.transcribe(audio, **kwargs)
    segments = list(result.get("segments") or [])
    alignment = {}
    if kwargs.get("word_timestamps"):
        segments, mode, coverage = align_script(transcript, segments, len(audio) / 16000)
        alignment = {"alignment": mode, "alignment_coverage": coverage}
    return {
        **alignment,
        "srt": segments_to_srt(segments),
        "segments": [
            {"start": round(float(s.get("start", 0.0)), 2),
             "end": round(float(s.get("end", 0.0)), 2),
             "text": str(s.get("text", "")).strip()}
            for s in segments if str(s.get("text", "")).strip()
        ],
        "language": result.get("language", ""),
    }
