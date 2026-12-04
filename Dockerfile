# syntax=docker/dockerfile:1.7
# CUDA 13.0 runtime; PyTorch is pinned to a CUDA 13.0 wheel below.
FROM scratch AS package
COPY scripts/start_services.py /usr/local/bin/start-services.py
COPY scripts/jupyter_entry.py /opt/jupyter/lib/python3.12/site-packages/jupyter_entry.py
COPY scripts/comfy_entry.py /opt/ComfyUI/custom_nodes/runpod_connect_entry.py
COPY workflows/Original.json /opt/ComfyUI/user/default/workflows/BSSxPiD-Fast-HighRes-ComfyUI.json
COPY manifest/assets.json /usr/local/share/runpod/assets.json
COPY scripts/setup_models.py /usr/local/bin/setup-models.py
COPY --chmod=755 start.sh /usr/local/bin/start.sh
COPY scripts/range_download.py /usr/local/bin/range_download.py

FROM nvidia/cuda:13.0.3-base-ubuntu24.04 AS system

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    COMFYUI_ROOT=/opt/ComfyUI \
    VIRTUAL_ENV=/opt/venv \
    CC=/usr/bin/gcc \
    CXX=/usr/bin/g++ \
    PATH=/opt/venv/bin:$PATH \
    PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

