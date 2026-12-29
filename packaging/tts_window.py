# -*- coding: utf-8 -*-
"""IndexTTS 2.5 desktop window launcher (pywebview + PyInstaller).

Self-contained on purpose: this file is frozen into a one-file exe and must
not import the studio package. Everything is resolved relative to the folder
that contains the launcher / webui.py, so the app is not tied to one install
path. An ASCII work directory (junction or 8.3 short path) is only needed
when the install path contains non-ASCII characters (a wetext C++ limitation).
"""
from __future__ import annotations

import ctypes
import html
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from pathlib import Path

APP_NAME = "IndexTTS 2.5"
HOST = "127.0.0.1"
PREFERRED_PORT = 7860
PORT = PREFERRED_PORT  # backwards-compatible name
HEALTH_PATH = "/api/v1/health"
_MUTEX_NAME = "Local\\IndexTTSStudioLauncher"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SINGLE_INSTANCE_HANDLE = None
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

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


SPLASH_DARK_CSS = r'''<style>
html[data-theme="dark"] body{background:#151320;color:#f2edf9}
html[data-theme="dark"] main{background:#201d2d;border-color:#6a6380;box-shadow:0 8px 26px #0006}
html[data-theme="dark"] p,html[data-theme="dark"] #elapsed{color:#c3bbd5}
html[data-theme="dark"] .track{background:#2b263c}
html[data-theme="dark"] .track::before{background:#9b82f0}
</style>'''


def _splash_html(theme: str) -> str:
    if theme != "dark":
        return SPLASH_HTML
    return SPLASH_HTML.replace(
        '<html lang="zh-CN">',
        '<html lang="zh-CN" data-theme="dark">',
    ).replace('</style></head>', '</style>' + SPLASH_DARK_CSS + '</head>')


def _same_dir(left: Path, right: Path) -> bool:
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def studio_data_dir(root: Path) -> Path:
    """Must mirror studio/paths.py: INDEXTTS_STUDIO_DATA, else <root>/data."""
    override = os.environ.get("INDEXTTS_STUDIO_DATA", "").strip()
    base = Path(root).resolve()
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_absolute():
            candidate = base / candidate
        return candidate.resolve()
    return base / "data"


def _read_ui_theme(root: Path) -> str:
    """Match the splash to the theme the WebUI last reported (data/ui-theme.txt)."""
    try:
        value = (studio_data_dir(root) / "ui-theme.txt").read_text(encoding="utf-8").strip().lower()
    except OSError:
        return "light"
    if value == "dark":
        return "dark"
    if value == "system":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                apps_use_light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(apps_use_light) else "dark"
        except Exception:
            return "light"
    return "light"


def _log_dir(root: Path | None) -> Path:
    if root is not None:
        return studio_data_dir(root) / "logs"
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir() or "."
    return Path(base) / "IndexTTS" / "logs"


def _rotate_log(path: Path, max_bytes: int = 1_000_000) -> None:
    try:
        if path.is_file() and path.stat().st_size >= max_bytes:
            backup = path.with_name(path.name + ".1")
            if backup.exists():
                backup.unlink()
            os.replace(path, backup)
    except OSError:
        pass


def _write_log(root: Path | None, message: str) -> None:
    try:
        d = _log_dir(root)
        d.mkdir(parents=True, exist_ok=True)
        path = d / "launcher.log"
        _rotate_log(path)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(path, "a", encoding="utf-8") as f:
            f.write(stamp + "  " + message + "\n")
    except Exception:
        pass


def _fatal(message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
    except Exception:
        pass


def _is_install_dir(candidate: Path) -> bool:
    try:
        return (
            (candidate / "webui.py").is_file()
            and (candidate / ".venv" / "Scripts" / "python.exe").is_file()
        )
    except OSError:
        return False


def find_root() -> Path | None:
    """Locate the IndexTTS install from the exe location or INDEXTTS_HOME."""
    candidates: list[Path] = []
    env = os.environ.get("INDEXTTS_HOME")
    if env:
        candidates.append(Path(env))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates += [exe_dir, exe_dir / "index-tts", exe_dir / "app", exe_dir.parent / "index-tts"]
    here = Path(__file__).resolve().parent
    candidates += [here, here.parent, here.parent.parent]
    try:
        candidates.append(Path.cwd())
    except OSError:
        pass
    seen = set()
    for candidate in candidates:
        try:
            key = str(candidate).lower()
            if key in seen:
                continue
            seen.add(key)
            if _is_install_dir(candidate):
                return candidate.resolve()
        except OSError:
            continue
    return None


def _short_path(path: Path) -> Path | None:
    """Return an ASCII 8.3 path for *path* when Windows has names enabled."""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 32768)
        if 0 < length < 32768:
            candidate = Path(buffer.value)
            if str(candidate).isascii() and _same_dir(candidate, path):
                return candidate
    except Exception:
        pass
    return None


