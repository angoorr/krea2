import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor


from range_download import download

content = bytes(range(256)) * 15723
digest = hashlib.sha256(content).hexdigest()
barrier = threading.Barrier(3, timeout=8)
class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_GET(self):
        lo, hi = map(int, self.headers["Range"].split("=")[1].split("-"))
        if self.path == "/no-range":
            self.send_response(200)
            self.end_headers()
            return
        self.send_response(206)
        self.send_header("Content-Range", f"bytes {lo}-{hi}/{len(content)}")
        self.send_header("ETag", '"fixture"' if lo == 0 or self.path != "/changed" else '"changed"')
        self.send_header("Content-Length", str(hi-lo+1))
        self.end_headers()
        if hi > 0 and self.path == "/ok":
            barrier.wait()
        try:
            self.wfile.write(content[lo:hi+1])
        except (ConnectionError,OSError):
            pass

with ThreadingHTTPServer(("127.0.0.1",0), Fixture) as server, tempfile.TemporaryDirectory() as td:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for path in ("/ok","/no-range","/changed"):
            part = Path(td) / (path[1:]+".part")
            result = download(f"http://127.0.0.1:{server.server_port}{path}", "", part, digest, 3, 60, print, minimum=1)
            assert result == (path == "/ok")
            if result:
                assert hashlib.sha256(part.read_bytes()).hexdigest() == digest
            elif part.exists():
                assert part.read_bytes() == content[:part.stat().st_size] and part.stat().st_size < len(content)
        print("PASS: three simultaneous disjoint ranges, byte-identical reconstruction, non-range and changed-entity fallback.")
    finally:
        server.shutdown()
