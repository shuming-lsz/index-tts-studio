# -*- coding: utf-8 -*-
"""Whisper-based SRT subtitle export for generated audio (CPU, on demand)."""
from __future__ import annotations

import threading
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


def generate_srt(audio_path: str | Path, *, language: str | None = None,
                 model_name: str = DEFAULT_MODEL, model: Any = None) -> dict:
    """Transcribe one audio file and return {srt, segments, language}."""
    path = Path(audio_path)
    if not path.is_file():
        raise FileNotFoundError("音频文件不存在：" + str(path))
    whisper_model = model if model is not None else _load_model(model_name)
    audio = _load_audio_16k(path)
    kwargs: dict[str, Any] = {"fp16": False}
    if language:
        kwargs["language"] = LANGS.get(str(language).strip().upper(), str(language).strip().lower())
    with _TRANSCRIBE_LOCK:
        result = whisper_model.transcribe(audio, **kwargs)
    segments = list(result.get("segments") or [])
    return {
        "srt": segments_to_srt(segments),
        "segments": [
            {"start": round(float(s.get("start", 0.0)), 2),
             "end": round(float(s.get("end", 0.0)), 2),
             "text": str(s.get("text", "")).strip()}
            for s in segments if str(s.get("text", "")).strip()
        ],
        "language": result.get("language", ""),
    }
