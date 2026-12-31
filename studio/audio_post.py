# -*- coding: utf-8 -*-
"""Optional, opt-in post-processing for generated speech WAVs."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

SILENCE_THRESHOLD_DB = -45.0
SILENCE_PAD_MS = 80.0
PEAK_DBFS = -1.0


def _trim_silence(data: np.ndarray, sample_rate: int,
                  threshold_db: float = SILENCE_THRESHOLD_DB,
                  pad_ms: float = SILENCE_PAD_MS) -> np.ndarray:
    """Cut leading/trailing silence below threshold_db, keeping pad_ms."""
    threshold = 10.0 ** (threshold_db / 20.0)
    peak = np.max(np.abs(data), axis=1)
    loud = np.flatnonzero(peak > threshold)
    if loud.size == 0:
        return data
    pad = int(sample_rate * pad_ms / 1000.0)
    start = max(0, int(loud[0]) - pad)
    end = min(len(data), int(loud[-1]) + 1 + pad)
    return data[start:end]


def _normalize_peak(data: np.ndarray, peak_dbfs: float = PEAK_DBFS) -> np.ndarray:
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    if peak <= 0.0:
        return data
    gain = (10.0 ** (peak_dbfs / 20.0)) / peak
    return data * gain


def postprocess_wav(path: str | Path, *, normalize: bool = False,
                    trim_silence: bool = False, pause_ms: int = 0) -> Path:
    """Apply the requested post-processing in place and return the path.

    Both options default to off, so callers that do not ask for them keep the
    0.1.3 behaviour exactly.  Peak normalisation targets -1 dBFS and silence
    trimming keeps 80 ms of padding so the speech edges are not clipped.
    Optional line pauses are appended after all other processing.
    """
    src = Path(path)
    if not (normalize or trim_silence or pause_ms):
        return src
    import soundfile as sf

    data, sample_rate = sf.read(str(src), dtype="float32", always_2d=True)
    if data.size == 0:
        return src
    if trim_silence:
        data = _trim_silence(data, int(sample_rate))
    if normalize:
        data = _normalize_peak(data)
    if pause_ms:
        data = np.pad(data, ((0, round(int(sample_rate) * pause_ms / 1000)), (0, 0)))
    tmp = src.with_name(src.name + ".post.tmp.wav")
    sf.write(str(tmp), data, int(sample_rate), format="WAV", subtype="PCM_16")
    os.replace(tmp, src)
    return src
