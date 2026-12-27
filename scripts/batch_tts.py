# -*- coding: utf-8 -*-
"""Submit a text file (one line = one clip) through the async job API.

Usage (after the Studio window/server is running):
    .venv\Scripts\python.exe scripts\batch_tts.py lines.txt --prompt examples\voice_03.wav
    ... --lang ZH --output-format mp3 --download-dir batch-out --api-key sk-...

The CLI keeps at most one active job in flight (the model itself is serial),
prints progress and reports a non-zero exit code if any line fails.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {"succeeded", "failed", "canceled"}


def _default_base() -> str:
    return os.environ.get("INDEXTTS_BASE_URL", "http://127.0.0.1:7860").rstrip("/")


def _wait_job(session, base, job_id, headers, timeout):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = session.get(base + "/api/v1/jobs/" + job_id, headers=headers, timeout=30)
        response.raise_for_status()
        job = response.json()
        if job.get("status") != last:
            last = job.get("status")
            print("  status=" + str(last) + " stage=" + str(job.get("stage", "")), flush=True)
        if job.get("status") in TERMINAL:
            return job
        time.sleep(0.5)
    raise TimeoutError("job did not finish in " + str(timeout) + " seconds: " + job_id)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Batch text-to-speech through IndexTTS Studio jobs API")
    parser.add_argument("text_file", help="UTF-8 text file, one non-empty line = one clip")
    parser.add_argument("--prompt", required=True, help="reference voice audio path")
    parser.add_argument("--lang", default="ZH", choices=["ZH", "EN", "JA", "AR", "ES"])
    parser.add_argument("--emotion-mode", default="same", choices=["same", "vector", "reference"])
    parser.add_argument("--emo-vector", default="", help='e.g. {"happy":0.8} (for vector mode)')
    parser.add_argument("--output-format", default="wav", choices=["wav", "mp3", "flac"])
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--duration-factor", default="1.0")
    parser.add_argument("--base-url", default=_default_base())
    parser.add_argument("--api-key", default=os.environ.get("INDEXTTS_API_KEY", ""))
    parser.add_argument("--download-dir", default="", help="optional local folder to copy the returned audio into")
    parser.add_argument("--timeout", type=float, default=600.0)
    args = parser.parse_args(argv)

    text_path = Path(args.text_file)
    lines = [line.strip() for line in text_path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not lines:
        print("No non-empty lines in " + str(text_path))
        return 2
    prompt = Path(args.prompt).expanduser().resolve()
    if not prompt.is_file():
        print("Prompt audio not found: " + str(prompt))
        return 2

    base = args.base_url.rstrip("/")
    headers = {"X-API-Key": args.api_key} if args.api_key else {}
    download_dir = Path(args.download_dir) if args.download_dir else None
    if download_dir is not None:
        download_dir.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    failed = 0
    for idx, text in enumerate(lines, 1):
        payload = {
            "text": text, "prompt_audio_path": str(prompt), "lang": args.lang,
            "emotion_mode": args.emotion_mode, "output_format": args.output_format,
            "duration_factor": args.duration_factor,
        }
        if args.emo_vector:
            payload["emo_vector"] = args.emo_vector
        if args.output_dir:
            payload["output_dir"] = args.output_dir
        print("[%d/%d] %s" % (idx, len(lines), text[:60].replace("\n", " ")), flush=True)
        response = session.post(base + "/api/v1/jobs", data=payload, headers=headers, timeout=60)
        if response.status_code == 429:
            print("  queue full, waiting 10s and retrying...", flush=True)
            time.sleep(10)
            response = session.post(base + "/api/v1/jobs", data=payload, headers=headers, timeout=60)
        if response.status_code != 202:
            print("  submit failed: HTTP " + str(response.status_code) + " " + response.text[:300])
            failed += 1
            continue
        job = response.json()
        job_id = job["id"]
        try:
            final = _wait_job(session, base, job_id, headers, args.timeout)
        except Exception as exc:
            print("  FAILED: " + str(exc))
            failed += 1
            continue
        if final.get("status") != "succeeded":
            print("  FAILED: " + str(final.get("error") or final.get("status")))
            failed += 1
            continue
        result = final.get("result") or {}
        print("  OK: " + str(result.get("filename", "")) + " (" + str(result.get("audio_seconds", "?")) + "s audio)", flush=True)
        if download_dir is not None:
            audio = session.get(base + str(result.get("audio_url", "")), headers=headers, timeout=120)
            if audio.status_code == 200:
                target = download_dir / str(result.get("filename", job_id + "." + args.output_format))
                target.write_bytes(audio.content)
                print("  saved: " + str(target))
            else:
                print("  download failed: HTTP " + str(audio.status_code))
                failed += 1
    print("Done: " + str(len(lines) - failed) + "/" + str(len(lines)) + " jobs succeeded.")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
