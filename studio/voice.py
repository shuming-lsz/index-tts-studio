# -*- coding: utf-8 -*-
"""Local voice-reference library: score multiple same-speaker clips and pick the best one.

This does NOT combine multiple voices inside the model. It evaluates available clips
with lightweight signal heuristics and lets the user pick one auto-selected clip as
the normal single IndexTTS reference.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import shutil
import time
from pathlib import Path
from typing import Any


AUDIO_EXTENSIONS = (
    ".wav", ".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac",
    ".webm", ".aif", ".aiff", ".wma", ".amr",
)


def require_audio(path: str | Path) -> None:
    """Read a small audio sample using the same decoders as model input."""
    import audioread
    import soundfile

    try:
        with soundfile.SoundFile(str(path)) as audio:
            if audio.read(1).size:
                return
    except (OSError, RuntimeError):
        # Match librosa's fallback for formats libsndfile cannot read.
        try:
            with audioread.audio_open(str(path)) as audio:
                if next(iter(audio), b""):
                    return
        except (OSError, audioread.DecodeError):
            pass
    raise ValueError("请选择可读取的音频文件（如 WAV、MP3 或 FLAC）。")


def _lib_path(root: str | Path) -> Path:
    return Path(root) / "voice-library.json"


def _files_dir(root: str | Path) -> Path:
    return Path(root) / "voice-library"


def load_library(root: str | Path) -> dict:
    p = _lib_path(root)
    if not p.is_file():
        return {"version": 1, "items": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            return {"version": 1, "items": []}
        return data
    except Exception as exc:
        print("[Studio voice library] unreadable: " + repr(exc), flush=True)
        return {"version": 1, "items": []}


def _save(root: str | Path, data: dict) -> None:
    p = _lib_path(root)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def sorted_items(root: str | Path) -> list[dict]:
    items = [x for x in load_library(root).get("items", []) if isinstance(x, dict)]
    for x in items:
        try:
            x["_score"] = float(x.get("score", 0))
        except Exception:
            x["_score"] = 0.0
    return sorted(items, key=lambda x: (x.get("_score", 0), float(x.get("duration", 0) or 0)), reverse=True)


def item_path(root: str | Path, item: dict) -> Path:
    rel = str(item.get("file", ""))
    p = Path(rel)
    if not p.is_absolute():
        p = Path(root) / p
    return p


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def analyze_audio(path: str | Path) -> dict:
    """Return heuristic reference quality metrics. Not a model-based listener score."""
    try:
        import numpy as np
        import librosa
        p = Path(path)
        y, sr = librosa.load(str(p), sr=16000, mono=True)
        y = np.asarray(y, dtype=np.float32)
        if y.size < 1600:
            return {"ok": False, "score": 0, "error": "音频太短或无法解析", "advice": "不可用"}
        if not np.isfinite(y).all():
            y = np.nan_to_num(y)
        duration = float(len(y) / float(sr))
        peak = float(np.max(np.abs(y)))
        peak_db = 20.0 * math.log10(max(peak, 1e-8))
        clip_ratio = float(np.mean(np.abs(y) >= 0.98))
        trimmed, _ = librosa.effects.trim(y, top_db=35)
        speech_duration = float(len(trimmed) / float(sr))
        rms = librosa.feature.rms(y=y, frame_length=400, hop_length=160)[0]
        quiet = float(np.percentile(rms, 10))
        loud = float(np.percentile(rms, 90))
        snr_db = 20.0 * math.log10((loud + 1e-7) / (quiet + 1e-7))
        active_ratio = float(np.mean(np.abs(y) > max(0.01, peak * 0.05)))

        if duration < 1:
            duration_score = 0.05
        elif duration < 5:
            duration_score = 0.15 + 0.85 * (duration - 1) / 4
        elif duration <= 15:
            duration_score = 1.0
        else:
            duration_score = max(0.55, 1.0 - (duration - 15) / 60.0)
        snr_score = max(0.0, min(1.0, (snr_db - 12.0) / 24.0))
        clip_score = max(0.0, min(1.0, 1.0 - clip_ratio / 0.01))
        activity_score = max(0.0, min(1.0, active_ratio / 0.45))
        level_score = max(0.0, min(1.0, (peak_db + 36.0) / 18.0)) if peak_db < -18 else 1.0
        score = 100.0 * (0.30 * duration_score + 0.25 * snr_score + 0.20 * clip_score + 0.15 * activity_score + 0.10 * level_score)
        score = int(round(score))

        advice = []
        if duration < 3:
            advice.append("偏短")
        elif duration < 5:
            advice.append("稍短")
        if duration > 15:
            advice.append("超过15秒，模型只取前15秒")
        if clip_ratio > 0.003:
            advice.append("可能削波")
        if snr_db < 18:
            advice.append("背景噪声可能偏大")
        if active_ratio < 0.25:
            advice.append("静音偏多")
        if peak_db < -24:
            advice.append("音量偏低")
        if not advice:
            advice.append("适合作为参考")
        return {
            "ok": True,
            "score": score,
            "duration": round(duration, 2),
            "speech_duration": round(speech_duration, 2),
            "snr_db": round(snr_db, 1),
            "clip_ratio": round(clip_ratio, 5),
            "active_ratio": round(active_ratio, 3),
            "peak_db": round(peak_db, 1),
            "advice": "；".join(advice),
        }
    except Exception as exc:
        return {"ok": False, "score": 0, "error": str(exc)[:200], "advice": "无法解析"}


def add_files(root: str | Path, files: list, names: list[str] | None = None) -> tuple[list[dict], dict]:
    """Copy uploaded audio candidates into the local library and score each."""
    root = Path(root)
    _files_dir(root).mkdir(parents=True, exist_ok=True)
    lib = load_library(root)
    existing_hashes = {str(x.get("sha256", "")): x for x in lib.get("items", []) if x.get("sha256")}
    results = []
    for idx, raw in enumerate(files):
        src = Path(str(raw))
        original = Path(str(names[idx])) if names and idx < len(names) and names[idx] else src
        name = Path(original).name
        if not src.is_file():
            results.append({"name": name, "status": "failed", "message": "文件不存在"})
            continue
        try:
            digest = _sha256(src)
            if digest in existing_hashes:
                results.append({"name": name, "status": "duplicate", "message": "已存在：" + str(existing_hashes[digest].get("name", "")), "item": existing_hashes[digest]})
                continue
            info = analyze_audio(src)
            if not info.get("ok"):
                results.append({"name": name, "status": "failed", "message": info.get("error", "无法解析")})
                continue
            ext = src.suffix.lower()
            if ext not in AUDIO_EXTENSIONS:
                ext = ".wav"
            existing_ids = {str(x.get("id", "")) for x in lib.get("items", [])}
            item_id = "voice_" + secrets.token_hex(4)
            while item_id in existing_ids:
                item_id = "voice_" + secrets.token_hex(4)
            dest = _files_dir(root) / (item_id + ext)
            shutil.copy2(str(src), str(dest))
            item = {
                "id": item_id,
                "name": name,
                "file": "voice-library/" + dest.name,
                "sha256": digest,
                "duration": info["duration"],
                "speech_duration": info["speech_duration"],
                "score": info["score"],
                "snr_db": info["snr_db"],
                "clip_ratio": info["clip_ratio"],
                "active_ratio": info["active_ratio"],
                "peak_db": info["peak_db"],
                "advice": info["advice"],
                "added_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            lib.setdefault("items", []).append(item)
            existing_hashes[digest] = item
            results.append({"name": name, "status": "added", "message": "已收录 · " + str(info["score"]) + " 分", "item": item})
        except Exception as exc:
            results.append({"name": name, "status": "failed", "message": str(exc)[:200]})
    _save(root, lib)
    return results, lib


def delete_item(root: str | Path, item_id: str) -> dict | None:
    root = Path(root)
    lib = load_library(root)
    found = None
    kept = []
    for item in lib.get("items", []):
        if str(item.get("id")) == str(item_id):
            found = item
        else:
            kept.append(item)
    if found is None:
        return None
    lib["items"] = kept
    _save(root, lib)
    p = item_path(root, found)
    try:
        if p.is_file():
            p.unlink()
    except OSError as exc:
        print("[Studio voice library] could not remove file: " + repr(exc), flush=True)
    return found


def choice_label(item: dict) -> str:
    return str(item.get("name", "?")) + " · " + str(item.get("score", 0)) + "分 · " + str(item.get("duration", 0)) + "s"


def best_item(root: str | Path) -> dict | None:
    items = sorted_items(root)
    return items[0] if items else None


def _esc(s) -> str:
    import html
    return html.escape(str(s))


def render_library_html(root: str | Path, message: str = "", is_error: bool = False, active_path: str | None = None) -> str:
    items = sorted_items(root)
    msg = ('<div class="voice-lib-msg ' + ('err' if is_error else 'ok') + '">' + _esc(message) + '</div>') if message else ""
    if not items:
        return ('<div class="voice-lib-empty"><b>素材库还是空的</b><p>一次上传同一说话人的多段参考音频，点「分析并入库」。系统会给出参考质量分，并推荐最适合的一条。</p></div>' + msg)
    rows = []
    for i, item in enumerate(items):
        badge = '<span class="voice-best">推荐</span>' if i == 0 else ''
        if active_path and os.path.abspath(str(item_path(root, item))) == os.path.abspath(str(active_path)):
            badge += '<span class="voice-active">当前参考</span>'
        p = item_path(root, item)
        missing = '' if p.is_file() else ' <span style="color:#ffb3c1">文件缺失</span>'
        rows.append(
            '<tr' + (' class="voice-best-row"' if i == 0 else '') + '><td>' + str(i + 1) + '</td>'
            '<td><b>' + _esc(item.get('name', '')) + '</b>' + badge + missing + '</td>'
            '<td>' + _esc(item.get('duration', 0)) + ' 秒</td>'
            '<td><span class="voice-score">' + _esc(item.get('score', 0)) + '</span></td>'
            '<td>' + _esc(item.get('advice', '')) + '</td></tr>'
        )
    table = ('<div class="voice-lib-head"><b>已收录 ' + str(len(items)) + ' 条素材</b>'
             '<span>按参考推荐分排序</span></div>'
             '<div style="overflow-x:auto"><table class="voice-lib-table"><thead><tr>'
             '<th>#</th><th>素材</th><th>时长</th><th>推荐分</th><th>评估</th></tr></thead><tbody>'
             + ''.join(rows) + '</tbody></table></div>'
             '<p class="voice-lib-note">推荐分是按「时长、音量、静音段、削波、估算信噪比」做的启发式排序，只用于挑参考素材，不等于主观听感；最终以试听为准。模型仍只使用自动选出的那条参考音频，最多取前 15 秒。</p>')
    return '<div class="voice-lib">' + table + msg + '</div>'
