# -*- coding: utf-8 -*-
"""Opt-in end-to-end acceptance tests for the real IndexTTS 2.5 model.

These tests launch the real webui.py process with an isolated data directory,
wait for the loaded model to answer /api/v1/health, then exercise the same
multipart HTTP path that clients use. They need a CUDA GPU, the real
checkpoints and several minutes of cold-start time.

Run:  scripts\\test_real_model.cmd
"""
from __future__ import annotations

import io
import json
import math
import os
import socket
import subprocess
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import pytest
import requests

ROOT = Path(__file__).resolve().parents[2]
RUN_REAL = os.environ.get('INDEXTTS_RUN_REAL_MODEL') == '1'

pytestmark = [
    pytest.mark.gpu,
    pytest.mark.skipif(not RUN_REAL, reason='set INDEXTTS_RUN_REAL_MODEL=1 (scripts\\test_real_model.cmd) to run the real-model acceptance tests'),
]

PROMPT = ROOT / 'examples' / 'voice_03.wav'
SYNC_TEXT = '大家好，这是一段真实模型端到端回归测试。'
JOB_TEXT = '后台任务测试成功。'
STARTUP_TIMEOUT = float(os.environ.get('INDEXTTS_E2E_STARTUP_TIMEOUT', '360'))
REQUEST_TIMEOUT = float(os.environ.get('INDEXTTS_E2E_REQUEST_TIMEOUT', '360'))


@dataclass
class LiveServer:
    base: str
    proc: subprocess.Popen
    data_dir: Path
    log_path: Path
    log_handle: object


def _tail(path: Path, lines: int = 80) -> str:
    try:
        return '\n'.join(path.read_text(encoding='utf-8', errors='replace').splitlines()[-lines:])
    except OSError:
        return '<no log>'


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope='session')
def live_server(tmp_path_factory):
    torch = pytest.importorskip('torch')
    if not torch.cuda.is_available():
        pytest.skip('CUDA GPU is required for the real-model acceptance test')
    if not PROMPT.is_file():
        pytest.skip('missing reference sample: ' + str(PROMPT))
    assert (ROOT / 'indextts' / 'infer_v2_5.py').is_file(), 'model package missing'

    # wetext's FST loader rejects non-ASCII working directories. The source
    # checkout uses the D:\IndexTTS junction; the installed copy is ASCII.
    cwd = ROOT if str(ROOT).isascii() else Path(os.environ.get('INDEXTTS_WORKDIR', r'D:\IndexTTS'))
    if not cwd.is_dir():
        pytest.skip('missing ASCII workdir for wetext: ' + str(cwd))

    # Use the ASCII alias for BOTH cwd and sys.executable. wetext resolves its
    # FST files from the package __file__ path, so launching the venv shim via
    # D:\AI工具\... (the real path) still triggers the C++ non-ASCII failure.
    executable = cwd / '.venv' / 'Scripts' / 'python.exe'
    if not executable.is_file():
        pytest.skip('missing ASCII venv interpreter: ' + str(executable))

    port = _free_port()
    data_dir = tmp_path_factory.mktemp('real-model-studio-data')
    log_dir = tmp_path_factory.mktemp('real-model-logs')
    log_path = log_dir / 'webui.log'
    log_handle = open(log_path, 'wb')
    env = os.environ.copy()
    env.update({
        'INDEXTTS_STUDIO_DATA': str(data_dir),
        'PYTHONUTF8': '1',
        'PYTHONIOENCODING': 'utf-8',
        'GRADIO_ANALYTICS_ENABLED': 'False',
    })
    env.pop('INDEXTTS_API_KEY', None)
    proc = subprocess.Popen(
        [str(executable), '-u', 'webui.py', '--host', '127.0.0.1', '--port', str(port)],
        cwd=str(cwd), env=env, stdout=log_handle, stderr=subprocess.STDOUT,
    )
    base = f'http://127.0.0.1:{port}'
    server = LiveServer(base, proc, data_dir, log_path, log_handle)
    deadline = time.time() + STARTUP_TIMEOUT
    last_error = ''
    while time.time() < deadline:
        if proc.poll() is not None:
            log_handle.close()
            pytest.fail(f'real webui exited early ({proc.returncode}).\n{_tail(log_path)}')
        try:
            r = requests.get(base + '/api/v1/health', timeout=3)
            body = r.json()
            if r.status_code == 200 and body.get('status') == 'ok':
                break
            last_error = f'HTTP {r.status_code}: {body}'
        except Exception as exc:
            last_error = repr(exc)
        time.sleep(1)
    else:
        proc.kill()
        log_handle.close()
        pytest.fail(f'real model did not become ready in {STARTUP_TIMEOUT:.0f}s ({last_error}).\n{_tail(log_path)}')
    try:
        yield server
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=20)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            log_handle.close()
        except Exception:
            pass


