"""Exercise the two browser interfaces during the Docker build, without a GPU."""
import json
import runpy
from pathlib import Path
import os
import secrets
import subprocess
import sys
import time
from contextlib import ExitStack
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def stop(process):
    process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


with ExitStack() as stack:
    os.makedirs("/root/preflight-user", exist_ok=True)
    token = secrets.token_urlsafe(32)
    processes = []
    for command in (
        [sys.executable, "main.py", "--cpu", "--listen", "0.0.0.0", "--port", "8188",
         "--user-directory", "/root/preflight-user"],
        runpy.run_path("/usr/local/bin/start-services.py")["jupyter_command"](Path.cwd()),
    ):
        process = subprocess.Popen(command, env={**os.environ, "JUPYTER_TOKEN": token})
        stack.callback(stop, process)
        processes.append(process)
    deadline = time.monotonic() + 180
    while True:
        if any(process.poll() is not None for process in processes):
            raise SystemExit("A preflight service exited during startup")
        try:
            for port, path in ((8188, "/"), (8888, "/"), (8888, "/login"), (8888, "/lab")):
                headers = {"Sec-Fetch-Site": "none", "Host": f"preflight-{port}.proxy.runpod.net"}
                if path == "/lab":
                    headers["Authorization"] = f"token {token}"
                request = Request(f"http://127.0.0.1:{port}{path}", headers=headers)
                with urlopen(request, timeout=5) as page:
                    if page.status != 200 or page.headers.get_content_type() != "text/html" or page.geturl() != request.full_url:
                        raise ValueError(f"Unexpected browser response for {path}")
                    if port == 8888 and path == "/" and b"Open JupyterLab" not in page.read():
                        raise ValueError("JupyterLab entry page missing")
            # RunPod Connect polls this authenticated URL for port 8888.
            status_url = "http://127.0.0.1:8888/api/status?" + urlencode({"token": token})
            with urlopen(status_url, timeout=2) as status:
                assert status.geturl() == status_url and "kernels" in json.load(status)
            with urlopen(Request("http://127.0.0.1:8888/", method="HEAD"), timeout=2) as head:
                assert head.geturl().endswith(":8888/") and head.status == 200
            with urlopen("http://127.0.0.1:8888/lab", timeout=2) as anonymous:
                assert "/login" in anonymous.geturl(), "Lab must require authentication"
            navigation = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate",
                          "Sec-Fetch-Dest": "document"}
            with urlopen(Request("http://127.0.0.1:8188/", headers=navigation), timeout=2) as landing:
                if b"Open ComfyUI" not in landing.read():
                    raise ValueError("ComfyUI Connect landing page missing")
            with urlopen("http://127.0.0.1:8188/object_info", timeout=10) as response:
                nodes = json.load(response)
            for name in ("PiDConditioning", "Power Lora Loader (rgthree)"):
                if name not in nodes:
                    raise SystemExit(f"Missing workflow node: {name}")
            break
        except (OSError, ValueError) as error:
            if time.monotonic() >= deadline:
                raise SystemExit(f"Browser preflight failed: {error}")
            time.sleep(1)
print("PASS: ComfyUI homepage, workflow nodes, Jupyter login and authenticated Lab page")
