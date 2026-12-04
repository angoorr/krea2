"""Bounded parallel ranges with identity checks and conservative resume on failure."""
from concurrent.futures import ThreadPoolExecutor
import re
import threading
import time
from urllib.parse import urlsplit

import requests


class SecureSession(requests.Session):
    def get_redirect_target(self, response):
        target = super().get_redirect_target(response)
        if target and urlsplit(target).scheme not in ("", "https"):
            raise ValueError("Unsupported redirect protocol")
        return target


def download(url, auth, partial, digest, count, limit, log, minimum=256 * 1024**2):
    """Return False to use the existing single-stream downloader."""
    headers = {"Accept-Encoding": "identity"}
    if auth:
        headers["Authorization"] = "Bearer " + auth
    name = partial.stem
    temp = partial.with_suffix(".ranging")
    received = [0] * count
    finished = [False] * count
    stop = threading.Event()
    start = time.monotonic()
    ranges = []
    try:
        with SecureSession() as session, session.get(
            url, headers={**headers, "Range": "bytes=0-0"}, stream=True, timeout=(5, 10)
        ) as probe:
            match = re.fullmatch(r"bytes 0-0/(\d+)", probe.headers.get("Content-Range", ""))
            if probe.status_code != 206 or not match:
                return False
            total = int(match[1])
            etag = probe.headers.get("ETag", "")
            strong = etag.startswith('"') and etag.endswith('"')
            if total < minimum or (not digest and not strong):
                return False
            if strong:
                headers["If-Match"] = etag

        ranges = [(total * i // count, total * (i + 1) // count - 1) for i in range(count)]
        temp.write_bytes(b"")

        def fetch(index):
            lo, hi = ranges[index]
            try:
                with SecureSession() as session, session.get(
                    url, headers={**headers, "Range": f"bytes={lo}-{hi}"},
                    stream=True, timeout=(8, 20)
                ) as response, temp.open("r+b", buffering=0) as out:
                    if (response.status_code != 206 or
                        response.headers.get("Content-Range") != f"bytes {lo}-{hi}/{total}" or
                        response.headers.get("Content-Encoding", "identity") != "identity" or
                        (strong and response.headers.get("ETag") != etag)):
                        raise ValueError("provider did not confirm the requested range")
                    out.seek(lo)
                    for block in response.iter_content(1024 * 1024):
                        if stop.is_set() or time.monotonic() - start > limit:
                            raise ValueError("range transfer interrupted")
                        if received[index] + len(block) > hi - lo + 1:
                            raise ValueError("range overflow")
                        out.write(block)
                        received[index] += len(block)
                    if received[index] != hi - lo + 1:
                        raise ValueError("incomplete range")
                    finished[index] = True
            except Exception:
                stop.set()
                raise

        log(f"{name}: {count} parallel ranges, {total / 1e6:.1f} MB")
        with ThreadPoolExecutor(max_workers=count) as pool:
            futures = [pool.submit(fetch, i) for i in range(count)]
            previous, last = 0, time.monotonic()
            while not all(f.done() for f in futures) and not stop.wait(1):
                now = time.monotonic()
                if now - last >= 5:
                    size = sum(received)
                    log(f"{name}: {size / 1e6:.1f}/{total / 1e6:.1f} MB, {(size-previous)/(now-last)/1e6:.1f} MB/s")
                    previous, last = size, now
            for future in futures:
                future.result()
        temp.replace(partial)
        log(f"{name}: {total / 1e6:.1f} MB at {total / (time.monotonic()-start) / 1e6:.1f} MB/s average")
        return True
    except (requests.RequestException, ValueError) as error:
        # A new ordinary curl request may see a different entity. Retain a prefix
        # only when the final file is also pinned by a published SHA-256.
        if digest and ranges and temp.exists() and finished[0]:
            contiguous = 0
            for valid, size in zip(finished, received):
                if not valid:
                    break
                contiguous += size
            with temp.open("r+b") as out:
                out.truncate(contiguous)
            temp.replace(partial)
        log(f"{name}: range transfer unavailable ({type(error).__name__}); using resumable curl")
        return False
    finally:
        temp.unlink(missing_ok=True)
