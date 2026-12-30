# -*- coding: utf-8 -*-
import random
import time


def tts_form(prompt_path, **overrides):
    data = {
        "text": "种子测试语音。",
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
    raise AssertionError("job did not finish: " + str(job_id))


def test_apply_seed_makes_python_rng_repeatable():
    from studio.runtime import apply_seed

    state = random.getstate()
    try:
        apply_seed(1234)
        first = random.random()
        apply_seed(1234)
        second = random.random()
        assert first == second
    finally:
        random.setstate(state)


def test_sync_seed_is_applied_and_absent_means_random(studio, wav_factory, monkeypatch):
    seen = []
    monkeypatch.setattr(studio.api, "apply_seed", lambda seed: seen.append(seed))
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    response = studio.local.post("/api/v1/tts", data=tts_form(ref, seed="424242"))
    assert response.status_code == 200, response.text
    assert seen[-1] == 424242
    random_response = studio.local.post("/api/v1/tts", data=tts_form(ref))
    assert random_response.status_code == 200
    assert 0 <= seen[-1] <= 4294967295
    assert int(random_response.headers["X-Indextts-Seed"]) == seen[-1]
    # seed is applied through the RNG helper, not forwarded as an infer keyword
    assert "seed" not in studio.tts.calls[-1]


def test_seed_is_validated_and_async_job_forwards_it(studio, wav_factory, monkeypatch):
    seen = []
    monkeypatch.setattr(studio.api, "apply_seed", lambda seed: seen.append(seed))
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    assert studio.local.post("/api/v1/tts", data=tts_form(ref, seed="-1")).status_code == 422
    assert studio.local.post("/api/v1/tts", data=tts_form(ref, seed="4294967296")).status_code == 422

    created = studio.local.post("/api/v1/jobs", data=tts_form(ref, seed="777"))
    assert created.status_code == 202, created.text
    job = wait_job(studio, created.json()["id"])
    assert job["status"] == "succeeded", job
    assert seen[-1] == 777
    assert job["result"]["seed"] == 777


def test_cross_site_generation_requests_are_rejected(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    data = tts_form(ref)
    for path in ("/api/v1/tts", "/api/v1/jobs"):
        rejected = studio.local.post(path, data=data, headers={"Origin": "https://evil.example"})
        assert rejected.status_code == 403, (path, rejected.text)
        assert rejected.json()["detail"] == "拒绝跨站请求。"
        rejected2 = studio.local.post(path, data=data, headers={"Sec-Fetch-Site": "cross-site"})
        assert rejected2.status_code == 403

    allowed = studio.local.post("/api/v1/tts", data=data, headers={"Sec-Fetch-Site": "same-origin"})
    assert allowed.status_code == 200, allowed.text
    allowed_origin = studio.local.post(
        "/api/v1/tts", data=data,
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
    )
    assert allowed_origin.status_code == 200, allowed_origin.text


def test_cancel_job_rejects_cross_site(studio):
    response = studio.local.post(
        "/api/v1/jobs/job_missing/cancel", headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403


def test_apply_seed_makes_torch_rng_repeatable():
    import torch
    from studio.runtime import apply_seed

    state = torch.random.get_rng_state()
    try:
        apply_seed(987)
        first = torch.rand(1).item()
        apply_seed(987)
        second = torch.rand(1).item()
        assert first == second
    finally:
        torch.random.set_rng_state(state)


def test_apply_seed_none_leaves_rng_alone():
    from studio.runtime import apply_seed

    state = random.getstate()
    try:
        random.seed(555)
        expected = random.random()
        random.seed(555)
        apply_seed(None)
        assert random.random() == expected
    finally:
        random.setstate(state)


def test_webui_wires_seed_input_and_batch_button():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "webui.py").read_text(encoding="utf-8")
    assert "seed_input = gr.Number(" in source
    assert "(batch_run_btn, \"pending\")" in source
    assert 'api_name="gen_batch"' in source
    assert "seed_input," in source
    assert "def gen_batch(" in source
