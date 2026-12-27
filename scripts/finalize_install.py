# -*- coding: utf-8 -*-
"""Finalize a copied install: point the venv at the bundled Python runtime.

Inno Setup copies .venv and runtime/python to whatever directory the user
chose. A Windows venv records the base interpreter as an absolute path in
pyvenv.cfg, so the installer runs this script once (with runtime/python's
own interpreter, before the venv is usable) to rewrite that path and to drop
the editable-install .pth that would point to the build machine.
"""
from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    base = root / "runtime" / "python"
    cfg = root / ".venv" / "pyvenv.cfg"
    if not (base / "python.exe").is_file():
        print("[finalize] missing runtime/python:", base)
        return 1
    if not cfg.is_file():
        print("[finalize] missing .venv/pyvenv.cfg:", cfg)
        return 1
    lines = cfg.read_text(encoding="utf-8-sig").splitlines()
    lines = [line for line in lines if not line.strip().lower().startswith("home")]
    lines.insert(0, "home = " + str(base))
    cfg.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    pth = root / ".venv" / "Lib" / "site-packages" / "_editable_impl_indextts.pth"
    if pth.exists():
        pth.unlink()
    print("[finalize] venv home ->", base)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
