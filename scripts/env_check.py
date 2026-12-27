# -*- coding: utf-8 -*-
"""Quick environment self-check for an IndexTTS Studio install."""
from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _status(ok: bool) -> str:
    return "OK" if ok else "FAIL"


def main() -> int:
    print("=" * 60)
    print("IndexTTS Studio 环境自检")
    print("=" * 60)
    print("系统:", platform.platform())
    print("Python:", sys.version.split()[0], "=", sys.executable)
    print("安装目录:", ROOT)
    failures = 0

    for rel in ("webui.py", "studio\\api.py", ".venv\\Scripts\\python.exe", "runtime\\python\\python.exe", "runtime\\bin\\ffmpeg.exe"):
        ok = (ROOT / rel).is_file()
        failures += 0 if ok else 1
        print(" ", _status(ok), rel)

    try:
        from scripts.verify_models import verify
        problems = verify(ROOT / "checkpoints", ROOT / "packaging" / "model_manifest.json")
        failures += len(problems)
    except Exception as exc:
        failures += 1
        print("  模型检查组出错:", repr(exc))

    try:
        import studio.output as studio_output
        ffmpeg = studio_output.find_ffmpeg()
        print("  可用 ffmpeg:", ffmpeg or "未找到")
        if not ffmpeg:
            failures += 1
    except Exception as exc:
        failures += 1
        print("  ffmpeg 检查出错:", repr(exc))

    try:
        import torch
        print("  torch:", torch.__version__, "| CUDA:", torch.cuda.is_available())
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            total_gb = props.total_memory / 1024 ** 3
            print("  显卡:", props.name, "| 显存: %.1f GB" % total_gb)
            print("  提示: 8GB 显卡会自动使用低显存模式（约需 7.4GB 可用显存）")
        else:
            failures += 1
            print("  [WARN] 当前没有可用的 CUDA GPU，合成会失败或极慢。")
    except Exception as exc:
        failures += 1
        print("  torch 检查出错:", repr(exc))

    try:
        import winreg
        key = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        found = False
        for root, sub in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"), (winreg.HKEY_LOCAL_MACHINE, key), (winreg.HKEY_CURRENT_USER, key)):
            try:
                with winreg.OpenKey(root, sub) as h:
                    winreg.QueryValueEx(h, "pv")
                    found = True
                    break
            except OSError:
                pass
        print("  WebView2 Runtime:", "已安装" if found else "未检测到")
        if not found:
            print("    可从 https://developer.microsoft.com/microsoft-edge/webview2/ 安装")
    except Exception as exc:
        print("  WebView2 检查出错:", repr(exc))

    try:
        from studio.paths import data_root
        print("  数据目录:", data_root(ROOT))
        free = shutil.disk_usage(ROOT).free / 1024 ** 3
        print("  磁盘剩余: %.1f GB" % free)
    except Exception as exc:
        print("  路径检查出错:", repr(exc))

    print("=" * 60)
    print("结果:", "通过" if failures == 0 else "发现 " + str(failures) + " 个需要处理的问题")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
