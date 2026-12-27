# -*- coding: utf-8 -*-
"""Console fallback for the Studio WebUI: works from any checkout path."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_launcher():
    path = ROOT / "packaging" / "tts_window.py"
    spec = importlib.util.spec_from_file_location("indextts_launcher", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _open_when_ready(launcher, port, url):
    for _ in range(120):
        if launcher.is_ready(port):
            try:
                webbrowser.open(url)
            except Exception:
                pass
            return
        time.sleep(1)


def main() -> int:
    launcher = _load_launcher()
    root = launcher.find_root()
    if root is None:
        print("找不到 IndexTTS 安装目录（需要 webui.py 和 .venv）。")
        return 1
    cwd = launcher.choose_workdir(root)
    preferred = launcher._preferred_port()
    existing = launcher.find_existing_instance(preferred)
    if existing is not None:
        url = launcher._base_url(existing)
        print("IndexTTS Studio 已在运行：" + url)
        try:
            webbrowser.open(url)
        except Exception:
            pass
        return 0
    port = launcher.choose_port(preferred)
    url = launcher._base_url(port)
    print("IndexTTS Studio: " + url + "  (Ctrl+C 停止)")
    watcher = threading.Thread(target=_open_when_ready, args=(launcher, port, url), daemon=True)
    watcher.start()
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
    python = cwd / ".venv" / "Scripts" / "python.exe"
    command = [str(python), "-u", str(cwd / "webui.py"), "--host", launcher.HOST, "--port", str(port)]
    try:
        return int(subprocess.call(command, cwd=str(cwd), env=env))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
