"""Start the upload UI and ComfyUI bootstrap in the same container."""

import json
import os
from pathlib import Path
import signal
import subprocess
import time
from urllib.error import URLError
from urllib.request import urlopen


def services_ready():
    try:
        # Jupyter's unauthenticated login page confirms availability without transmitting its token.
        with urlopen("http://127.0.0.1:8888/login", timeout=2):
            pass
        with urlopen("http://127.0.0.1:8188/object_info", timeout=5) as response:
            nodes = json.load(response)
    except (URLError, TimeoutError, OSError):
        return False
    expected = {"Power Lora Loader (rgthree)", "PiDConditioning",
                "EmptyChromaRadianceLatentImage", "ComfyMathExpression"}
    missing = expected - nodes.keys()
    if missing:
        raise SystemExit(f"ComfyUI did not register required nodes: {', '.join(sorted(missing))}")
    return True


def main():
    env = os.environ.copy()
    token = env.pop("JUPYTER_TOKEN", "")
    if not token.strip() or token.lstrip().startswith("{{"):
        raise SystemExit("Set JUPYTER_TOKEN to a resolved RunPod secret before starting this image.")

    root = Path(env["COMFYUI_ROOT"])
    (root / "models" / "loras").mkdir(parents=True, exist_ok=True)
    lab_env = env.copy()
    lab_env.pop("CIVITAI_TOKEN", None)
    lab_env.pop("HF_TOKEN", None)
    lab_env["JUPYTER_TOKEN"] = token
    lab_command = [
        "/opt/jupyter/bin/jupyter-lab",
        "--no-browser",
        "--allow-root",
        "--ServerApp.ip=0.0.0.0",
        "--ServerApp.port=8888",
        "--ServerApp.port_retries=0",
        "--ServerApp.allow_remote_access=True",
        "--ServerApp.log_level=WARN",
        f"--ServerApp.root_dir={root}",
    ]
    services = {}
    stop_requested = False

    def request_stop(signum, frame):
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    def stop_groups(sig):
        for process in services.values():
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                pass

    try:
        print("Starting token-protected JupyterLab on port 8888.", flush=True)
        services["JupyterLab"] = subprocess.Popen(lab_command, env=lab_env, start_new_session=True)
        services["ComfyUI"] = subprocess.Popen(
            ["/usr/local/bin/start.sh"], env=env, start_new_session=True
        )
        ready = False
        next_check = 0.0
        while not stop_requested:
            for name, process in services.items():
                status = process.poll()
                if status is not None:
                    print(f"{name} exited with status {status}.", flush=True)
                    if status < 0:
                        return 128 - status
                    return status or 1
            if not ready and time.monotonic() >= next_check:
                next_check = time.monotonic() + 5
                ready = services_ready()
                if ready:
                    print("=== TEMPLATE READY — You can now upload your Character LoRA and open ComfyUI ===", flush=True)
            time.sleep(0.2)
        return 0
    finally:
        stop_groups(signal.SIGTERM)
        deadline = time.monotonic() + 8
        for process in services.values():
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                break
        stop_groups(signal.SIGKILL)
        for process in services.values():
            process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
