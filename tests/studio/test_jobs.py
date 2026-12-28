# -*- coding: utf-8 -*-
import threading
import time

import pytest

from studio.jobs import JobCancelled, JobNotFound, JobQueue, JobQueueFull


def _wait_for(predicate, timeout=4.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("condition not reached in time")


def _final(queue, job_id, timeout=4.0):
    return _wait_for(lambda: (lambda j: j if j["status"] in ("succeeded", "failed", "canceled") else None)(queue.get(job_id)), timeout)


def test_job_queue_runs_and_reports_result_and_progress():
    seen = []

    def runner(job_id, payload, progress):
        progress(0.3, "阶段一")
        seen.append((job_id, payload))
        return {"ok": True, "_file": "hidden"}

    queue = JobQueue(runner, max_pending=4, keep_finished=10)
    try:
        submitted = queue.submit({"text": "hi"}, {"chars": 2})
        assert submitted["status"] == "queued"
        assert submitted["position"] == 1
        final = _final(queue, submitted["id"])
        assert final["status"] == "succeeded"
        assert final["progress"] == 1.0
        assert final["result"] == {"ok": True}  # _file is private
        assert final["summary"] == {"chars": 2}
        assert seen and seen[0][0] == submitted["id"]
        assert queue.list()[0]["id"] == submitted["id"]
        assert queue.counts()["total"] == 1
    finally:
        queue.close()


def test_job_queue_cap_and_cancel_queued():
    gate = threading.Event()
    discarded = []

    def runner(job_id, payload, progress):
        gate.wait(5)
        return {"ok": True}

    queue = JobQueue(runner, max_pending=2, keep_finished=10, on_discard=discarded.append)
    try:
        first = queue.submit({}, {})
        _wait_for(lambda: queue.get(first["id"])["status"] == "running")
        second = queue.submit({}, {})
        assert second["status"] == "queued"
        with pytest.raises(JobQueueFull):
            queue.submit({}, {})
        canceled = queue.cancel(second["id"])
        assert canceled["status"] == "canceled"
        assert discarded == [{}]
        gate.set()
        assert _final(queue, first["id"])["status"] == "succeeded"
    finally:
        gate.set()
        queue.close()


def test_job_queue_close_discards_queued_payloads():
    gate = threading.Event()
    discarded = []

    def runner(job_id, payload, progress):
        gate.wait(5)
        return {"ok": True}

    queue = JobQueue(runner, max_pending=4, on_discard=discarded.append)
    try:
        first = queue.submit({"id": 1}, {})
        _wait_for(lambda: queue.get(first["id"])["status"] == "running")
        second = queue.submit({"id": 2}, {})
        third = queue.submit({"id": 3}, {})
        queue.close(timeout=0.05)
        assert sorted(p["id"] for p in discarded) == [2, 3]
        assert queue.get(second["id"])["status"] == "canceled"
        assert queue.get(third["id"])["status"] == "canceled"
    finally:
        gate.set()
        queue.close()


def test_job_queue_cancel_running_is_best_effort_and_failure_is_reported():
    def slow_runner(job_id, payload, progress):
        for i in range(300):
            time.sleep(0.01)
            progress(min(0.99, 0.1 + i * 0.003), "working")
        return {"ok": True}

    queue = JobQueue(slow_runner, max_pending=2)
    try:
        job_id = queue.submit({}, {})["id"]
        _wait_for(lambda: queue.get(job_id)["status"] == "running")
        assert queue.cancel(job_id)["cancel_requested"] is True
        final = _final(queue, job_id)
        assert final["status"] == "canceled"
        assert queue.cancel(job_id)["status"] == "canceled"  # idempotent
    finally:
        queue.close()

    def broken_runner(job_id, payload, progress):
        raise RuntimeError("boom")

    queue2 = JobQueue(broken_runner, max_pending=2)
    try:
        final = _final(queue2, queue2.submit({}, {})["id"])
        assert final["status"] == "failed"
        assert "boom" in (final["error"] or "")
        with pytest.raises(JobNotFound):
            queue2.get("job_missing")
    finally:
        queue2.close()
