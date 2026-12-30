"""Run an optional design engine with its own Python dependency set."""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from .model_memory import measure_memory


def memory_error(exc: Exception) -> bool:
    if isinstance(exc, MemoryError):
        return True
    message = str(exc).lower()
    return "out of memory" in message or "not enough memory" in message or "显存不足" in message


def main() -> None:
    from .engines import create_engine
    from .runtime import apply_seed

    # Keep library logs off the line-delimited reply pipe.
    replies, sys.stdout = sys.stdout, sys.stderr

    def send(**payload):
        print(json.dumps(payload, ensure_ascii=True), file=replies, flush=True)

    def error(exc):
        traceback.print_exc()
        send(error=str(exc)[:600] or type(exc).__name__, oom=memory_error(exc))

    model, directory, store = sys.argv[1:]
    try:
        with measure_memory() as memory:
            engine = create_engine(model, Path(directory), Path(store))
        send(memory=memory)
    except Exception as exc:
        error(exc)
        return

    for line in sys.stdin:
        try:
            options = json.loads(line)
            with measure_memory() as memory:
                apply_seed(options.pop("studio_seed", None))
                output = engine.infer(**options)
            send(output=str(output) if output else None, memory=memory)
        except Exception as exc:
            error(exc)


if __name__ == "__main__":
    main()
