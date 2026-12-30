# -*- coding: utf-8 -*-
"""Coordination for model loading and inference across the WebUI and REST API."""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Callable, Iterator


# All inference paths (Gradio handler, sync API and async jobs) must hold this
# lock.  IndexTTS exposes progress as one attribute on the model rather than a
# per-call argument, so the attribute is only safe to write inside the lock.
GENERATION_LOCK = threading.RLock()


@contextmanager
def inference_slot(tts: Any, progress: Callable[..., None] | None = None) -> Iterator[None]:
    """Own the model and its shared ``gr_progress`` callback for one inference."""
    with GENERATION_LOCK:
        prepare = getattr(type(tts), "prepare_inference", None)
        if prepare:
            prepare(tts, progress)
        previous = getattr(tts, "gr_progress", None)
        tts.gr_progress = progress
        try:
            yield
        finally:
            tts.gr_progress = previous


def apply_seed(seed: int | None) -> None:
    """Seed the RNGs the sampler uses, for reproducible generation.

    Call this right before inference while holding GENERATION_LOCK.  ``None``
    leaves the RNGs alone (the historical behaviour: every run differs).
    Reproducibility is best-effort: identical seed + inputs + outputs on the
    same machine/software stack give the same samples, but bit-identical
    output across different GPUs/torch builds is not guaranteed.
    """
    if seed is None:
        return
    seed = int(seed)
    import random

    random.seed(seed)
    try:
        import numpy as np

        np.random.seed(seed % (2 ** 32))
    except Exception:
        pass
    try:
        import torch

        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
    except Exception:
        pass
