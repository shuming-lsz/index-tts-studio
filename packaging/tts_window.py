# -*- coding: utf-8 -*-
"""IndexTTS 2.5 desktop window launcher (pywebview + PyInstaller)."""
from __future__ import annotations

import ctypes
import html
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path

APP_NAME = "IndexTTS 2.5"
HOST = "127.0.0.1"
PORT = 7860
URL = "http://" + HOST + ":" + str(PORT) + "/"
DEFAULT_ROOT = Path(r"D:\AI工具\index-tts")
ALIAS_ROOT = Path(r"D:\IndexTTS")

SPLASH_HTML = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>IndexTTS 2.5</title>
<style>
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{display:grid;place-items:center;padding:20px;background:#f5f5fa;color:#24223a;font-family:"Microsoft YaHei UI","Segoe UI",sans-serif}
main{width:min(100%,440px);padding:31px;background:#fff;border:1px solid #e2e1ec;border-radius:18px;box-shadow:0 8px 26px #24223a0d}
.brand{display:flex;align-items:center;gap:12px;margin-bottom:28px}
.mark{display:flex;justify-content:center;align-items:center;gap:3px;width:46px;height:46px;background:#5a3bd0;border-radius:14px}
.mark i{width:3px;height:11px;border-radius:3px;background:#fff}
.mark i:nth-child(2),.mark i:nth-child(4){height:17px}
.mark i:nth-child(3){height:24px}
h1{margin:0;font-size:23px;letter-spacing:-.5px}
h2{margin:0 0 8px;font-size:17px}
p{margin:0;color:#605e76;font-size:13px;line-height:1.7}
.track{height:5px;margin:20px 0 10px;overflow:hidden;border-radius:5px;background:#eee9ff}
.track::before{content:"";display:block;width:34%;height:100%;border-radius:inherit;background:#694bd8;animation:advance 1.5s ease-in-out infinite alternate}
#elapsed{min-height:20px;font-size:12px;color:#605e76}
@keyframes advance{from{transform:translateX(-90%)}to{transform:translateX(280%)}}
@media (prefers-reduced-motion:reduce){.track::before{animation:none}}
</style></head>
<body><main>
  <div class="brand">
    <span class="mark" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>
    <h1>IndexTTS 2.5</h1>
  </div>
  <h2>正在加载本地语音模型</h2>
  <p>就绪后会自动打开声音工作室。</p>
  <div class="track" role="progressbar" aria-label="模型加载进度"></div>
  <p id="elapsed"></p>
</main></body></html>'''

def _log_dir(root: Path | None) -> Path:
    if root is not None:
        return root / "logs"
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or "."
    return Path(base) / "IndexTTS"

def _write_log(root: Path | None, message: str) -> None:
    try:
        d = _log_dir(root)
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(d / "launcher.log", "a", encoding="utf-8") as f:
            f.write(stamp + "  " + message + "\n")
    except Exception:
        pass

def _fatal(message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
    except Exception:
        pass

def find_root() -> Path | None:
    candidates: list[Path] = []
    env = os.environ.get("INDEXTTS_HOME")
    if env:
        candidates.append(Path(env))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates += [exe_dir, exe_dir / "index-tts", exe_dir.parent / "index-tts"]
    here = Path(__file__).resolve().parent
    candidates += [here, here.parent, here.parent.parent]
    candidates += [DEFAULT_ROOT, ALIAS_ROOT]
    seen = set()
    for c in candidates:
        try:
            key = str(c).lower()
            if key in seen:
                continue
            seen.add(key)
            if (c / "webui.py").is_file() and (c / ".venv" / "Scripts" / "python.exe").is_file():
                return c.resolve()
        except OSError:
            continue
    return None

def choose_workdir(root: Path) -> Path:
    try:
        if ALIAS_ROOT.exists() and os.path.samefile(ALIAS_ROOT, root):
            return ALIAS_ROOT
    except OSError:
        pass
    try:
        if not ALIAS_ROOT.exists():
            subprocess.run(["cmd", "/c", "mklink", "/J", str(ALIAS_ROOT), str(root)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if ALIAS_ROOT.exists():
                return ALIAS_ROOT
    except OSError:
        pass
    return root

def is_port_open() -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=0.4):
            return True
    except OSError:
        return False

def is_ready() -> bool:
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "IndexTTS-Launcher"})
        with urllib.request.urlopen(req, timeout=1.2) as resp:
            return 200 <= resp.status < 400
    except Exception:
        return False

def wait_ready(proc, window, stop_event: threading.Event, timeout: float = 300.0) -> bool:
    start = time.time()
    last_bucket = -1
    while time.time() - start < timeout:
        if stop_event.is_set():
            return False
        if is_ready():
            return True
        if proc is not None and proc.poll() is not None:
            return False
        elapsed = int(time.time() - start)
        bucket = elapsed // 5
        if window is not None and bucket != last_bucket:
            last_bucket = bucket
            secs = int(elapsed)
            try:
                window.evaluate_js("document.getElementById('elapsed').textContent = '已等待 " + str(secs) + " 秒'")
            except Exception:
                pass
        time.sleep(0.8)
    return False

def start_server(root: Path, cwd: Path):
    py = cwd / ".venv" / "Scripts" / "python.exe"
    webui = cwd / "webui.py"
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "webui-window.log"
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["GRADIO_ANALYTICS_ENABLED"] = "False"
    env["HF_ENDPOINT"] = "https://hf-mirror.com"
    env["USE_MODELSCOPE"] = "true"
    with open(log_path, "wb") as lf:
        lf.write(("--- IndexTTS desktop launcher started " + time.strftime("%Y-%m-%d %H:%M:%S") + " ---\n").encode("utf-8"))
        lf.flush()
        proc = subprocess.Popen(
            [str(py), "-u", str(webui), "--host", HOST, "--port", str(PORT)],
            cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return proc, log_path

def stop_server(proc) -> None:
    if proc is None:
        return
    # The venv python is a small launcher that spawns the real Python interpreter as a child.
    # Kill the whole tree so the Gradio port and VRAM are actually released when the window closes.
    try:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass

def _tail(path: Path, max_chars: int = 1200) -> str:
    try:
        data = path.read_bytes()[-max_chars * 4:]
        return data.decode("utf-8", errors="replace")[-max_chars:]
    except Exception:
        return ""

def _error_html(title: str, detail: str) -> str:
    return ("<!doctype html><html><head><meta charset='utf-8'><style>"
            "body{margin:0;background:#f5f5fa;color:#24223a;font-family:'Microsoft YaHei UI',sans-serif;padding:46px}"
            "h1{font-size:30px;margin:0 0 18px;color:#9c2942}p{line-height:1.8;color:#605e76}"
            "pre{white-space:pre-wrap;word-break:break-all;background:#fff;border:1px solid #e2e1ec;"
            "border-radius:14px;padding:16px;color:#24223a;font-size:12px;max-height:360px;overflow:auto}"
            "</style></head><body><h1>" + html.escape(title) + "</h1>" +
            "<p>" + detail + "</p></body></html>")

def main() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = find_root()
    if root is None:
        _fatal("找不到 IndexTTS 安装目录。\n请确认 D:\\AI工具\\index-tts 内仍有 webui.py 和 .venv。")
        return
    _write_log(root, "launcher started; root=" + str(root))
    cwd = choose_workdir(root)

    try:
        import webview
    except Exception as exc:
        _write_log(root, "pywebview import failed: " + repr(exc))
        _fatal("窗口组件加载失败：\n" + repr(exc))
        return

    state = {"proc": None, "stop": threading.Event()}

    def boot(window) -> None:
        try:
            _write_log(root, "boot thread started; cwd=" + str(cwd))
            if is_ready():
                _write_log(root, "server already running; loading URL")
                window.load_url(URL)
                return
            if is_port_open():
                _write_log(root, "port is open, waiting for server to become ready")
                proc = None
            else:
                proc, log_path = start_server(root, cwd)
                state["proc"] = proc
                _write_log(root, "spawned server pid=" + str(proc.pid) + " log=" + str(log_path))
            ok = wait_ready(proc, window, state["stop"], timeout=300.0)
            if state["stop"].is_set():
                return
            if ok:
                _write_log(root, "server ready; loading WebUI")
                window.load_url(URL)
            else:
                log_path = root / "logs" / "webui-window.log"
                tail = _tail(log_path)
                detail = "服务器没有在 5 分钟内就绪。请查看日志：" + html.escape(str(log_path)) + "<pre>" + html.escape(tail) + "</pre>"
                _write_log(root, "server failed to become ready")
                try:
                    window.load_html(_error_html("IndexTTS 2.5 启动失败", detail))
                except Exception:
                    pass
        except Exception as exc:
            _write_log(root, "boot exception:\n" + traceback.format_exc())
            try:
                window.load_html(_error_html("IndexTTS 2.5 启动出错", html.escape(str(exc))))
            except Exception:
                pass

    window = webview.create_window(
        APP_NAME, html=SPLASH_HTML, width=1280, height=840, min_size=(760, 560),
        background_color="#f5f5fa", text_select=True, zoomable=True,
    )
    data_dir = _log_dir(root) / "webview2"
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        webview.start(func=boot, args=(window,), gui="edgechromium", private_mode=False,
                       storage_path=str(data_dir), debug=False)
    except Exception as exc:
        _write_log(root, "webview start failed:\n" + traceback.format_exc())
        _fatal("窗口启动失败：\n" + repr(exc))
    finally:
        state["stop"].set()
        stop_server(state["proc"])
        _write_log(root, "launcher exited")

if __name__ == "__main__":
    main()
