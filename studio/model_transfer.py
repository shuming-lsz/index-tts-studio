"""Stream model files with resumable HTTP ranges and byte-level progress."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

_CHUNK_BYTES = 64 * 1024
_CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")


def _stream(session, url, partial: Path, size: int, report) -> None:
    offset = partial.stat().st_size if partial.is_file() else 0
    if offset > size:
        partial.unlink()
        offset = 0
    report(offset)
    if offset == size:
        return

    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    with session.get(url, headers=headers, stream=True, timeout=(10, 8)) as response:
        if response.status_code == 206:
            match = _CONTENT_RANGE.fullmatch(response.headers.get("Content-Range", ""))
            if match is None or tuple(map(int, match.groups())) != (offset, size - 1, size):
                raise OSError("服务器返回的文件区间与请求不符。")
        elif response.status_code == 200:
            offset = 0
        else:
            raise OSError(f"下载请求失败（HTTP {response.status_code}）。")

        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise OSError("服务器返回了无法按字节续传的编码。")
        with partial.open("ab" if offset else "wb") as stream:
            report(offset)
            for chunk in response.iter_content(chunk_size=_CHUNK_BYTES):
                if not chunk:
                    continue
                if offset + len(chunk) > size:
                    raise OSError("服务器返回的文件超过了预期大小。")
                stream.write(chunk)
                offset += len(chunk)
                report(offset, len(chunk))
    if offset != size:
        raise OSError("文件传输提前结束，请重试。")


def download_file(repo: str, filename: str, *, stage: Path, revision: str, endpoint: str,
                  size: int, report) -> Path:
    from huggingface_hub import get_hf_file_metadata, hf_hub_url
    from huggingface_hub._local_folder import get_local_download_paths
    from huggingface_hub.utils import get_session
    from requests.exceptions import ChunkedEncodingError, ConnectionError, Timeout

    url = hf_hub_url(repo, filename, revision=revision, endpoint=endpoint)
    paths = get_local_download_paths(stage, filename)
    if paths.file_path.is_file() and paths.file_path.stat().st_size == size:
        report(size)
        return paths.file_path
    for attempt in range(3):
        report()
        try:
            info = get_hf_file_metadata(url, token=False, endpoint=endpoint, timeout=10)
            if (info.commit_hash != revision or info.size != size or not info.etag
                    or not re.fullmatch(r"[A-Za-z0-9_-]+", info.etag)):
                raise OSError("仓库返回的文件版本或大小与下载任务不符。")
            # Use the Hub cache naming so partial files from previous Studio versions can be resumed.
            partial = paths.incomplete_path(info.etag)
            _stream(get_session(), urljoin(url, info.location), partial, size, report)
            partial.replace(paths.file_path)
            return paths.file_path
        except (ConnectionError, Timeout, ChunkedEncodingError) as exc:
            if attempt == 2:
                raise OSError("下载连接中断，已保留下载进度。请重试。") from exc
