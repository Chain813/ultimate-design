"""One small, pinned DEM sample. No arbitrary URLs, cache or persistent staging."""
from __future__ import annotations

import base64
from collections.abc import Iterator
import hashlib
import os
import re
from urllib.parse import urlsplit

import requests

GITHUB = (
    "https://github.com/Chain813/ultimate-design-gis-data/releases/download/"
    "edu-dem-changchun-v1/UltimateDESIGN-Changchun-Teaching-Elevation-v1.zip"
)
RELAY = "https://www.jiyan.ink/ud-data/v1/changchun-elevation-v1.zip"
SIZE = 378897
SHA256 = "45948080b75c129fcc5a082cd09fed92f491ca3c8c2d88646bcea751ce0c1b2f"


def _read(source: str, buf: bytearray) -> Iterator[dict]:
    offset = len(buf)
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    url = GITHUB if source == "github" else RELAY
    # The release page redirects once to its signed asset. Never redirect the relay.
    for hop in range(2):
        with requests.get(url, stream=True, timeout=(4, 10), headers=headers, allow_redirects=False) as res:
            if not hop and source == "github" and res.status_code in (301, 302, 303, 307, 308):
                url = res.headers.get("Location", "")
                dest = urlsplit(url)
                if (dest.scheme != "https" or dest.netloc != "release-assets.githubusercontent.com"
                        or dest.fragment or not re.fullmatch(
                            r"/github-production-release-asset(?:-[a-z0-9]+)?/[0-9]+/[A-Za-z0-9-]+", dest.path
                        )):
                    raise ValueError
                continue
            if res.status_code == 200:
                # Some sources ignore Range. Never append a complete file to a prefix.
                buf.clear()
            elif not (offset and res.status_code == 206
                      and res.headers.get("Content-Range") == f"bytes {offset}-{SIZE-1}/{SIZE}"):
                raise ValueError
            expected = SIZE - len(buf)
            if (int(res.headers.get("Content-Length", expected)) != expected
                    or res.headers.get("Content-Encoding", "identity").lower() != "identity"):
                raise ValueError
            for chunk in res.iter_content(chunk_size=16384):
                if len(buf) + len(chunk) > SIZE:
                    raise ValueError
                buf.extend(chunk)
                yield {"type": "progress", "source": source, "received": len(buf)}
            return


def download_events() -> Iterator[dict]:
    """Keep only this 370 KiB file in RAM. Never send a partial ZIP to the renderer."""
    relay = os.getenv("UD_TEACHING_DEM_RELAY") == "1"
    buf = bytearray()
    checksum_error = False
    for source in (["github", "relay"] if relay else ["github"]):
        # Move straight to Chengdu on direct failure. Allow one recovery on the final source.
        attempts = 1 if relay and source == "github" else 2
        for _ in range(attempts):
            offset = len(buf)
            yield {"type": "progress", "source": source, "received": offset}
            try:
                yield from _read(source, buf)
            except ValueError:
                buf.clear()
            except requests.RequestException:
                if len(buf) == SIZE:
                    buf.clear()
            else:
                if len(buf) == SIZE:
                    if hashlib.sha256(buf).hexdigest() == SHA256:
                        yield {"type": "verified", "source": source, "zip": base64.b64encode(buf).decode("ascii")}
                        return
                    checksum_error = True
                    buf.clear()
            if not buf and not offset:
                break
    reason = "文件校验未通过" if checksum_error else "下载未完成"
    yield {"type": "error", "message": f"{reason}，未保存。请重试，或使用下方链接手动下载。"}