def choose_workdir(root: Path) -> Path:
    """Return an ASCII path for the install (wetext C++ rejects CJK paths).

    Existing junctions are reused (for example a hand-made D:\\IndexTTS).
    Otherwise a junction is created next to the drive root, falling back to
    the Windows 8.3 short path. If everything fails the real path is returned.
    """
    if str(root).isascii():
        return root

    env = os.environ.get("INDEXTTS_WORKDIR", "").strip()
    if env:
        candidate = Path(env).expanduser()
        if candidate.is_absolute() and str(candidate).isascii() and _same_dir(candidate, root):
            return candidate

    anchor = Path(root.anchor) if root.anchor else Path(root.parent)
    existing = [anchor / "IndexTTS", root.parent / "IndexTTS"]
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    if local_appdata:
        existing.append(Path(local_appdata) / "IndexTTS" / "work")
    for candidate in existing:
        if candidate.exists() and str(candidate).isascii() and _same_dir(candidate, root):
            return candidate

    for candidate in (anchor / "IndexTTS", anchor / "IndexTTS_Studio", root.parent / "IndexTTS_Studio"):
        if candidate.exists():
            continue
        try:
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(candidate), str(root)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_CREATE_NO_WINDOW,
            )
        except OSError:
            continue
        if candidate.exists() and _same_dir(candidate, root):
            return candidate

    short = _short_path(root)
    if short is not None:
        return short

    _write_log(root, "warning: no ASCII work directory available for root=" + str(root))
    return root


