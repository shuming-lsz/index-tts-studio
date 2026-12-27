# -*- coding: utf-8 -*-
"""Regenerate packaging/model_manifest.json from the local checkpoints."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKPOINTS = ROOT / "checkpoints"
OUT = ROOT / "packaging" / "model_manifest.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            block = f.read(8 * 1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    files = []
    for path in sorted(CHECKPOINTS.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(CHECKPOINTS).as_posix()
        print("hashing", rel, flush=True)
        files.append({"path": rel, "size": path.stat().st_size, "sha256": sha256(path)})
    payload = {
        "version": 1,
        "model": "IndexTTS-2.5",
        "huggingface_repo": "IndexTeam/IndexTTS-2.5",
        "files": files,
        "notes": "Auxiliary models live under hf_cache/. qwen0.6bemo4-merge is optional and deliberately not included.",
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("wrote", OUT, "files:", len(files))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
