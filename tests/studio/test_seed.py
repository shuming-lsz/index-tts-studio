# -*- coding: utf-8 -*-
import random
import time

import pytest


def tts_form(prompt_path, **overrides):
    data = {
        "text": "你好，这是 seed 回归测试。",
        "prompt_audio_path": str(prompt_path),
        "lang": "ZH",
        "emotion_mode": "same",
    }
    data.update(overrides)
    return {k: v for k, v in data.items() if v is not None}


def wait_job(studio, job_id, timeout=6.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = studio.local.get("/api/v1/jobs/" + job_id).json()
        if job["status"] in ("succeeded", "failed", "canceled"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish: " + job_id)


def test_sync_seed_reproduces_sampling_and_restores_rng(studio, wav_factory, monkeypatch):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    for bad in ("-1", "2147483648", "abc"):
        assert studio.local.post("/api/v1/tts", data=tts_form(ref, seed=bad)).status_code == 422

    seen = []
    original = studio.tts.infer
    def probe(**kwargs):
        seen.append(random.random())
        return original(**kwargs)
    monkeypatch.setattr(studio.tts, "infer", probe)

    import torch
    random.seed(99)
    random_state = random.getstate()
    torch.manual_seed(99)
    torch_state = torch.get_rng_state().clone()

    first = studio.local.post("/api/v1/tts", data=tts_form(ref, seed="12345"))
    assert first.status_code == 200, first.text
    assert first.headers["X-Indextts-Seed"] == "12345"
    assert random.getstate() == random_state
    assert torch.equal(torch.get_rng_state(), torch_state)

    second = studio.local.post("/api/v1/tts", data=tts_form(ref, seed="12345"))
    assert second.status_code == 200, second.text
    assert seen[0] == seen[1]
    assert random.getstate() == random_state

    third = studio.local.post("/api/v1/tts", data=tts_form(ref, seed="54321"))
    assert third.status_code == 200, third.text
    assert seen[-1] != seen[0]


def test_job_seed_reaches_worker(studio, wav_factory, monkeypatch):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    seen = []
    original = studio.tts.infer
    def probe(**kwargs):
        seen.append(random.random())
        return original(**kwargs)
    monkeypatch.setattr(studio.tts, "infer", probe)

    bad = studio.local.post("/api/v1/jobs", data=tts_form(ref, seed="-1"))
    assert bad.status_code == 422
    created = studio.local.post("/api/v1/jobs", data=tts_form(ref, seed="24680"))
    assert created.status_code == 202, created.text
    job = created.json()
    assert job["summary"].get("seed") == 24680
    final = wait_job(studio, job["id"])
    assert final["status"] == "succeeded", final
    assert len(seen) == 1
    assert seen[0] == random.Random(24680).random()
