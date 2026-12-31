"""Local, restartable line lists for the Studio batch workspace."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from . import history, output, script_tools
from .generation import resolve_seed

_BATCH_ID = re.compile(r"[0-9a-f]{32}")


def _path(data_dir, batch_id):
    if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
        raise ValueError("请选择一个批次。")
    return Path(data_dir) / "batches" / (batch_id + ".json")


def save(data_dir, batch):
    with output.OUTPUT_LOCK:
        if output.relocation_path(data_dir).is_file():
            _relocate_batch(batch, lambda path: _existing_relocation(data_dir, path))
        _save(data_dir, batch)


def _existing_relocation(data_dir, path):
    relocated = output.relocated_path(data_dir, path)
    return str(relocated) if relocated.is_file() else None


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


def load(data_dir, batch_id, *, refresh=True):
    try:
        batch = json.loads(_path(data_dir, batch_id).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError("未找到所选批次，可能已被移动或删除。") from exc
    if refresh:
        refresh_pronunciation(data_dir, batch)
    return batch


def refresh_pronunciation(data_dir, batch):
    apply = script_tools.pronunciation(script_tools.glossary_for(data_dir, batch))
    changed = 0
    for row in batch["rows"]:
        text = row["text"]
        spoken = apply(text)
        previous = row.get("spoken_text", text)
        if spoken == previous:
            continue
        _remember_result(batch, row)
        _invalidate(row)
        if spoken == text:
            row.pop("spoken_text", None)
        else:
            row["spoken_text"] = spoken
        changed += 1
    if changed:
        batch.pop("run", None)
    return changed


def choices(data_dir):
    results = []
    for path in (Path(data_dir) / "batches").glob("*.json"):
        try:
            batch = load(data_dir, path.stem, refresh=False)
            results.append((batch["created_at"], batch["title"], batch["id"]))
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return [(title, batch_id) for _, title, batch_id in sorted(results, reverse=True)]


def read_script(path):
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        return _parse_script(reader)
    except csv.Error as exc:
        raise ValueError(f"CSV 第 {reader.line_num} 行格式错误：{exc}") from exc


def _parse_script(reader):
    aliases = {"id": "id", "编号": "id", "台词编号": "id", "role": "role", "角色": "role",
               "text": "text", "台词": "text", "正文": "text", "lang": "lang", "语言": "lang"}
    columns = [aliases.get(name.strip().casefold()) for name in next(reader, [])]
    known = [name for name in columns if name]
    if not {"id", "role", "text"}.issubset(known) or len(set(known)) != len(known):
        raise ValueError("CSV 需要编号、角色、台词三列，可选语言列。每个列名只能出现一次。")
    rows, seen = [], set()
    for cells in reader:
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) != len(columns):
            raise ValueError(f"CSV 第 {reader.line_num} 行的列数不一致。")
        row = {key: value.strip() for key, value in zip(columns, cells) if key}
        line_id = row["id"]
        if not re.fullmatch(r"[\w-]{1,40}", line_id) or line_id.casefold() in seen:
            raise ValueError(f"CSV 第 {reader.line_num} 行的编号无效或重复。可用字母、数字、下划线和连字符。")
        if not row["role"] or not row["text"]:
            raise ValueError(f"CSV 第 {reader.line_num} 行缺少角色或台词。")
        seen.add(line_id.casefold())
        rows.append(row)
    if not rows:
        raise ValueError("CSV 里没有可生成的台词。")
    return rows


def create(data_dir, lines, snapshot, mode, seed, output_dir, *, use_default_output=False,
           project="", script=None, roles=None, timeline=None):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    batch = {
        "id": uuid.uuid4().hex,
        "created_at": stamp,
        "title": stamp[5:] + " · " + (project or lines[0][:32]) + f"（{len(lines)} 条）",
        "project": project,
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
    if script is not None:
        batch["roles"] = roles
        for row, item in zip(batch["rows"], script):
            row.update(id=item["id"], role=item["role"], lang=item.get("lang", "").upper())
    if timeline is not None:
        for row, cue in zip(batch["rows"], timeline, strict=True):
            row.update(id=cue["id"], start_ms=cue["start_ms"], end_ms=cue["end_ms"])
    refresh_pronunciation(data_dir, batch)
    save(data_dir, batch)
    return batch


def update_script(data_dir, batch, script, new_roles):
    if "roles" not in batch:
        raise ValueError("请打开一个从多角色 CSV 创建的批次。")
    roles = {**batch["roles"], **new_roles}
    existing = {row["id"].casefold(): row for row in batch["rows"]}
    removed = {row["id"].casefold(): row for row in batch.get("removed_rows", [])}
    rows, counts = [], {"added": 0, "changed": 0, "unchanged": 0, "removed": 0}
    for item in script:
        key = item["id"].casefold()
        role, lang = item["role"], item.get("lang", "").upper()
        settings = roles[role]["settings"]
        row = existing.pop(key, None)
        if row is None:
            row = removed.pop(key, None)
            counts["added"] += 1
            if row is None:
                row = {"id": item["id"], "seed": None, "result": None}
            else:
                _remember_result(batch, row)
            row.update(text=item["text"], role=role, lang=lang, status="pending", error="")
            _invalidate(row)
        elif (row["text"], row["role"], _row_language(batch, row)) != (
                item["text"], role, lang or settings["inference"].get("lang")):
            _remember_result(batch, row)
            row.update(text=item["text"], role=role, lang=lang, status="pending", error="")
            _invalidate(row)
            counts["changed"] += 1
        else:
            row["lang"] = lang
            counts["unchanged"] += 1
        rows.append(row)
    counts["removed"] = len(existing)
    order_changed = [row["id"] for row in rows] != [row["id"] for row in batch["rows"]]
    if order_changed or counts["changed"]:
        batch.pop("run", None)
    batch.update(rows=rows, roles=roles, removed_rows=[*removed.values(), *existing.values()])
    prefix = batch["title"].rsplit("（", 1)[0]
    batch["title"] = prefix + f"（{len(rows)} 条）"
    refresh_pronunciation(data_dir, batch)
    save(data_dir, batch)
    return counts


def row_settings(batch, row):
    if "roles" not in batch:
        return batch["settings"], batch["mode"]
    role = batch["roles"][row["role"]]
    snapshot = role["settings"]
    if row.get("lang"):
        snapshot = {**snapshot, "inference": {**snapshot["inference"], "lang": row["lang"]}}
    return snapshot, role["mode"]


def output_folder(data_dir, batch):
    if "roles" in batch:
        base = Path(batch["output_dir"])
        if batch.get("use_default_output"):
            base = output.directory_path(data_dir, output.load_settings(data_dir)["default_output_dir"])
        name = output.voice_folder(batch.get("project") or "批次")[:45].rstrip(" .")
        return base / f"{name}_{batch['id'][:12]}"
    if batch.get("use_default_output"):
        return output.result_directory(data_dir, voice_preset=batch["settings"].get("voice_preset"))
    return Path(batch["output_dir"])


def _relocate_batch(batch, replace_path):
    changed = False
    for row in [*batch["rows"], *batch.get("removed_rows", [])]:
        records = [row.get("result"), row.get("attempt"), *row.get("takes", [])]
        pinned = row.get("pinned")
        if pinned and (replacement := replace_path(pinned)) and replacement != pinned:
            row["pinned"] = replacement
            changed = True
        for record in records:
            if not record or not record.get("path"):
                continue
            replacement = replace_path(record["path"])
            if replacement and replacement != record["path"]:
                record["path"] = replacement
                changed = True
    return changed


def relocate_outputs(data_dir, replace_path):
    for _, batch_id in choices(data_dir):
        item = load(data_dir, batch_id, refresh=False)
        if _relocate_batch(item, replace_path):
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
    if action == "retake":
        return [row for row in batch["rows"] if row.get("review", {}).get("state") == "retake"]
    raise ValueError("未知的批量操作。")


def _row_language(batch, row):
    snapshot, _ = row_settings(batch, row)
    return snapshot.get("inference", {}).get("lang")


def _with_line_info(batch, row, take):
    return {"role": row.get("role"), "lang": _row_language(batch, row), **take}


def takes_for(batch, row, *, data_dir=None):
    takes = list(row.get("takes", []))
    result = row.get("result")
    if result and all(take["path"] != result["path"] for take in takes):
        takes.append(_with_line_info(batch, row, result))
    if data_dir is not None:
        paths = {output.path_key(take["path"]) for take in takes}
        for item in history.takes_for_line(data_dir, batch["id"], row["id"]):
            path = str(output.relocated_path(data_dir, item["output"]))
            if output.path_key(path) not in paths:
                role = item.get("batch_role")
                if role is None and "roles" in batch:
                    role = item.get("voice_preset")
                takes.append({"path": path, "text": item["text"], "seed": item["seed"],
                              "spoken_text": item.get("spoken_text", item["text"]),
                              "role": role, "lang": item.get("lang") or None})
                paths.add(output.path_key(path))
    return takes


def _remember_result(batch, row):
    if row.get("result"):
        row["takes"] = takes_for(batch, row)


def choose_take(data_dir, batch, row, path):
    selected = output.relocated_path(data_dir, path)
    available = takes_for(batch, row, data_dir=data_dir)
    candidate = next(
        (take for take in available
         if output.path_key(output.relocated_path(data_dir, take["path"])) == output.path_key(selected)),
        None,
    )
    if candidate is None or not selected.is_file():
        raise ValueError("找不到该版本的音频。")
    if not _is_current_take(batch, row, candidate):
        raise ValueError("该版本对应的台词、角色或语言与当前脚本不同。")
    path = str(selected)
    candidate = {**candidate, "path": path}
    _remember_result(batch, row)
    if all(take["path"] != path for take in row.get("takes", [])):
        row.setdefault("takes", []).append(dict(candidate))
    if (row.get("result") or {}).get("path") != path:
        _reset_review(row)
    row.update(result=dict(candidate), pinned=path, status="completed", error="")
    row.pop("attempt", None)
    save(data_dir, batch)


def _is_current_take(batch, row, take):
    return (take.get("text"), take.get("role"), take.get("lang"), take.get("spoken_text", take.get("text"))) == (
        row["text"], row.get("role"), _row_language(batch, row), row.get("spoken_text", row["text"]),
    )


def _reset_review(row):
    if "review" in row:
        row["review"]["state"] = "pending"


def review_row(row, state, note):
    if state not in script_tools.REVIEW_STATES:
        raise ValueError("未知的审听状态。")
    if state == "approved" and (row["status"] != "completed" or not row.get("result")):
        raise ValueError("请先生成当前台词，再标记通过。")
    row["review"] = {"state": state, "note": str(note or "").strip()}
    if state == "retake":
        row.pop("pinned", None)


def _invalidate(row):
    row.update(status="pending", error="")
    row.pop("pinned", None)
    row.pop("attempt", None)
    _reset_review(row)


def set_line_options(row, options):
    if row.get("line_options", {}) != options:
        row["line_options"] = options
        _invalidate(row)


def edit(row, text):
    if not text:
        raise ValueError("台词不能为空。")
    if text != row["text"]:
        row["text"] = text
        _invalidate(row)


def generate_rows(data_dir, batch, rows, *, use_new_seed, render, should_pause=None, remember_run=False,
                  prepare=None):
    """Persist each transition so successful and interrupted lines can be recovered."""
    for row in rows:
        if should_pause is not None and should_pause():
            break
        active_run = batch.get("run") if remember_run else None
        attempt = row.get("attempt") if row["status"] == "running" else None
        previously_started = attempt or (active_run and active_run.get("started") == row["id"])
        if row["seed"] is None or (use_new_seed and not previously_started):
            role_seed = batch.get("roles", {}).get(row.get("role"), {}).get("seed", batch["seed"])
            row["seed"] = resolve_seed(-1 if use_new_seed else role_seed)
        if prepare is not None and attempt is None:
            row["attempt"] = {"id": uuid.uuid4().hex, "path": str(prepare(row))}
        row.update(status="running", error="")
        if active_run is not None:
            active_run["started"] = row["id"]
        save(data_dir, batch)
        yield row
        try:
            path = render(row)
        except Exception as exc:
            row.update(status="failed", error=str(exc)[:400])
        else:
            _remember_result(batch, row)
            take = {"path": str(path), "seed": row["seed"], "text": row["text"]}
            if row.get("spoken_text"):
                take["spoken_text"] = row["spoken_text"]
            if batch["settings"]:
                take = _with_line_info(batch, row, take)
            versions = row.setdefault("takes", [])
            if all(old["path"] != take["path"] for old in versions):
                versions.append(take)
            if not row.get("pinned"):
                row["result"] = take
                _reset_review(row)
            row["status"] = "completed"
        row.pop("attempt", None)
        if active_run is not None:
            active_run["remaining"].remove(row["id"])
            active_run.pop("started", None)
            if not active_run["remaining"]:
                batch.pop("run", None)
        save(data_dir, batch)


def export_delivery(data_dir, batch, *, add_subtitles=None):
    """Package the current audio selections in script order."""
    items, missing = [], []
    for row in batch["rows"]:
        path = output.relocated_path(data_dir, (row.get("result") or {}).get("path") or "")
        if (row["status"] != "completed" and not row.get("pinned")) or not path.is_file():
            missing.append(row["id"])
        else:
            items.append((row, path))
    if missing:
        preview = "、".join(missing[:12]) + ("…" if len(missing) > 12 else "")
        raise ValueError(f"还有 {len(missing)} 条台词没有当前成品：{preview}。")
    root = Path(data_dir) / "outputs" / "gradio_tmp"
    root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="delivery_", dir=root))
    name = output.voice_folder(batch.get("project") or "配音批次")[:45].rstrip(" .")
    target = folder / f"{name}.zip"
    manifest = io.StringIO(newline="")
    writer = csv.writer(manifest)
    writer.writerow(("顺序", "编号", "角色", "语言", "台词", "音频", "字幕", "种子", "字幕时间"))
    width = max(3, len(str(len(items))))
    try:
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for index, (row, path) in enumerate(items, 1):
                take = _with_line_info(batch, row, row["result"])
                stem = f"{index:0{width}}_台词_{row['id']}"
                audio_name = f"音频/{stem}{path.suffix.lower()}"
                subtitle = path.with_suffix(".srt")
                subtitle_name, timing = "", ""
                archive.write(path, audio_name)
                if subtitle.is_file():
                    subtitle_name, timing = f"字幕/{stem}.srt", "已有字幕"
                    archive.write(subtitle, subtitle_name)
                elif add_subtitles is not None:
                    result = add_subtitles(path, take.get("lang"), take.get("text") or row["text"])
                    srt = (result.get("srt") or "").strip()
                    if not srt:
                        raise ValueError(f"台词 {row['id']} 无法生成字幕。")
                    subtitle_name = f"字幕/{stem}.srt"
                    timing = "估算" if result.get("alignment") == "script_estimated" else "对齐"
                    archive.writestr(subtitle_name, srt + "\n")
                writer.writerow((index, row["id"], take.get("role") or batch["settings"].get("voice_preset") or "",
                                 take.get("lang") or "", take.get("text") or row["text"], audio_name,
                                 subtitle_name, take.get("seed", ""), timing))
            archive.writestr("交付清单.csv", manifest.getvalue().encode("utf-8-sig"))
    except Exception:
        target.unlink(missing_ok=True)
        folder.rmdir()
        raise
    return target
