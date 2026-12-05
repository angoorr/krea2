"""Install verified models before starting ComfyUI."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
from urllib.parse import unquote, urlsplit

from safetensors import SafetensorError, safe_open


log_lock = threading.Lock()


def log(message):
    with log_lock:
        print(message, flush=True)


def bytes_written(path):
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


@contextmanager
def transfer_progress(name, path, interval=5):
    done = threading.Event()
    start = time.monotonic()
    initial = bytes_written(path)

    def report():
        previous, last = initial, start
        while not done.wait(interval):
            now = time.monotonic()
            total = bytes_written(path)
            speed = max(0, total - previous) / (now - last) / 1e6
            log(f"{name}: {total / 1e6:.1f} MB on disk, {speed:.1f} MB/s, {now - start:.0f}s elapsed")
            previous, last = total, now

    worker = threading.Thread(target=report, daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join()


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


def character_asset(env):
    url = env.get("CHARACTER_LORA_URL", "").strip()
    if not url:
        return None
    source = urlsplit(url)
    if source.scheme != "https" or not source.hostname or source.username or source.password or source.fragment:
        raise SystemExit("CHARACTER_LORA_URL must be a direct HTTPS file URL.")
    name = env.get("CHARACTER_LORA_FILENAME") or unquote(source.path.rsplit("/", 1)[-1])
    if not re.fullmatch(r"[\w-][\w .-]{0,180}\.safetensors", name):
        raise SystemExit("Set CHARACTER_LORA_FILENAME to a plain .safetensors filename.")
    digest = env.get("CHARACTER_LORA_SHA256", "").strip().lower()
    if digest and not re.fullmatch("[0-9a-f]{64}", digest):
        raise SystemExit("CHARACTER_LORA_SHA256 must contain 64 hex digits.")
    return {"destination": f"loras/character/{name}", "url": url, "sha256": digest, "character": True}


def install(asset, model_root, token, transfer_limit, mirror="", hf_token="", streams=3):
    destination = model_root / asset["destination"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(".part")
    digest = asset.get("sha256")
    url = asset["url"]
    civitai = url.startswith(("https://civitai.com/", "https://civitai.red/"))
    auth = token if civitai else ""
    character = asset.get("character", False)
    if character:
        streams = 2
        if url.startswith("https://huggingface.co/"):
            auth = hf_token
            if auth and not re.fullmatch(r"[A-Za-z0-9_]+", auth):
                raise RuntimeError("Set HF_TOKEN to a resolved Hugging Face read token.")
    if civitai and mirror and not character:
        url = f"https://huggingface.co/{mirror}/resolve/main/{asset['destination']}"
        auth = hf_token

    with destination.with_suffix(".lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (not character or digest) and check_file(destination, digest):
            log(f"Cached and verified {destination.name}")
            return
        if character:
            # The URL may point to a new revision with the same filename.
            partial = destination.with_suffix(f".{digest or 'fresh'}.part")
            if not digest:
                partial.unlink(missing_ok=True)
        else:
            destination.unlink(missing_ok=True)
        if check_file(partial, digest):
            partial.replace(destination)
            log(f"Recovered verified {destination.name}")
            return

        command = [
            "curl", "--disable", "--globoff", "--fail", "--location", "--silent", "--show-error",
            "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "20",
            "--speed-time", "30", "--speed-limit", "16384", "--max-time", str(transfer_limit),
            "--retry", "2", "--retry-connrefused", "--retry-max-time", str(transfer_limit),
            "--output", str(partial),
            "--write-out", f"{destination.name}: downloaded %{{size_download}} bytes in %{{time_total}} s at %{{speed_download}} bytes/s\\n",
        ]
        headers = ""
        if auth:
            command.extend(["--config", "-"])
            headers = f'header = "Authorization: Bearer {auth}"\n'
        log(f"Downloading {destination.name}")
        ranged = False
        category = asset["destination"].split("/", 1)[0]
        if streams > 1 and not partial.exists() and category in {"loras", "diffusion_models", "text_encoders", "vae"}:
            from range_download import download
            alternate = None
            base = os.environ.get("HF_RANGE_MIRROR_BASE", "").rstrip("/")
            if not character and base.startswith("https://") and digest and url.startswith("https://huggingface.co/"):
                alternate = f"{base}/{asset['destination']}"
            minimum = 2 if character else (64 if category in {"vae", "loras"} else 256) * 1024**2
            if category == "loras":
                streams = 2
            ranged = download(url, auth, partial, digest, streams, transfer_limit, log,
                              minimum=minimum, alternate_url=alternate)
        status = 0
        if not ranged:
            with transfer_progress(destination.name, partial):
                status = subprocess.run(
                    [*command, "--continue-at", "-", url], input=headers, text=True, check=False
                ).returncode
                if status in (18, 56, 92):
                    log(f"Connection interrupted for {destination.name} (curl {status}); resuming once.")
                    status = subprocess.run(
                        [*command, "--continue-at", "-", url], input=headers, text=True, check=False
                    ).returncode
                if status == 33:
                    log(f"Server rejected resume for {destination.name}. Starting a fresh transfer.")
                    partial.unlink(missing_ok=True)
                    status = subprocess.run([*command, url], input=headers, text=True, check=False).returncode
        if status:
            raise RuntimeError(f"{destination.name}: curl exited with {status}. Any partial file was retained.")
        log(f"Verifying {destination.name}")
        if not check_file(partial, digest):
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"{destination.name}: downloaded file failed integrity checks.")
        partial.replace(destination)
        log(f"Installed and verified {destination.name}")


def main():
    token = os.environ.pop("CIVITAI_TOKEN", "")
    mirror = os.environ.get("HF_MODEL_MIRROR", "")
    hf_token = os.environ.pop("HF_TOKEN", "")
    if mirror and not re.fullmatch(r"[\w-]+/[\w.-]+", mirror):
        raise SystemExit("HF_MODEL_MIRROR must be owner/repo.")
    if mirror and not re.fullmatch(r"[A-Za-z0-9_]+", hf_token):
        raise SystemExit("Set HF_TOKEN to a read token for the private mirror.")
    if token and not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", token):
        raise SystemExit("CIVITAI_TOKEN must be a resolved Civitai token.")
    workers = int(os.environ.get("MODEL_DOWNLOAD_WORKERS", "9"))
    streams = int(os.environ.get("MODEL_STREAMS_PER_LARGE_FILE", "3"))
    if not 1 <= streams <= 4:
        raise SystemExit("MODEL_STREAMS_PER_LARGE_FILE must be 1–4.")
    timeout = int(os.environ.get("MODEL_TRANSFER_TIMEOUT", "3600"))
    if not 1 <= workers <= 9 or timeout < 60:
        raise SystemExit("Set MODEL_DOWNLOAD_WORKERS to 1–9 and MODEL_TRANSFER_TIMEOUT to at least 60 seconds.")
    root = Path(os.environ["COMFYUI_ROOT"])
    model_root = root / "models"
    (model_root / "loras" / "character").mkdir(parents=True, exist_ok=True)
    manifest = json.loads(Path("/usr/local/share/runpod/assets.json").read_text())
    failures = []
    character = character_asset(os.environ)
    with ThreadPoolExecutor(max_workers=workers + int(character is not None)) as pool:
        futures = [pool.submit(install, asset, model_root, token, timeout, mirror, hf_token, streams) for asset in manifest["downloads"]]
        if character:
            futures.append(pool.submit(install, character, model_root, token, timeout, "", hf_token, 2))
        for future in as_completed(futures):
            try:
                future.result()
            except (RuntimeError, OSError) as error:
                print(f"Model setup failed: {error}", flush=True)
                failures.append(error)
    if failures:
        raise SystemExit(f"{len(failures)} model download(s) failed. Review the messages above.")
    log(f"All {len(futures)} configured model files passed integrity checks.")


if __name__ == "__main__":
    main()
