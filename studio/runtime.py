# -*- coding: utf-8 -*-
"""Coordination for the single GPU model shared by the WebUI and REST API."""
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
        previous = getattr(tts, "gr_progress", None)
        tts.gr_progress = progress
        try:
            yield
        finally:
            tts.gr_progress = previous
