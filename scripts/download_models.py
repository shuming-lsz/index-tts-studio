# -*- coding: utf-8 -*-
"""Repair/download the IndexTTS-2.5 model files (resumable HF download + sha256 check).

The offline installer already ships checkpoints/. This helper is for a manual
repair or for a future lightweight install. Run with the venv Python:
    .venv\Scripts\python.exe scripts\download_models.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.verify_models import DEFAULT_MANIFEST, load_manifest, verify  # noqa: E402

CHECKPOINTS = ROOT / "checkpoints"


def main() -> int:
    manifest = load_manifest(DEFAULT_MANIFEST)
    problems = verify(CHECKPOINTS, DEFAULT_MANIFEST, quiet=True)
    if not problems:
        verify(CHECKPOINTS, DEFAULT_MANIFEST, quiet=False)
        print("无需下载。")
        return 0

    print("发现 ", len(problems), " 个缺失或大小不符的模型文件，开始下载…")
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    print("HF_ENDPOINT=", os.environ.get("HF_ENDPOINT"))
    from huggingface_hub import snapshot_download

    repo = str(manifest.get("huggingface_repo") or "IndexTeam/IndexTTS-2.5")
    main_files = [
        str(item["path"]) for item in manifest.get("files", [])
        if not str(item.get("path", "")).startswith("hf_cache/")
    ]
    print("下载主模型文件（支持断点续传、显示进度条）：", repo)
    snapshot_download(repo_id=repo, local_dir=str(CHECKPOINTS), allow_patterns=main_files)

    # Auxiliary models (w2v-bert / semantic codec / campplus / bigvgan) are
    # shared with the running WebUI's own download helper.
    import indextts.utils.model_download as model_download

    print("检查并下载辅助模型（hf_cache）…")
    model_download.ensure_models_available(str(CHECKPOINTS))

    verify(CHECKPOINTS, DEFAULT_MANIFEST, do_hash=True)
    print("下载流程结束。若上面仍有 SHA256 错误，请重新运行本脚本。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
