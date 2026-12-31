"""Plan and apply a change of Studio's output root."""
from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path

from . import batch, history, output

_GENERATED_NAME = re.compile(r"IndexTTS_(?:\d{8}_\d{6}_[a-f0-9]{4,8}|job_[a-f0-9]{12})(?:_\d+)*", re.I)
_BATCH_FOLDER = re.compile(r".+_[a-f0-9]{12}")
_BATCH_LINE = re.compile(r"台词_[\w-]+(?:\.v\d+)?(?:_\d+)*")


def _inventory(source: Path, destination: Path):
    """List only Studio-generated audio and matching subtitles, one directory deep."""
    groups = defaultdict(list)
    if not source.is_dir():
        return groups
    folders = [(source, output.UNASSIGNED_FOLDER)]
    for child in source.iterdir():
        if child.name.casefold() in output.STUDIO_WORK_FOLDERS or not child.is_dir() or child.resolve() != child:
            continue
        if destination != source and child.is_relative_to(destination) and destination.is_relative_to(source):
            continue
        folders.append((child, child.name))
    for folder, group in folders:
        script_folder = folder != source and _BATCH_FOLDER.fullmatch(folder.name)
        for audio in sorted(folder.iterdir()):
            generated = _GENERATED_NAME.fullmatch(audio.stem) or (script_folder and _BATCH_LINE.fullmatch(audio.stem))
            if (audio.suffix.lower().lstrip(".") not in output.FORMATS or not generated
                    or not audio.is_file() or audio.resolve() != audio):
                continue
            subtitle = audio.with_suffix(".srt")
            groups[group].append((audio, subtitle if subtitle.is_file() and subtitle.resolve() == subtitle else None))
    return groups


def plan(data_dir, new_dir: str) -> dict:
    with output.OUTPUT_LOCK:
        source = output.directory_path(data_dir, output.load_settings(data_dir)["default_output_dir"])
        destination = output.directory_path(data_dir, new_dir)
        notice = ""
        try:
            groups = _inventory(source, destination) if source != destination else {}
        except OSError:
            groups = {}
            notice = "无法读取原目录，仍可更改后续保存位置。"
        return {
            "source": str(source), "destination": str(destination), "changed": source != destination,
            "notice": notice,
            "groups": [
                {"name": name, "audio": len(files), "subtitles": len({subtitle for _, subtitle in files if subtitle})}
                for name, files in sorted(groups.items(), key=lambda item: item[0].casefold())
            ],
        }


def _signature(path: Path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _same_content(source: Path, target: Path) -> bool:
    return target.is_file() and target.resolve() == target and filecmp.cmp(source, target, shallow=False)


def _targets(audio: Path, subtitle: Path | None, folder: Path):
    number = 1
    while True:
        stem = audio.stem if number == 1 else f"{audio.stem}_{number}"
        dest_audio = folder / (stem + audio.suffix)
        dest_subtitle = folder / (stem + ".srt")
        audio_free = not os.path.lexists(dest_audio) or _same_content(audio, dest_audio)
        subtitle_free = not os.path.lexists(dest_subtitle) or (subtitle is not None and _same_content(subtitle, dest_subtitle))
        if audio_free and subtitle_free:
            return dest_audio, dest_subtitle if subtitle else None
        number += 1


def _copy_verified(source: Path, target: Path) -> None:
    if _same_content(source, target):
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".studio-copy-", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        shutil.copy2(source, temporary)
        if not _same_content(source, temporary):
            raise OSError(f"副本校验失败：{source}")
        if os.name == "nt":
            os.rename(temporary, target)  # Windows rename fails if the target already exists.
        else:
            os.link(temporary, target)  # Publish atomically without replacing an existing file.
    finally:
        temporary.unlink(missing_ok=True)


def _remember_moves(data_dir, moves):
    path = output.relocation_path(data_dir)
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        previous = {}
    if not isinstance(previous, dict):
        raise ValueError("输出迁移记录损坏，原文件已保留。")
    previous.update(moves)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(previous, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def change_settings(data_dir, new_dir, output_format, *, action="leave", groups=None, expected_source=None, progress=None):
    """Verify all copies before committing links and deleting any original."""
    if action not in {"leave", "copy", "move"}:
        raise ValueError("请选择处理原文件的方式。")
    fmt = output.normalize_format(output_format)
    with output.OUTPUT_LOCK:
        source = output.directory_path(data_dir, output.load_settings(data_dir)["default_output_dir"])
        destination = output.directory_path(data_dir, new_dir)
        if expected_source is not None and source != Path(expected_source):
            raise ValueError("默认输出文件夹已改变，请重新打开确认窗口。")
        if source == destination or action == "leave":
            return {"settings": output.save_settings(data_dir, new_dir, fmt), "audio": 0, "subtitles": 0, "kept": 0}

        available = _inventory(source, destination)
        if groups is not None and (not groups or not set(groups) <= available.keys()):
            raise ValueError("请重新选择要处理的角色文件夹。")
        selected = available.keys() if groups is None else dict.fromkeys(groups)
        total = sum(len(available[name]) for name in selected)
        output.resolve_output_dir(data_dir, str(destination))
        processed = 0
        copies = {}
        for name in selected:
            folder = destination / name
            if folder.resolve() != folder:
                raise ValueError(f"目标子文件夹指向其他位置：{folder}")
            folder.mkdir(exist_ok=True)
            for audio, subtitle in available[name]:
                if progress:
                    progress((processed, max(1, total)), desc=f"正在核验副本 {processed + 1} / {total}")
                dest_audio, dest_subtitle = _targets(audio, subtitle, folder)
                for original, target in ((audio, dest_audio), (subtitle, dest_subtitle)):
                    if original is not None and original != target:
                        signature = _signature(original)
                        _copy_verified(original, target)
                        copies[original] = (target, signature)
                processed += 1

        kept = 0
        if action == "move" and copies:
            moves = {output.path_key(original): str(target) for original, (target, _) in copies.items()}

            def replace_path(value):
                return moves.get(output.path_key(value)) if isinstance(value, str) and value else None

            _remember_moves(data_dir, moves)
            history.relocate_outputs(data_dir, replace_path)
            batch.relocate_outputs(data_dir, replace_path)
        settings = output.save_settings(data_dir, new_dir, fmt)
        if action == "move":
            for original, (target, signature) in copies.items():
                try:
                    if _signature(original) == signature and _same_content(original, target):
                        original.unlink()
                    else:
                        kept += 1
                except OSError:
                    kept += 1
        return {"settings": settings, "audio": processed, "subtitles": sum(p.suffix == ".srt" for p in copies), "kept": kept}


def result_message(result, action):
    if action == "leave":
        return "已保存默认输出设置。"
    label = "已迁移" if action == "move" else "已复制"
    message = f"{label} {result['audio']} 个音频和 {result['subtitles']} 个字幕。"
    if result["kept"]:
        message += f" {result['kept']} 个原文件因占用或变更而保留。"
    return message
