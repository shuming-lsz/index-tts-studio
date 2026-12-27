# -*- coding: utf-8 -*-
"""Single source of truth for where Studio keeps runtime data."""
from __future__ import annotations

import os
from pathlib import Path

DATA_DIR_ENV = "INDEXTTS_STUDIO_DATA"


def project_root() -> Path:
    """Repository / application root (the parent of the ``studio`` package)."""
    return Path(__file__).resolve().parent.parent


def data_root(root: str | os.PathLike | None = None) -> Path:
    """Return the directory that holds settings, keys, presets and generated audio.

    An explicit ``INDEXTTS_STUDIO_DATA`` environment variable wins (relative
    values are resolved against ``root``). Otherwise the layout is
    ``<root>/data``; when ``root`` is omitted the repository root is used.
    """
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    base = Path(root).expanduser().resolve() if root is not None else project_root()
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_absolute():
            candidate = base / candidate
        return candidate.resolve()
    return base / "data"


def outputs_dir(root: str | os.PathLike | None = None) -> Path:
    return data_root(root) / "outputs"


def presets_dir(root: str | os.PathLike | None = None) -> Path:
    return outputs_dir(root) / "presets"


def ensure_data_layout(root: str | os.PathLike | None = None) -> Path:
    """Create the runtime data folders if needed and return the data root."""
    base = data_root(root)
    for relative in (
        "outputs",
        "outputs/presets",
        "outputs/gradio_tmp",
        "outputs/api_tmp",
        "outputs/tasks",
    ):
        (base / relative).mkdir(parents=True, exist_ok=True)
    return base
