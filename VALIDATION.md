# Validation

The build accepts a checkout without `.gitattributes` when the workflow checksum matches. Keep the bundled `.gitattributes` in the repository to prevent Git from changing the workflow's line endings. The checksum still rejects any change to the workflow.

- The workflow inside this package is byte-for-byte identical to the uploaded JSON. SHA-256 `b848f0122a8d9cbd7ecf31d56e8ef13194f8c8ced6fa3a9a6f6d95339231236e`.
- The project validator checks Docker build inputs, all five supplied Civitai URLs, all four exact Hugging Face model destinations, and Python syntax. The build runs this validator and checks the startup shell syntax before compiling the container.
- Local fixture tests exercised resume, cache reuse, partial transfer retention after failure, range rejection, corrupt-file and checksum rejection, and service readiness with missing-node detection. The model transfers and HTTP service responses were simulated. Safetensors verification used the actual library.
- Both selected encoders, the Qwen Image VAE, and the selected PiD decoder were found at exact Hugging Face filenames with published hashes. The five Civitai URLs were included verbatim. Authenticated downloads were unavailable in this environment.
- The original graph still selects `BSS_DesireX4_Amateur_INT8_ConvRot.safetensors`. There is no verified direct URL for that original selection in this package. The supplied download is configured as `DesireX3_INT8_ConvRot.safetensors` and must be selected manually.
- The Linux container image, rgthree installation, GHCR publication, RunPod startup, and GPU generation are pending. This workspace has no Docker engine or RunPod credentials.
