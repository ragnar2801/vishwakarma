"""Download only the required official Hunyuan3D Paint 2.0 files and verify them."""

import hashlib
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen
from concurrent.futures import ThreadPoolExecutor

from download_file import download

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://huggingface.co/tencent/Hunyuan3D-2"


def main():
    with urlopen(BASE.replace("/tencent/", "/api/models/tencent/") + "?blobs=true", timeout=30) as response:
        metadata = json.load(response)
    files = [entry for entry in metadata["siblings"] if entry["rfilename"].startswith("hunyuan3d-paint-v2-0/")]
    names = {entry["rfilename"] for entry in files}
    files = [entry for entry in files if not (
        entry["rfilename"].endswith("diffusion_pytorch_model.bin")
        and entry["rfilename"].removesuffix(".bin") + ".safetensors" in names
    ) and not entry["rfilename"].endswith(".gitattributes")]
    report = {"repository": "tencent/Hunyuan3D-2", "revision": metadata["sha"], "files": files}
    (ROOT / "texture-model-metadata.json").write_text(json.dumps(report, indent=2))

    def fetch(entry):
        name = entry["rfilename"]
        destination = ROOT / "ComfyUI/models/diffusers" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() and destination.stat().st_size == entry["size"]:
            pass
        else:
            url = f"{BASE}/resolve/{metadata['sha']}/{quote(name)}?localsetup=texture"
            if entry["size"] > 32 * 1024 * 1024:
                download(url, destination)
            else:
                with urlopen(url, timeout=60) as response, destination.open("wb") as target:
                    while block := response.read(1024 * 1024):
                        target.write(block)
        if destination.stat().st_size != entry["size"]:
            raise RuntimeError(f"Size mismatch: {name}")
        if "lfs" in entry:
            with destination.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
            if digest != entry["lfs"]["sha256"]:
                raise RuntimeError(f"Checksum mismatch: {name}")
        print(f"Verified {name} ({entry['size']:,} bytes)", flush=True)

    with ThreadPoolExecutor(max_workers=3) as executor:
        list(executor.map(fetch, files))
    report["verified"] = True
    (ROOT / "texture-model-metadata.json").write_text(json.dumps(report, indent=2))
    print("Hunyuan3D Paint 2.0 download complete", flush=True)


if __name__ == "__main__":
    main()
