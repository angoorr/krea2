"""Validate the build inputs and byte-for-byte preservation of the workflow."""

import hashlib
import json
from pathlib import Path
import re


root = Path(__file__).resolve().parents[1]
dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
for source in re.findall(r"^COPY (?!.*--from=)(?:--\S+ )?(\S+)\s", dockerfile, re.MULTILINE):
    assert (root / source).is_file(), f"Missing Docker COPY source: {source}"

original = (root / "workflows/Original.json").read_bytes()
expected_sha256 = "b848f0122a8d9cbd7ecf31d56e8ef13194f8c8ced6fa3a9a6f6d95339231236e"
if hashlib.sha256(original).hexdigest() != expected_sha256:
    raise SystemExit(
        "workflows/Original.json differs from the uploaded workflow. "
        "Restore the original bytes and add 'workflows/Original.json -text' "
        "to the repository's .gitattributes before committing."
    )
assert "COPY workflows/Original.json " in dockerfile
assert not (root / "start.sh").read_bytes().count(b"\r")
print("PASS: workflow bytes, Docker build inputs, and shell line endings")

workflow = json.loads(original)
manifest = json.loads((root / "manifest/assets.json").read_bytes())
assets = manifest["downloads"]
assert len(assets) == len({asset["destination"] for asset in assets}) == 9
assert {asset["url"] for asset in assets if "sha256" not in asset} == {
    "https://civitai.red/api/download/models/3411639?fileId=3303945",
    "https://civitai.com/api/download/models/3075606?fileId=2954661",
    "https://civitai.red/api/download/models/3371956?fileId=3263556",
    "https://civitai.red/api/download/models/3470538?fileId=3374662",
    "https://civitai.red/api/download/models/3431552?fileId=3327545",
}
destinations = {asset["destination"] for asset in assets}
assert sum(path.startswith("loras/") for path in destinations) == 4
assert "diffusion_models/DesireX3_INT8_ConvRot.safetensors" in destinations
categories = {"CLIPLoader": "text_encoders", "VAELoader": "vae", "UNETLoader": "diffusion_models"}
exact_selections = set()
for node in workflow["nodes"]:
    if node["type"] not in categories:
        continue
    name = node["widgets_values"][0]
    if name not in {*manifest["builtin"], manifest["original_checkpoint_selection"]}:
        exact_selections.add(f'{categories[node["type"]]}/{name}')
assert exact_selections == {asset["destination"] for asset in assets if "sha256" in asset}
for asset in assets:
    if "sha256" in asset:
        assert re.fullmatch("[0-9a-f]{64}", asset["sha256"])
        assert asset["url"].startswith("https://huggingface.co/")
        assert asset["url"].endswith("/" + Path(asset["destination"]).name)

for source in re.findall(r"--mount=type=bind,source=([^, ]+)", dockerfile):
    assert (root / source).is_file(), f"Missing Docker mount source: {source}"
for script in (root / "scripts").glob("*.py"):
    compile(script.read_bytes(), str(script), "exec")
print("PASS: all five supplied links, all four exact workflow file destinations, and Python syntax")
