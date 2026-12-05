# DesireX3 / Krea2 / PiD on RunPod

## 1. Template configuration

| RunPod field | Setting |
| --- | --- |
| Template type | GPU Pod, Linux x86-64 |
| Container image | `ghcr.io/<your-lowercase-github-owner>/runpod-comfyui-desirex3-pid:sha-<full-commit-sha>` from the successful build |
| Container start command | Leave blank to use the image entrypoint |
| Container disk | 100 GB starting allocation |
| Volume disk | 0 GB |
| Network Volume | None |
| HTTP ports | 8188 ComfyUI, 8888 JupyterLab |
| TCP ports | Leave blank. This image runs ComfyUI and JupyterLab. Use JupyterLab Terminal for shell access. |
| Environment variables | Use the Pod's `JUPYTER_PASSWORD` for RunPod Connect on port 8888. The launcher passes it to Jupyter as its token. Older installations can still use `JUPYTER_TOKEN` alone for manual login. Set `CIVITAI_TOKEN` as a RunPod secret for authenticated downloads. |
| GPU | Use a host with CUDA 13.0 driver support. Start with a 48 GB Ampere/Ada GPU such as RTX A6000 or L40S. A 24 GB RTX 4090 is a trial tier. VRAM for the original 2048 Ãƒâ€” 3584 graph has yet to be measured. |

