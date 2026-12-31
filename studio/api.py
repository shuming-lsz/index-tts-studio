# -*- coding: utf-8 -*-
"""Small REST API attached to the same running IndexTTS 2.5 process as the WebUI.

It reuses the already-loaded TTS object (no second model copy in VRAM) and
serializes generation with the WebUI through a shared lock.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import math
import os
import shutil
import tempfile
import threading
import time
import uuid
import wave
from collections import deque
from pathlib import Path
from urllib.parse import quote, urlsplit

from . import audio_post as studio_audio_post
from . import folder_picker as studio_folder_picker
from . import generation as studio_generation
from . import history as studio_history
from . import output as studio_output
from . import output_migration as studio_output_migration
from . import subtitles as studio_subtitles
from . import voice as studio_voice
from .engines import (
    INDEX_MODELS, KOKORO, KOKORO_VOICES, MAX_VOICE_AVOID, MAX_VOICE_DESCRIPTION, QWEN, QWEN_DESIGN,
    VOICE_DESIGN_MODELS, languages, model_name, validate_voice_avoid, validate_voice_description,
)
from .paths import data_root
from .runtime import GENERATION_LOCK, apply_seed, inference_slot
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .jobs import JobCancelled, JobNotFound, JobQueue, JobQueueFull

EMO_NAMES = ("happy", "angry", "sad", "afraid", "disgusted", "melancholic", "surprised", "calm")
EMO_LABELS = ("喜", "怒", "哀", "惧", "厌恶", "低落", "惊喜", "平静")

# API safety limits (Step 4). They apply to /api/v1/tts and /api/v1/jobs.
MAX_TEXT_CHARS = 4000
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_TOTAL_UPLOAD_BYTES = 100 * 1024 * 1024
MAX_PROMPT_AUDIO_FILES = 8
RATE_LIMIT_PER_MINUTE = 60
MAX_PENDING_JOBS = 8
_RATE_LOCK = threading.Lock()
_RATE_HITS: dict[str, deque] = {}
_RATE_WINDOW_SECONDS = 60.0

# Re-used by the WebUI's tts.infer wrapper and by API handlers, so only one
# generation at a time can use the 8GB card.
_GENERATION_LOCK = GENERATION_LOCK  # backwards-compatible alias
_REGISTERED = False

_API_STARTED_AT = time.time()
_API_STATS_LOCK = threading.Lock()
_API_STATS = {"requests_ok": 0, "requests_failed": 0, "audio_seconds_total": 0.0, "elapsed_seconds_total": 0.0}
_API_RECENT: list[dict] = []
_JOB_QUEUE: Any = None
_STATS_PATH: Optional[Path] = None


def _record_call(chars: int, lang: str, mode: str, audio_seconds: float | None, elapsed: float) -> None:
    item = {
        "time": time.strftime("%H:%M:%S"),
        "chars": int(chars),
        "lang": lang,
        "mode": mode,
        "audio_seconds": None if audio_seconds is None else round(float(audio_seconds), 2),
        "elapsed_seconds": round(float(elapsed), 2),
    }
    with _API_STATS_LOCK:
        _API_STATS["requests_ok"] += 1
        _API_STATS["elapsed_seconds_total"] += float(elapsed)
        if audio_seconds is not None:
            _API_STATS["audio_seconds_total"] += float(audio_seconds)
        _API_RECENT.append(item)
        del _API_RECENT[:-20]
    _persist_stats()


def _record_failure() -> None:
    with _API_STATS_LOCK:
        _API_STATS["requests_failed"] += 1
    _persist_stats()


def _restore_stats() -> None:
    """Restore cumulative API counters/recent rows after a restart."""
    path = _STATS_PATH
    if path is None or not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(data, dict):
        return
    with _API_STATS_LOCK:
        for key in ("requests_ok", "requests_failed"):
            try:
                _API_STATS[key] = int(data.get(key, 0) or 0)
            except (TypeError, ValueError):
                pass
        for key in ("audio_seconds_total", "elapsed_seconds_total"):
            try:
                _API_STATS[key] = float(data.get(key, 0.0) or 0.0)
            except (TypeError, ValueError):
                pass
        recent = data.get("recent")
        if isinstance(recent, list):
            _API_RECENT[:] = [item for item in recent[-20:] if isinstance(item, dict)]


def _persist_stats() -> None:
    path = _STATS_PATH
    if path is None:
        return
    with _API_STATS_LOCK:
        payload = dict(_API_STATS)
        payload["recent"] = list(_API_RECENT)
        payload["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            print("[Studio API] could not persist stats: " + repr(exc), flush=True)


_KEY_STORE_PATH: Optional[Path] = None
_KEY_STORE_LOCK = threading.RLock()


def _new_key_store() -> dict:
    return {"version": 2, "require_key": False, "keys": []}


def _hash_api_key(raw: str) -> str:
    """SHA-256 of the presented secret; only this digest is stored on disk."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _load_key_store() -> dict:
    with _KEY_STORE_LOCK:
        path = _KEY_STORE_PATH
        if path is None or not path.exists():
            return _new_key_store()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return _new_key_store()
        except Exception as exc:
            print("[Studio API] api-keys.json unreadable: " + repr(exc), flush=True)
            return _new_key_store()
        keys = data.get("keys")
        if not isinstance(keys, list):
            keys = []
        clean = []
        migrated = False
        for item in keys:
            if not isinstance(item, dict):
                continue
            legacy = item.get("key")
            if isinstance(legacy, str) and legacy:
                # One-way migration from the old plaintext store. Keep only a
                # digest + display mask; the raw secret cannot be recovered.
                item["key_hash"] = _hash_api_key(legacy)
                item["key_masked"] = _key_masked(legacy)
                item.pop("key", None)
                migrated = True
            if not isinstance(item.get("key_hash"), str) or not item.get("key_hash"):
                continue
            if "key_masked" not in item:
                item["key_masked"] = "••••"
            clean.append(item)
        data["keys"] = clean
        data["require_key"] = bool(data.get("require_key", False))
        data["version"] = 2
        if migrated:
            try:
                _save_key_store(data)
                print("[Studio API] migrated legacy plaintext API keys to hashes", flush=True)
            except Exception as exc:
                print("[Studio API] could not persist hashed key store: " + repr(exc), flush=True)
        return data


def _save_key_store(data: dict) -> None:
    with _KEY_STORE_LOCK:
        if _KEY_STORE_PATH is None:
            raise RuntimeError("API key store path is not configured")
        tmp = _KEY_STORE_PATH.with_name(_KEY_STORE_PATH.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, _KEY_STORE_PATH)


def _env_key() -> str:
    return os.environ.get("INDEXTTS_API_KEY", "").strip()


def _auth_required() -> bool:
    if _env_key():
        return True
    return bool(_load_key_store().get("require_key", False))


def _extract_api_key(request: Request) -> str:
    supplied = request.headers.get("x-api-key", "").strip()
    if not supplied:
        auth = request.headers.get("authorization", "").strip()
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
    return supplied


def _safe_equals(a: str, b: str) -> bool:
    try:
        return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
    except Exception:
        return False


def _key_masked(key: str) -> str:
    if len(key) <= 12:
        return key[:2] + "…" + key[-2:]
    return key[:8] + "…" + key[-4:]


def _rate_actor(request: Request) -> str:
    # _check_key sets this only after a key has been verified.  Falling back
    # to the raw header here would let anyone restart the limit with a fresh
    # fake X-API-Key on every request when authentication is disabled.
    verified_actor = getattr(request.state, "studio_rate_actor", None)
    if verified_actor:
        return str(verified_actor)
    client = request.client.host if request.client else ""
    return "ip:" + (client or "unknown")