def _wav_metrics(payload: bytes) -> dict:
    """Decode PCM WAV and return basic signal-health metrics."""
    import numpy as np

    assert payload[:4] == b'RIFF' and payload[8:12] == b'WAVE', 'response is not RIFF/WAVE'
    with wave.open(io.BytesIO(payload), 'rb') as wf:
        channels, width, rate, nframes = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()
        assert channels == 1 and width == 2 and rate == 22050, (channels, width, rate)
        raw = wf.readframes(nframes)
    samples = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768.0
    assert samples.size == nframes and samples.size > 0
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(np.square(samples))))
    rms_db = 20.0 * math.log10(max(rms, 1e-9))
    peak_db = 20.0 * math.log10(max(peak, 1e-9))
    # 100 ms frames: a real speech render should have substantial voiced energy.
    frame = max(1, rate // 10)
    usable = samples[: (samples.size // frame) * frame].reshape(-1, frame)
    frame_rms = np.sqrt(np.mean(np.square(usable), axis=1)) if usable.size else np.array([0.0])
    active_fraction = float(np.mean(frame_rms > 0.001))
    clipping = float(np.mean(np.abs(samples) >= 0.999))
    dc_offset = float(abs(np.mean(samples)))
    return {
        'channels': channels, 'sample_width': width, 'sample_rate': rate,
        'frames': int(nframes), 'duration_s': round(nframes / float(rate), 3),
        'rms_dbfs': round(rms_db, 2), 'peak_dbfs': round(peak_db, 2),
        'active_fraction': round(active_fraction, 3), 'clipping_fraction': round(clipping, 5),
        'dc_offset': round(dc_offset, 5),
    }


def _assert_speech_audio(payload: bytes) -> dict:
    m = _wav_metrics(payload)
    print('AUDIO_METRICS ' + json.dumps(m, ensure_ascii=False))
    assert 0.8 <= m['duration_s'] <= 25.0, m
    assert m['rms_dbfs'] > -45.0, m
    assert m['peak_dbfs'] > -20.0, m
    assert m['active_fraction'] >= 0.15, m
    assert m['clipping_fraction'] < 0.02, m
    assert m['dc_offset'] < 0.05, m
    return m


def _report(name: str, metrics: dict, **extra) -> None:
    out = os.environ.get('INDEXTTS_E2E_REPORT', '').strip()
    if not out:
        return
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    doc[name] = {'metrics': metrics, **extra}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def test_real_model_health_sync_and_history(live_server):
    base = live_server.base
    health = requests.get(base + '/api/v1/health', timeout=20).json()
    assert health['status'] == 'ok' and 'IndexTTS' in health['service']
    assert health['sample_rate'] == 22050
    assert health['local_paths_allowed'] is True
    assert {'ZH', 'EN', 'JA', 'AR', 'ES'}.issubset(set(health['languages']))
    assert len(health['emotion_dimensions']) == 8
    print('HEALTH ' + json.dumps(health, ensure_ascii=False))

    # The WebUI shell must also be served by the same process.
    page = requests.get(base + '/', timeout=30)
    assert page.status_code == 200 and len(page.content) > 10_000

    with open(PROMPT, 'rb') as fh:
        files = {'prompt_audio': (PROMPT.name, fh, 'audio/wav')}
        form = {
            'text': SYNC_TEXT, 'lang': 'ZH', 'emotion_mode': 'same',
            'output_format': 'wav', 'duration_factor': '1.0',
            'max_text_tokens_per_segment': '120',
        }
        started = time.time()
        response = requests.post(base + '/api/v1/tts', data=form, files=files, timeout=REQUEST_TIMEOUT)
    wall = time.time() - started
    assert response.status_code == 200, response.text[:1500]
    assert response.headers.get('content-type', '').startswith('audio/wav'), response.headers
    assert response.headers.get('X-Indextts-Format') == 'wav'
    assert float(response.headers['X-Indextts-Elapsed']) > 0
    assert float(response.headers['X-Indextts-Seconds']) > 0
    metrics = _assert_speech_audio(response.content)
    assert abs(metrics['duration_s'] - float(response.headers['X-Indextts-Seconds'])) < 0.2

    saved = Path(unquote(response.headers['X-Indextts-File']))
    assert saved.is_file() and saved.stat().st_size == len(response.content)
    assert live_server.data_dir.resolve() in saved.resolve().parents

    history = (live_server.data_dir / 'history.jsonl').read_text(encoding='utf-8').splitlines()
    entries = [json.loads(line) for line in history if line.strip()]
    assert any(e.get('text') == SYNC_TEXT and e.get('source') == 'api' for e in entries)
    stats = requests.get(base + '/api/v1/stats', timeout=20).json()
    assert stats.get('requests_ok', 0) >= 1
    _report('sync', metrics, wall_seconds=round(wall, 2), device=health.get('device'),
            low_vram=health.get('low_vram'), elapsed_header=response.headers.get('X-Indextts-Elapsed'))


def test_real_model_async_job(live_server):
    base = live_server.base
    form = {
        'text': JOB_TEXT, 'lang': 'ZH', 'emotion_mode': 'same',
        'prompt_audio_path': str(PROMPT), 'output_format': 'wav',
    }
    response = requests.post(base + '/api/v1/jobs', data=form, timeout=60)
    assert response.status_code == 202, response.text[:1500]
    job = response.json()
    job_id = job['id']
    assert response.headers.get('Location', '').endswith(job_id)
    deadline = time.time() + REQUEST_TIMEOUT
    snap = job
    while time.time() < deadline:
        snap = requests.get(base + '/api/v1/jobs/' + job_id, timeout=20).json()
        if snap.get('status') in ('succeeded', 'failed', 'canceled'):
            break
        time.sleep(1)
    assert snap.get('status') == 'succeeded', snap
    assert 0.0 < float(snap.get('progress', 0)) <= 1.0
    result = snap.get('result') or {}
    assert result.get('audio_url', '').endswith('/audio')
    assert float(result.get('audio_seconds') or 0) > 0.3
    assert float(result.get('elapsed_seconds') or 0) > 0
    audio = requests.get(base + result['audio_url'], timeout=60)
    assert audio.status_code == 200 and audio.headers.get('content-type', '').startswith('audio/wav')
    metrics = _assert_speech_audio(audio.content)
    assert metrics['duration_s'] > 0.3
    stats = requests.get(base + '/api/v1/stats', timeout=20).json()
    assert stats.get('requests_ok', 0) >= 2
    listing = requests.get(base + '/api/v1/jobs', timeout=20).json()
    assert any(j.get('id') == job_id for j in listing.get('jobs', []))
    _report('async_job', metrics, status=snap.get('status'), audio_seconds=result.get('audio_seconds'),
            elapsed_seconds=result.get('elapsed_seconds'))
