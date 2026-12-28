#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-command acceptance report for a clean Windows PC (IndexTTS Studio 0.1.3).

Run from an extracted 0.1.3 portable folder, normally via
scripts\clean_machine_acceptance.cmd --zip <the-zip-you-downloaded>.
The script only reads/hashes files and runs the project's existing checks; it
does not install software or modify source code. The JSON and Markdown report
are written on the Desktop by default so they can be sent back for review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_VERSION = '0.1.3'
EXPECTED_ZIP_BYTES = 10279922739
EXPECTED_ZIP_SHA256 = '50994934b7519c56c3ecda816a8ccfecb2ba188cca45a9c97c1d8d32449ca932'
ZIP_NAME = 'IndexTTS-Studio-0.1.3-Portable-Windows-x64.zip'


def sha256_file(path: Path, progress_every: int = 0) -> str:
    digest = hashlib.sha256()
    size = 0
    last_report = 0
    with path.open('rb') as handle:
        while True:
            chunk = handle.read(8 * 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
            if progress_every and size >= last_report + progress_every:
                print(f'    hash {size / (1024 ** 3):.1f} GiB ...', flush=True)
                last_report = size
    return digest.hexdigest()


def _tail(text: str, limit: int = 1800) -> str:
    text = (text or '').strip()
    return text if len(text) <= limit else '...\n' + text[-limit:]


def _write_log(report_dir: Path, stem: str, name: str, text: str) -> str:
    path = report_dir / (stem + '-' + name + '.log')
    path.write_text(text or '', encoding='utf-8', errors='replace')
    return path.name


def _run(name: str, argv: list[str], timeout: int, report_dir: Path, stem: str, extra_env: dict | None = None) -> dict:
    env = os.environ.copy()
    env.setdefault('PYTHONUTF8', '1')
    env.setdefault('PYTHONIOENCODING', 'utf-8')
    env.setdefault('GRADIO_ANALYTICS_ENABLED', 'False')
    if extra_env:
        env.update(extra_env)
    print(f'[{name}] running ...', flush=True)
    started = time.perf_counter()
    try:
        cp = subprocess.run(argv, cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                            errors='replace', timeout=timeout)
        output = cp.stdout or ''
        status = 'pass' if cp.returncode == 0 else 'fail'
        tail_lines = _tail(output).splitlines()
        detail = ('exit=' + str(cp.returncode) + '; ' + tail_lines[-1]) if tail_lines else ('exit=' + str(cp.returncode))
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout if isinstance(exc.stdout, str) else ''
        status = 'fail'
        detail = f'timeout after {timeout}s'
    except OSError as exc:
        output = ''
        status = 'fail'
        detail = str(exc)
    seconds = round(time.perf_counter() - started, 1)
    log_name = _write_log(report_dir, stem, name.replace(' ', '_').replace('/', '_'), output)
    print(f'[{name}] {status.upper()} ({seconds}s) {detail}', flush=True)
    return {'name': name, 'status': status, 'seconds': seconds, 'detail': detail,
            'log': log_name, 'output_tail': _tail(output)}


def check_manifest() -> dict:
    manifest = ROOT / 'SHA256SUMS.txt'
    started = time.perf_counter()
    if not manifest.is_file():
        return {'name': 'package SHA256SUMS.txt', 'status': 'fail', 'seconds': 0.0,
                'detail': 'package manifest missing', 'log': '', 'output_tail': ''}
    checked = missing = mismatch = 0
    missing_examples: list[str] = []
    bad_examples: list[str] = []
    for raw in manifest.read_text(encoding='utf-8').splitlines():
        if not raw.strip():
            continue
        try:
            want, relative = raw.split('  ', 1)
        except ValueError:
            mismatch += 1
            continue
        target = ROOT / relative
        if not target.is_file():
            missing += 1
            if len(missing_examples) < 12:
                missing_examples.append(relative)
            continue
        got = sha256_file(target)
        checked += 1
        if got.lower() != want.lower():
            mismatch += 1
            if len(bad_examples) < 12:
                bad_examples.append(relative)
        if checked % 2000 == 0:
            print(f'    manifest {checked} files checked ...', flush=True)
    ok = checked > 0 and not missing and not mismatch
    detail = f'checked={checked} missing={missing} mismatch={mismatch}'
    if missing_examples:
        detail += '; missing examples: ' + ', '.join(missing_examples)
    if bad_examples:
        detail += '; mismatch examples: ' + ', '.join(bad_examples)
    return {'name': 'package SHA256SUMS.txt', 'status': 'pass' if ok else 'fail',
            'seconds': round(time.perf_counter() - started, 1), 'detail': detail,
            'log': '', 'output_tail': ''}


def find_zip() -> Path | None:
    candidates = [ROOT.parent / ZIP_NAME, Path.home() / 'Downloads' / ZIP_NAME,
                  Path.home() / 'Desktop' / ZIP_NAME]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def check_zip(zip_path: Path) -> dict:
    started = time.perf_counter()
    print('[zip sha256] hashing the release ZIP ...', flush=True)
    try:
        size = zip_path.stat().st_size
        got = sha256_file(zip_path, progress_every=2 * 1024 ** 3)
    except OSError as exc:
        return {'name': 'release ZIP SHA-256', 'status': 'fail', 'seconds': round(time.perf_counter() - started, 1),
                'detail': str(exc), 'log': '', 'output_tail': ''}
    ok = (size == EXPECTED_ZIP_BYTES and got.lower() == EXPECTED_ZIP_SHA256)
    detail = f'size={size} sha256={got}' + ('' if ok else f' (expected {EXPECTED_ZIP_BYTES} bytes / {EXPECTED_ZIP_SHA256})')
    return {'name': 'release ZIP SHA-256', 'status': 'pass' if ok else 'fail',
            'seconds': round(time.perf_counter() - started, 1), 'detail': detail,
            'log': '', 'output_tail': str(zip_path)}


def choose_report_dir(requested: str | None) -> Path:
    if requested:
        out = Path(requested).expanduser().resolve()
    else:
        out = Path.home() / 'Desktop'
        if not out.is_dir():
            out = ROOT
    out.mkdir(parents=True, exist_ok=True)
    return out


def gpu_text() -> str:
    try:
        cp = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total,memory.used,driver_version',
                             '--format=csv,noheader'], capture_output=True, text=True, timeout=20)
        return (cp.stdout or '').strip() or ('nvidia-smi exit ' + str(cp.returncode))
    except Exception as exc:
        return 'nvidia-smi unavailable: ' + str(exc)