def _enforce_rate_limit(request: Request) -> None:
    """Simple per-actor sliding-window limit for generation endpoints."""
    now = time.time()
    actor = _rate_actor(request)
    cutoff = now - _RATE_WINDOW_SECONDS
    with _RATE_LOCK:
        # Drop idle actors so a long-running process does not keep every old
        # bucket forever.  The map is tiny on a local single-user server, so a
        # sweep on each call is cheaper than maintaining another timer.
        for other, old_bucket in list(_RATE_HITS.items()):
            while old_bucket and old_bucket[0] <= cutoff:
                old_bucket.popleft()
            if not old_bucket:
                del _RATE_HITS[other]
        bucket = _RATE_HITS.setdefault(actor, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_PER_MINUTE:
            retry = max(1, int(_RATE_WINDOW_SECONDS - (now - bucket[0]) + 0.999))
            raise HTTPException(status_code=429, detail="请求过于频繁：每分钟最多 " + str(RATE_LIMIT_PER_MINUTE) + " 次，请稍后再试。", headers={"Retry-After": str(retry)})
        bucket.append(now)


def _mark_key_used(key_id: str) -> None:
    with _KEY_STORE_LOCK:
        data = _load_key_store()
        changed = False
        for item in data.get("keys", []):
            if str(item.get("id")) == str(key_id):
                item["use_count"] = int(item.get("use_count", 0)) + 1
                item["last_used_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                changed = True
                break
        if changed:
            try:
                _save_key_store(data)
            except Exception as exc:
                print("[Studio API] could not update key use count: " + repr(exc), flush=True)


def _check_key(request: Request) -> None:
    if not _auth_required():
        return
    supplied = _extract_api_key(request)
    env_key = _env_key()
    if supplied and env_key and _safe_equals(supplied, env_key):
        # Remember only a key that actually passed authentication.  The rate
        # limiter must never treat an arbitrary caller-supplied header as an
        # identity while auth is disabled.
        request.state.studio_rate_actor = "key:" + _hash_api_key(supplied)[:16]
        return
    supplied_hash = _hash_api_key(supplied) if supplied else ""
    store = _load_key_store()
    for item in store.get("keys", []):
        stored_hash = str(item.get("key_hash", ""))
        if not item.get("enabled", True) or not supplied_hash or not stored_hash:
            continue
        if _safe_equals(supplied_hash, stored_hash):
            request.state.studio_rate_actor = "key:" + supplied_hash[:16]
            _mark_key_used(str(item.get("id", "")))
            return
    raise HTTPException(status_code=401,
                        detail="Unauthorized. Send X-API-Key, Authorization: Bearer <key>, or configure a key in the API 管理台.",
                        headers={"WWW-Authenticate": "Bearer"})


def _is_local_request(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost")


_UNSAFE_ADMIN_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _is_cross_site_request(request: Request) -> bool:
    """True when a browser says this request comes from another site."""
    site = request.headers.get("sec-fetch-site", "").strip().lower()
    if site and site not in ("same-origin", "none"):
        return True
    origin = request.headers.get("origin", "").strip()
    if origin:
        parsed = urlsplit(origin)
        host = (request.headers.get("host", "") or "").strip().lower()
        if (parsed.scheme.lower() != request.url.scheme.lower()
                or parsed.netloc.lower() != host):
            return True
    return False


def _reject_cross_site(request: Request) -> None:
    """Block cross-site browser writes to the TTS/job endpoints.

    A malicious page can submit a form to 127.0.0.1:7860 even when the API
    needs no key.  Curl/native clients send neither Origin nor Sec-Fetch-Site
    and stay allowed (a remote website cannot forge that)."""
    if _is_cross_site_request(request):
        raise HTTPException(status_code=403, detail="拒绝跨站请求。")


def _require_admin(request: Request) -> None:
    if not _is_local_request(request):
        raise HTTPException(status_code=403, detail="API Key 管理只允许在本机 127.0.0.1 打开管理台时操作。")
    # A malicious page opened in the user's browser can send a simple form POST
    # to localhost; the socket source is still 127.0.0.1.  Reject cross-site
    # browser writes by checking the browser-supplied origin headers.
    if request.method.upper() in _UNSAFE_ADMIN_METHODS and _is_cross_site_request(request):
        raise HTTPException(status_code=403, detail="拒绝跨站管理请求。")

def _parse_vector(raw: Optional[str]) -> Optional[list[float]]:
    if raw is None or not raw.strip():
        return None
    s = raw.strip().replace("，", ",")
    obj: Any = None
    try:
        obj = json.loads(s)
    except Exception:
        try:
            obj = [float(x) for x in s.split(",") if x.strip() != ""]
        except Exception:
            raise HTTPException(status_code=422, detail="emo_vector must be a JSON array of 8 numbers, a JSON object, or comma-separated numbers.")

    if isinstance(obj, dict):
        unknown = set(obj) - set(EMO_NAMES)
        if unknown:
            raise HTTPException(status_code=422, detail="Unknown emotion names: " + ", ".join(sorted(unknown)) + ". Allowed: " + ", ".join(EMO_NAMES))
        try:
            values = [float(obj.get(n, 0.0)) for n in EMO_NAMES]
        except Exception:
            raise HTTPException(status_code=422, detail="Emotion values must be numbers.")
    elif isinstance(obj, (list, tuple)):
        if len(obj) != 8:
            raise HTTPException(status_code=422, detail="emo_vector array must contain exactly 8 values (happy, angry, sad, afraid, disgusted, melancholic, surprised, calm).")
        try:
            values = [float(v) for v in obj]
        except Exception:
            raise HTTPException(status_code=422, detail="Emotion values must be numbers.")
    else:
        raise HTTPException(status_code=422, detail="emo_vector must be a JSON array or JSON object.")

    if any((not math.isfinite(v)) or v < 0 or v > 1 for v in values):
        raise HTTPException(status_code=422, detail="Each emo_vector value must be between 0.0 and 1.0.")
    return values


def _validate_audio(path: Path, field: str) -> None:
    try:
        studio_voice.require_audio(path)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{field}：{exc}") from exc


def _save_upload(upload: UploadFile, folder: Path, stem: str, *, check_audio: bool = True) -> Path:
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in studio_voice.AUDIO_EXTENSIONS:
        suffix = ".wav"
    data = upload.file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail=stem + " upload is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="上传音频过大：单文件最多 " + str(MAX_UPLOAD_BYTES // (1024 * 1024)) + " MB。")
    p = folder / (stem + suffix)
    p.write_bytes(data)
    if check_audio:
        _validate_audio(p, stem)
    return p


def _check_upload_budget(prompt_audio: Optional[UploadFile], prompt_audios: Optional[list[UploadFile]], emo_audio: Optional[UploadFile]) -> None:
    """Bound the number and total declared size of reference uploads."""
    candidates = list(prompt_audios or [])
    if len(candidates) > MAX_PROMPT_AUDIO_FILES:
        raise HTTPException(status_code=413, detail="prompt_audios 最多 " + str(MAX_PROMPT_AUDIO_FILES) + " 个文件。")
    uploads = ([prompt_audio] if prompt_audio is not None else []) + candidates
    if emo_audio is not None:
        uploads.append(emo_audio)
    total = 0
    for upload in uploads:
        size = getattr(upload, "size", None)
        if isinstance(size, int) and size > 0:
            total += size
    if total > MAX_TOTAL_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="上传音频总大小最多 " + str(MAX_TOTAL_UPLOAD_BYTES // (1024 * 1024)) + " MB。")


def _resolve_file(value: Optional[str], field: str, root: Path) -> Optional[Path]:
    if value is None or not value.strip():
        return None
    p = Path(value.strip().strip('"').strip("'"))
    if not p.is_absolute():
        p = (root / p).resolve()
    if not p.is_file():
        raise HTTPException(status_code=422, detail=field + " does not point to a readable file: " + str(p))
    _validate_audio(p, field)
    return p


def _check_path_policy(loopback_only: bool, prompt_audio_path: Optional[str], emo_audio_path: Optional[str], output_dir: Optional[str]) -> None:
    """When bound beyond loopback, reject local-path reads and unsafe output dirs."""
    if loopback_only:
        return
    if (prompt_audio_path and prompt_audio_path.strip()) or (emo_audio_path and emo_audio_path.strip()):
        raise HTTPException(status_code=403, detail="服务器不是只在本机监听：禁止使用 prompt_audio_path / emo_audio_path，请改用上传文件。")
    if output_dir and output_dir.strip():
        p = Path(output_dir.strip().strip('"').strip("'"))
        if p.is_absolute() or ".." in p.parts:
            raise HTTPException(status_code=403, detail="服务器不是只在本机监听：output_dir 只能是 data 目录下的相对路径。")


API_PAGE_THEME = """<script>
(() => {
  // Matches the preference written by the workbench settings in studio-ui.js.
  const preferenceKey = "indextts.display-theme";
  const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");

  function updateTheme() {
    let preference;
    try {
      preference = localStorage.getItem(preferenceKey);
    } catch {
      // Follow the system when storage is unavailable.
    }
    document.documentElement.dataset.theme =
      preference === "dark" || preference === "light"
        ? preference
        : (systemTheme.matches ? "dark" : "light");
  }

  updateTheme();
  systemTheme.addEventListener("change", updateTheme);
  window.addEventListener("storage", (event) => {
    if (event.key === preferenceKey || event.key === null) updateTheme();
  });
  window.addEventListener("pageshow", updateTheme);
})();
</script>
<style>
:root {
  color-scheme: light;
  --bg: #f5f5fa;
  --card: #fff;
  --input: #f8f8fc;
  --ink: #24223a;
  --muted: #504b65;
  --line: #aaa5bb;
  --control-line: #827b9a;
  --accent: #5a3bd0;
  --accent-hover: #4829b9;
  --soft: #eee9ff;
  --primary: #5a3bd0;
  --primary-hover: #4829b9;
  --focus: #7655d7;
  --focus-ring: #e6dfff;
  --good: #236445;
  --good-fill: #e8f5ee;
  --good-line: #82b79b;
  --bad: #9c2942;
  --bad-fill: #fff0f3;
  --bad-hover: #ffe1e8;
  --bad-line: #c16f84;
  --warn: #715021;
  --warn-fill: #fff5e4;
  --warn-line: #b2782e;
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --bg: #151320;
  --card: #201d2d;
  --input: #171522;
  --ink: #f2edf9;
  --muted: #c3bbd5;
  --line: #6a6380;
  --control-line: #8c82a4;
  --accent: #cbb8ff;
  --accent-hover: #e6daff;
  --soft: #352955;
  --primary: #6847ca;
  --primary-hover: #7556d9;
  --focus: #bda6ff;
  --focus-ring: #4a396d;
  --good: #a8e4c0;
  --good-fill: #203b30;
  --good-line: #6b9f81;
  --bad: #f3b2c6;
  --bad-fill: #422735;
  --bad-hover: #593247;
  --bad-line: #a36278;
  --warn: #f8d4a5;
  --warn-fill: #3c2d24;
  --warn-line: #cb915c;
}
:where(a, button, input, select, textarea):focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
</style>
"""


API_DOCS_HTML = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>API 文档 · 声笺</title>
''' + API_PAGE_THEME + r'''<style>
*{box-sizing:border-box}
body{margin:0;padding:44px 24px 70px;background:var(--bg);color:var(--ink);font-family:"Microsoft YaHei UI","Segoe UI",sans-serif;line-height:1.75}
main{max-width:980px;margin:0 auto}
.eyebrow{color:var(--accent);letter-spacing:.09em;font-weight:800;font-size:12px}
h1{font-size:36px;letter-spacing:-.04em;margin:10px 0 8px;color:var(--ink)}
h2{font-size:24px;margin:34px 0 12px}h3{font-size:17px;margin:24px 0 8px}
p{color:var(--muted)}a{color:var(--accent)}
.card{border:1px solid var(--line);background:var(--card);border-radius:14px;padding:20px 24px;margin:14px 0}
code{font-family:Consolas,"Cascadia Code",monospace;background:var(--soft);padding:2px 6px;border-radius:6px;color:var(--accent)}
pre{white-space:pre-wrap;word-break:break-word;background:var(--soft);border:1px solid var(--line);border-radius:14px;padding:16px 18px;overflow:auto;font-family:Consolas,monospace;font-size:13px;line-height:1.65;color:var(--ink)}
table{width:100%;border-collapse:collapse;font-size:13.5px;margin:10px 0}th,td{border-bottom:1px solid var(--line);padding:9px 8px;text-align:left;vertical-align:top}th{color:var(--muted)}
.pill{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:4px 11px;margin-right:6px;font-size:12px;color:var(--muted)}
.warn{border-left:3px solid var(--warn-line);padding:8px 14px;color:var(--warn);background:var(--warn-fill);border-radius:0 10px 10px 0}
</style></head><body><main>
<div style="display:flex;flex-wrap:wrap;gap:18px;font-size:13px;margin-bottom:20px"><a href="/">← 返回声笺</a><a href="/api/v1/admin">API 管理台 →</a></div>
<div class="eyebrow">声笺 · 本地 REST API</div>
<h1>声笺 API 文档</h1>
<p><span class="pill">127.0.0.1:7860</span><span class="pill">IndexTTS 2.5</span><span class="pill">WAV ± 22 kHz</span></p>
<p>这个接口直接复用当前窗口程序里已加载的 IndexTTS 模型，不需要再开第二个服务。它和 WebUI 共用同一把生成锁，同一时间只会执行一个推理请求。</p>

<h2>健康检查</h2>
<div class="card"><code>GET /api/v1/health</code><p>返回服务是否在线、语言列表、情感向量顺序、是否需要 API Key。也可用 <a href="/api/v1/health">/api/v1/health</a> 直接查看。</p></div>

<h2>生成语音</h2>
<div class="card"><code>POST /api/v1/tts</code><p>表单为 <code>multipart/form-data</code>。成功按所选格式返回 <code>audio/wav</code> / <code>audio/mpeg</code> / <code>audio/flac</code>；错误返回 JSON <code>detail</code>。生成长文本可能需要较久，客户端超时建议设为 180 秒以上。</p></div>
<table>
<tr><th>字段</th><th>类型 / 默认值</th><th>说明</th></tr>
<tr><td>text</td><td>string，必填</td><td>要朗读的文本。</td></tr>
<tr><td>prompt_audio</td><td>file；与 prompt_audio_path 二选一</td><td>参考音色音频（推荐 5–15 秒干净人声）。</td></tr>
<tr><td>prompt_audio_path</td><td>string</td><td>本机上的参考音频路径，方便另一程序直接传路径。</td></tr>
<tr><td>prompt_audios</td><td>可传多个文件（同一说话人）</td><td>系统先按参考质量启发式评分，自动选最好的一条再用于推理；不是把多条音频一起喂给模型。与 prompt_audio / prompt_audio_path 三选一。</td></tr>
<tr><td>lang</td><td>ZH / EN / JA / AR / ES，默认 ZH</td><td>朗读语言。</td></tr>
<tr><td>output_format</td><td>wav / mp3 / flac；留空用默认格式（初始 wav）</td><td>本次输出格式。WAV 无损 · MP3 192 kbps · FLAC 无损压缩。</td></tr>
<tr><td>output_dir</td><td>string，可选</td><td>本次自定义输出文件夹。留空写入默认输出根目录下的「未归档」。相对路径以数据目录为起点。</td></tr>
<tr><td>emotion_mode</td><td>same / reference / vector，默认自动</td><td>same：沿用参考音色音频的语气；reference：用 emo_audio 控制情绪；vector：用 8 维向量控制情绪。</td></tr>
<tr><td>emo_audio</td><td>file</td><td>reference 模式下的情感参考音频；也可用 emo_audio_path。</td></tr>
<tr><td>emo_vector</td><td>string：JSON 数组或 JSON 对象</td><td>顺序：happy, angry, sad, afraid, disgusted, melancholic, surprised, calm（喜 怒 哀 惧 厌恶 低落 惊喜 平静）。数值 0–1；也可传 {"happy":0.8}。</td></tr>
<tr><td>emo_alpha</td><td>0–1，默认 0.65</td><td>情感强度，向量模式下也缩放向量强度。建议从 0.65 以内开始；0.7 以上可能改变音高或音色，参考音色与情感参考音域差异大时尤其明显。</td></tr>
<tr><td>duration_factor</td><td>0.5–2.0，默认 1.0</td><td>时长系数，越大语速越慢。</td></tr>
<tr><td>可选生成参数</td><td>top_p=0.8, top_k=30, temperature=0.8, num_beams=3, repetition_penalty=10.0, max_mel_tokens=1500, max_text_tokens_per_segment=120, do_sample=true, length_penalty=0</td><td>一般用默认值即可。</td></tr>
<tr><td>seed</td><td>0–4294967295，可选，默认留空</td><td>随机种子。留空时抽取新种子，成功后写入本机生成历史；相同的种子、输入、参数和环境可复现同一采样。</td></tr>
<tr><td>normalize_loudness / trim_silence</td><td>false / false</td><td>可选后期（默认关）：峰值归一化到 −1 dBFS；按 −45 dBFS 阈值裁剪首尾静音并保留 80ms 余量。</td></tr>
</table>

<p class="note">音色提示：高权重情感向量可能推高或压低音高、降低音色相似度；强情感参考或高 emo_alpha 也可能让音色偏离。建议先从 0.65 或中等强度开始试听；跨性别/跨音域时尽量选用同性别或音域相近的情感参考音频，因为即使 0.65 也可能拉偏音高。</p>

<h3>curl 示例（PowerShell，一行执行）</h3>
<pre>curl.exe -X POST "http://127.0.0.1:7860/api/v1/tts" -F "text=你好，这是一段通过 API 生成的语音。" -F "prompt_audio=@D:\AI工具\声笺\examples\voice_03.wav" -F "lang=ZH" -F "emotion_mode=same" -o output.wav</pre>

<h3>Python 示例</h3>
<pre>import requests

r = requests.post(
    "http://127.0.0.1:7860/api/v1/tts",
    data={"text": "你好，这是一段通过 API 生成的语音。", "lang": "ZH"},
    files={"prompt_audio": open(r"D:\AI工具\声笺\examples\voice_03.wav", "rb")},
    timeout=300,
)
r.raise_for_status()
open("output.wav", "wb").write(r.content)</pre>

<h3>情感向量示例</h3>
<pre>curl.exe -X POST "http://127.0.0.1:7860/api/v1/tts" -F "text=明天就是周末了！我们一起去公园吧！" -F "prompt_audio_path=D:\AI工具\声笺\examples\voice_03.wav" -F "emotion_mode=vector" -F "emo_vector=[1,0,0,0,0,0,0,0]" -F "lang=ZH" -o happy.wav</pre>

<h2>API Key 管理</h2>
<p>默认不需要 Key。打开 <a href="/api/v1/admin">API 管理台</a>，在「API Key 管理」里可以手动添加多个 Key（也可以留空自动生成），启用/停用、删除，或用开关控制「要求 API Key 鉴权」。Key 只在创建时显示一次，之后只保留哈希和掩码。添加第一个 Key 后自动开启鉴权；删除最后一个 Key 后自动回到开放模式。</p>
<pre>Authorization: Bearer &lt;你的 Key&gt;
# 或
X-API-Key: &lt;你的 Key&gt;</pre>
<p>Key 只以 SHA-256 哈希 + 掩码保存在本机的 <code>data/api-keys.json</code>，创建后无法再查看原文。管理台的 Key 操作只接受本机 <code>127.0.0.1</code> 访问。环境变量 <code>INDEXTTS_API_KEY</code> 仍可继续使用，并在管理台里显示为已生效。</p>
<p class="warn">本桌面版只允许本机监听：启动器和 CLI 默认使用 <code>127.0.0.1</code>，传入其他 <code>--host</code> 会被拒绝。不要直接暴露 Gradio 页面：API Key 只保护这里的 REST 路由，并不能替代对网页本身的访问控制。如确需远程调用，请在独立的鉴权网关后只转发所需的 <code>/api/v1</code> 路由，不要转发 WebUI、管理台或统计接口。</p>

<h2>多个参考音频</h2>
<p>同一表单字段 <code>prompt_audios</code> 可以重复传多个文件；系统会自动挑出推荐分最高的一条， 模型仍然只使用这一条。返回头里 <code>X-Indextts-Prompt-Count</code> 是候选数，<code>X-Indextts-Prompt-Score</code> 是所选素材的推荐分，<code>X-Indextts-Prompt</code> 是 URL 编码后的文件名。</p>
<pre>curl.exe -X POST "http://127.0.0.1:7860/api/v1/tts" -F "text=同一句话。" -F "prompt_audios=@D:\AI工具\声笺\examples\voice_03.wav" -F "prompt_audios=@D:\AI工具\声笺\examples\voice_04.wav" -o output.wav</pre>
<p class="warn">只把同一个人的干净参考音频放在一起评分；如果混入不同人的声音，推荐分最高的那条可能不是你想要的人。想要可视化管理和试听，请在主界面的「音色档案 → 音色素材库」里操作（每个预设独立）。</p>

<h2>接口行为</h2>
<ul>
<li>按 <code>output_format</code> 返回 WAV（PCM 16-bit，约 22.05 kHz 单声道）/ MP3（192 kbps）/ FLAC（无损）。</li>
<li>每次生成都会保存一份到最终输出文件夹；响应头 <code>X-Indextts-File</code> 是 URL 编码后的保存路径，<code>X-Indextts-Format</code> 是实际格式。</li>
<li>默认输出文件夹和默认格式可在 <a href="/api/v1/admin">API 管理台 → 输出设置</a> 修改；主界面「输出设置（格式 / 保存位置）」也可选择本次格式，并填写「本次自定义输出文件夹」临时覆盖。</li>
<li>响应头 <code>X-Indextts-Seconds</code> 是音频时长，<code>X-Indextts-Elapsed</code> 是推理耗时。</li>
<li>请把音频上传作为 prompt_audio；本机路径 prompt_audio_path 只适合可信环境。</li>
<li>一次只处理一个生成请求，其余会排队等待。</li>
</ul>
<h2>异步任务（长文本 / 批量推荐）</h2>
<div class="card"><code>POST /api/v1/jobs</code><p>提交字段与 <code>/api/v1/tts</code> 基本一致。可选 <code>project</code>、<code>row_id</code>、<code>role</code> 会写入历史。入队后返回 202 + 任务 JSON（<code>id</code>、<code>status=queued</code>、<code>position</code>）。之后用 <code>GET /api/v1/jobs/{id}</code> 查进度（progress 0–1、stage、status），成功后 <code>GET /api/v1/jobs/{id}/audio</code> 取音频；<code>POST /api/v1/jobs/{id}/cancel</code> 可取消排队任务或尽力取消运行中任务；<code>GET /api/v1/jobs</code> 列出最近任务。</p></div>
<pre>curl.exe -X POST "http://127.0.0.1:7860/api/v1/jobs" -F "text=你好，后台任务。" -F "prompt_audio_path=D:\AI工具\声笺\examples\voice_03.wav" -F "lang=ZH"
curl.exe "http://127.0.0.1:7860/api/v1/jobs/job_xxxxxxxxxxxx"
curl.exe -o job.wav "http://127.0.0.1:7860/api/v1/jobs/job_xxxxxxxxxxxx/audio"
curl.exe -X POST "http://127.0.0.1:7860/api/v1/jobs/job_xxxxxxxxxxxx/cancel"</pre>
<p>任务状态：queued → running → succeeded / failed / canceled。队列最多同时保留 8 个排队+运行任务（可调），满了返回 429。已结束的任务（最近 60 条）持久化在 data/jobs-state.json，重启后仍可查询并取回音频；重启后，未取消的排队或中断任务会用原 ID 和随机种子重新入队。切换模型或版本后需重新提交。也可以用命令行批量：<code>.venv\Scripts\python.exe scripts\batch_tts.py lines.txt --prompt examples\voice_03.wav</code>。</p>
<h2>字幕（Whisper）</h2>
<div class="card"><code>POST /api/v1/subtitles</code><p>表单：<code>audio_path</code>（本机音频）或上传 <code>audio</code>；可选 <code>lang</code>（Whisper 语言代码，如 ZH / EN / FR；AUTO 自动识别）和 <code>text</code>（原台词）。音频路径匹配生成历史时会自动取原台词。用本机 Whisper small（CPU）对齐时间或听写，返回 <code>srt</code>、<code>saved_to</code>、<code>segments</code>、<code>language</code>。使用本机路径时会尝试在同目录写入同名 SRT。</p></div>
<pre>curl.exe -X POST "http://127.0.0.1:7860/api/v1/subtitles" -F "audio_path=D:\AI工具\声笺\output.wav" -F "lang=ZH"
# 或上传： curl.exe -X POST "http://127.0.0.1:7860/api/v1/subtitles" -F "audio=@output.wav" -F "lang=ZH"</pre>
<p>有原台词时返回原文、<code>alignment</code> 和 <code>alignment_coverage</code>。<code>script_aligned</code> 表示利用识别时间对齐，<code>script_estimated</code> 表示按音频时长估算。没有原台词时返回听写结果。首次使用需要加载约 480MB 的 Whisper small 模型。字幕接口与生成接口共享每分钟 60 次限流。字段见<a href="/help/api#srt-字幕-api">内置接口文档</a>。</p>
<h2>限制与安全</h2>
<ul>
<li>单次 text 最长 4000 字符（超了 413）；单个上传音频最长 50 MB，参考音频最多 8 个、上传总量最多 100 MB。</li>
<li>每个 API Key（或同一 IP）每分钟最多 60 次生成请求，超过返回 429 + Retry-After。</li>
<li>API Key 只在请求头 <code>X-API-Key</code> 或 <code>Authorization: Bearer</code> 里传；不再接受 URL 查询参数。服务端只保存 SHA-256 哈希和掩码，创建时显示一次的 secret 请自己保存好。</li>
<li>桌面版只允许本机监听；传入其他 --host 会在启动前被拒绝。管理写接口还会校验 Origin / Sec-Fetch-Site，拒绝恶意网页发起的跨站请求。</li>
<li>生成成功会写入 data/history.jsonl；API 调用统计也持久化到 data/api-stats.json。</li>
</ul>
</main></body></html>'''


API_ADMIN_HTML = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>API 管理 · 声笺</title>
''' + API_PAGE_THEME + r'''<style>

*{box-sizing:border-box}
body{margin:0;padding:34px 24px 70px;background:var(--bg);color:var(--ink);font-family:"Microsoft YaHei UI","Segoe UI",sans-serif;line-height:1.7}
main{max-width:1080px;margin:0 auto}
a{color:var(--accent);text-decoration:none}a:hover{color:var(--accent-hover)}
.top{display:flex;justify-content:space-between;gap:14px;font-size:13px;margin-bottom:26px}
.eyebrow{color:var(--accent);letter-spacing:.09em;font-weight:800;font-size:12px}
h1{font-size:36px;letter-spacing:-.04em;margin:9px 0 6px;color:var(--ink)}
.lead{color:var(--muted);margin:0 0 18px;font-size:14.5px}
.statusline{display:flex;gap:12px;align-items:center;margin:0 0 16px;font-size:12px;color:var(--muted)}
.badge{display:inline-flex;align-items:center;gap:7px;padding:6px 12px;border-radius:999px;border:1px solid var(--good-line);background:var(--good-fill);color:var(--good)}
.badge i{width:7px;height:7px;border-radius:50%;background:var(--good);}
.badge.off{border-color:var(--bad-line);color:var(--bad);background:var(--bad-fill)}.badge.off i{background:var(--bad);box-shadow:none}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:14px 0}
.stat,.panel{border:1px solid var(--line);background:var(--card);border-radius:14px;padding:18px 20px}
.stat small{display:block;color:var(--muted);font-size:11px;letter-spacing:.06em}.stat b{display:block;margin-top:5px;font-size:20px;font-weight:800;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.panel{margin-top:14px}.panel h2{font-size:20px;margin:0 0 12px}.panel p{margin:0;color:var(--muted);font-size:13px}
.endpoint{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
code,.endpoint{font-family:Consolas,"Cascadia Code",monospace}
.endpoint .url{flex:1;min-width:240px;padding:11px 14px;border-radius:12px;background:var(--soft);border:1px solid var(--line);color:var(--accent);word-break:break-all}
button{cursor:pointer;border:1px solid var(--line);border-radius:11px;padding:9px 14px;color:var(--ink);background:var(--card);font:inherit;font-size:13px}
button:hover{background:var(--soft)}button:disabled{opacity:.5;cursor:default}
button.primary{border-color:transparent;color:#fff;font-weight:750;background:var(--primary)}
button.primary:hover{background:var(--primary-hover)}
.endpoint + p{margin-top:10px}
table{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:8px}
th,td{text-align:left;border-bottom:1px solid var(--line);padding:8px 4px;white-space:nowrap}
th{color:var(--muted);font-weight:600}
.row{display:flex;gap:12px;flex-wrap:wrap}label{font-size:12px;color:var(--muted);display:block;margin-bottom:5px}
input,textarea,select{width:100%;background:var(--input);border:1px solid var(--control-line);border-radius:12px;color:var(--ink);font:inherit;font-size:13px;padding:10px 12px}
textarea{min-height:76px;resize:vertical}input:focus,textarea:focus,select:focus{outline:none;border-color:var(--focus);box-shadow:0 0 0 3px var(--focus-ring)}
.field{flex:1;min-width:180px}.field.wide{flex:3}
.actions{display:flex;gap:10px;align-items:center;margin-top:12px;flex-wrap:wrap}
#testresult{white-space:pre-wrap;color:var(--muted);font-size:12px;margin:10px 0 0;min-height:20px}
audio{width:100%;margin-top:12px;display:none}
.note{color:var(--muted);font-size:12px;margin-top:10px}
.warn{border-left:3px solid var(--warn-line);padding:8px 14px;color:var(--warn);background:var(--warn-fill);border-radius:0 10px 10px 0;font-size:12.5px}
.hidden{display:none!important}

.keyhead{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.switch{display:inline-flex;align-items:center;gap:8px;font-size:13px;color:var(--ink);background:var(--input);border:1px solid var(--control-line);border-radius:999px;padding:7px 12px;cursor:pointer}
.switch input{width:auto!important;margin:0;accent-color:var(--accent)}
.btn-small{padding:5px 10px;border-radius:9px;font-size:12px;line-height:1.3}
.btn-danger{color:var(--bad);border-color:var(--bad-line);background:var(--bad-fill)}
.btn-danger:hover{background:var(--bad-hover)}
.key-mask{font-family:Consolas,"Cascadia Code",monospace;color:var(--ink)}
.kstatus{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;border:1px solid var(--good-line);color:var(--good);background:var(--good-fill)}
.kstatus.off{border-color:var(--line);color:var(--muted);background:var(--input)}
.keyrow td{vertical-align:middle}
.keyrow .acts{display:flex;gap:6px;flex-wrap:wrap}
#keySecret{margin-top:10px;padding:12px 14px;border-radius:12px;background:var(--soft);border:1px solid var(--line);color:var(--accent);font-family:Consolas,"Cascadia Code",monospace;font-size:12px;white-space:pre-wrap;word-break:break-all;display:none}
#keyMsg{min-height:20px;font-size:12px;color:var(--muted);margin-top:8px;white-space:pre-wrap}
#keysTable th{white-space:nowrap}
#outMoveDialog{width:min(560px,calc(100vw - 28px));max-height:85vh;overflow:auto;border:1px solid var(--line);border-radius:14px;padding:20px;background:var(--card);color:var(--ink)}
#outMoveDialog::backdrop{background:#17122688}
#outMoveDialog h2{margin:0 0 8px}#outMoveDialog .field{margin-top:10px}
#outMovePaths{white-space:pre-wrap;overflow-wrap:anywhere}
#outMoveGroupList label{display:flex;align-items:center;gap:8px}
#outMoveGroupList input{width:auto;accent-color:var(--accent)}

@media(max-width:780px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}h1{font-size:36px}body{padding:22px 14px 50px}}
</style></head>
<body><main>
<div class="eyebrow">声笺 · API 管理</div>
<h1>API 管理台</h1>
<p class="lead">查看接口状态、调用统计，并且可以直接在线试一条语音。</p>
<div class="statusline"><span class="badge" id="badge"><i></i><span id="badgeText">连接中…</span></span><span id="updated"></span></div>
<section class="cards">
  <div class="stat"><small>模型</small><b id="vModel">—</b></div>
  <div class="stat"><small>设备</small><b id="vDevice">—</b></div>
  <div class="stat"><small>低显存模式</small><b id="vLow">—</b></div>
  <div class="stat"><small>API Key</small><b id="vAuth">—</b></div>
</section>
<section class="panel">
  <div class="keyhead">
    <h2 style="margin:0">API Key 管理</h2>
    <label class="switch"><input type="checkbox" id="requireKey"><span>要求 API Key 鉴权</span></label>
  </div>
  <p class="note">添加第一个 Key 后会自动开启鉴权。管理页刷新时同步更新状态；管理操作仅允许本机 127.0.0.1。</p>
  <div id="keyNotice" class="warn hidden"></div>
  <div class="row" style="margin-top:12px;align-items:flex-end">
    <div class="field"><label for="newKeyName">名称</label><input id="newKeyName" placeholder="例如：配音工具"></div>
    <div class="field" style="flex:2"><label for="newKeyValue">手动填写 API Key（留空则自动生成）</label><input id="newKeyValue" placeholder="至少 8 位，不含空格"></div>
    <button type="button" class="primary" id="addKeyBtn">添加 Key</button>
  </div>
  <div id="keySecret"></div>
  <div id="keyMsg"></div>
  <div style="overflow-x:auto">
    <table id="keysTable"><thead><tr><th>名称</th><th>Key</th><th>状态</th><th>使用次数</th><th>最近使用</th><th>操作</th></tr></thead>
    <tbody id="keysBody"><tr><td colspan="6" style="color:var(--muted)">正在读取 Key 列表…</td></tr></tbody></table>
  </div>
  <p class="note">Key 只保存哈希和掩码（<code>data/api-keys.json</code>），创建时请保存好原文；停用或删除后立即失效。环境变量 <code>INDEXTTS_API_KEY</code> 若已设置也会生效（不在此列表中）。</p>
</section>
<section class="panel">
  <h2>输出设置</h2>
  <div class="field" style="margin-top:12px">
    <label for="defOutDir">默认输出根目录（绝对路径）</label>
    <div style="display:flex;gap:10px;align-items:center">
      <input id="defOutDir" placeholder="D:\AI工具\声笺\data\outputs" autocomplete="off" style="flex:1;min-width:0">
      <button type="button" id="pickOutDirBtn" style="white-space:nowrap">📁 更改</button>
    </div>
  </div>
  <div class="row" style="margin-top:12px;align-items:flex-end">
    <div class="field"><label for="defOutFmt">默认输出格式</label><select id="defOutFmt"><option value="wav">WAV · 无损</option><option value="mp3">MP3 · 192 kbps</option><option value="flac">FLAC · 无损压缩</option></select></div>
    <button type="button" class="primary" id="saveOutBtn">保存默认输出设置</button>
  </div>
  <div id="outMsg"></div>
  <p class="note" id="outInfo">正在读取输出设置…</p>
  <p class="note">工作台和 API 共用输出根目录。API 默认写入「未归档」；可用 <code>output_dir</code> / <code>output_format</code> 指定本次输出。</p>
</section>
<dialog id="outMoveDialog" aria-labelledby="outMoveTitle">
  <h2 id="outMoveTitle">更改默认输出根目录</h2>
  <p id="outMovePaths" class="note"></p>
  <div class="field">
    <label for="outMoveAction">原文件处理方式</label>
    <select id="outMoveAction">
      <option value="leave">仅更改保存位置</option><option value="copy">复制成品</option><option value="move">迁移成品</option>
    </select>
  </div>
  <div class="field" id="outMoveScopeField" hidden>
    <label for="outMoveScope">处理范围</label>
    <select id="outMoveScope"><option value="all">全部成品</option><option value="selected">指定角色文件夹</option></select>
  </div>
  <div id="outMoveGroupList" class="field" hidden></div>
  <p id="outMoveError" role="status"></p>
  <div class="actions">
    <button type="button" id="outMoveCancel">取消</button>
    <button type="button" id="outMoveApply" class="primary">确认更改</button>
  </div>
</dialog>
<section class="panel">
  <h2>接口入口</h2>
  <div class="endpoint"><span class="url" id="vUrl">…</span><button type="button" id="copyBtn">复制地址</button></div>
<p class="note">仅本机可访问（127.0.0.1）；不支持用 <code>--host 0.0.0.0</code> 对外暴露。API Key 只保护 REST 路由，WebUI 页面本身没有 Key 鉴权；远程接入必须另设只转发所需 API 路由的鉴权网关。</p>
</section>
<section class="panel">
  <h2>调用统计</h2>
  <section class="cards">
    <div class="stat"><small>成功调用</small><b id="vOk">—</b></div>
    <div class="stat"><small>失败</small><b id="vFail">—</b></div>
    <div class="stat"><small>累计生成音频</small><b id="vAudio">—</b></div>
    <div class="stat"><small>平均推理耗时</small><b id="vAvg">—</b></div>
  </section>
  <table><thead><tr><th>时间</th><th>字数</th><th>语言</th><th>情感模式</th><th>音频秒</th><th>耗时秒</th></tr></thead><tbody id="recentBody"><tr><td colspan="6" style="color:var(--muted)">还没有通过 API 的调用记录。</td></tr></tbody></table>
  <p class="note" id="since">—</p>
</section>
<section class="panel">
  <h2>在线试一下</h2>
  <div class="row">
    <div class="field wide"><label for="testText">台词</label><textarea id="testText">你好，这是在管理台里生成的一段测试语音。</textarea></div>
  </div>
  <div class="row" style="margin-top:10px">
    <div class="field"><label for="testLang">语言</label><select id="testLang"><option value="ZH">ZH · 中文</option><option value="EN">EN · English</option><option value="JA">JA · 日本語</option><option value="AR">AR</option><option value="ES">ES</option></select></div>
    <div class="field"><label for="testVector">情感向量（可留空）</label><input id="testVector" placeholder="[0.8,0,0,0,0,0,0,0] = 喜"></div>
    <div class="field"><label for="testPrompt">本机参考音频路径</label><input id="testPrompt" value="examples/voice_03.wav"></div>
    <div class="field" hidden><label for="testDescription">音色描述</label><input id="testDescription" maxlength="500" placeholder="温暖、中低音、轻声讲述"></div>
    <div class="field" hidden><label for="testVoiceAvoid">负面提示词（选填）</label><input id="testVoiceAvoid" maxlength="200" placeholder="鼻音重、尾音拖长"></div>
  </div>
  <div class="row" id="keyRow" style="margin-top:10px"><div class="field"><label for="testKey">API Key（启用鉴权时填写）</label><input id="testKey" type="password" autocomplete="off"></div></div>
  <div class="actions"><button type="button" class="primary" id="testBtn">合成试听</button><span class="note" id="testHint"></span></div>
  <audio id="testAudio" controls></audio>
  <pre id="testresult"></pre>
</section>
<p class="note">接口文档：<a href="/api/v1/docs">/api/v1/docs</a> · 健康检查：<a href="/api/v1/health">/api/v1/health</a></p>
</main>
<script>
var $=function(id){return document.getElementById(id);};
var lastHealth=null;
var keyData={require_key:false,auth_required:false,env_key_active:false,keys:[]};
var keyBusy=false;
function fmtSec(s){if(s==null)return "—";s=Number(s);if(s<60)return s.toFixed(1)+" 秒";var m=Math.floor(s/60);return m+" 分 "+Math.round(s-m*60)+" 秒";}
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c];});}
async function refresh(){
  try{
    var h=await (await fetch("/api/v1/health",{cache:"no-store"})).json();
    var st=await (await fetch("/api/v1/stats",{cache:"no-store"})).json();
    if (h.voice_description_supported && !lastHealth?.voice_description_supported) {
      $("testPrompt").value="";
      $("testPrompt").placeholder="可留空，仅用文字定制";
    }
    lastHealth=h;
    $("badge").classList.remove("off"); $("badgeText").textContent="服务在线";
    $("vModel").textContent=h.model_name || ("IndexTTS "+h.model_version); $("vDevice").textContent=h.device;
    var selectedLanguage=$("testLang").value;
    $("testLang").replaceChildren(...h.languages.map(function(code){return new Option(code,code);}));
    if(h.languages.includes(selectedLanguage)) $("testLang").value=selectedLanguage;
    $("testPrompt").closest(".field").hidden=!h.accepts_reference_audio;
    $("testDescription").closest(".field").hidden=!h.voice_description_supported;
    $("testVoiceAvoid").closest(".field").hidden=!h.voice_description_supported;
    $("testVector").closest(".field").hidden=!h.emotion_control;
    $("vLow").textContent=h.low_vram?"已开启 · BF16":"未开启"; $("vAuth").textContent=h.api_key_required?"已启用":"未启用";
    $("vUrl").textContent=location.origin+"/api/v1/tts";
    $("vOk").textContent=st.requests_ok; $("vFail").textContent=st.requests_failed;
    $("vAudio").textContent=fmtSec(st.audio_seconds_total);
    $("vAvg").textContent=st.requests_ok?fmtSec(st.elapsed_seconds_total/st.requests_ok):"—";
    var rows="";
    st.recent.slice().reverse().forEach(function(x){rows+="<tr><td>"+esc(x.time)+"</td><td>"+esc(x.chars)+"</td><td>"+esc(x.lang)+"</td><td>"+esc(x.mode)+"</td><td>"+(x.audio_seconds==null?"—":esc(x.audio_seconds))+"</td><td>"+esc(x.elapsed_seconds)+"</td></tr>";});
    $("recentBody").innerHTML=rows||"<tr><td colspan='6' style='color:var(--muted)'>还没有通过 API 的调用记录。</td></tr>";
    $("since").textContent="接口已运行 "+fmtSec(st.uptime_seconds);
    $("keyRow").style.display=h.api_key_required?"":"none";
    $("updated").textContent="刷新于 "+new Date().toLocaleTimeString();
    loadKeys();
  }catch(e){
    $("badge").classList.add("off"); $("badgeText").textContent="接口未连接";
  }
}
$("copyBtn").addEventListener("click",function(){
  var t=$("vUrl").textContent;
  if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(t).then(function(){ $("copyBtn").textContent="已复制"; setTimeout(function(){$("copyBtn").textContent="复制地址";},1200); });}
  else { window.prompt("复制接口地址",t); }
});
$("testBtn").addEventListener("click",async function(){
  var text=$("testText").value.trim();
  if(!text){$("testresult").textContent="请先输入台词。";return;}
  $("testBtn").disabled=true; $("testresult").textContent="合成中… 8GB 显存下可能需要 10–60 秒。";
  try{
    var fd=new FormData();
    fd.append("text",text); fd.append("lang",$("testLang").value);
    if(lastHealth?.accepts_reference_audio && $("testPrompt").value.trim()) fd.append("prompt_audio_path",$("testPrompt").value.trim());
    if(lastHealth?.voice_description_supported) {
      fd.append("voice_description",$("testDescription").value.trim());
      fd.append("voice_avoid",$("testVoiceAvoid").value.trim());
    }
    var v=lastHealth?.emotion_control ? $("testVector").value.trim() : "";
    if(v){ fd.append("emotion_mode","vector"); fd.append("emo_vector",v); } else { fd.append("emotion_mode","same"); }
    var headers={}; var k=$("testKey").value.trim(); if(k)headers["X-API-Key"]=k;
    var started=Date.now();
    var r=await fetch("/api/v1/tts",{method:"POST",body:fd,headers:headers});
    if(!r.ok){ $("testresult").textContent="失败："+r.status+" "+(await r.text()).slice(0,600); return; }
    var blob=await r.blob(); var a=$("testAudio"); a.src=URL.createObjectURL(blob); a.style.display="block"; a.play().catch(function(){});
    $("testresult").textContent="完成：音频 "+((r.headers.get("X-Indextts-Seconds")||"?")+" 秒，耗时 "+((Date.now()-started)/1000).toFixed(1)+" 秒。");
    refresh();
  }catch(e){$("testresult").textContent="请求失败："+e;}
  finally{$("testBtn").disabled=false;}
});
function setKeyMsg(m,bad){var el=$("keyMsg"); el.textContent=m||""; el.style.color=bad?"var(--bad)":"var(--muted)";}
async function loadKeys(){
  if(keyBusy)return;
  try{
    var r=await fetch("/api/v1/admin/keys",{cache:"no-store"});
    if(!r.ok){
      $("keysBody").innerHTML="<tr><td colspan='6' style='color:var(--bad)'>"+(r.status===403?"API Key 管理只允许在本机 127.0.0.1 打开管理台时使用。":"读取 Key 列表失败：HTTP "+r.status)+"</td></tr>";
      return;
    }
    var d=await r.json(); keyData=d;
    var notice=$("keyNotice");
    if(d.env_key_active){notice.classList.remove("hidden");notice.textContent="环境变量 INDEXTTS_API_KEY 已设置：它始终有效，不在此列表中。";}else{notice.classList.add("hidden");}
    var cb=$("requireKey"); cb.disabled=!!d.env_key_active; cb.checked=!!d.auth_required;
    var rows="";
    (d.keys||[]).forEach(function(k){
      rows+="<tr class='keyrow'><td>"+esc(k.name)+"</td><td class='key-mask'>"+esc(k.key_masked)+"</td><td>"+(k.enabled?"<span class='kstatus'>启用</span>":"<span class='kstatus off'>停用</span>")+"</td><td>"+esc(k.use_count)+"</td><td>"+esc(k.last_used_at||"从未")+"</td><td><div class='acts'><button class='btn-small' data-kaction='toggle' data-kid='"+esc(k.id)+"'>"+(k.enabled?"停用":"启用")+"</button><button class='btn-small btn-danger' data-kaction='delete' data-kid='"+esc(k.id)+"'>删除</button></div></td></tr>";
    });
    $("keysBody").innerHTML=rows||"<tr><td colspan='6' style='color:var(--muted)'>还没有 API Key。填写名称后点击「添加 Key」。</td></tr>";
  }catch(e){$("keysBody").innerHTML="<tr><td colspan='6' style='color:var(--bad)'>读取 Key 列表失败。</td></tr>";}
}
$("addKeyBtn").addEventListener("click",async function(){
  var name=$("newKeyName").value.trim(); var raw=$("newKeyValue").value.trim();
  this.disabled=true; keyBusy=true; var d=null; var errText="";
  try{
    var fd=new FormData(); fd.append("name",name); fd.append("key",raw);
    var r=await fetch("/api/v1/admin/keys",{method:"POST",body:fd});
    var txt=await r.text();
    try{d=JSON.parse(txt);}catch(e){d=null;}
    if(!r.ok){errText=(d&&d.detail)?d.detail:("HTTP "+r.status+" "+txt.slice(0,300));}
  }catch(e){errText="请求失败："+e;}
  keyBusy=false; this.disabled=false;
  if(errText){setKeyMsg("添加失败："+errText,true); return;}
  $("newKeyName").value=""; $("newKeyValue").value="";
  var box=$("keySecret"); box.style.display="block"; box.textContent="新 API Key（请妥善保存）\n"+d.secret+"\n\n名称："+d.key.name;
  try{ await navigator.clipboard.writeText(d.secret); setKeyMsg("已添加并复制到剪贴板。"+(d.auto_enabled?" 已自动开启鉴权。":""),false); }
  catch(e){ setKeyMsg("已添加。请手动复制上方 Key。"+(d.auto_enabled?" 已自动开启鉴权。":""),false); }
  await loadKeys(); refresh();
});
$("keysBody").addEventListener("click",async function(ev){
  var b=ev.target.closest("button[data-kaction]"); if(!b)return;
  var action=b.getAttribute("data-kaction"); var id=b.getAttribute("data-kid");
  var item=null; (keyData.keys||[]).forEach(function(k){if(k.id===id)item=k;});
  if(!item)return;
  try{
    if(action==="toggle"){
      var want=!item.enabled;
      var fd=new FormData(); fd.append("enabled",want?"true":"false");
      var r=await fetch("/api/v1/admin/keys/"+encodeURIComponent(id)+"/toggle",{method:"POST",body:fd});
      if(!r.ok){setKeyMsg("切换失败：HTTP "+r.status,true);return;}
      setKeyMsg((want?"已启用":"已停用")+"「"+item.name+"」。",false); await loadKeys(); refresh(); return;
    }
    if(action==="delete"){
      if(!confirm("确定删除「"+item.name+"」？\n删除后使用这个 Key 的调用会立刻失败。"))return;
      var r=await fetch("/api/v1/admin/keys/"+encodeURIComponent(id)+"/delete",{method:"POST"});
      if(!r.ok){setKeyMsg("删除失败：HTTP "+r.status,true);return;}
      setKeyMsg("已删除「"+item.name+"」。",false); await loadKeys(); refresh(); return;
    }
  }catch(e){setKeyMsg("操作失败："+e,true);}
});
$("requireKey").addEventListener("change",async function(){
  var want=this.checked; this.disabled=true; keyBusy=true;
  try{
    var fd=new FormData(); fd.append("require_key",want?"true":"false");
    var r=await fetch("/api/v1/admin/settings",{method:"POST",body:fd});
    var txt=await r.text(); var d=null; try{d=JSON.parse(txt);}catch(e){}
    if(!r.ok){setKeyMsg((d&&d.detail)?d.detail:("设置失败：HTTP "+r.status),true); this.checked=!want; return;}
    setKeyMsg(d.auth_required?"API Key 鉴权已开启。":"API Key 鉴权已关闭，接口恢复无需 Key 访问。",false);
  }catch(e){setKeyMsg("设置失败："+e,true); this.checked=!want;}
  finally{keyBusy=false; this.disabled=false; await loadKeys(); if(lastHealth)refresh();}
});
async function loadOutputSettings(){
  try{
    var r=await fetch("/api/v1/admin/output-settings",{cache:"no-store"});
    if(!r.ok){$("outInfo").textContent="读取输出设置失败：HTTP "+r.status;return;}
    var d=await r.json();
    $("defOutDir").value=d.resolved_default_output_dir||d.default_output_dir||"";
    $("defOutFmt").value=d.default_output_format||"wav";
    $("outInfo").textContent="实际保存到："+(d.resolved_default_output_dir||"—")+" · 支持："+((d.formats||[]).join(" / "))+" · ffmpeg："+(d.ffmpeg_available?"可用":"未找到");
  }catch(e){$("outInfo").textContent="读取输出设置失败。";}
}
$("pickOutDirBtn").addEventListener("click",async function(){
  this.disabled=true;
  try{
    var fd=new FormData(); fd.append("initial",$("defOutDir").value.trim());
    var r=await fetch("/api/v1/admin/pick-folder",{method:"POST",body:fd});
    var txt=await r.text(); var d=null; try{d=JSON.parse(txt);}catch(e){}
    if(!r.ok){$("outMsg").textContent="打开文件夹选择窗口失败："+((d&&d.detail)?d.detail:("HTTP "+r.status)); $("outMsg").style.color="var(--bad)"; return;}
    if(d.path){$("defOutDir").value=d.path; $("outMsg").textContent="已选择文件夹，点「保存默认输出设置」生效。"; $("outMsg").style.color="var(--muted)";}
  }catch(e){$("outMsg").textContent="打开文件夹选择窗口失败："+e; $("outMsg").style.color="var(--bad)";}
  finally{this.disabled=false;}
});
async function postOutputSettings(path, form){
  var response=await fetch("/api/v1/admin/output-settings"+path,{method:"POST",body:form});
  var data=await response.json();
  if(!response.ok) throw new Error(data.detail || ("HTTP "+response.status));
  return data;
}
async function finishOutputSettings(form){
  var saved=await postOutputSettings("",form);
  $("outMsg").textContent=saved.message+" "+saved.resolved_default_output_dir;
  $("outMsg").style.color="var(--good)";
  await loadOutputSettings();
}
var outputChange=null;
function updateOutputScope(){
  var transfer=$("outMoveAction").value!=="leave";
  $("outMoveScopeField").hidden=!transfer;
  $("outMoveGroupList").hidden=!transfer || $("outMoveScope").value!=="selected";
}
$("outMoveAction").onchange=updateOutputScope;
$("outMoveScope").onchange=updateOutputScope;
$("outMoveCancel").onclick=()=>$("outMoveDialog").close();
$("outMoveDialog").addEventListener("cancel", (event)=>{
  if($("outMoveApply").disabled) event.preventDefault();
});
$("saveOutBtn").addEventListener("click",async function(){
  this.disabled=true;
  $("outMsg").textContent="";
  try{
    var form=new FormData();
    form.set("default_output_dir",$("defOutDir").value.trim());
    var planned=await postOutputSettings("/plan",form);
    form.set("default_output_format",$("defOutFmt").value);
    form.set("old_output_root",planned.source);
    if(!planned.changed){await finishOutputSettings(form);return;}
    outputChange=form;
    $("outMovePaths").textContent="原目录　"+planned.source+"\n新目录　"+planned.destination
      +(planned.groups.length?"":"\n"+(planned.notice||"原目录没有可处理的 Studio 成品。"));
    $("outMoveAction").value="leave";
    $("outMoveScope").value="all";
    $("outMoveAction").options[1].disabled=$("outMoveAction").options[2].disabled=!planned.groups.length;
    $("outMoveGroupList").replaceChildren(...planned.groups.map(group=>{
      var label=document.createElement("label");
      var input=document.createElement("input");
      input.type="checkbox";
      input.value=group.name;
      label.append(input,group.name+" · "+group.audio+" 个音频 · "+group.subtitles+" 个字幕");
      return label;
    }));
    $("outMoveError").textContent="";
    updateOutputScope();
    $("outMoveDialog").showModal();
  }catch(e){$("outMsg").textContent="保存失败："+e.message;$("outMsg").style.color="var(--bad)";}
  finally{this.disabled=false;}
});
$("outMoveApply").addEventListener("click",async function(){
  var action=$("outMoveAction").value;
  var selected=[...$("outMoveGroupList").querySelectorAll("input:checked")];
  outputChange.set("old_output_action",action);
  outputChange.delete("old_output_groups");
  if(action!=="leave" && $("outMoveScope").value==="selected"){
    if(!selected.length){$("outMoveError").textContent="请至少选择一个角色文件夹。";return;}
    selected.forEach(input=>outputChange.append("old_output_groups",input.value));
  }
  this.disabled=$("outMoveCancel").disabled=true;
  $("outMoveError").textContent="正在处理…";
  try{
    await finishOutputSettings(outputChange);
    $("outMoveDialog").close();
  }catch(e){$("outMoveError").textContent="保存失败："+e.message;}
  finally{this.disabled=$("outMoveCancel").disabled=false;}
});
loadOutputSettings();
refresh(); setInterval(refresh,3000); loadKeys();
</script>
</body></html>'''


def register_studio_api(app: FastAPI, tts: Any, root: Path | str, host: str = "127.0.0.1", port: int = 7860) -> None:
    """Attach /api/v1 routes to the Gradio FastAPI app that is already running."""
    global _REGISTERED, _KEY_STORE_PATH, _JOB_QUEUE, _STATS_PATH
    if _REGISTERED:
        return
    _REGISTERED = True
    root = Path(root)
    studio_data = data_root(root)
    studio_data.mkdir(parents=True, exist_ok=True)
    loopback_only = str(host or "").strip().lower() in ("127.0.0.1", "localhost", "::1")
    gpt_cfg = getattr(getattr(tts, "cfg", None), "gpt", None)
    model_family = getattr(tts, "studio_model_family", "2.5")
    model_revision = getattr(tts, "studio_model_revision", None)
    language_codes = languages(model_family)
    voice_design_supported = model_family in VOICE_DESIGN_MODELS
    accepts_reference = model_family not in (KOKORO, QWEN_DESIGN)
    clone_required = accepts_reference and not voice_design_supported
    duration_control = model_family in {"2.5", KOKORO}

    def validate_voice_options(mode, voice, ref_text, has_reference, description, avoid):
        if model_family not in INDEX_MODELS and mode != "same":
            raise HTTPException(status_code=422, detail="当前模型仅支持 emotion_mode=same。")
        if model_family == KOKORO and (voice not in KOKORO_VOICES or has_reference):
            raise HTTPException(status_code=422, detail="Kokoro 使用 voice 预设音色字段。请检查音色名称并省略参考录音。")
        if model_family == QWEN_DESIGN and has_reference:
            raise HTTPException(status_code=422, detail="Qwen3-TTS VoiceDesign 使用文字描述，请省略参考录音。")
        if ref_text and model_family != QWEN:
            raise HTTPException(status_code=422, detail="ref_text 当前用于 Qwen3-TTS 0.6B Base。")
        if voice != "af_heart" and model_family != KOKORO:
            raise HTTPException(status_code=422, detail="voice 当前用于 Kokoro 预设音色。")
        if voice_design_supported:
            try:
                return validate_voice_description(description, has_reference), validate_voice_avoid(avoid)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        if (description or "").strip():
            raise HTTPException(status_code=422, detail="voice_description 用于音色定制模型。")
        if (avoid or "").strip():
            raise HTTPException(status_code=422, detail="voice_avoid 用于音色定制模型。")
        return None, ""

    def infer_with_active_model(inference):
        if model_family == "2":
            inference = {key: value for key, value in inference.items() if key not in ("lang", "duration_factor")}
        return tts.infer(**inference)

    def _configured_limit(name: str, fallback: int) -> int:
        try:
            value = int(getattr(gpt_cfg, name, fallback) or fallback)
        except (TypeError, ValueError):
            value = fallback
        return value if value > 0 else fallback

    # Keep the API's ranges aligned with the sliders in the WebUI.  Values
    # beyond these can exhaust 8GB VRAM or hang a request for a very long time.
    max_mel_tokens_limit = _configured_limit("max_mel_tokens", 1815)
    max_text_tokens_limit = _configured_limit("max_text_tokens", 600)
    _KEY_STORE_PATH = studio_data / "api-keys.json"
    tmp_root = studio_data / "outputs" / "api_tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    _STATS_PATH = studio_data / "api-stats.json"
    _restore_stats()

    # Serialize all generation calls, including the WebUI's own gen_single.
    original_infer = tts.infer
    if not getattr(original_infer, "_studio_serialized", False):
        def _serialized_infer(*args, **kwargs):
            with _GENERATION_LOCK:
                return original_infer(*args, **kwargs)
        _serialized_infer._studio_serialized = True  # type: ignore[attr-defined]
        tts.infer = _serialized_infer

    @app.get("/api/v1/health", summary="IndexTTS API 健康检查")
    def health(request: Request) -> dict:
        store = _load_key_store()
        enabled = sum(1 for k in store.get("keys", []) if k.get("enabled", True))
        return {
            "status": "ok",
            "service": "IndexTTS 2.5",
            "model_version": getattr(tts, "model_version", None),
            "model_ready": True,
            "model_revision": model_revision,
            "duration_control": duration_control,
            "model_name": model_name(model_family),
            "requires_reference_audio": clone_required,
            "accepts_reference_audio": accepts_reference,
            "voice_description_supported": voice_design_supported,
            "emotion_control": model_family in INDEX_MODELS,
            "ref_text_supported": model_family == QWEN,
            "preset_voices": KOKORO_VOICES if model_family == KOKORO else {},
            "device": str(getattr(tts, "device", "unknown")),
            "low_vram": bool(getattr(tts, "low_vram", False)),
            "sample_rate": getattr(tts, "sample_rate", 22050),
            "languages": list(language_codes),
            "emotion_dimensions": list(EMO_NAMES),
            "api_key_required": _auth_required(),
            "env_key_active": bool(_env_key()),
            "managed_keys_enabled": enabled,
            "admin_local": _is_local_request(request),
            "local_paths_allowed": loopback_only,
            "endpoint": "/api/v1/tts",
            "docs": "/api/v1/docs",
            "admin": "/api/v1/admin",
        }

    @app.get("/api/v1/docs", response_class=HTMLResponse, include_in_schema=False)
    def docs() -> HTMLResponse:
        return HTMLResponse(API_DOCS_HTML)

    @app.get("/api/v1/admin", response_class=HTMLResponse, include_in_schema=False)
    def admin() -> HTMLResponse:
        return HTMLResponse(API_ADMIN_HTML)

    @app.get("/api/v1/stats")
    def stats() -> dict:
        with _API_STATS_LOCK:
            snap = dict(_API_STATS)
            recent = list(_API_RECENT)
        snap["uptime_seconds"] = round(time.time() - _API_STARTED_AT, 1)
        snap["since_epoch"] = round(_API_STARTED_AT, 1)
        snap["recent"] = recent
        return snap

    def _public_key(item: dict) -> dict:
        return {
            "id": str(item.get("id", "")),
            "name": str(item.get("name", "")),
            "key_masked": str(item.get("key_masked") or "••••"),
            "enabled": bool(item.get("enabled", True)),
            "created_at": item.get("created_at", ""),
            "last_used_at": item.get("last_used_at"),
            "use_count": int(item.get("use_count", 0)),
        }

    @app.get("/api/v1/admin/keys")
    def list_keys(request: Request) -> dict:
        _require_admin(request)
        store = _load_key_store()
        return {
            "require_key": bool(store.get("require_key", False)),
            "auth_required": _auth_required(),
            "env_key_active": bool(_env_key()),
            "keys": [_public_key(k) for k in store.get("keys", [])],
        }

    @app.post("/api/v1/admin/keys")
    def add_key(request: Request, name: str = Form(""), key: str = Form("")) -> dict:
        _require_admin(request)
        name = (name or "").strip()
        if not name:
            name = "未命名 Key"
        if len(name) > 60:
            raise HTTPException(status_code=422, detail="名称最长 60 个字符。")
        supplied = (key or "").strip()
        if supplied:
            if len(supplied) < 8 or len(supplied) > 200:
                raise HTTPException(status_code=422, detail="手动填写的 API Key 长度必须在 8–200 个字符之间。")
            if any(ch.isspace() or ord(ch) < 32 for ch in supplied):
                raise HTTPException(status_code=422, detail="API Key 不能包含空格或控制字符。")
            raw = supplied
        else:
            raw = "sk-indextts-" + secrets.token_urlsafe(24)

        with _KEY_STORE_LOCK:
            data = _load_key_store()
            raw_hash = _hash_api_key(raw)
            if any(str(k.get("key_hash", "")) == raw_hash for k in data.get("keys", [])):
                raise HTTPException(status_code=409, detail="这个 API Key 已经存在，请换一个或直接管理已有 Key。")
            ids = {str(k.get("id", "")) for k in data.get("keys", [])}
            key_id = "key_" + secrets.token_hex(5)
            while key_id in ids:
                key_id = "key_" + secrets.token_hex(5)
            item = {
                "id": key_id,
                "name": name,
                # Only a digest + display mask are persisted. The raw secret is
                # returned exactly once from this endpoint's response.
                "key_hash": raw_hash,
                "key_masked": _key_masked(raw),
                "enabled": True,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "last_used_at": None,
                "use_count": 0,
            }
            data.setdefault("keys", []).insert(0, item)
            auto_enabled = not bool(data.get("require_key", False))
            data["require_key"] = True
            _save_key_store(data)
        print("[Studio API] added API key id=" + key_id + " name=" + name, flush=True)
        return {"ok": True, "secret": raw, "key": _public_key(item), "require_key": True,
                "auto_enabled": auto_enabled,
                "message": "API Key 已添加。" + ("已自动开启 API Key 鉴权。" if auto_enabled else "")}

    def _find_key(data: dict, key_id: str):
        for item in data.get("keys", []):
            if str(item.get("id", "")) == str(key_id):
                return item
        return None

    @app.post("/api/v1/admin/keys/{key_id}/toggle")
    def toggle_key(key_id: str, request: Request, enabled: bool = Form(...)) -> dict:
        _require_admin(request)
        with _KEY_STORE_LOCK:
            data = _load_key_store()
            item = _find_key(data, key_id)
            if item is None:
                raise HTTPException(status_code=404, detail="找不到这个 API Key。")
            item["enabled"] = bool(enabled)
            _save_key_store(data)
        return {"ok": True, "key": _public_key(item)}

    @app.post("/api/v1/admin/keys/{key_id}/delete")
    def delete_key(key_id: str, request: Request) -> dict:
        _require_admin(request)
        with _KEY_STORE_LOCK:
            data = _load_key_store()
            item = _find_key(data, key_id)
            if item is None:
                raise HTTPException(status_code=404, detail="找不到这个 API Key。")
            data["keys"] = [k for k in data.get("keys", []) if str(k.get("id", "")) != str(key_id)]
            if not data["keys"] and not _env_key():
                data["require_key"] = False
            _save_key_store(data)
        return {"ok": True, "deleted": key_id, "require_key": bool(data.get("require_key", False))}

    @app.post("/api/v1/admin/settings")
    def update_settings(request: Request, require_key: bool = Form(...)) -> dict:
        _require_admin(request)
        with _KEY_STORE_LOCK:
            data = _load_key_store()
            if require_key and not any(k.get("enabled", True) for k in data.get("keys", [])) and not _env_key():
                raise HTTPException(status_code=400, detail="还没有已启用的 API Key。请先添加或启用一个 Key，再开启鉴权。")
            data["require_key"] = bool(require_key)
            _save_key_store(data)
        return {"ok": True, "require_key": bool(data["require_key"]), "auth_required": _auth_required()}


    @app.post("/api/v1/ui-theme")
    def set_ui_theme(request: Request, theme: str = Form(...)) -> dict:
        _reject_cross_site(request)
        value = (theme or "").strip().lower()
        if value not in ("light", "dark", "system"):
            raise HTTPException(status_code=422, detail="theme 必须是 light / dark / system。")
        try:
            path = studio_data / "ui-theme.txt"
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(value, encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            raise HTTPException(status_code=500, detail="保存主题偏好失败：" + str(exc)[:200])
        return {"ok": True, "theme": value}

    @app.get("/api/v1/admin/output-settings")
    def get_output_settings(request: Request) -> dict:
        _require_admin(request)
        return studio_output.describe_settings(studio_data)

    @app.post("/api/v1/admin/output-settings")
    def set_output_settings(request: Request,
                            default_output_dir: str = Form(...),
                            default_output_format: str = Form(...),
                            old_output_action: str = Form("leave"),
                            old_output_groups: Optional[list[str]] = Form(None),
                            old_output_root: Optional[str] = Form(None)) -> dict:
        _require_admin(request)
        try:
            if old_output_action in {"copy", "move"} and old_output_root is None:
                raise ValueError("请先读取原输出目录和可处理的文件夹。")
            updated = studio_output_migration.change_settings(
                studio_data, default_output_dir, default_output_format, action=old_output_action,
                groups=old_output_groups, expected_source=old_output_root,
            )
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        result = studio_output.describe_settings(studio_data)
        result["ok"] = True
        result["message"] = studio_output_migration.result_message(updated, old_output_action)
        return result

    @app.post("/api/v1/admin/output-settings/plan")
    def plan_output_settings(request: Request, default_output_dir: str = Form(...)) -> dict:
        _require_admin(request)
        try:
            return studio_output_migration.plan(studio_data, default_output_dir)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/v1/admin/pick-folder")
    def admin_pick_folder(request: Request, initial: str = Form("")) -> dict:
        _require_admin(request)
        try:
            chosen = studio_folder_picker.pick_folder((initial or "").strip() or None)
        except Exception as exc:
            raise HTTPException(status_code=500, detail="无法打开文件夹选择窗口：" + str(exc)[:300])
        return {"ok": True, "path": chosen or ""}

    def archive_generation_inputs(inference, fmt, normalize_loudness, trim_silence):
        try:
            model = getattr(tts, "model_version", None) or "2.5"
            snapshot = studio_generation.capture(
                studio_data, model, inference, fmt, normalize_loudness, trim_silence, revision=model_revision,
            )
            stored = studio_generation.restore(studio_data, snapshot, model, inference["text"], revision=model_revision)
            inference.update(stored)
            return snapshot
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print("[Studio API] reference archive failed: " + repr(exc), flush=True)
            return None

    def record_api_generation(source, inference, mode, fmt, output, seed, snapshot, **metadata):
        try:
            studio_history.add_entry(studio_data, {
                "source": source, "text": inference["text"], "lang": inference["lang"],
                "mode": mode, "duration_factor": inference["duration_factor"],
                "output_format": fmt, "output": str(output), "seed": seed,
                "settings": snapshot, "voice_preset": inference.get("voice"), **metadata,
            })
        except (OSError, ValueError, TypeError) as exc:
            print("[Studio API] history write failed: " + repr(exc), flush=True)

    @app.post("/api/v1/tts", summary="用参考音色合成语音（返回 WAV/MP3/FLAC）")
    def synthesize(
        request: Request,
        text: str = Form(..., description="要朗读的文本"),
        prompt_audio: Optional[UploadFile] = File(None, description="参考音色音频文件；和 prompt_audio_path 二选一"),
        prompt_audio_path: Optional[str] = Form(None, description="本机上的参考音频路径；和 prompt_audio 二选一"),
        prompt_audios: Optional[list[UploadFile]] = File(None, description="多个参考音频文件（同一说话人）；系统自动评分并选最佳的一条"),
        lang: str = Form("", description="根据 /health 查询模型支持的语言"),
        voice: str = Form("af_heart", description="Kokoro 预设音色"),
        ref_text: Optional[str] = Form(None, max_length=2000, description="Qwen3-TTS 的参考录音原文"),
        voice_description: Optional[str] = Form(None, max_length=MAX_VOICE_DESCRIPTION, description="音色定制模型使用的自然语言描述"),
        voice_avoid: Optional[str] = Form(None, max_length=MAX_VOICE_AVOID, description="音色定制时希望避免的声音特征"),
        output_format: Optional[str] = Form(None, description="wav / mp3 / flac；留空用设置里的默认格式"),
        output_dir: Optional[str] = Form(None, description="本次输出文件夹；留空用默认输出文件夹"),
        emotion_mode: Optional[str] = Form(None, description="same / reference / vector；留空自动判断"),
        emo_audio: Optional[UploadFile] = File(None, description="情感参考音频文件（reference 模式）"),
        emo_audio_path: Optional[str] = Form(None, description="本机上的情感参考音频路径（reference 模式）"),
        emo_vector: Optional[str] = Form(None, description="8 维情感向量 JSON 数组，或 {happy:0.8} 这样的对象"),
        emo_alpha: float = Form(0.65, ge=0.0, le=1.0, description="情感参考音频权重 0–1"),
        duration_factor: float = Form(1.0, ge=0.5, le=2.0, description="时长系数 0.5–2.0"),
        max_text_tokens_per_segment: int = Form(120, ge=20, le=max_text_tokens_limit, description="分句最大 token 数"),
        top_p: float = Form(0.8, ge=0.0, le=1.0),
        top_k: int = Form(30, ge=0, le=100),
        temperature: float = Form(0.8, ge=0.1, le=2.0),
        length_penalty: float = Form(0.0, ge=-2.0, le=2.0),
        num_beams: int = Form(3, ge=1, le=10),
        repetition_penalty: float = Form(10.0, ge=0.1, le=20.0),
        max_mel_tokens: int = Form(1500, ge=50, le=max_mel_tokens_limit),
        do_sample: bool = Form(True),
        seed: Optional[int] = Form(None, ge=0, le=4294967295, description="随机种子；留空每次随机，相同种子+相同输入可复现"),
        normalize_loudness: bool = Form(False, description="可选后期：峰值归一化到 -1 dBFS"),
        trim_silence: bool = Form(False, description="可选后期：裁剪首尾静音（保留 80ms 余量）"),
    ) -> Response:
        _reject_cross_site(request)
        _check_key(request)
        _enforce_rate_limit(request)
        _check_path_policy(loopback_only, prompt_audio_path, emo_audio_path, output_dir)
        _check_upload_budget(prompt_audio, prompt_audios, emo_audio)
        text = (text or "").strip()
        if not text:
            raise HTTPException(status_code=422, detail="text 不能为空。")
        if len(text) > MAX_TEXT_CHARS:
            raise HTTPException(status_code=413, detail="text 过长：最多 " + str(MAX_TEXT_CHARS) + " 个字符。")
        lang = (lang or language_codes[0]).strip().upper()
        if lang not in language_codes:
            raise HTTPException(status_code=422, detail="当前模型支持的 lang：" + " / ".join(language_codes))
        if not duration_control and duration_factor != 1.0:
            raise HTTPException(status_code=422, detail="当前模型要求 duration_factor=1.0。")
        if not (0.5 <= duration_factor <= 2.0):
            raise HTTPException(status_code=422, detail="duration_factor 必须在 0.5 到 2.0 之间。")
        if not (0.0 <= emo_alpha <= 1.0):
            raise HTTPException(status_code=422, detail="emo_alpha 必须在 0.0 到 1.0 之间。")
        if max_text_tokens_per_segment < 20:
            raise HTTPException(status_code=422, detail="max_text_tokens_per_segment 必须 >= 20。")
        if not (0.0 <= top_p <= 1.0) or temperature <= 0.0 or num_beams < 1:
            raise HTTPException(status_code=422, detail="top_p / temperature / num_beams 参数超出范围。")


        settings = studio_output.load_settings(studio_data)
        try:
            fmt = studio_output.normalize_format(output_format or settings.get("default_output_format", "wav"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        try:
            folder = studio_output.result_directory(studio_data, output_dir)
            studio_output.resolve_output_dir(studio_data, str(folder))
        except Exception as exc:
            raise HTTPException(status_code=422, detail="输出文件夹无效：" + str(exc))

        mode = (emotion_mode or "auto").strip().lower()
        if mode not in ("auto", "same", "reference", "vector"):
            raise HTTPException(status_code=422, detail="emotion_mode 必须是 same / reference / vector（或留空自动判断）。")
        vec = _parse_vector(emo_vector)
        if mode == "auto":
            if vec is not None:
                mode = "vector"
            elif emo_audio is not None or (emo_audio_path and emo_audio_path.strip()):
                mode = "reference"
            else:
                mode = "same"
        if mode == "vector" and vec is None:
            raise HTTPException(status_code=422, detail="emotion_mode=vector 时必须提供 emo_vector。")
        if mode == "reference" and emo_audio is None and not (emo_audio_path and emo_audio_path.strip()):
            raise HTTPException(status_code=422, detail="emotion_mode=reference 时必须提供 emo_audio 或 emo_audio_path。")
        multi_prompt = list(prompt_audios or [])
        has_reference = bool(prompt_audio is not None or multi_prompt or (prompt_audio_path or "").strip())
        voice_description, voice_avoid = validate_voice_options(
            mode, voice, ref_text, has_reference, voice_description, voice_avoid,
        )
        if clone_required and not has_reference:
            raise HTTPException(status_code=422, detail="请提供 prompt_audio、prompt_audios 多个文件，或 prompt_audio_path 本机路径。")
        prompt_headers = {}

        try:
            with tempfile.TemporaryDirectory(prefix="req_", dir=str(tmp_root)) as td:
                tdir = Path(td)
                if multi_prompt:
                    candidates = []
                    for ci, up in enumerate(multi_prompt):
                        cp = _save_upload(up, tdir, "candidate_" + str(ci + 1), check_audio=False)
                        ci_info = studio_voice.analyze_audio(cp)
                        if ci_info.get("ok"):
                            candidates.append((float(ci_info.get("score", 0)), ci, cp, ci_info, up.filename or cp.name))
                    if not candidates:
                        raise HTTPException(status_code=422, detail="prompt_audios 中没有可解析的音频。")
                    best = max(candidates, key=lambda x: (x[0], -x[1]))
                    prompt_path = best[2]
                    prompt_headers["X-Indextts-Prompt-Count"] = str(len(multi_prompt))
                    prompt_headers["X-Indextts-Prompt-Score"] = str(int(round(best[0])))
                    prompt_headers["X-Indextts-Prompt"] = quote(str(best[4]), safe="")
                elif prompt_audio is not None:
                    prompt_path = _save_upload(prompt_audio, tdir, "prompt")
                    prompt_headers["X-Indextts-Prompt-Count"] = "1"
                    prompt_headers["X-Indextts-Prompt"] = quote(str(prompt_audio.filename or prompt_path.name), safe="")
                elif has_reference:
                    prompt_path = _resolve_file(prompt_audio_path, "prompt_audio_path", root)
                    prompt_headers["X-Indextts-Prompt-Count"] = "1"
                    if prompt_path is not None:
                        prompt_headers["X-Indextts-Prompt"] = quote(str(prompt_path.name), safe="")
                else:
                    prompt_path = None
                if clone_required and prompt_path is None:
                    raise HTTPException(status_code=422, detail="缺少参考音色音频。")

                emo_path: Optional[Path] = None
                if mode == "reference":
                    if emo_audio is not None:
                        emo_path = _save_upload(emo_audio, tdir, "emotion")
                    else:
                        emo_path = _resolve_file(emo_audio_path, "emo_audio_path", root)
                    if emo_path is None:
                        raise HTTPException(status_code=422, detail="emotion_mode=reference 时缺少情感参考音频。")

                if mode == "vector":
                    # Apply the same bias/normalization as the WebUI.
                    if hasattr(tts, "normalize_emo_vec"):
                        vec = list(tts.normalize_emo_vec(vec, apply_bias=True))

                output_path = tdir / "result.wav"
                wav_temp = output_path
                started = time.time()
                inference = dict(
                    spk_audio_prompt=str(prompt_path) if prompt_path else None,
                    text=text,
                    output_path=str(output_path),
                    lang=lang,
                    emo_audio_prompt=str(emo_path) if emo_path is not None else None,
                    emo_alpha=float(emo_alpha),
                    emo_vector=vec if mode == "vector" else None,
                    use_emo_text=False,
                    emo_text=None,
                    use_random=False,
                    verbose=False,
                    max_text_tokens_per_segment=int(max_text_tokens_per_segment),
                    duration_factor=float(duration_factor),
                    do_sample=bool(do_sample),
                    top_p=float(top_p),
                    top_k=(int(top_k) if int(top_k) > 0 else None),
                    temperature=float(temperature),
                    length_penalty=float(length_penalty),
                    num_beams=int(num_beams),
                    repetition_penalty=float(repetition_penalty),
                    max_mel_tokens=int(max_mel_tokens),
                )
                if model_family == KOKORO:
                    inference["voice"] = voice
                elif model_family == QWEN:
                    inference["ref_text"] = ref_text
                elif voice_design_supported:
                    inference["voice_description"] = voice_description
                    inference["voice_avoid"] = voice_avoid
                snapshot = archive_generation_inputs(inference, fmt, normalize_loudness, trim_silence)
                effective_seed = studio_generation.resolve_seed(seed)
                with inference_slot(tts, None):
                    try:
                        apply_seed(effective_seed)
                        infer_with_active_model(inference)
                    except Exception as exc:
                        print("[Studio API] inference failed: " + repr(exc), flush=True)
                        raise HTTPException(status_code=500, detail="IndexTTS inference failed: " + str(exc)[:500])

                if normalize_loudness or trim_silence:
                    try:
                        studio_audio_post.postprocess_wav(
                            output_path, normalize=bool(normalize_loudness), trim_silence=bool(trim_silence))
                    except Exception as exc:
                        raise HTTPException(status_code=500, detail="音频后期处理失败: " + str(exc)[:300])
                if not output_path.is_file() or output_path.stat().st_size < 100:
                    raise HTTPException(status_code=500, detail="IndexTTS did not produce an output WAV.")
                seconds = None
                try:
                    with wave.open(str(output_path), "rb") as wf:
                        seconds = wf.getnframes() / float(wf.getframerate())
                except Exception:
                    pass
                with studio_output.OUTPUT_LOCK:
                    try:
                        final_path = studio_output.make_output_path(studio_data, output_dir, fmt)
                        studio_output.export_audio(wav_temp, final_path, fmt)
                    except Exception as exc:
                        raise HTTPException(status_code=500, detail="输出文件保存失败: " + str(exc)[:500])
                    data = final_path.read_bytes()
                    elapsed = time.time() - started
                    record_api_generation(
                        "api", inference, mode, fmt, final_path, effective_seed, snapshot,
                        audio_seconds=seconds, elapsed_seconds=round(elapsed, 2),
                    )
                print("[Studio API] text_chars=" + str(len(text)) + " audio_sec=" + (str(round(seconds, 2)) if seconds else "?") + " elapsed_sec=" + str(round(elapsed, 1)), flush=True)
                _record_call(len(text), lang, mode, seconds, elapsed)
                headers = {
                    "Content-Disposition": 'inline; filename="indextts-api.' + fmt + '"',
                    "Cache-Control": "no-store",
                    "X-Indextts-Elapsed": str(round(elapsed, 2)),
                    "X-Indextts-Format": fmt,
                    "X-Indextts-Seed": str(effective_seed),
                    "X-Indextts-File": quote(str(final_path), safe=""),
                }
                if seconds is not None:
                    headers["X-Indextts-Seconds"] = str(round(seconds, 2))
                headers.update(prompt_headers)
                media_type = {"wav": "audio/wav", "mp3": "audio/mpeg", "flac": "audio/flac"}.get(fmt, "application/octet-stream")
                return Response(content=data, media_type=media_type, headers=headers)
        except HTTPException:
            _record_failure()
            raise
        except Exception as exc:
            _record_failure()
            print("[Studio API] unexpected error: " + repr(exc), flush=True)
            raise HTTPException(status_code=500, detail="IndexTTS API error: " + str(exc)[:500])

    # ------------------------------------------------------------------
    # Async jobs: POST /api/v1/jobs -> poll /api/v1/jobs/{id} -> /audio
    # ------------------------------------------------------------------
    job_root = studio_data / "jobs"
    job_root.mkdir(parents=True, exist_ok=True)
    def _discard_job_workdir(payload: dict) -> None:
        raw = payload.get("work_dir") if isinstance(payload, dict) else None
        if not raw:
            return
        try:
            target = Path(str(raw)).resolve()
            target.relative_to(job_root.resolve())
        except (OSError, ValueError):
            return
        if target != job_root.resolve() and target.name.startswith("req_"):
            shutil.rmtree(target, ignore_errors=True)

    def _run_tts_job(job_id: str, payload: dict, progress) -> dict:
        """Executed by JobQueue's single worker thread."""
        started = time.time()
        work_dir = Path(str(payload.get("work_dir", "")))
        wav_path = work_dir / "result.wav"
        fmt = str(payload["output_format"])
        try:
            work_dir = work_dir.resolve()
            if work_dir.parent != job_root.resolve() or not work_dir.name.startswith("req_") or not work_dir.is_dir():
                raise RuntimeError("任务暂存目录不可用，请重新提交任务。")
            if payload.get("model_family") != model_family or payload.get("model_revision") != model_revision:
                raise RuntimeError("恢复任务时发现模型或版本已更换，请切回原模型后重新提交任务。")
            inference = dict(
                spk_audio_prompt=payload["prompt_path"],
                text=str(payload["text"]),
                output_path=str(wav_path),
                lang=str(payload["lang"]),
                emo_audio_prompt=(str(payload["emo_audio_path"]) if payload.get("emo_audio_path") else None),
                emo_alpha=float(payload["emo_alpha"]),
                emo_vector=(list(payload["emo_vector"]) if payload.get("emo_vector") is not None else None),
                use_emo_text=False,
                emo_text=None,
                use_random=False,
                verbose=False,
                max_text_tokens_per_segment=int(payload["max_text_tokens_per_segment"]),
                duration_factor=float(payload["duration_factor"]),
                do_sample=bool(payload["do_sample"]),
                top_p=float(payload["top_p"]),
                top_k=(int(payload["top_k"]) if int(payload["top_k"]) > 0 else None),
                temperature=float(payload["temperature"]),
                length_penalty=float(payload["length_penalty"]),
                num_beams=int(payload["num_beams"]),
                repetition_penalty=float(payload["repetition_penalty"]),
                max_mel_tokens=int(payload["max_mel_tokens"]),
            )
            if model_family == KOKORO:
                inference["voice"] = payload["voice"]
            elif model_family == QWEN:
                inference["ref_text"] = payload["ref_text"]
            elif voice_design_supported:
                inference["voice_description"] = payload["voice_description"]
                inference["voice_avoid"] = payload.get("voice_avoid", "")
            snapshot = archive_generation_inputs(
                inference, fmt, payload.get("normalize_loudness"), payload.get("trim_silence"),
            )
            effective_seed = payload["seed"]
            receipt = work_dir / "export.json"
            if receipt.is_file():
                result = json.loads(receipt.read_text(encoding="utf-8"))
                final_path = studio_output.relocated_path(studio_data, result["_file"])
                if final_path.is_file():
                    result["_file"] = str(final_path)
                    record_api_generation(
                        "job", inference, payload["mode"], fmt, final_path, effective_seed, snapshot,
                        job_id=job_id, **payload.get("archive", {}),
                        audio_seconds=result["audio_seconds"], elapsed_seconds=result["elapsed_seconds"],
                    )
                    return result
            wav_path.unlink(missing_ok=True)
            progress(0.01, "等待 GPU")
            with inference_slot(tts, progress):
                apply_seed(effective_seed)
                infer_with_active_model(inference)
            if payload.get("normalize_loudness") or payload.get("trim_silence"):
                studio_audio_post.postprocess_wav(
                    wav_path, normalize=bool(payload.get("normalize_loudness")),
                    trim_silence=bool(payload.get("trim_silence")))
            if not wav_path.is_file() or wav_path.stat().st_size < 100:
                raise RuntimeError("IndexTTS did not produce an output WAV.")
            progress(0.95, "导出音频")
            seconds = None
            try:
                with wave.open(str(wav_path), "rb") as wf:
                    seconds = wf.getnframes() / float(wf.getframerate())
            except Exception:
                pass
            with studio_output.OUTPUT_LOCK:
                folder = studio_output.result_directory(studio_data, payload["output_dir"])
                directory = studio_output.resolve_output_dir(studio_data, str(folder))
                final_path = directory / f"IndexTTS_{job_id}.{fmt}"
                staged_path = directory / f".{job_id}.partial.{fmt}"
                try:
                    staged_path.unlink(missing_ok=True)
                    studio_output.export_audio(wav_path, staged_path, fmt)
                    progress(0.99, "保存音频")
                    elapsed = time.time() - started
                    result = {
                        "format": fmt, "seed": effective_seed, "filename": final_path.name,
                        "audio_seconds": None if seconds is None else round(seconds, 2),
                        "elapsed_seconds": round(elapsed, 2),
                        "audio_url": "/api/v1/jobs/" + job_id + "/audio", "_file": str(final_path),
                    }
                    receipt_temp = receipt.with_suffix(".tmp")
                    receipt_temp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
                    os.replace(receipt_temp, receipt)
                    os.replace(staged_path, final_path)
                finally:
                    staged_path.unlink(missing_ok=True)
                record_api_generation(
                    "job", inference, payload["mode"], fmt, final_path, effective_seed, snapshot,
                    job_id=job_id, **payload.get("archive", {}),
                    audio_seconds=None if seconds is None else round(seconds, 2),
                    elapsed_seconds=round(elapsed, 2),
                )
            _record_call(len(str(payload["text"])), str(payload["lang"]), str(payload.get("mode", "")), seconds, elapsed)
            print("[Studio API] job " + job_id + " done: text_chars=" + str(len(str(payload["text"]))) + " elapsed_sec=" + str(round(elapsed, 1)), flush=True)
            return result
        except JobCancelled:
            raise
        except Exception:
            _record_failure()
            raise

    try:
        if _JOB_QUEUE is not None:
            _JOB_QUEUE.close()
    except Exception:
        pass
    _JOB_QUEUE = JobQueue(
        _run_tts_job, max_pending=MAX_PENDING_JOBS, on_discard=_discard_job_workdir,
        state_path=studio_data / "jobs-state.json",
    )
    retained = {Path(item["work_dir"]).resolve() for item in _JOB_QUEUE.active_payloads() if item.get("work_dir")}
    for stale in job_root.glob("req_*"):
        if stale.is_dir() and not stale.is_symlink() and stale.resolve() not in retained:
            _discard_job_workdir({"work_dir": str(stale)})

    @app.post("/api/v1/jobs", summary="提交异步语音合成任务")
    def create_job(
        request: Request,
        text: str = Form(..., description="要朗读的文本"),
        prompt_audio: Optional[UploadFile] = File(None),
        prompt_audio_path: Optional[str] = Form(None),
        prompt_audios: Optional[list[UploadFile]] = File(None),
        lang: str = Form(""),
        voice: str = Form("af_heart"),
        ref_text: Optional[str] = Form(None, max_length=2000),
        voice_description: Optional[str] = Form(None, max_length=MAX_VOICE_DESCRIPTION),
        voice_avoid: Optional[str] = Form(None, max_length=MAX_VOICE_AVOID, description="音色定制时希望避免的声音特征"),
        output_format: Optional[str] = Form(None),
        output_dir: Optional[str] = Form(None),
        emotion_mode: Optional[str] = Form(None),
        emo_audio: Optional[UploadFile] = File(None),
        emo_audio_path: Optional[str] = Form(None),
        emo_vector: Optional[str] = Form(None),
        emo_alpha: float = Form(0.65, ge=0.0, le=1.0),
        duration_factor: float = Form(1.0, ge=0.5, le=2.0),
        max_text_tokens_per_segment: int = Form(120, ge=20, le=max_text_tokens_limit),
        top_p: float = Form(0.8, ge=0.0, le=1.0),
        top_k: int = Form(30, ge=0, le=100),
        temperature: float = Form(0.8, ge=0.1, le=2.0),
        length_penalty: float = Form(0.0, ge=-2.0, le=2.0),
        num_beams: int = Form(3, ge=1, le=10),
        repetition_penalty: float = Form(10.0, ge=0.1, le=20.0),
        max_mel_tokens: int = Form(1500, ge=50, le=max_mel_tokens_limit),
        do_sample: bool = Form(True),
        seed: Optional[int] = Form(None, ge=0, le=4294967295, description="随机种子；留空每次随机，相同种子+相同输入可复现"),
        normalize_loudness: bool = Form(False, description="可选后期：峰值归一化到 -1 dBFS"),
        trim_silence: bool = Form(False, description="可选后期：裁剪首尾静音（保留 80ms 余量）"),
        project: str = Form("", max_length=120),
        row_id: str = Form("", max_length=40),
        role: str = Form("", max_length=120),
    ) -> JSONResponse:
        _reject_cross_site(request)
        _check_key(request)
        _enforce_rate_limit(request)
        _check_path_policy(loopback_only, prompt_audio_path, emo_audio_path, output_dir)
        _check_upload_budget(prompt_audio, prompt_audios, emo_audio)
        text = (text or "").strip()
        if not text:
            raise HTTPException(status_code=422, detail="text 不能为空。")
        if len(text) > MAX_TEXT_CHARS:
            raise HTTPException(status_code=413, detail="text 过长：最多 " + str(MAX_TEXT_CHARS) + " 个字符。")
        lang = (lang or language_codes[0]).strip().upper()
        if lang not in language_codes:
            raise HTTPException(status_code=422, detail="当前模型支持的 lang：" + " / ".join(language_codes))
        if not duration_control and duration_factor != 1.0:
            raise HTTPException(status_code=422, detail="当前模型要求 duration_factor=1.0。")
        if not (0.5 <= duration_factor <= 2.0):
            raise HTTPException(status_code=422, detail="duration_factor 必须在 0.5 到 2.0 之间。")
        if not (0.0 <= emo_alpha <= 1.0):
            raise HTTPException(status_code=422, detail="emo_alpha 必须在 0.0 到 1.0 之间。")
        if max_text_tokens_per_segment < 20:
            raise HTTPException(status_code=422, detail="max_text_tokens_per_segment 必须 >= 20。")
        if not (0.0 <= top_p <= 1.0) or temperature <= 0.0 or num_beams < 1:
            raise HTTPException(status_code=422, detail="top_p / temperature / num_beams 参数超出范围。")

        settings = studio_output.load_settings(studio_data)
        try:
            fmt = studio_output.normalize_format(output_format or settings.get("default_output_format", "wav"))
            folder = studio_output.result_directory(studio_data, output_dir)
            studio_output.resolve_output_dir(studio_data, str(folder))
        except Exception as exc:
            raise HTTPException(status_code=422, detail="输出设置无效：" + str(exc))

        mode = (emotion_mode or "auto").strip().lower()
        if mode not in ("auto", "same", "reference", "vector"):
            raise HTTPException(status_code=422, detail="emotion_mode 必须是 same / reference / vector（或留空自动判断）。")
        vec = _parse_vector(emo_vector)
        if mode == "auto":
            if vec is not None:
                mode = "vector"
            elif emo_audio is not None or (emo_audio_path and emo_audio_path.strip()):
                mode = "reference"
            else:
                mode = "same"
        if mode == "vector" and vec is None:
            raise HTTPException(status_code=422, detail="emotion_mode=vector 时必须提供 emo_vector。")
        if mode == "reference" and emo_audio is None and not (emo_audio_path and emo_audio_path.strip()):
            raise HTTPException(status_code=422, detail="emotion_mode=reference 时必须提供 emo_audio 或 emo_audio_path。")
        multi_prompt = list(prompt_audios or [])
        has_reference = bool(prompt_audio is not None or multi_prompt or (prompt_audio_path or "").strip())
        voice_description, voice_avoid = validate_voice_options(
            mode, voice, ref_text, has_reference, voice_description, voice_avoid,
        )
        if clone_required and not has_reference:
            raise HTTPException(status_code=422, detail="请提供 prompt_audio、prompt_audios 或多个文件，或 prompt_audio_path 本机路径。")
        if mode == "vector" and hasattr(tts, "normalize_emo_vec"):
            vec = list(tts.normalize_emo_vec(vec, apply_bias=True))

        job_dir = job_root / ("req_" + uuid.uuid4().hex)
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            if multi_prompt:
                candidates = []
                for ci, up in enumerate(multi_prompt):
                    cp = _save_upload(up, job_dir, "candidate_" + str(ci + 1), check_audio=False)
                    ci_info = studio_voice.analyze_audio(cp)
                    if ci_info.get("ok"):
                        candidates.append((float(ci_info.get("score", 0)), ci, cp, up.filename or cp.name))
                if not candidates:
                    raise HTTPException(status_code=422, detail="prompt_audios 中没有可解析的音频。")
                best = max(candidates, key=lambda x: (x[0], -x[1]))
                prompt_path = best[2]
            elif prompt_audio is not None:
                prompt_path = _save_upload(prompt_audio, job_dir, "prompt")
            elif has_reference:
                prompt_path = _resolve_file(prompt_audio_path, "prompt_audio_path", root)
            else:
                prompt_path = None
            if clone_required and prompt_path is None:
                raise HTTPException(status_code=422, detail="缺少参考音色音频。")
            emo_path: Optional[Path] = None
            if mode == "reference":
                if emo_audio is not None:
                    emo_path = _save_upload(emo_audio, job_dir, "emotion")
                else:
                    emo_path = _resolve_file(emo_audio_path, "emo_audio_path", root)
            prompt_name = prompt_path.name if prompt_path else voice if model_family == KOKORO else "文字描述"
            if prompt_path is not None and prompt_path.parent != job_dir:
                prompt_path = Path(shutil.copyfile(prompt_path, job_dir / ("local_prompt" + prompt_path.suffix)))
            if emo_path is not None and emo_path.parent != job_dir:
                emo_path = Path(shutil.copyfile(emo_path, job_dir / ("local_emotion" + emo_path.suffix)))
            payload = {
                "text": text, "lang": lang, "mode": mode,
                "model_family": model_family, "model_revision": model_revision,
                "prompt_path": str(prompt_path) if prompt_path else None, "voice": voice, "ref_text": ref_text,
                "voice_description": voice_description,
                "voice_avoid": voice_avoid,
                "emo_audio_path": (str(emo_path) if emo_path is not None else None),
                "emo_vector": (list(vec) if mode == "vector" and vec is not None else None),
                "emo_alpha": float(emo_alpha), "duration_factor": float(duration_factor),
                "max_text_tokens_per_segment": int(max_text_tokens_per_segment),
                "seed": studio_generation.resolve_seed(seed),
                "normalize_loudness": bool(normalize_loudness), "trim_silence": bool(trim_silence),
                "do_sample": bool(do_sample), "top_p": float(top_p), "top_k": int(top_k),
                "temperature": float(temperature), "length_penalty": float(length_penalty),
                "num_beams": int(num_beams), "repetition_penalty": float(repetition_penalty),
                "max_mel_tokens": int(max_mel_tokens), "output_format": fmt,
                "output_dir": (output_dir or ""), "work_dir": str(job_dir),
                "archive": {key: value.strip() for key, value in (
                    ("project", project), ("row_id", row_id), ("voice_preset", role),
                ) if value.strip()},
            }
            summary = {
                "text_chars": len(text), "preview": text[:60], "lang": lang, "mode": mode,
                "output_format": fmt,
                "prompt": prompt_name,
            }
            try:
                job = _JOB_QUEUE.submit(payload, summary)
            except JobQueueFull as exc:
                raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": "10"})
            except OSError as exc:
                raise HTTPException(status_code=503, detail="无法保存异步任务：" + str(exc)[:300]) from exc
        except Exception:
            shutil.rmtree(str(job_dir), ignore_errors=True)
            raise
        return JSONResponse(
            status_code=202,
            content=job,
            headers={"Location": "/api/v1/jobs/" + job["id"], "Retry-After": "2"},
        )

    @app.get("/api/v1/jobs", summary="列出最近的任务")
    def list_jobs(request: Request, limit: int = 20) -> dict:
        _check_key(request)
        limit = max(1, min(int(limit), 100))
        return {"jobs": _JOB_QUEUE.list(limit), **_JOB_QUEUE.counts()}

    @app.get("/api/v1/jobs/{job_id}", summary="查询任务状态与进度")
    def get_job(job_id: str, request: Request) -> dict:
        _check_key(request)
        try:
            return _JOB_QUEUE.get(job_id)
        except JobNotFound:
            raise HTTPException(status_code=404, detail="找不到这个任务。")

    @app.post("/api/v1/jobs/{job_id}/cancel", summary="取消排队/运行中的任务")
    def cancel_job(job_id: str, request: Request) -> dict:
        _reject_cross_site(request)
        _check_key(request)
        try:
            return _JOB_QUEUE.cancel(job_id)
        except JobNotFound:
            raise HTTPException(status_code=404, detail="找不到这个任务。")
        except OSError as exc:
            raise HTTPException(status_code=503, detail="无法保存取消状态：" + str(exc)[:300]) from exc

    @app.get("/api/v1/jobs/{job_id}/audio", summary="获取异步任务生成的音频")
    def get_job_audio(job_id: str, request: Request) -> Response:
        _check_key(request)
        try:
            snap = _JOB_QUEUE.get(job_id)
        except JobNotFound:
            raise HTTPException(status_code=404, detail="找不到这个任务。")
        if snap["status"] != "succeeded":
            raise HTTPException(status_code=409, detail="任务还没有成功完成，当前状态：" + snap["status"])
        raw = _JOB_QUEUE.raw_result(job_id) or {}
        with studio_output.OUTPUT_LOCK:
            path = studio_output.relocated_path(studio_data, str(raw.get("_file", "")))
            if not path.is_file():
                raise HTTPException(status_code=404, detail="任务输出文件不存在。")
            data = path.read_bytes()
        fmt = str(raw.get("format", "wav"))
        media_type = {"wav": "audio/wav", "mp3": "audio/mpeg", "flac": "audio/flac"}.get(fmt, "application/octet-stream")
        headers = {
            "Content-Disposition": 'inline; filename="' + path.name + '"',
            "Cache-Control": "no-store",
            "X-Indextts-Format": fmt,
        }
        if raw.get("audio_seconds") is not None:
            headers["X-Indextts-Seconds"] = str(raw["audio_seconds"])
        if raw.get("elapsed_seconds") is not None:
            headers["X-Indextts-Elapsed"] = str(raw["elapsed_seconds"])
        return Response(content=data, media_type=media_type, headers=headers)

    @app.post("/api/v1/subtitles", summary="用本机 Whisper 为音频生成 SRT 字幕")
    def create_subtitles(
        request: Request,
        audio_path: Optional[str] = Form(None),
        audio: Optional[UploadFile] = File(None),
        lang: Optional[str] = Form(None),
        text: Optional[str] = Form(None, max_length=MAX_TEXT_CHARS),
    ) -> dict:
        _reject_cross_site(request)
        _check_key(request)
        _enforce_rate_limit(request)
        if (not audio_path or not audio_path.strip()) and audio is None:
            raise HTTPException(status_code=422, detail="请提供 audio_path（本机音频）或上传 audio 文件。")
        norm_lang = (lang or "").strip().upper() or None
        try:
            studio_subtitles.normalize_language(norm_lang)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if norm_lang == "AUTO":
            norm_lang = None
        _check_path_policy(loopback_only, audio_path, None, None)
        with tempfile.TemporaryDirectory(prefix="srt_", dir=str(tmp_root)) as td:
            if audio is not None:
                src = _save_upload(audio, Path(td), "audio")
            else:
                src = _resolve_file(audio_path, "audio_path", root)
            try:
                entry = studio_history.find_output(studio_data, src) if audio is None and not text else None
                transcript = (text or (entry or {}).get("text") or "").strip()
                options = {"transcript": transcript} if transcript else {}
                result = studio_subtitles.generate_srt(src, language=norm_lang, **options)
            except Exception as exc:
                print("[Studio API] subtitle failed: " + repr(exc), flush=True)
                raise HTTPException(status_code=500, detail="Whisper 字幕生成失败: " + str(exc)[:300])
            srt = (result.get("srt") or "").strip()
            saved_to = None
            if audio is None and srt:
                target = src.with_suffix(".srt")
                try:
                    target.write_text(srt + "\n", encoding="utf-8")
                    saved_to = str(target)
                except OSError as exc:
                    print("[Studio API] could not save srt: " + repr(exc), flush=True)
            return {
                "ok": True, "srt": srt, "saved_to": saved_to,
                "segments": result.get("segments") or [],
                "language": result.get("language", ""),
                **{key: result[key] for key in ("alignment", "alignment_coverage") if key in result},
            }

    print("[Studio API] REST API ready at http://" + host + ":" + str(port) + "/api/v1/tts", flush=True)
