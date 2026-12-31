"""Project pronunciations and batch audio tracks."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from html import unescape
from math import gcd
from pathlib import Path

from . import output, subtitles

_TIMESTAMP = re.compile(r"(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})")
_TIMING = re.compile(r"(\S+)\s*-->\s*(\S+)(?:\s+.*)?")
_EMOTIONS = ("happy", "angry", "sad", "afraid", "disgusted", "melancholic", "surprised", "calm")
REVIEW_STATES = {"pending": "待审听", "approved": "已通过", "retake": "待补录"}


def parse_glossary(text):
    rules = {}
    for number, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip():
            continue
        term, separator, reading = line.partition("=")
        term, reading = term.strip(), reading.strip()
        if not separator or not term or not reading or term in rules:
            raise ValueError(f"第 {number} 行应为「原词 = 读法」，原词不能重复。")
        rules[term] = reading
    return rules


def glossary_text(rules):
    return "\n".join(f"{term} = {reading}" for term, reading in rules.items())


def glossary_for(data_dir, batch):
    path = Path(data_dir) / "project-glossaries.json"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return document.get(_glossary_key(batch), {})


def _glossary_key(batch):
    project = (batch.get("project") or "").strip().casefold()
    return f"project:{project}" if project else f"batch:{batch['id']}"


def save_glossary(data_dir, batch, text):
    rules = parse_glossary(text)
    path = Path(data_dir) / "project-glossaries.json"
    with output.OUTPUT_LOCK:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            document = {}
        key = _glossary_key(batch)
        if rules:
            document[key] = rules
        else:
            document.pop(key, None)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    return rules


def pronunciation(rules):
    if not rules:
        return lambda text: text
    alternatives = []
    for term in sorted(rules, key=len, reverse=True):
        left = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", term) else ""
        right = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9_]$", term) else ""
        alternatives.append(left + re.escape(term) + right)
    pattern = re.compile("|".join(alternatives))
    return lambda text: pattern.sub(lambda match: rules[match[0]], text)


def line_options(duration, emotion, strength, pause_ms):
    values = {}
    if duration not in (None, ""):
        value = float(duration)
        if not 0.5 <= value <= 2.0:
            raise ValueError("语速的时长系数需要在 0.5–2.0 之间，留空沿用角色设置。")
        values["duration_factor"] = value
    if emotion and emotion != "inherit":
        if emotion not in ("same", *_EMOTIONS):
            raise ValueError("未知的情感选项。")
        values["emotion"] = emotion
        if emotion != "same":
            weight = float(strength)
            if not 0.0 <= weight <= 1.0:
                raise ValueError("情感强度需要在 0–1 之间。")
            values["strength"] = weight
    pause = float(pause_ms or 0)
    if not 0 <= pause <= 10000 or not pause.is_integer():
        raise ValueError("句尾停顿需要是 0–10000 毫秒之间的整数。")
    if pause:
        values["pause_ms"] = int(pause)
    return values


def apply_line_options(snapshot, mode, options, normalize_vector=None):
    if not options:
        return snapshot, mode
    inference = dict(snapshot.get("inference", {}))
    snapshot = {**snapshot, "inference": inference}
    if "duration_factor" in options:
        inference["duration_factor"] = options["duration_factor"]
    if "pause_ms" in options:
        snapshot["pause_ms"] = options["pause_ms"]
    if emotion := options.get("emotion"):
        snapshot["emotion_reference"] = None
        inference.update(use_emo_text=False, emo_text=None, use_random=False)
        if emotion == "same":
            mode = "0"
            inference.update(emo_vector=None, emo_alpha=1.0)
        else:
            mode = "2"
            vector = [1.0 if label == emotion else 0.0 for label in _EMOTIONS]
            inference.update(
                emo_vector=list(normalize_vector(vector, apply_bias=True)) if normalize_vector else vector,
                emo_alpha=options["strength"],
            )
    return snapshot, mode


def _milliseconds(value):
    match = _TIMESTAMP.fullmatch(value)
    if not match:
        raise ValueError(f"无效的 SRT 时间戳「{value}」。")
    h, m, s, ms = map(int, match.groups())
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def read_srt(path):
    raw = Path(path).read_bytes()
    try:
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    rows, seen = [], set()
    for block in re.split(r"\n[ \t]*\n+", text):
        fields = block.splitlines()
        index = fields[0].strip() if fields else ""
        timestamp = fields[1] if len(fields) > 1 else ""
        lines = fields[2:]
        timing = _TIMING.fullmatch(timestamp.strip()) if timestamp else None
        if not re.fullmatch(r"[0-9]{1,40}", index) or index in seen or not timing or not lines:
            raise ValueError("SRT 需要唯一的数字编号、有效的起止时间和字幕正文。")
        start, end = map(_milliseconds, timing.groups())
        cue = unescape(re.sub(r"</?(?:b|i|u|font)(?:\s[^<>]*)?>", "", "\n".join(lines), flags=re.I)).strip()
        if start >= end or not cue:
            raise ValueError(f"SRT 第 {index} 段的字幕或时长无效。")
        rows.append({"id": index, "text": cue, "start_ms": start, "end_ms": end})
        seen.add(index)
    if not rows:
        raise ValueError("SRT 没有可导入的字幕。")
    return rows


def _audio(path, rate):
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly

    data, source_rate = sf.read(path, dtype="float32", always_2d=True)
    mono = np.mean(data, axis=1, dtype=np.float32)
    if rate != source_rate and mono.size:
        factor = gcd(rate, source_rate)
        mono = resample_poly(mono, rate // factor, source_rate // factor)
    return mono


def inspect_audio(data, rate, slot_ms=None):
    import numpy as np

    if not len(data):
        return ["无有效音频"]
    magnitude = np.abs(data)
    flags = []
    if float(np.max(magnitude)) < 0.01:
        flags.append("静音或电平很低")
    elif float(np.mean(magnitude > 0.006)) < 0.1:
        flags.append("大部分为静音")
    if float(np.mean(magnitude >= 0.998)) > 0.001:
        flags.append("疑似削波")
    if slot_ms is not None and len(data) * 1000 > slot_ms * rate:
        flags.append(f"超时 {(len(data) / rate - slot_ms / 1000):.2f} 秒")
    return flags


def _track_rows(data_dir, batch, timed, row_ids=None):
    import soundfile as sf

    rows, missing = [], []
    for row in batch["rows"]:
        if row_ids is not None and row["id"] not in row_ids:
            continue
        result = row.get("result") or {}
        path = output.relocated_path(data_dir, result.get("path") or "")
        has_time = row.get("start_ms") is not None and row.get("end_ms") is not None
        current = row["status"] == "completed" or row.get("pinned")
        if path.is_file() and (not timed or (has_time and current)):
            rows.append((row, path, sf.info(path)))
        else:
            missing.append(row["id"])
    if timed and missing:
        raise ValueError("这些台词缺少当前音频或时间段：" + "、".join(missing[:12]))
    if not rows:
        raise ValueError("没有可播放的成品。")
    return rows


def build_track(data_dir, batch, *, timed=False, row_ids=None):
    """Build an ordered audition WAV or lay takes out at their SRT start times."""
    import numpy as np
    import soundfile as sf

    rows = _track_rows(data_dir, batch, timed, row_ids)
    rate = int(rows[0][2].samplerate)
    root = Path(data_dir) / "outputs" / "gradio_tmp"
    root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="track_", dir=root))
    filename = folder / ("时间轴配音.wav" if timed else "批次审听.wav")
    entries = []
    try:
        if timed:
            length = max(
                max(round(row["end_ms"] * rate / 1000),
                    round(row["start_ms"] * rate / 1000) + (info.frames * rate + info.samplerate - 1) // info.samplerate)
                for row, _, info in rows
            )
            if shutil.disk_usage(folder).free < length * 6:
                raise ValueError("剩余空间不足，无法生成整轨 WAV。")
            buffer_path = folder / "mix.float"
            mix = np.memmap(buffer_path, mode="w+", dtype=np.float32, shape=(length,))
            try:
                for row, path, _ in rows:
                    data = _audio(path, rate)
                    start = round(row["start_ms"] * rate / 1000)
                    mix[start:start + len(data)] += data
                    entries.append(_track_entry(row, data, rate, start))
                peak = max(float(np.max(np.abs(mix[i:i + rate * 20]))) for i in range(0, length, rate * 20))
                with sf.SoundFile(filename, "w", samplerate=rate, channels=1, subtype="PCM_16") as stream:
                    for start in range(0, length, rate * 20):
                        stream.write(mix[start:start + rate * 20] / max(1.0, peak))
            finally:
                del mix
                buffer_path.unlink(missing_ok=True)
        else:
            start = 0
            with sf.SoundFile(filename, "w", samplerate=rate, channels=1, subtype="PCM_16") as stream:
                for row, path, _ in rows:
                    data = _audio(path, rate)
                    stream.write(data)
                    entries.append(_track_entry(row, data, rate, start))
                    start += len(data)
    except Exception:
        filename.unlink(missing_ok=True)
        folder.rmdir()
        raise
    return filename, entries


def _track_entry(row, data, rate, start):
    limit = row["end_ms"] - row["start_ms"] if row.get("end_ms") is not None else None
    return {"id": row["id"], "text": row["text"], "start": start / rate, "duration": len(data) / rate,
            "flags": inspect_audio(data, rate, limit)}


def timeline_srt(batch):
    cues = [
        {"start": row["start_ms"] / 1000, "end": row["end_ms"] / 1000, "text": row["text"]}
        for row in batch["rows"]
    ]
    return subtitles.segments_to_srt(sorted(cues, key=lambda cue: cue["start"]))