def write_report(report_dir: Path, stem: str, doc: dict) -> tuple[Path, Path]:
    json_path = report_dir / (stem + '.json')
    md_path = report_dir / (stem + '.md')
    json_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    checks = doc['checks']
    lines = ['# IndexTTS Studio 0.1.3 干净电脑验收报告', '',
             '- 时间：' + doc['finished_at'],
             '- 主机：' + doc['hostname'] + ' · ' + doc['os'],
             '- Python：' + doc['python'] + '（64-bit=' + str(doc['is_64bit']) + '）',
             '- 目录：' + doc['root'],
             '- GPU：' + doc['gpu'].replace('\n', ' | '), '',
             '**自动结果：' + ('PASS' if doc['overall'] == 'pass' else 'FAIL') + '**', '',
             '| 检查 | 结果 | 耗时(s) | 摘要 |', '|---|---|---:|---|']
    for check in checks:
        detail = str(check['detail']).replace('|', '\\|')[:500]
        lines.append('| ' + check['name'] + ' | ' + check['status'] + ' | ' + str(check['seconds']) + ' | ' + detail + ' |')
    lines += ['', '完整日志在报告同目录的 *-<检查名>.log（如果生成）。', '',
              '## 人工确认（请在第二台电脑上实际检查）', '',
              '- [ ] 双击 start-portable.cmd，窗口打开、页面显示 0.1.3 的当前交付说明',
              '- [ ] 在页面生成一条中文语音并播放成功',
              '- [ ] 关闭窗口后重新打开，再生成一次成功',
              '- [ ] 断网后重新启动，确认不需要联网补下载',
              '- [ ] 人工查看控制台/日志无异常', '',
              '自动脚本不启动 GUI，也不会替你勾上面这些人工项。', '']
    md_path.write_text('\n'.join(lines), encoding='utf-8')
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', help='解压后的 0.1.3 便携目录（默认：脚本所在目录的上一级）')
    parser.add_argument('--zip', help='下载的 0.1.3 Portable Windows x64 ZIP 路径（强烈建议传）')
    parser.add_argument('--report-dir', help='报告目录（默认 桌面）')
    parser.add_argument('--skip-manifest', action='store_true', help='跳过包内 34,676 条 SHA256SUMS 检查')
    parser.add_argument('--skip-model-hash', action='store_true', help='跳过 6.76GB 模型 SHA256 检查')
    parser.add_argument('--skip-pytest', action='store_true', help='跳过 73 项 CPU 测试')
    parser.add_argument('--skip-e2e', action='store_true', help='跳过真实模型 E2E（会加载 GPU）')
    args = parser.parse_args(argv)

    global ROOT
    if args.root:
        ROOT = Path(args.root).expanduser().resolve()
    if not (ROOT / 'webui.py').is_file():
        print('ERROR: not an extracted IndexTTS Studio folder (webui.py missing): ' + str(ROOT))
        return 2

    os.environ.setdefault('PYTHONUTF8', '1')
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')

    report_dir = choose_report_dir(args.report_dir)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    host = socket.gethostname().replace(' ', '_')
    stem = f'IndexTTS-0.1.3-acceptance-{host}-{stamp}'
    started_at = time.strftime('%Y-%m-%d %H:%M:%S')
    print('IndexTTS Studio 0.1.3 clean-machine acceptance')
    print('root:', ROOT)
    print('report dir:', report_dir)

    version = 'unknown'
    try:
        version_text = (ROOT / 'studio' / '__init__.py').read_text(encoding='utf-8')
        m = re.search('__version__ = "([^"]+)"', version_text)
        version = m.group(1) if m else 'unknown'
    except OSError:
        pass
    checks: list[dict] = []
    checks.append({'name': 'studio version', 'status': 'pass' if version == EXPECTED_VERSION else 'fail',
                   'seconds': 0.0, 'detail': 'version=' + version + ' (expected ' + EXPECTED_VERSION + ')',
                   'log': '', 'output_tail': ''})

    zip_path = Path(args.zip).expanduser().resolve() if args.zip else find_zip()
    if zip_path is not None:
        if zip_path.is_file():
            checks.append(check_zip(zip_path))
        else:
            checks.append({'name': 'release ZIP SHA-256', 'status': 'fail', 'seconds': 0.0,
                           'detail': 'zip not found: ' + str(zip_path), 'log': '', 'output_tail': ''})
    else:
        checks.append({'name': 'release ZIP SHA-256', 'status': 'skip', 'seconds': 0.0,
                       'detail': 'no --zip given and no ZIP next to the extracted folder / Desktop / Downloads',
                       'log': '', 'output_tail': ''})

    if args.skip_manifest:
        checks.append({'name': 'package SHA256SUMS.txt', 'status': 'skip', 'seconds': 0.0,
                       'detail': 'skipped by --skip-manifest', 'log': '', 'output_tail': ''})
    else:
        checks.append(check_manifest())

    checks.append(_run('env_check.py', [sys.executable, str(ROOT / 'scripts' / 'env_check.py')], 120, report_dir, stem))
    if args.skip_model_hash:
        checks.append({'name': 'verify_models.py --hash', 'status': 'skip', 'seconds': 0.0,
                       'detail': 'skipped by --skip-model-hash', 'log': '', 'output_tail': ''})
    else:
        checks.append(_run('verify_models.py --hash', [sys.executable, str(ROOT / 'scripts' / 'verify_models.py'), '--hash'], 600, report_dir, stem))
    if args.skip_pytest:
        checks.append({'name': 'pytest tests/studio', 'status': 'skip', 'seconds': 0.0,
                       'detail': 'skipped by --skip-pytest', 'log': '', 'output_tail': ''})
    else:
        checks.append(_run('pytest tests/studio', [sys.executable, '-m', 'pytest', 'tests/studio', '-q'], 300, report_dir, stem))
    e2e_file = report_dir / (stem + '-e2e.json')
    if args.skip_e2e:
        checks.append({'name': 'real-model E2E', 'status': 'skip', 'seconds': 0.0,
                       'detail': 'skipped by --skip-e2e', 'log': '', 'output_tail': ''})
    else:
        e2e = _run('real-model E2E', ['cmd.exe', '/d', '/s', '/c', 'scripts\\test_real_model.cmd'], 900, report_dir, stem, {'INDEXTTS_E2E_REPORT': str(e2e_file)})
        e2e['e2e_report'] = str(e2e_file) if e2e_file.is_file() else None
        checks.append(e2e)

    overall = 'fail' if any(c['status'] == 'fail' for c in checks) else 'pass'
    doc = {'schema': 1, 'started_at': started_at, 'finished_at': time.strftime('%Y-%m-%d %H:%M:%S'),
           'hostname': host, 'os': platform.platform(), 'python': platform.python_version(),
           'is_64bit': sys.maxsize > 2 ** 32, 'root': str(ROOT), 'gpu': gpu_text(),
           'version': version, 'zip_path': str(zip_path) if zip_path else None,
           'overall': overall, 'checks': checks}
    json_path, md_path = write_report(report_dir, stem, doc)
    print('', 'OVERALL:', overall.upper())
    for c in checks:
        print("  %-4s  %s: %s" % (c['status'].upper(), c['name'], c['detail']))
    print('JSON:', json_path)
    print('MD:  ', md_path)
    return 0 if overall == 'pass' else 1


if __name__ == '__main__':
    raise SystemExit(main())
