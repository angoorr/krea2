"""Compare the two published linux/amd64 manifests without fetching the image layers."""
import json
import os
import subprocess
import sys
from pathlib import Path


def inspect(reference):
    raw = subprocess.check_output(["docker", "buildx", "imagetools", "inspect", "--raw", reference])
    return json.loads(raw)


def sizes(repository, digest):
    manifest = inspect(f"{repository}@{digest}")
    if "manifests" in manifest:
        child = next(item for item in manifest["manifests"]
                     if item["platform"]["architecture"] == "amd64" and item["platform"]["os"] == "linux")
        manifest = inspect(f"{repository}@{child['digest']}")
    layers = [item["size"] for item in manifest["layers"]]
    return sum(layers), max(layers)


repo, revised = sys.argv[1:]
old = sizes(repo, "sha256:ca807f970bdb17daaad9d93e5d8b0b5cb825f6aa54497a4375098d004285f059")
new = sizes(repo, revised)
rows = ["### RunPod image transfer comparison", "", "| Compressed MiB | Deployed Dec 3 | New image |",
        "|---|---:|---:|"]
for name, previous, current in zip(("All layers", "Largest layer"), old, new):
    rows.append(f"| {name} | {previous / 2**20:.1f} | {current / 2**20:.1f} |")
report = "\n".join(rows) + "\n"
print(report)
with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
    summary.write(report)
if new[0] >= old[0] or new[1] >= old[1]:
    raise SystemExit("Image size target missed. Inspect the layer report before deploying.")
