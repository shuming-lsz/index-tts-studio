"""Local, restartable line lists for the Studio batch workspace."""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
import uuid
from pathlib import Path

from . import output
from .generation import resolve_seed

_BATCH_ID = re.compile(r"[0-9a-f]{32}")


def _path(data_dir, batch_id):
    if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
        raise ValueError("请选择一个批次。")
    return Path(data_dir) / "batches" / (batch_id + ".json")


def save(data_dir, batch):
    with output.OUTPUT_LOCK:
        if output.relocation_path(data_dir).is_file():
            for row in batch["rows"]:
                result = row.get("result")
                if result and result.get("path"):
                    path = output.relocated_path(data_dir, result["path"])
                    if path.is_file():
                        result["path"] = str(path)
        _save(data_dir, batch)


def _save(data_dir, batch):
    path = _path(data_dir, batch["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
        ) as temp:
            temp_path = Path(temp.name)
            json.dump(batch, temp, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def load(data_dir, batch_id):
    try:
        return json.loads(_path(data_dir, batch_id).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError("未找到所选批次，可能已被移动或删除。") from exc


def choices(data_dir):
    results = []
    for path in (Path(data_dir) / "batches").glob("*.json"):
        try:
            batch = load(data_dir, path.stem)
            results.append((batch["created_at"], batch["title"], batch["id"]))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return [(title, batch_id) for _, title, batch_id in sorted(results, reverse=True)]


def create(data_dir, lines, snapshot, mode, seed, output_dir, *, use_default_output=False):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    batch = {
        "id": uuid.uuid4().hex,
        "created_at": stamp,
        "title": stamp[5:] + " · " + lines[0][:32] + f"（{len(lines)} 条）",
        "settings": snapshot,
        "mode": mode,
        "seed": seed,
        "output_dir": str(output_dir),
        "use_default_output": use_default_output,
        "rows": [
            {"id": str(index), "text": line, "status": "pending", "seed": None, "result": None, "error": ""}
            for index, line in enumerate(lines, start=1)
        ],
    }
    save(data_dir, batch)
    return batch


def output_folder(data_dir, batch):
    if batch.get("use_default_output"):
        return output.result_directory(data_dir, voice_preset=batch["settings"].get("voice_preset"))
    return Path(batch["output_dir"])


def relocate_outputs(data_dir, replace_path):
    for _, batch_id in choices(data_dir):
        item = load(data_dir, batch_id)
        changed = False
        for row in item["rows"]:
            result = row.get("result")
            if result and (replacement := replace_path(result.get("path"))):
                result["path"] = replacement
                changed = True
        if changed:
            _save(data_dir, item)


def selected_rows(batch, selection):
    ids = set(selection or [])
    return [row for row in batch["rows"] if row["id"] in ids]


def rows_to_run(batch, selection, action):
    if action == "pending":
        return [row for row in batch["rows"] if row["status"] == "pending"]
    if action == "failed":
        return [row for row in batch["rows"] if row["status"] in ("failed", "running")]
    if action == "selected":
        return selected_rows(batch, selection)
    raise ValueError("未知的批量操作。")


def edit(row, text):
    if not text:
        raise ValueError("台词不能为空。")
    if text != row["text"]:
        row.update(text=text, status="pending", error="")


def generate_rows(data_dir, batch, rows, *, use_new_seed, render):
    """Persist each transition so successful and interrupted lines can be recovered."""
    for row in rows:
        if row["seed"] is None or use_new_seed:
            row["seed"] = resolve_seed(-1 if use_new_seed else batch["seed"])
        row.update(status="running", error="")
        save(data_dir, batch)
        yield row
        try:
            output = render(row)
        except Exception as exc:
            row.update(status="failed", error=str(exc)[:400])
        else:
            row.update(
                status="completed",
                result={"path": str(output), "seed": row["seed"], "text": row["text"]},
            )
        save(data_dir, batch)
