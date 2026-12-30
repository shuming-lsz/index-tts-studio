# -*- coding: utf-8 -*-
from __future__ import annotations

import math
import struct
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def write_tone(path, seconds=1.0, rate=16000, freq=220.0):
    """Write a small mono PCM WAV tone used as a stand-in for real audio."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    total = int(seconds * rate)
    fade = max(1, int(0.04 * rate))
    frames = bytearray()
    for i in range(total):
        envelope = min(1.0, i / fade, (total - i) / fade)
        sample = int(12000 * envelope * math.sin(2 * math.pi * freq * i / rate))
        frames.extend(struct.pack("<h", sample))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))
    return path


@pytest.fixture(autouse=True)
def _clean_studio_env(monkeypatch):
    for name in ("INDEXTTS_API_KEY", "INDEXTTS_STUDIO_DATA", "INDEXTTS_FFMPEG"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def wav_factory():
    return write_tone


class FakeTTS:
    """Minimal stand-in for IndexTTS2 so API tests never load a model."""

    model_version = "2.5-test"
    device = "cpu"
    low_vram = False

    def __init__(self):
        self.calls = []

    def normalize_emo_vec(self, values, apply_bias=True):
        return [float(v) * 0.5 for v in values]

    def infer(self, **kwargs):
        self.calls.append(dict(kwargs))
        out = Path(kwargs["output_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        write_tone(out, seconds=0.25)
        return str(out)


@pytest.fixture
def studio(tmp_path, request):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import studio.api as api

    api._REGISTERED = False
    if getattr(api, "_JOB_QUEUE", None) is not None:
        api._JOB_QUEUE.close()
        api._JOB_QUEUE = None
    with api._API_STATS_LOCK:
        api._API_STATS.update({"requests_ok": 0, "requests_failed": 0, "audio_seconds_total": 0.0, "elapsed_seconds_total": 0.0})
        api._API_RECENT.clear()
    with api._RATE_LOCK:
        api._RATE_HITS.clear()

    root = tmp_path / "app"
    root.mkdir()
    fake = FakeTTS()
    family = getattr(request, "param", None)
    if family:
        fake.studio_model_family = family
        fake.model_version = family
        fake.studio_model_revision = "a" * 40
    app = FastAPI()
    api.register_studio_api(app, fake, root, host="127.0.0.1")
    local = TestClient(app, client=("127.0.0.1", 50000))
    remote = TestClient(app, client=("192.168.1.20", 50000))
    yield SimpleNamespace(app=app, local=local, remote=remote, tts=fake, root=root, api=api)
    local.close()
    remote.close()
    if getattr(api, "_JOB_QUEUE", None) is not None:
        api._JOB_QUEUE.close()
        api._JOB_QUEUE = None
    api._REGISTERED = False