def _preferred_port() -> int:
    raw = os.environ.get("INDEXTTS_PORT", "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return PREFERRED_PORT
    return value if 1 <= value <= 65535 else PREFERRED_PORT


def _base_url(port: int) -> str:
    return "http://" + HOST + ":" + str(port) + "/"


def fetch_health(port: int, timeout: float = 1.2) -> dict | None:
    """Return the /api/v1/health payload when an IndexTTS instance is ready."""
    try:
        request = urllib.request.Request(
            "http://" + HOST + ":" + str(port) + HEALTH_PATH,
            headers={"User-Agent": "IndexTTS-Launcher"},
        )
        with _OPENER.open(request, timeout=timeout) as response:
            if not (200 <= response.status < 300):
                return None
            payload = json.loads(response.read().decode("utf-8"))
        if (
            isinstance(payload, dict)
            and payload.get("status") == "ok"
            and "IndexTTS" in str(payload.get("service", ""))
        ):
            return payload
    except Exception:
        return None
    return None


def is_ready(port: int | None = None) -> bool:
    return fetch_health(PREFERRED_PORT if port is None else port) is not None


def port_is_free(port: int) -> bool:
    """Bind-based check (connect() can hang on a full listener backlog)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((HOST, port))
        return True
    except OSError:
        return False


def choose_port(preferred: int | None = None) -> int:
    """Use the preferred port when free, otherwise the next free one."""
    preferred = _preferred_port() if preferred is None else int(preferred)
    if port_is_free(preferred):
        return preferred
    for candidate in range(preferred + 1, min(preferred + 20, 65536)):
        if port_is_free(candidate):
            return candidate
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((HOST, 0))
        return int(probe.getsockname()[1])


def find_existing_instance(preferred: int | None = None) -> int | None:
    """Scan a small port range for a healthy IndexTTS instance to reuse."""
    preferred = _preferred_port() if preferred is None else int(preferred)
    for port in range(preferred, min(preferred + 10, 65536)):
        if fetch_health(port) is not None:
            return port
    return None


def wait_ready(proc, window, stop_event: threading.Event, timeout: float = 300.0, port: int = PREFERRED_PORT) -> bool:
    start = time.time()
    last_bucket = -1
    while time.time() - start < timeout:
        if stop_event.is_set():
            return False
        if is_ready(port):
            return True
        if proc is not None and proc.poll() is not None:
            return False
        elapsed = int(time.time() - start)
        bucket = elapsed // 5
        if window is not None and bucket != last_bucket:
            last_bucket = bucket
            try:
                message = "已等待 " + str(elapsed) + " 秒 · 端口 " + str(port)
                window.evaluate_js(
                    "var __ttsElapsed=document.getElementById('elapsed');"
                    "if(__ttsElapsed){__ttsElapsed.textContent=" + json.dumps(message) + ";}"
                )
            except Exception:
                pass
        time.sleep(0.8)
    return False


def start_server(root: Path, cwd: Path, port: int):
    py = cwd / ".venv" / "Scripts" / "python.exe"
    webui = cwd / "webui.py"
    logs = _log_dir(root)
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "webui-window.log"
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["GRADIO_ANALYTICS_ENABLED"] = "False"
    env["HF_ENDPOINT"] = "https://hf-mirror.com"
    env["USE_MODELSCOPE"] = "true"
    with open(log_path, "wb") as log_file:
        log_file.write(("--- IndexTTS desktop launcher started " + time.strftime("%Y-%m-%d %H:%M:%S") + " ---\n").encode("utf-8"))
        log_file.flush()
        proc = subprocess.Popen(
            [str(py), "-u", str(webui), "--host", HOST, "--port", str(port)],
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=_CREATE_NO_WINDOW,
        )
    return proc, log_path


def stop_server(proc) -> None:
    """Stop only the server this launcher started. Ask first, then force."""
    if proc is None or proc.poll() is not None:
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
            timeout=10,
        )
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        pass
    if proc.poll() is None:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_CREATE_NO_WINDOW,
                timeout=10,
            )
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


def _acquire_single_instance() -> bool:
    """Hold a per-session mutex for the lifetime of this launcher window."""
    global _SINGLE_INSTANCE_HANDLE
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _SINGLE_INSTANCE_HANDLE = handle
        return True
    except Exception:
        return True


def _focus_existing_window() -> bool:
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, APP_NAME)
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def main() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = find_root()
    if root is None:
        _fatal("找不到 IndexTTS 安装目录。\n请把启动器放在含 webui.py 与 .venv 的安装目录内，或设置 INDEXTTS_HOME 指向安装目录。")
        return
    _write_log(root, "launcher started; root=" + str(root))
    if not _acquire_single_instance():
        _write_log(root, "another launcher window is already running; focusing it")
        if not _focus_existing_window():
            _fatal("IndexTTS 2.5 已经在一个窗口中运行。\n请在任务栏切换到已打开的窗口。")
        return
    cwd = choose_workdir(root)
    _write_log(root, "workdir=" + str(cwd))

    try:
        import webview
    except Exception as exc:
        _write_log(root, "pywebview import failed: " + repr(exc))
        _fatal("窗口组件加载失败：\n" + repr(exc))
        return

    state = {"proc": None, "port": None, "stop": threading.Event()}

    def boot(window) -> None:
        try:
            _write_log(root, "boot thread started; cwd=" + str(cwd))
            preferred = _preferred_port()
            existing_port = find_existing_instance(preferred)
            if existing_port is not None:
                state["port"] = existing_port
                _write_log(root, "healthy instance already running on port " + str(existing_port) + "; reusing (will not stop it on close)")
                window.load_url(_base_url(existing_port))
                return
            port = choose_port(preferred)
            state["port"] = port
            if port != preferred:
                _write_log(root, "preferred port " + str(preferred) + " busy; using free port " + str(port))
            proc, log_path = start_server(root, cwd, port)
            state["proc"] = proc
            _write_log(root, "spawned server pid=" + str(proc.pid) + " port=" + str(port) + " log=" + str(log_path))
            ok = wait_ready(proc, window, state["stop"], timeout=300.0, port=port)
            if state["stop"].is_set():
                return
            if ok:
                _write_log(root, "server ready; loading WebUI on port " + str(port))
                window.load_url(_base_url(port))
            else:
                log_path = _log_dir(root) / "webui-window.log"
                tail = _tail(log_path)
                detail = ("服务器没有在 5 分钟内就绪（端口 " + str(port) + "）。请查看日志：" + html.escape(str(log_path)) + "<pre>" + html.escape(tail) + "</pre>")
                _write_log(root, "server failed to become ready; port=" + str(port))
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

    splash_theme = _read_ui_theme(root)
    splash_bg = "#151320" if splash_theme == "dark" else "#f5f5fa"
    window = webview.create_window(
        APP_NAME, html=_splash_html(splash_theme), width=1280, height=840, min_size=(760, 560),
        background_color=splash_bg, text_select=True, zoomable=True,
    )
    data_dir = studio_data_dir(root)
    webview_data = data_dir / "webview2"
    webview_data.mkdir(parents=True, exist_ok=True)
    try:
        webview.start(func=boot, args=(window,), gui="edgechromium", private_mode=False,
                      storage_path=str(webview_data), debug=False)
    except Exception as exc:
        _write_log(root, "webview start failed:\n" + traceback.format_exc())
        _fatal("窗口启动失败：\n" + repr(exc))
    finally:
        state["stop"].set()
        stop_server(state["proc"])
        _write_log(root, "launcher exited")


if __name__ == "__main__":
    main()
