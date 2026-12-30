# -*- coding: utf-8 -*-
from collections import deque
import hashlib
import json
import threading
import time

import pytest
from fastapi import HTTPException


def tts_form(prompt_path, **overrides):
    data = {
        "text": "你好，这是步骤四的测试语音。",
        "prompt_audio_path": str(prompt_path),
        "lang": "ZH",
        "emotion_mode": "same",
    }
    data.update(overrides)
    return {k: v for k, v in data.items() if v is not None}


def wait_job(studio, job_id, timeout=6.0, headers=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = studio.local.get("/api/v1/jobs/" + job_id, headers=headers).json()
        if job["status"] in ("succeeded", "failed", "canceled"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish: " + str(job_id))


def wait_until(predicate, timeout=4.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("condition not reached in time")


def test_api_key_is_hashed_never_returned_again_and_no_reveal(studio):
    secret = "sk-step4-hash-test-123456"
    created = studio.local.post("/api/v1/admin/keys", data={"name": "step4", "key": secret})
    assert created.status_code == 200
    payload = created.json()
    assert payload["secret"] == secret
    key_id = payload["key"]["id"]

    store_path = studio.root / "data" / "api-keys.json"
    store_text = store_path.read_text(encoding="utf-8")
    store = json.loads(store_text)
    entry = store["keys"][0]
    assert "key" not in entry
    assert entry["key_hash"] == hashlib.sha256(secret.encode("utf-8")).hexdigest()
    assert secret not in store_text
    assert entry["key_masked"] != secret

    listed = studio.local.get("/api/v1/admin/keys").json()
    assert secret not in json.dumps(listed)
    assert "key_hash" not in json.dumps(listed)
    assert studio.local.post(f"/api/v1/admin/keys/{key_id}/reveal").status_code == 404


def test_query_param_api_key_is_rejected(studio, wav_factory):
    secret = "sk-step4-query-test-123456"
    assert studio.local.post("/api/v1/admin/keys", data={"name": "query", "key": secret}).status_code == 200
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    denied = studio.local.post("/api/v1/tts?api_key=" + secret, data=tts_form(ref))
    assert denied.status_code == 401
    allowed = studio.local.post("/api/v1/tts", data=tts_form(ref), headers={"X-API-Key": secret})
    assert allowed.status_code == 200


def test_legacy_plaintext_key_is_migrated_to_hash(studio, wav_factory):
    legacy = "sk-legacy-plaintext-987654"
    store = {
        "version": 1,
        "require_key": True,
        "keys": [{"id": "key_legacy", "name": "旧 Key", "key": legacy, "enabled": True,
                  "created_at": "2026-01-01 00:00:00", "last_used_at": None, "use_count": 0}],
    }
    path = studio.root / "data" / "api-keys.json"
    path.write_text(json.dumps(store, ensure_ascii=False), encoding="utf-8")
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    response = studio.local.post("/api/v1/tts", data=tts_form(ref), headers={"X-API-Key": legacy})
    assert response.status_code == 200, response.text
    text = path.read_text(encoding="utf-8")
    assert legacy not in text
    migrated = json.loads(text)["keys"][0]
    assert migrated["key_hash"] == hashlib.sha256(legacy.encode("utf-8")).hexdigest()
    assert "key" not in migrated
    assert migrated["use_count"] == 1


def test_rate_limit_returns_429(studio, wav_factory, monkeypatch):
    monkeypatch.setattr(studio.api, "RATE_LIMIT_PER_MINUTE", 2)
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    assert studio.local.post("/api/v1/tts", data=tts_form(ref)).status_code == 200
    assert studio.local.post("/api/v1/tts", data=tts_form(ref)).status_code == 200
    limited = studio.local.post("/api/v1/tts", data=tts_form(ref))
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers
    assert "请求过于频繁" in limited.json()["detail"]


def test_rate_limit_ignores_unverified_key_headers_when_auth_is_off(studio, wav_factory, monkeypatch):
    monkeypatch.setattr(studio.api, "RATE_LIMIT_PER_MINUTE", 2)
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    for fake_key in ("fake-key-one", "fake-key-two"):
        response = studio.local.post(
            "/api/v1/tts", data=tts_form(ref), headers={"X-API-Key": fake_key},
        )
        assert response.status_code == 200, response.text
    limited = studio.local.post(
        "/api/v1/tts", data=tts_form(ref), headers={"X-API-Key": "fake-key-three"},
    )
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


def test_rate_limit_has_a_separate_bucket_for_each_verified_key(studio, wav_factory, monkeypatch):
    monkeypatch.setattr(studio.api, "RATE_LIMIT_PER_MINUTE", 2)
    key_a = "sk-step4-rate-limit-key-a-123456"
    key_b = "sk-step4-rate-limit-key-b-654321"
    for name, key in (("rate-a", key_a), ("rate-b", key_b)):
        created = studio.local.post("/api/v1/admin/keys", data={"name": name, "key": key})
        assert created.status_code == 200, created.text
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    for _ in range(2):
        response = studio.local.post("/api/v1/tts", data=tts_form(ref), headers={"X-API-Key": key_a})
        assert response.status_code == 200, response.text
    assert studio.local.post("/api/v1/tts", data=tts_form(ref), headers={"X-API-Key": key_a}).status_code == 429

    # A different verified key has its own bucket instead of sharing A's.
    assert studio.local.post("/api/v1/tts", data=tts_form(ref), headers={"X-API-Key": key_b}).status_code == 200


def test_expired_rate_limit_buckets_are_removed(studio, wav_factory):
    stale_at = time.time() - studio.api._RATE_WINDOW_SECONDS - 1.0
    with studio.api._RATE_LOCK:
        studio.api._RATE_HITS["ip:stale"] = deque([stale_at])
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    assert studio.local.post("/api/v1/tts", data=tts_form(ref)).status_code == 200
    with studio.api._RATE_LOCK:
        assert "ip:stale" not in studio.api._RATE_HITS


def test_text_and_upload_size_limits(studio, wav_factory, monkeypatch):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    too_long = "字" * (studio.api.MAX_TEXT_CHARS + 1)
    response = studio.local.post("/api/v1/tts", data=tts_form(ref, text=too_long))
    assert response.status_code == 413

    monkeypatch.setattr(studio.api, "MAX_UPLOAD_BYTES", 100)
    data = tts_form(ref)
    data.pop("prompt_audio_path")
    response = studio.local.post(
        "/api/v1/tts", data=data,
        files={"prompt_audio": ("big.wav", b"x" * 101, "audio/wav")},
    )
    assert response.status_code == 413
    assert "过大" in response.json()["detail"]


def test_upload_count_and_total_size_are_bounded(studio, monkeypatch):
    for path in ("/api/v1/tts", "/api/v1/jobs"):
        data = {"text": "你好", "lang": "ZH", "emotion_mode": "same"}
        too_many = [("prompt_audios", (f"ref-{i}.wav", b"RIFFxxxx", "audio/wav")) for i in range(9)]
        response = studio.local.post(path, data=data, files=too_many)
        assert response.status_code == 413, (path, response.text)
        assert "最多" in response.json()["detail"]

        monkeypatch.setattr(studio.api, "MAX_TOTAL_UPLOAD_BYTES", 100)
        response = studio.local.post(
            path, data=data, files=[("prompt_audios", ("big.wav", b"x" * 101, "audio/wav"))],
        )
        assert response.status_code == 413, (path, response.text)
        assert "总大小" in response.json()["detail"]
    assert studio.tts.calls == []


def test_path_policy_blocks_local_paths_only_when_exposed():
    from studio.api import _check_path_policy

    _check_path_policy(True, "C:/any/ref.wav", "C:/any/emo.wav", "C:/any/out")
    with pytest.raises(HTTPException) as exc:
        _check_path_policy(False, "C:/any/ref.wav", None, None)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException):
        _check_path_policy(False, None, None, "C:/Windows/Temp/out")
    with pytest.raises(HTTPException):
        _check_path_policy(False, None, None, "../outside")
    _check_path_policy(False, None, None, "safe-relative-dir")


def test_jobs_submit_poll_and_fetch_audio(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    data = tts_form(ref, emotion_mode="vector", emo_vector='{"happy": 0.8}')
    created = studio.local.post("/api/v1/jobs", data=data)
    assert created.status_code == 202, created.text
    job = created.json()
    assert job["id"].startswith("job_")
    assert job["status"] == "queued"
    assert created.headers["location"] == "/api/v1/jobs/" + job["id"]

    final = wait_job(studio, job["id"])
    assert final["status"] == "succeeded", final
    assert final["progress"] == 1.0
    result = final["result"]
    assert result["format"] == "wav"
    assert result["audio_url"] == "/api/v1/jobs/" + job["id"] + "/audio"
    assert result["audio_seconds"] == pytest.approx(0.25, abs=0.04)
    saved = studio.root / "data" / "outputs" / "未归档" / result["filename"]
    assert saved.is_file()

    audio = studio.local.get(result["audio_url"])
    assert audio.status_code == 200
    assert audio.content[:4] == b"RIFF"
    assert audio.headers["content-type"].startswith("audio/wav")
    assert studio.tts.calls[-1]["emo_vector"][0] == pytest.approx(0.4)

    listed = studio.local.get("/api/v1/jobs").json()
    assert listed["jobs"][0]["id"] == job["id"]
    assert listed["total"] >= 1
    assert studio.local.get("/api/v1/stats").json()["requests_ok"] == 1
    root = studio.root / "data" / "outputs"
    migrated = studio.local.post("/api/v1/admin/output-settings", data={
        "default_output_dir": "migrated", "default_output_format": "wav",
        "old_output_root": str(root), "old_output_action": "move",
    })
    assert migrated.status_code == 200, migrated.text
    assert not saved.exists() and studio.local.get(result["audio_url"]).content == audio.content


def test_jobs_queue_cap_and_cancel_queued_via_api(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    gate = threading.Event()
    original = studio.tts.infer

    def slow_infer(**kwargs):
        cb = getattr(studio.tts, "gr_progress", None)
        if callable(cb):
            cb(0.2, "blocked in test")
        gate.wait(5)
        return original(**kwargs)

    studio.tts.infer = slow_infer
    q = studio.api._JOB_QUEUE
    try:
        first = studio.local.post("/api/v1/jobs", data=tts_form(ref))
        assert first.status_code == 202
        first_id = first.json()["id"]
        wait_until(lambda: studio.local.get("/api/v1/jobs/" + first_id).json()["status"] == "running")

        old_max = q._max_pending
        q._max_pending = 1
        full = studio.local.post("/api/v1/jobs", data=tts_form(ref))
        assert full.status_code == 429
        q._max_pending = old_max

        jobs_dir = studio.root / "data" / "jobs"
        before_second = {p.name for p in jobs_dir.iterdir() if p.is_dir()}
        second = studio.local.post("/api/v1/jobs", data=tts_form(ref))
        assert second.status_code == 202
        second_id = second.json()["id"]
        assert second.json()["status"] == "queued"
        second_dirs = {p.name for p in jobs_dir.iterdir() if p.is_dir()} - before_second
        assert len(second_dirs) == 1
        canceled = studio.local.post("/api/v1/jobs/" + second_id + "/cancel")
        assert canceled.status_code == 200
        assert canceled.json()["status"] == "canceled"
        assert studio.local.get("/api/v1/jobs/" + second_id + "/audio").status_code == 409
        assert not any((jobs_dir / name).exists() for name in second_dirs)

        gate.set()
        final = wait_job(studio, first_id)
        assert final["status"] == "succeeded", final
    finally:
        gate.set()
        try:
            q._max_pending = 8
        except Exception:
            pass


def test_jobs_require_auth_when_key_enabled(studio, wav_factory):
    secret = "sk-step4-jobs-auth-123456"
    assert studio.local.post("/api/v1/admin/keys", data={"name": "jobs-auth", "key": secret}).status_code == 200
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    denied = studio.local.post("/api/v1/jobs", data=tts_form(ref))
    assert denied.status_code == 401
    allowed = studio.local.post("/api/v1/jobs", data=tts_form(ref), headers={"X-API-Key": secret})
    assert allowed.status_code == 202
    final = wait_job(studio, allowed.json()["id"], headers={"X-API-Key": secret})
    assert final["status"] == "succeeded"


def test_register_removes_stale_job_dirs_from_a_previous_process(tmp_path):
    from types import SimpleNamespace
    from fastapi import FastAPI
    import studio.api as api

    stale = tmp_path / "app" / "data" / "jobs" / "req_stale_leftover"
    stale.mkdir(parents=True)
    (stale / "prompt.wav").write_bytes(b"leftover")
    previous_registered = api._REGISTERED
    previous_queue = api._JOB_QUEUE
    try:
        if previous_queue is not None:
            previous_queue.close()
        api._REGISTERED = False
        api._JOB_QUEUE = None
        fake = SimpleNamespace(infer=lambda **kwargs: None)
        api.register_studio_api(FastAPI(), fake, tmp_path / "app", host="127.0.0.1", port=7860)
        assert not stale.exists()
    finally:
        if api._JOB_QUEUE is not None:
            api._JOB_QUEUE.close()
            api._JOB_QUEUE = None
        api._REGISTERED = previous_registered
