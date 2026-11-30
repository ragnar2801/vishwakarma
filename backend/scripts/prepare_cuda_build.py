"""Prepare project-local NVIDIA compiler components for the Turing rasterizer build."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://developer.download.nvidia.com/compute/cuda/redist/"


def prepare(item):
    name, metadata = item
    archive = ROOT / "downloads" / Path(metadata["relative_path"]).name
    archive.parent.mkdir(exist_ok=True)
    if not archive.exists() or archive.stat().st_size != int(metadata["size"]):
        with urlopen(BASE + metadata["relative_path"], timeout=60) as source, archive.open("wb") as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != metadata["sha256"]:
            raise RuntimeError(f"NVIDIA archive checksum mismatch: {name}")
    root = ROOT / ".build-tools/cuda-12.8"
    root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        prefix = bundle.namelist()[0].split("/")[0] + "/"
        for member in bundle.infolist():
            relative = member.filename.removeprefix(prefix)
            if not relative or member.is_dir():
                continue
            destination = root / relative
            if not destination.resolve().is_relative_to(root.resolve()):
                raise RuntimeError("Unexpected archive path")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(member) as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target)
    print(f"Prepared {name}", flush=True)


if __name__ == "__main__":
    components = json.loads((ROOT / "cuda-build-components.json").read_text())
    with ThreadPoolExecutor(max_workers=3) as executor:
        list(executor.map(prepare, components.items()))