The image uses NVIDIA CUDA 13.0, PyTorch 2.9.1 and an isolated JupyterLab 4.6.5 environment. The container disk is temporary. Download your work and outputs before stopping or terminating the Pod. JupyterLab is token-protected. Restrict access to the ComfyUI connection URL, which serves a UI without its own login. [RunPod storage documentation](https://docs.runpod.io/pods/storage/types)

## 2. Startup

The complete [start.sh](start.sh) invokes [setup_models.py](scripts/setup_models.py). The image entrypoint starts JupyterLab and runs model setup automatically. It verifies cached files, resumes partial transfers when the same container disk is available, and installs finished files atomically. The inside-Pod ready message checks both homepages, authenticated Lab HTML, and the required ComfyUI nodes. The public Connect routes must also work to meet the ten-minute target. The CPU browser test runs during the image build only.

All nine files can start together. Remove an old MODEL_DOWNLOAD_WORKERS override or set it to 9. Values 1 through 9 are supported. Active transfers report bytes on disk and the last five seconds' average throughput, including zero progress. MODEL_TRANSFER_TIMEOUT sets the curl attempt timeout in seconds (default 3600). A low-speed timeout triggers after 30 seconds below 16 KiB/s. Connection retries keep partial files when possible.

ComfyUI, JupyterLab and the installer start concurrently. Wait for TEMPLATE READY before selecting models. Refresh the UI if you opened it before verification finished. Local readiness requires successful model setup. The image includes no model weights and all new transfers use the container disk.

The build requests gzip level 9 for newly emitted layers and preserves reusable base layers. Before renting a GPU, open the Actions job summary. For the angoorr repository it compares the published linux/amd64 manifest with the fd8a6545 deployment in logs (17). Both total compressed bytes and layer count must fall before the job passes. Use the new immutable sha- tag only after green CI.

To use a second image registry, create a Docker Hub repository you control. In GitHub Settings → Secrets and variables → Actions, set variable DOCKERHUB_IMAGE to your lowercase namespace/repository and add secrets DOCKERHUB_USERNAME and DOCKERHUB_TOKEN with push access to the destination. After a successful build and mirror step, use docker.io/<namespace>/<repository>:sha-<full-commit-sha> in RunPod. For private images also configure RunPod registry read credentials. Without the variable, only GHCR is used. This mirror serves the Docker image, independently of the optional Civitai model mirror.

MODEL_STREAMS_PER_LARGE_FILE defaults to 3 (1 disables segmentation; maximum 4). The downloader requests disjoint byte ranges for fresh diffusion models and encoders of at least 256 MiB, and VAEs of at least 64 MiB. It checks Content-Range boundaries and a strong ETag or a configured SHA-256, writes directly into a staging file and verifies before publication. In-progress range speeds use actual received bytes. Existing ordinary partial transfers use resumable curl. If the provider rejects ranges, the downloader falls back to curl. A hard Pod stop during segmented download can require restarting that file. Small files already transfer concurrently. Increasing streams can hurt performance on a saturated connection. Start with the defaults.

See COLD-START.md for timing evidence and the ten-minute acceptance test.

## 3. Model manifest

[assets.json](manifest/assets.json) lists all nine downloads with their URLs and paths relative to `/opt/ComfyUI/models`.

- `diffusion_models/` contains DesireX3 INT8 ConvRot and the exact PiD v1.5 Qwen-Image 4-step BF16 decoder.
- `text_encoders/` contains the exact Huihui Qwen3-VL FP8-scaled and Gemma 2 ELM FP8-scaled encoders.
- `vae/` contains the exact Qwen Image VAE. PiD uses ComfyUI's built-in `pixel_space` VAE.
- `loras/` contains Lenovo Ultra Real Krea2, Casual Snapshot Realism Krea2, Natural Photography Krea2 by SeedraAI, and Krea2 Useful LoRA v5.

The four Hugging Face weights are checked against their published SHA-256 hashes. The five Civitai downloads use the exact supplied URLs and undergo Safetensors structure and payload-length checks. The Civitai endpoints could not be verified with a live download here.

To use your private Hugging Face mirror for the five Civitai assets, set HF_MODEL_MIRROR to owner/repository and HF_TOKEN to a scoped read token. Match the five destination paths in assets.json exactly. Leave HF_MODEL_MIRROR unset to use the original providers.

## 4. Custom nodes

The Docker build installs rgthree-comfy Registry version `1.0.2610300006` for Power Lora Loader, including its requirements file if present. ComfyUI `v0.38.0` supplies native Krea2 and PiD support. [ComfyUI release](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.38.0)

A small bundled HTTP handler serves a static landing page for cross-site browser navigation to the ComfyUI homepage. Other requests follow the standard ComfyUI handlers. JupyterLab uses a separate entry handler for GET and HEAD on its root path.

## 5. Deploy and open

1. Extract the ZIP. Put the contents of its top-level folder in the root of a GitHub repository, including the hidden `.github` folder. A push to `main` or a manual run of **Build and publish RunPod ComfyUI image** builds and publishes the container to GHCR. Use RunPod registry credentials for a private GHCR image.
2. After the build succeeds, select the newly published sha- tag in your RunPod GPU template using the settings above and launch the Pod. Watch the logs for **TEMPLATE READY**.
3. Open JupyterLab on 8888. Its entry page opens /lab. If prompted, enter the Pod's JUPYTER_PASSWORD. For a private character LoRA, upload it to `models/loras/character/`.
4. Open ComfyUI on 8188. If Connect displays an Open ComfyUI link, click it once. Load **BSSxPiD-Fast-HighRes-ComfyUI** from your workflows. You can also drag the ZIP's `workflows/Original.json` into ComfyUI.
5. In the first **Load Diffusion Model** node, choose `DesireX3_INT8_ConvRot.safetensors`. Add or enable the LoRAs you want in Power Lora Loader, then queue the workflow.

## 6. Original workflow and validation

The embedded workflow is byte-for-byte identical to the uploaded JSON. Its initial first-stage selection is `BSS_DesireX4_Amateur_INT8_ConvRot.safetensors`. The package provisions the requested DesireX3 and neither installs nor aliases an X4 file. Choose the installed checkpoint before generation. The supplied LoRAs are available for manual activation.

[Validation results](VALIDATION.md)

Large segmented downloads reconnect slow ranges from their last written byte after a 25-second sample below 2 MB/s per range, with at most two reconnects. Optionally set HF_RANGE_MIRROR_BASE to an independent HTTPS object-store prefix serving the exact hash-pinned files at their manifest destination paths (such as text_encoders/filename). The mirror must allow GET byte ranges without Hugging Face credentials. The first range retry tries the mirror and the last uses the original source. Final SHA-256 verification remains required.

## Optional character LoRA

Set CHARACTER_LORA_URL to a direct HTTPS download URL to install one additional model in models/loras/character/. Leave it unset for the original nine files. For a private Hugging Face model repository, use https://huggingface.co/OWNER/REPO/resolve/REVISION/filename.safetensors and set HF_TOKEN to your own read-only RunPod secret. Prefer a commit SHA for a permanent revision. A direct presigned storage URL also works while valid. Put signed URLs in a Pod secret. Each friend should supply their own credentials at deployment.

CHARACTER_LORA_FILENAME is optional for links ending in a plain .safetensors filename and required for opaque download URLs. CHARACTER_LORA_SHA256 is optional and recommended. With a digest, cached copies and the downloaded file must match it. Without one, the installer fetches a fresh copy and validates its Safetensors structure. The character uses an additional worker with two parallel byte ranges on fresh downloads. A host that declines ranges, or lacks a strong ETag when no digest is configured, uses the single-stream fallback. Successful installation atomically publishes one file. Select character/filename.safetensors in Power LoRA Loader.

The optional character requires only its direct URL plus credentials for private storage. On a range-capable source with a strong ETag, two connections work without CHARACTER_LORA_SHA256. Without a user-provided checksum, fresh downloads still undergo Safetensors validation; restarts fetch a fresh character copy. Fixed LoRAs of at least 64 MiB also try two concurrent ranges when MODEL_STREAMS_PER_LARGE_FILE exceeds 1. Providers without a strong ETag or expected digest use the single-stream fallback.