ARG COMFYUI_REF=v0.38.0
ARG RGTREE_VERSION=1.0.2610300006
ARG TORCH_VERSION=2.9.1
ARG TORCHVISION_VERSION=0.24.1

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git unzip python3 python3-venv python3-pip \
      build-essential gcc g++ python3-dev util-linux \
      libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/* \
    && printf 'int main(void) { return 0; }\n' > /tmp/compiler-smoke.c \
    && "$CC" /tmp/compiler-smoke.c -o /tmp/compiler-smoke-c \
    && "$CXX" -x c++ /tmp/compiler-smoke.c -o /tmp/compiler-smoke-cxx \
    && /tmp/compiler-smoke-c && /tmp/compiler-smoke-cxx \
    && rm /tmp/compiler-smoke.c /tmp/compiler-smoke-c /tmp/compiler-smoke-cxx \
    && python3 -m venv "${VIRTUAL_ENV}" \
    && "${VIRTUAL_ENV}/bin/python" -m pip install --upgrade pip setuptools wheel

FROM system AS wheels
RUN --mount=type=bind,source=scripts/split_runtime.py,target=/tmp/split_runtime.py \
    pip install --no-compile --index-url https://download.pytorch.org/whl/cu130 \
      "torch==${TORCH_VERSION}" "torchvision==${TORCHVISION_VERSION}" \
    && cd /opt/venv && find . -type f -print0 | sort -z | xargs -0 sha256sum > /runtime.SHA256 \
    && /usr/bin/python3 /tmp/split_runtime.py

FROM system AS runtime
COPY --from=wheels /opt/venv/ /opt/venv/
COPY --from=wheels /runtime-parts/0/ /opt/venv/
COPY --from=wheels /runtime-parts/1/ /opt/venv/
COPY --from=wheels /runtime-parts/2/ /opt/venv/
RUN --mount=type=bind,from=wheels,source=/runtime.SHA256,target=/tmp/runtime.SHA256 \
    cd /opt/venv && sha256sum --quiet -c /tmp/runtime.SHA256 \
    && python -c 'import torch, torchvision, triton; assert torch.version.cuda == "13.0"' && pip check

RUN git clone --depth 1 --branch "${COMFYUI_REF}" \
      https://github.com/Comfy-Org/ComfyUI.git "${COMFYUI_ROOT}" \
    && cd "${COMFYUI_ROOT}" \
    && rm -rf .git \
    && printf 'torch==%s\ntorchvision==%s\n' "${TORCH_VERSION}" "${TORCHVISION_VERSION}" > /tmp/torch-constraints.txt \
    && pip install -c /tmp/torch-constraints.txt -r requirements.txt \
    && pip check \
    && python -c 'import sysconfig; from pathlib import Path; from safetensors import safe_open; import torch, triton; assert torch.version.cuda == "13.0"; assert (Path(sysconfig.get_path("include")) / "Python.h").is_file()' \
    && rm /tmp/torch-constraints.txt

# Install the exact rgthree-comfy Registry version referenced by the workflow.
RUN mkdir -p "${COMFYUI_ROOT}/custom_nodes/rgthree-comfy" /tmp/rgthree \
    && curl --fail --location --retry 4 --retry-delay 3 \
      "https://cdn.comfy.org/rgthree/rgthree-comfy/${RGTREE_VERSION}/node.zip" \
      -o /tmp/rgthree/node.zip \
    && unzip -q /tmp/rgthree/node.zip -d /tmp/rgthree/unpacked \
    && if [ -f /tmp/rgthree/unpacked/pyproject.toml ]; then \
         cp -a /tmp/rgthree/unpacked/. "${COMFYUI_ROOT}/custom_nodes/rgthree-comfy/"; \
       else \
         first_dir="$(find /tmp/rgthree/unpacked -mindepth 1 -maxdepth 1 -type d | head -n1)"; \
         test -n "$first_dir"; \
         cp -a "$first_dir"/. "${COMFYUI_ROOT}/custom_nodes/rgthree-comfy/"; \
       fi \
    && grep -q "${RGTREE_VERSION}" "${COMFYUI_ROOT}/custom_nodes/rgthree-comfy/pyproject.toml" \
    && if [ -f "${COMFYUI_ROOT}/custom_nodes/rgthree-comfy/requirements.txt" ]; then \
         printf 'torch==%s\ntorchvision==%s\n' "${TORCH_VERSION}" "${TORCHVISION_VERSION}" > /tmp/torch-constraints.txt; \
         pip install -c /tmp/torch-constraints.txt -r "${COMFYUI_ROOT}/custom_nodes/rgthree-comfy/requirements.txt"; \
       fi \
    && pip check \
    && rm -f /tmp/torch-constraints.txt \
    && rm -rf /tmp/rgthree

# Exercise the installed Safetensors reader without a GPU or model download.
RUN python - <<'PY'
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from safetensors import SafetensorError, safe_open

header = b'{"probe":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'
data = struct.pack("<Q", len(header)) + header + bytes(4)
with TemporaryDirectory() as folder:
    sample = Path(folder) / "probe.safetensors"
    sample.write_bytes(data)
    with safe_open(str(sample), framework="np") as probe:
        assert probe.keys() == ["probe"]
    sample.write_bytes(data[:-1])
    try:
        with safe_open(str(sample), framework="np"):
            pass
    except SafetensorError:
        pass
    else:
        raise SystemExit("Safetensors accepted a truncated payload.")
PY

# Use an isolated environment so Jupyter dependencies cannot replace ComfyUI packages.
RUN python3 -m venv /opt/jupyter \
    && /opt/jupyter/bin/python -m pip install --no-compile "jupyterlab==4.6.5" "jupyter-server==2.21.1" \
    && /opt/jupyter/bin/python -m pip check \
    && /opt/jupyter/bin/jupyter-lab --version

COPY --from=package / /
RUN bash -n /usr/local/bin/start.sh

WORKDIR ${COMFYUI_ROOT}
EXPOSE 8188 8888
ENTRYPOINT ["/opt/venv/bin/python", "/usr/local/bin/start-services.py"]

FROM runtime AS checked
RUN --mount=type=bind,source=scripts/preflight.py,target=/tmp/preflight.py \
    --mount=type=tmpfs,target=/root \
    python /tmp/preflight.py && touch /tmp/browser-check-passed

FROM runtime
COPY --from=checked /tmp/browser-check-passed /usr/local/share/runpod/browser-check-passed
