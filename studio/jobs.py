# -*- coding: utf-8 -*-
"""Single-worker TTS queue with optional recovery of unfinished jobs."""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

TERMINAL_STATUSES = {"succeeded", "failed", "canceled"}


class JobQueueFull(Exception):
    """Raised when the bounded queue already has too many pending jobs."""


class JobNotFound(LookupError):
    """Raised when a job id does not exist."""


class JobCancelled(Exception):
    """Raised from a progress callback to abort a running job."""


def _stamp(ts: float | None) -> str | None:
    if ts is None:
        return None
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


class JobQueue:
    """Bounded FIFO with one daemon worker thread."""

    def __init__(
        self,
        runner: Callable[[str, dict, Callable[..., None]], dict[str, Any]],
        max_pending: int = 8,
        keep_finished: int = 60,
        name: str = "indextts-job-worker",
        on_discard: Callable[[dict], None] | None = None,
        state_path: str | Path | None = None,
    ) -> None:
        if max_pending < 1:
            raise ValueError("max_pending must be >= 1")
        self._runner = runner
        self._max_pending = int(max_pending)
        self._keep_finished = int(keep_finished)
        self._on_discard = on_discard
        self._state_path = Path(state_path) if state_path else None
        self._jobs: "OrderedDict[str, dict]" = OrderedDict()
        self._pending: list[str] = []
        self._cv = threading.Condition(threading.RLock())
        self._stopped = False
        self._restore()
        self._worker = threading.Thread(target=self._loop, name=name, daemon=True)
        self._worker.start()

    # ------------- public API -------------
    def submit(self, payload: dict, summary: dict | None = None) -> dict:
        with self._cv:
            if self._stopped:
                raise JobQueueFull("任务服务正在关闭，请重启后再试。")
            active = sum(1 for record in self._jobs.values() if record["status"] not in TERMINAL_STATUSES)
            if active >= self._max_pending:
                raise JobQueueFull("排队任务已满（最多 " + str(self._max_pending) + " 个）。请稍后再试。")
            job_id = "job_" + uuid.uuid4().hex[:12]
            record = {
                "id": job_id,
                "status": "queued",
                "progress": 0.0,
                "stage": "排队中",
                "created_ts": time.time(),
                "started_ts": None,
                "finished_ts": None,
                "error": None,
                "result": None,
                "payload": payload,
                "summary": dict(summary or {}),
                "cancel_requested": False,
            }
            self._jobs[job_id] = record
            self._pending.append(job_id)
            try:
                self._persist(required=True)
            except (OSError, ValueError, TypeError):
                self._pending.remove(job_id)
                self._jobs.pop(job_id)
                raise
            self._cv.notify_all()
            return self._snapshot(record)

    def get(self, job_id: str) -> dict:
        with self._cv:
            record = self._jobs.get(str(job_id))
            if record is None:
                raise JobNotFound(job_id)
            return self._snapshot(record)

    def list(self, limit: int = 20) -> list[dict]:
        with self._cv:
            ids = list(self._jobs.keys())[-max(1, int(limit)):]
            return [self._snapshot(self._jobs[i]) for i in reversed(ids)]

    def counts(self) -> dict:
        with self._cv:
            return {
                "total": len(self._jobs),
                "queued": sum(1 for r in self._jobs.values() if r["status"] == "queued"),
                "running": sum(1 for r in self._jobs.values() if r["status"] == "running"),
                "max_pending": self._max_pending,
            }

    def cancel(self, job_id: str) -> dict:
        payload_to_discard = None
        with self._cv:
            record = self._jobs.get(str(job_id))
            if record is None:
                raise JobNotFound(job_id)
            if record["status"] in TERMINAL_STATUSES:
                return self._snapshot(record)
            original = dict(record)
            pending = list(self._pending)
            if record["status"] == "queued":
                record.update(status="canceled", stage="已取消", cancel_requested=True, finished_ts=time.time())
                self._pending.remove(record["id"])
                payload_to_discard = record["payload"]
                record["payload"] = None
            else:
                # The next inference progress callback observes cancellation.
                record.update(cancel_requested=True, stage="正在取消…")
            try:
                self._persist(required=True)
            except (OSError, ValueError, TypeError):
                record.update(original)
                self._pending[:] = pending
                raise
            self._cv.notify_all()
            snapshot = self._snapshot(record)
        if payload_to_discard is not None:
            self._discard(payload_to_discard)
        return snapshot

    def raw_result(self, job_id: str) -> dict | None:
        """Internal result (may include a leading-underscore file path)."""
        with self._cv:
            record = self._jobs.get(str(job_id))
            if record is None:
                raise JobNotFound(job_id)
            result = record.get("result")
            return dict(result) if isinstance(result, dict) else None

    def active_payloads(self) -> list[dict]:
        with self._cv:
            return [dict(record["payload"]) for record in self._jobs.values()
                    if isinstance(record.get("payload"), dict)]

    def close(self, timeout: float = 2.0) -> None:
        payloads_to_discard = []
        with self._cv:
            self._stopped = True
            # In-memory queues have no restart path for waiting work.
            for job_id in self._pending if self._state_path is None else ():
                record = self._jobs.get(job_id)
                if record is not None and record["status"] == "queued":
                    record["status"] = "canceled"
                    record["stage"] = "已取消"
                    record["cancel_requested"] = True
                    record["finished_ts"] = time.time()
                    payload = record.get("payload")
                    if payload is not None:
                        payloads_to_discard.append(payload)
                        record["payload"] = None
            if self._state_path is None:
                self._pending.clear()
            self._cv.notify_all()
            self._persist()
        for payload in payloads_to_discard:
            self._discard(payload)
        if self._worker.is_alive():
            self._worker.join(timeout)

    def _restore(self) -> None:
        """Restore completed jobs and restart unfinished jobs from their saved inputs."""
        path = self._state_path
        if path is None or not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print("[Studio jobs] could not read state: " + repr(exc), flush=True)
            return
        rows = data.get("jobs") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return
        restored = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            job_id = str(row.get("id", ""))
            status = row.get("status")
            payload = row.get("payload")
            if not job_id or (status not in TERMINAL_STATUSES and
                              (status not in ("queued", "running") or not isinstance(payload, dict))):
                continue
            canceled = status not in TERMINAL_STATUSES and row.get("cancel_requested")
            recovering = status not in TERMINAL_STATUSES and not canceled
            result = row.get("result")
            restored.append({
                "id": job_id,
                "status": "queued" if recovering else "canceled" if canceled else status,
                "progress": 0.0 if recovering else float(row.get("progress") or 0.0),
                "stage": "已恢复，等待生成" if recovering else "已取消" if canceled else str(row.get("stage", "")),
                "created_ts": row.get("created_ts"),
                "started_ts": None if recovering else row.get("started_ts"),
                "finished_ts": time.time() if canceled else row.get("finished_ts"),
                "error": row.get("error"),
                "result": result if isinstance(result, dict) else None,
                "payload": payload if recovering else None,
                "summary": row.get("summary") if isinstance(row.get("summary"), dict) else {},
                "cancel_requested": bool(row.get("cancel_requested", False)),
            })
        restored.sort(key=lambda r: float(r.get("created_ts") or 0.0))
        for record in restored:
            job_id = record["id"]
            self._jobs[job_id] = record
            if record["status"] == "queued":
                self._pending.append(job_id)
        self._prune()

    def _persist(self, *, required=False) -> bool:
        """Persist active inputs and keep only the result and summary after completion."""
        path = self._state_path
        if path is None:
            return True
        rows = [dict(record) for record in self._jobs.values()]
        for row in rows:
            if row["status"] in TERMINAL_STATUSES:
                row.pop("payload", None)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            with tmp.open("w", encoding="utf-8") as stream:
                json.dump({"version": 2, "jobs": rows}, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
        except (OSError, ValueError, TypeError) as exc:
            if required:
                raise
            print("[Studio jobs] could not persist state: " + repr(exc), flush=True)
            return False
        return True

    # ------------- internals -------------
    def _discard(self, payload: dict) -> None:
        if self._on_discard is None:
            return
        try:
            self._on_discard(payload)
        except Exception as exc:  # cleanup must not break queue state
            print("[Studio jobs] discard cleanup failed: " + repr(exc), flush=True)

    def _prune(self) -> None:
        terminal = [jid for jid, rec in self._jobs.items() if rec["status"] in TERMINAL_STATUSES]
        while len(terminal) > self._keep_finished:
            self._jobs.pop(terminal.pop(0), None)

    @staticmethod
    def _public_result(result: Any) -> Any:
        if isinstance(result, dict):
            return {k: v for k, v in result.items() if not str(k).startswith("_")}
        return result

    def _snapshot(self, record: dict) -> dict:
        status = record["status"]
        position = None
        if status == "queued":
            try:
                position = self._pending.index(record["id"]) + 1
            except ValueError:
                position = None
        return {
            "id": record["id"],
            "status": status,
            "progress": round(float(record["progress"]), 3),
            "stage": record["stage"],
            "position": position,
            "created_at": _stamp(record.get("created_ts")),
            "started_at": _stamp(record.get("started_ts")),
            "finished_at": _stamp(record.get("finished_ts")),
            "error": record.get("error"),
            "result": self._public_result(record.get("result")),
            "summary": dict(record.get("summary") or {}),
            "cancel_requested": bool(record.get("cancel_requested")),
        }

    def _progress_callback(self, job_id: str):
        def callback(value=0.0, desc=None, **kwargs):
            with self._cv:
                record = self._jobs.get(job_id)
                if record is None or record.get("cancel_requested"):
                    raise JobCancelled(job_id)
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    numeric = float(record["progress"])
                record["progress"] = max(float(record["progress"]), min(max(numeric, 0.0), 1.0))
                if desc:
                    record["stage"] = str(desc)
                self._cv.notify_all()
        return callback

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._pending and not self._stopped:
                    self._cv.wait()
                if self._stopped:
                    return
                if not self._pending:
                    continue
                job_id = self._pending.pop(0)
                record = self._jobs.get(job_id)
                if record is None or record["status"] != "queued":
                    continue
                record["status"] = "running"
                record["started_ts"] = time.time()
                record["progress"] = max(float(record["progress"]), 0.01)
                record["stage"] = "开始生成"
                payload = record["payload"]
                self._persist()
                self._cv.notify_all()
            try:
                result = self._runner(job_id, payload, self._progress_callback(job_id))
            except JobCancelled:
                with self._cv:
                    record["status"] = "canceled"
                    record["stage"] = "已取消"
                    record["finished_ts"] = time.time()
            except Exception as exc:  # noqa: BLE001 - failure belongs in the job snapshot
                with self._cv:
                    record["status"] = "failed"
                    record["error"] = str(exc)[:800]
                    record["stage"] = "失败"
                    record["finished_ts"] = time.time()
            else:
                with self._cv:
                    record["status"] = "succeeded"
                    record["progress"] = 1.0
                    record["stage"] = "完成"
                    record["result"] = result
                    record["finished_ts"] = time.time()
            finally:
                with self._cv:
                    self._prune()
                    persisted = self._persist()
                    if persisted:
                        record["payload"] = None
                    self._cv.notify_all()
                if persisted and payload is not None and self._state_path is not None:
                    self._discard(payload)
