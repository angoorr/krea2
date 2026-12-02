"""Install verified models before starting ComfyUI."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from safetensors import SafetensorError, safe_open


def check_file(path, digest):
    try:
        with safe_open(str(path), framework="np") as model:
            if not model.keys():
                return False
        if digest:
            with path.open("rb") as stream:
                checksum = hashlib.sha256()
                for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                    checksum.update(block)
                return checksum.hexdigest() == digest
    except (OSError, SafetensorError):
        return False
    return True


def install(asset, model_root, token, transfer_limit, mirror="", hf_token=""):
    destination = model_root / asset["destination"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(".part")
    digest = asset.get("sha256")
    url = asset["url"]
    civitai = url.startswith(("https://civitai.com/", "https://civitai.red/"))
    auth = token if civitai else ""
    if civitai and mirror:
        url = f"https://huggingface.co/{mirror}/resolve/main/{asset['destination']}"
        auth = hf_token

    with destination.with_suffix(".lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if check_file(destination, digest):
            print(f"Cached and verified {destination.name}", flush=True)
            return
        destination.unlink(missing_ok=True)
        if check_file(partial, digest):
            partial.replace(destination)
            print(f"Recovered verified {destination.name}", flush=True)
            return

        command = [
            "curl", "--disable", "--fail", "--location", "--silent", "--show-error",
            "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "20",
            "--speed-time", "90", "--speed-limit", "16384", "--max-time", str(transfer_limit),
            "--retry", "2", "--retry-connrefused", "--retry-max-time", str(transfer_limit),
            "--output", str(partial),
            "--write-out", f"{destination.name}: downloaded %{{size_download}} bytes in %{{time_total}} s at %{{speed_download}} bytes/s\\n",
        ]
        headers = ""
        if auth:
            command.extend(["--config", "-"])
            headers = f'header = "Authorization: Bearer {auth}"\n'
        print(f"Downloading {destination.name}", flush=True)
        status = subprocess.run(
            [*command, "--continue-at", "-", url], input=headers, text=True, check=False
        ).returncode
        if status == 33:
            print(f"Server rejected resume for {destination.name}. Starting a fresh transfer.", flush=True)
            partial.unlink(missing_ok=True)
            status = subprocess.run([*command, url], input=headers, text=True, check=False).returncode
        if status:
            raise RuntimeError(f"{destination.name}: curl exited with {status}. Any partial file was retained.")
        if not check_file(partial, digest):
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"{destination.name}: downloaded file failed integrity checks.")
        partial.replace(destination)
        print(f"Installed and verified {destination.name}", flush=True)


def main():
    import torch
    from triton.runtime.driver import driver

    if not torch.cuda.is_available():
        raise SystemExit("ComfyUI requires a visible CUDA GPU.")
    print(f"PyTorch {torch.__version__}, GPU {driver.active.get_current_target()}", flush=True)
    token = os.environ.pop("CIVITAI_TOKEN", "")
    mirror = os.environ.get("HF_MODEL_MIRROR", "")
    hf_token = os.environ.pop("HF_TOKEN", "")
    if mirror and not re.fullmatch(r"[\w-]+/[\w.-]+", mirror):
        raise SystemExit("HF_MODEL_MIRROR must be owner/repo.")
    if mirror and not re.fullmatch(r"[A-Za-z0-9_]+", hf_token):
        raise SystemExit("Set HF_TOKEN to a read token for the private mirror.")
    if token and not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", token):
        raise SystemExit("CIVITAI_TOKEN must be a resolved Civitai token.")
    workers = int(os.environ.get("MODEL_DOWNLOAD_WORKERS", "4"))
    timeout = int(os.environ.get("MODEL_TRANSFER_TIMEOUT", "3600"))
    if not 1 <= workers <= 6 or timeout < 60:
        raise SystemExit("Set MODEL_DOWNLOAD_WORKERS to 1–6 and MODEL_TRANSFER_TIMEOUT to at least 60 seconds.")
    root = Path(os.environ["COMFYUI_ROOT"])
    model_root = root / "models"
    (model_root / "loras" / "character").mkdir(parents=True, exist_ok=True)
    manifest = json.loads(Path("/usr/local/share/runpod/assets.json").read_text())
    failures = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(install, asset, model_root, token, timeout, mirror, hf_token) for asset in manifest["downloads"]]
        for future in futures:
            try:
                future.result()
            except (RuntimeError, OSError) as error:
                print(f"Model setup failed: {error}", flush=True)
                failures.append(error)
    if failures:
        raise SystemExit(f"{len(failures)} model download(s) failed. Review the messages above.")
    print("All nine configured model files passed integrity checks. Starting ComfyUI.", flush=True)
    os.chdir(root)
    os.execvp("python", ["python", "main.py", "--listen", "0.0.0.0", "--port", "8188"])


if __name__ == "__main__":
    main()
