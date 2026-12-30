# -*- coding: utf-8 -*-
"""Lightweight persistent generation history (one JSON object per line)."""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path

MAX_ENTRIES = 200
_LOCK = threading.RLock()
_NAME = "history.jsonl"


def path_for(data_dir: str | Path) -> Path:
    return Path(data_dir) / _NAME


def _read_all(path: Path, *, strict=False) -> list[dict]:
    if not path.is_file():
        return []
    entries: list[dict] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(item, dict):
                entries.append(item)
    except OSError:
        if strict:
            raise
        return []
    return entries


def _write_all(path: Path, entries: list[dict]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    text = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries[-MAX_ENTRIES:])
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def add_entry(data_dir: str | Path, entry: dict) -> dict:
    """Append one history record and return the stored copy."""
    path = path_for(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(entry)
    record.setdefault("id", "hist_" + uuid.uuid4().hex[:12])
    record.setdefault("time", time.strftime("%Y-%m-%d %H:%M:%S"))
    with _LOCK:
        entries = _read_all(path)
        entries.append(record)
        _write_all(path, entries)
    return record


def recent(data_dir: str | Path, limit: int = 20) -> list[dict]:
    with _LOCK:
        entries = _read_all(path_for(data_dir))
    return list(reversed(entries[-max(1, int(limit)):]))


def find(data_dir: str | Path, entry_id: str) -> dict | None:
    with _LOCK:
        entries = _read_all(path_for(data_dir))
    for item in reversed(entries):
        if str(item.get("id")) == str(entry_id):
            return item
    return None


def relocate_outputs(data_dir, replace_path) -> None:
    path = path_for(data_dir)
    with _LOCK:
        entries = _read_all(path, strict=True)
        changed = False
        for entry in entries:
            replacement = replace_path(entry.get("output"))
            if replacement:
                entry["output"] = replacement
                changed = True
        if changed:
            _write_all(path, entries)
