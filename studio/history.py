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
    rolling = [entry for entry in entries if not (entry.get("project") or entry.get("favorite"))]
    keep = {id(entry) for entry in rolling[-MAX_ENTRIES:]}
    text = "".join(
        json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries
        if entry.get("project") or entry.get("favorite") or id(entry) in keep
    )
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
        for key in ("job_id", "generation_id"):
            if not record.get(key):
                continue
            for previous in reversed(entries):
                if previous.get(key) == record[key]:
                    return previous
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


def search(data_dir, *, query="", project="", role="", favorites=False, limit=MAX_ENTRIES):
    fields = [(field, value.strip().casefold()) for field, value in (
        ("text", query), ("project", project), ("voice_preset", role),
    ) if value and value.strip()]
    with _LOCK:
        entries = _read_all(path_for(data_dir))
    matches = []
    for entry in reversed(entries):
        if favorites and not entry.get("favorite"):
            continue
        if any(value not in str(entry.get(field) or "").casefold() and
               (field != "text" or value not in str(entry.get("row_id") or "").casefold())
               for field, value in fields):
            continue
        matches.append(entry)
        if len(matches) >= limit:
            break
    return matches


def annotate(data_dir, entry_id, *, project=None, favorite=None):
    path = path_for(data_dir)
    with _LOCK:
        entries = _read_all(path, strict=True)
        for entry in reversed(entries):
            if entry.get("id") == entry_id:
                if project is not None:
                    name = project.strip()
                    if any(ord(char) < 32 for char in name):
                        raise ValueError("项目名称不能包含换行或控制字符。")
                    entry["project"] = name
                if favorite is not None:
                    entry["favorite"] = bool(favorite)
                _write_all(path, entries)
                return entry
    raise ValueError("未找到所选生成记录。")


def takes_for_line(data_dir, batch_id, row_id):
    with _LOCK:
        return [
            entry for entry in _read_all(path_for(data_dir))
            if entry.get("source") in ("batch", "replay") and entry.get("batch_id") == batch_id
            and entry.get("row_id") == row_id and entry.get("output")
        ]


def find_output(data_dir, audio_path):
    from .output import path_key, relocated_path

    target = path_key(audio_path)
    with _LOCK:
        entries = _read_all(path_for(data_dir))
    for entry in reversed(entries):
        output = entry.get("output")
        if output and (path_key(output) == target or path_key(relocated_path(data_dir, output)) == target):
            return entry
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
