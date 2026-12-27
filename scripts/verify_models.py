# -*- coding: utf-8 -*-
"""Verify the local IndexTTS model files against packaging/model_manifest.json."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "packaging" / "model_manifest.json"
DEFAULT_ROOT = ROOT / "checkpoints"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(8 * 1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def load_manifest(path: str | Path = DEFAULT_MANIFEST) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify(root: str | Path = DEFAULT_ROOT, manifest: str | Path = DEFAULT_MANIFEST, do_hash: bool = False, quiet: bool = False) -> list[str]:
    """Return a list of human-readable problems; an empty list means OK."""
    data = load_manifest(manifest)
    base = Path(root)
    problems: list[str] = []
    total = 0
    for item in data.get("files", []):
        rel = str(item.get("path", ""))
        expected = int(item.get("size", 0))
        target = base / Path(rel)
        total += expected
        if not target.is_file():
            problems.append("MISSING " + rel)
            continue
        actual = target.stat().st_size
        if actual != expected:
            problems.append("SIZE " + rel + " expected=" + str(expected) + " actual=" + str(actual))
            continue
        if do_hash:
            digest = _sha256(target)
            if digest.lower() != str(item.get("sha256", "")).lower():
                problems.append("SHA256 " + rel + " expected=" + str(item.get("sha256", "")) + " actual=" + digest)
    if not quiet:
        if problems:
            print("Model verification FAILED: " + str(len(problems)) + " problem(s)")
            for problem in problems:
                print("  " + problem)
        else:
            print("Model verification OK: " + str(len(data.get("files", []))) + " files, " + format(total / 1024 ** 3, ".2f") + " GB" + (" (sha256 checked)" if do_hash else " (size only; pass --hash for sha256)"))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify IndexTTS model files")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="checkpoints folder")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--hash", action="store_true", help="also verify SHA-256 of every file")
    args = parser.parse_args(argv)
    return 1 if verify(args.root, args.manifest, do_hash=args.hash) else 0


if __name__ == "__main__":
    raise SystemExit(main())
