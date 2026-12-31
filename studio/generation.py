"""Capture the effective settings and reference audio used by a generation."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import tempfile
from pathlib import Path

from . import history
from .engines import KOKORO, VOICE_DESIGN_MODELS, model_name
from .output import normalize_format

MAX_SEED = 2**32 - 1
_ASSET_NAME = re.compile(r"[0-9a-f]{64}(?:\.[a-z0-9]{1,12})?")
_INFERENCE_KEYS = (
    "lang", "duration_factor", "emo_alpha", "emo_vector", "use_emo_text",
    "emo_text", "use_random", "max_text_tokens_per_segment", "ref_text", "voice", "voice_description", "voice_avoid",
    "do_sample", "top_p", "top_k", "temperature", "length_penalty",
    "num_beams", "repetition_penalty", "max_mel_tokens",
)


def resolve_seed(seed):
    """Resolve the random option to an actual, serializable 32-bit seed."""
    if seed is None or seed == -1:
        return secrets.randbits(32)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
        raise ValueError("随机种子必须是 -1 或 0 到 4294967295 的整数。")
    return seed


def _store_audio(data_dir, source):
    source = Path(source)
    folder = Path(data_dir) / "replay-audio"
    folder.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix):
        suffix = ""
    digest = hashlib.sha256()
    temp_path = None
    try:
        with source.open("rb") as original, tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
            temp_path = Path(temp.name)
            for chunk in iter(lambda: original.read(1024 * 1024), b""):
                digest.update(chunk)
                temp.write(chunk)
        name = digest.hexdigest() + suffix
        destination = folder / name
        if not destination.exists():
            try:
                os.replace(temp_path, destination)
            except OSError:
                if not destination.is_file():
                    raise
        return name
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def capture(data_dir, model_version, inference, output_format, normalize_loudness, trim_silence, *, revision=None):
    """Save reference bytes and capture the options passed to the model."""
    emotion_path = inference.get("emo_audio_prompt")
    reference = inference.get("spk_audio_prompt")
    return {
        "version": 1,
        "model": str(model_version),
        **({"model_revision": revision} if revision else {}),
        "reference": _store_audio(data_dir, reference) if reference else None,
        "emotion_reference": _store_audio(data_dir, emotion_path) if emotion_path else None,
        "inference": {key: inference[key] for key in _INFERENCE_KEYS if key in inference},
        "format": normalize_format(output_format),
        "normalize_loudness": bool(normalize_loudness),
        "trim_silence": bool(trim_silence),
    }


def _audio_path(data_dir, name, label):
    if not isinstance(name, str) or not _ASSET_NAME.fullmatch(name):
        raise ValueError(label + "记录无效。")
    folder = (Path(data_dir) / "replay-audio").resolve()
    path = (folder / name).resolve()
    if path.parent != folder or not path.is_file():
        raise ValueError(label + "已丢失，无法使用原设置生成。")
    return str(path)


def check_model(snapshot, model_version, *, revision=None):
    if not isinstance(snapshot, dict) or snapshot.get("version") != 1:
        raise ValueError("这条记录没有完整的生成设置。")
    if snapshot["model"] != str(model_version):
        raise ValueError(f"这条记录使用 {model_name(snapshot['model'])}，请切换到该模型后再试。")
    saved_revision = snapshot.get("model_revision")
    if saved_revision and saved_revision != revision:
        raise ValueError(f"这条记录使用模型提交 {saved_revision[:8]}，请在模型管理切换到该版本后再试。")


def restore(data_dir, snapshot, model_version, text, *, revision=None):
    check_model(snapshot, model_version, revision=revision)
    reference = snapshot.get("reference")
    if not reference and model_version not in (KOKORO, *VOICE_DESIGN_MODELS):
        raise ValueError("这条记录缺少参考音色。")
    options = snapshot["inference"]
    emotion = snapshot.get("emotion_reference")
    return {
        **{key: options[key] for key in _INFERENCE_KEYS if key in options},
        "text": text,
        "spk_audio_prompt": _audio_path(data_dir, reference, "参考音色") if reference else None,
        "emo_audio_prompt": _audio_path(data_dir, emotion, "情感参考音频") if emotion else None,
    }


def record(data_dir, *, source, text, mode, output, seed, snapshot, **metadata):
    """Save a successful result in the common Studio history."""
    inference = snapshot["inference"]
    return history.add_entry(data_dir, {
        "source": source, "text": text, "mode": mode,
        "lang": inference.get("lang", ""),
        "duration_factor": inference.get("duration_factor", 1.0),
        "output_format": snapshot["format"], "output": str(output),
        "seed": seed, "settings": snapshot,
        "voice_preset": snapshot.get("voice_preset") or inference.get("voice"), **metadata,
    })
