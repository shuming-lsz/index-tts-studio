# -*- coding: utf-8 -*-
import json
import threading
import time

import pytest

from studio.jobs import JobNotFound, JobQueue


def _wait_final(queue, job_id, timeout=4.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        snap = queue.get(job_id)
        if snap["status"] in ("succeeded", "failed", "canceled"):
            return snap
        time.sleep(0.01)
    raise AssertionError("job did not finish" + str(job_id))


def test_job_queue_persists_terminal_jobs_across_instances(tmp_path):
    state = tmp_path / "jobs-state.json"

    def runner(job_id, payload, progress):
        return {"ok": True, "_file": str(tmp_path / "out.wav")}

    first = JobQueue(runner, keep_finished=10, state_path=state)
    try:
        job_id = first.submit({"text": "hi"}, {"text_chars": 2})["id"]
        assert _wait_final(first, job_id)["status"] == "succeeded"
    finally:
        first.close()

    assert state.is_file()
    text = state.read_text(encoding="utf-8")
    assert "payload" not in text
    assert "text\"" not in text  # payload content (the prompt text) is never stored

    second = JobQueue(runner, keep_finished=10, state_path=state)
    try:
        assert second.get(job_id)["status"] == "succeeded"
        assert second.get(job_id)["summary"] == {"text_chars": 2}
        assert second.raw_result(job_id)["_file"].endswith("out.wav")
        assert second.counts()["total"] == 1
    finally:
        second.close()


def test_restore_skips_unfinished_jobs_and_tolerates_corrupt_state(tmp_path):
    state = tmp_path / "jobs.json"
    state.write_text('{"version": 1, "jobs": ['
        '{"id": "j_run", "status": "running", "created_ts": 1, "summary": {}},'
        '{"id": "j_done", "status": "succeeded", "progress": 1.0, "stage": "完成",'
        ' "created_ts": 2, "finished_ts": 3, "result": {"ok": true}, "summary": {}}]}',
        encoding="utf-8")
    queue = JobQueue(lambda *a: {"ok": True}, state_path=state)
    try:
        with pytest.raises(JobNotFound):
            queue.get("j_run")
        assert queue.get("j_done")["status"] == "succeeded"
    finally:
        queue.close()

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    queue2 = JobQueue(lambda *a: {"ok": True}, state_path=broken)
    try:
        assert queue2.counts()["total"] == 0
    finally:
        queue2.close()


def tts_form(prompt_path, **overrides):
    data = {
        "text": "持久化任务测试语音。",
        "prompt_audio_path": str(prompt_path),
        "lang": "ZH",
        "emotion_mode": "same",
    }
    data.update(overrides)
    return {k: v for k, v in data.items() if v is not None}


def test_api_jobs_survive_register_restart(studio, wav_factory):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import studio.api as api

    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    created = studio.local.post("/api/v1/jobs", data=tts_form(ref))
    assert created.status_code == 202, created.text
    job_id = created.json()["id"]
    deadline = time.time() + 6
    while time.time() < deadline:
        snap = studio.local.get("/api/v1/jobs/" + job_id).json()
        if snap["status"] in ("succeeded", "failed", "canceled"):
            break
        time.sleep(0.02)
    assert snap["status"] == "succeeded", snap

    state_file = studio.root / "data" / "jobs-state.json"
    assert state_file.is_file()

    # Simulate a process restart: drop the old queue and re-register on the same data dir.
    api._JOB_QUEUE.close()
    api._REGISTERED = False
    app2 = FastAPI()
    api.register_studio_api(app2, studio.tts, studio.root, host="127.0.0.1")
    client2 = TestClient(app2, client=("127.0.0.1", 50000))
    try:
        got = client2.get("/api/v1/jobs/" + job_id)
        assert got.status_code == 200, got.text
        assert got.json()["status"] == "succeeded"
        audio = client2.get("/api/v1/jobs/" + job_id + "/audio")
        assert audio.status_code == 200
        assert len(audio.content) > 100
        listed = client2.get("/api/v1/jobs").json()
        assert any(j["id"] == job_id for j in listed["jobs"])
    finally:
        client2.close()



def test_api_restores_interrupted_job_with_original_seed_and_copied_reference(studio, wav_factory):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    entered, release = threading.Event(), threading.Event()
    infer = studio.tts.infer

    def hold_first(**kwargs):
        entered.set()
        assert release.wait(8)
        return infer(**kwargs)

    studio.tts.infer = hold_first
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    old = studio.api._JOB_QUEUE
    try:
        first = studio.local.post("/api/v1/jobs", data=tts_form(ref))
        assert first.status_code == 202 and entered.wait(4)
        second = studio.local.post("/api/v1/jobs", data=tts_form(ref, text="中断后恢复。"))
        assert second.status_code == 202, second.text
        job_id = second.json()["id"]
        ref.unlink()
        old.close(timeout=0)
    finally:
        release.set()
        old.close(timeout=8)

    state_file = studio.root / "data" / "jobs-state.json"
    state = json.loads(state_file.read_text(encoding="utf-8"))
    pending = next(row for row in state["jobs"] if row["id"] == job_id)
    assert pending["status"] == "queued"
    assert pending["payload"]["prompt_path"] != str(ref)
    seed = pending["payload"]["seed"]
    pending.update(status="running", progress=0.7, stage="生成中")
    state_file.write_text(json.dumps(state), encoding="utf-8")

    studio.api._REGISTERED = False
    app = FastAPI()
    studio.api.register_studio_api(app, studio.tts, studio.root)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        restored = _wait_final(studio.api._JOB_QUEUE, job_id)
        assert restored["status"] == "succeeded", restored
        assert restored["result"]["seed"] == seed
        assert client.get(restored["result"]["audio_url"]).content.startswith(b"RIFF")
