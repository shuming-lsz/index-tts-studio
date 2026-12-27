# -*- coding: utf-8 -*-
"""Output format + destination helpers for the IndexTTS Studio WebUI and REST API."""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

FORMATS = ("wav", "mp3", "flac")
DEFAULT_OUTPUT_DIR = "outputs"
DEFAULT_OUTPUT_FORMAT = "wav"
_SETTINGS_NAME = "studio-settings.json"
_FFMPEG_ENV = "INDEXTTS_FFMPEG"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def normalize_format(value) -> str:
    s = str(value or "").strip().lower().lstrip(".")
    if s not in FORMATS:
        raise ValueError("output_format must be one of: wav, mp3, flac")
    return s


def settings_path(root: str | Path) -> Path:
    return Path(root) / _SETTINGS_NAME


def load_settings(root: str | Path) -> dict:
    default = {"version": 1, "default_output_dir": DEFAULT_OUTPUT_DIR, "default_output_format": DEFAULT_OUTPUT_FORMAT}
    p = settings_path(root)
    if not p.is_file():
        return default
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default
    except Exception as exc:
        print("[Studio output] settings unreadable: " + repr(exc), flush=True)
        return default
    out = default.copy()
    value = str(data.get("default_output_dir") or "").strip()
    if value:
        out["default_output_dir"] = value
    try:
        out["default_output_format"] = normalize_format(data.get("default_output_format", DEFAULT_OUTPUT_FORMAT))
    except ValueError:
        pass
    return out


def save_settings(root: str | Path, default_output_dir: str, default_output_format: str) -> dict:
    d = str(default_output_dir or "").strip()
    if not d:
        raise ValueError("default_output_dir 不能为空。")
    fmt = normalize_format(default_output_format)
    # Validate / create the directory before saving.
    resolve_output_dir(root, d)
    data = {"version": 1, "default_output_dir": d, "default_output_format": fmt}
    p = settings_path(root)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return data


def _resolve_dir_value(root: str | Path, value: str) -> Path:
    raw = str(value or "").strip().strip('"').strip("'")
    if not raw:
        raise ValueError("输出文件夹不能为空。")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = (Path(root) / p).resolve()
    if p.exists() and not p.is_dir():
        raise ValueError("输出路径不是文件夹：" + str(p))
    p.mkdir(parents=True, exist_ok=True)
    probe = p / (".indextts_write_test_" + secrets.token_hex(4))
    try:
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        try:
            probe.unlink()
        except OSError:
            pass
        raise ValueError("输出文件夹不可写：" + str(p) + " (" + str(exc) + ")")
    return p


def resolve_output_dir(root: str | Path, custom_dir: str | None = None) -> Path:
    value = (custom_dir or "").strip()
    if not value:
        value = str(load_settings(root).get("default_output_dir", DEFAULT_OUTPUT_DIR))
    return _resolve_dir_value(root, value)


def make_output_path(root: str | Path, custom_dir: str | None, output_format: str) -> Path:
    fmt = normalize_format(output_format)
    directory = resolve_output_dir(root, custom_dir)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    for _ in range(20):
        name = "IndexTTS_" + stamp + "_" + secrets.token_hex(2) + "." + fmt
        candidate = directory / name
        if not candidate.exists():
            return candidate
    return directory / ("IndexTTS_" + stamp + "_" + secrets.token_hex(4) + "." + fmt)


def _bundled_ffmpeg_candidates():
    """Locations searched for the ffmpeg shipped next to the app."""
    roots = [Path(__file__).resolve().parent.parent / "runtime" / "bin"]
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent / "runtime" / "bin")
    for folder in roots:
        yield folder / "ffmpeg.exe"
        yield folder / "ffmpeg"


def find_ffmpeg() -> str | None:
    """Find ffmpeg: explicit env var, bundled copy, then system PATH.

    The explicit override is only used when it points to an existing file,
    otherwise lookup continues to the next source.
    """
    override = os.environ.get(_FFMPEG_ENV, "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return str(candidate)
    for candidate in _bundled_ffmpeg_candidates():
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffmpeg")


def export_audio(wav_path: str | Path, dest_path: str | Path, output_format: str) -> Path:
    """Write the generated PCM WAV to dest_path in wav / mp3 / flac format."""
    fmt = normalize_format(output_format)
    src = Path(wav_path)
    dst = Path(dest_path)
    if not src.is_file():
        raise RuntimeError("生成的临时 WAV 不存在：" + str(src))
    dst.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "wav":
        if src.resolve() != dst.resolve():
            shutil.copyfile(src, dst)
        return dst

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg，无法导出 " + fmt + "。请安装 ffmpeg 并加入 PATH。")
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if fmt == "mp3":
        cmd += ["-codec:a", "libmp3lame", "-b:a", "192k", "-f", "mp3"]
    else:
        cmd += ["-codec:a", "flac", "-f", "flac"]
    cmd += [str(dst)]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=180, creationflags=_CREATE_NO_WINDOW)
    except Exception as exc:
        raise RuntimeError("ffmpeg 转换失败：" + str(exc))
    if result.returncode != 0 or not dst.is_file() or dst.stat().st_size < 100:
        try:
            if dst.exists():
                dst.unlink()
        except OSError:
            pass
        msg = (result.stderr or b"").decode("utf-8", errors="replace")[-600:]
        raise RuntimeError("ffmpeg 转换失败：" + msg)
    return dst


def describe_settings(root: str | Path) -> dict:
    d = load_settings(root)
    try:
        resolved = str(resolve_output_dir(root))
    except Exception as exc:
        resolved = ""
        d["error"] = str(exc)
    safe = dict(d)
    safe["resolved_default_output_dir"] = resolved
    safe["formats"] = list(FORMATS)
    safe["ffmpeg_available"] = bool(find_ffmpeg())
    return safe
