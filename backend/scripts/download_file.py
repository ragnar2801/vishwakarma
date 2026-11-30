"""Download a large public artifact in resumable, bounded HTTP ranges."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import re
import time
from urllib.request import Request, urlopen


def download(url, output, workers=4):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(Request(url, headers={"Range": "bytes=0-0"}), timeout=30) as response:
        match = re.fullmatch(r"bytes 0-0/(\d+)", response.headers.get("Content-Range", ""))
        if not match:
            raise RuntimeError("Server did not honor the size probe's byte range.")
        total = int(match[1])
    chunk_size = 16 * 1024 * 1024
    chunks = (total + chunk_size - 1) // chunk_size
    parts = output.with_name(output.name + ".parts")
    parts.mkdir(exist_ok=True)

    def fetch(index):
        start = index * chunk_size
        end = min(total, start + chunk_size) - 1
        part = parts / f"{index:05}.part"
        if part.exists() and part.stat().st_size == end - start + 1:
            return index
        for attempt in range(5):
            try:
                request = Request(url, headers={"Range": f"bytes={start}-{end}"})
                with urlopen(request, timeout=45) as response:
                    expected = f"bytes {start}-{end}/{total}"
                    if response.status != 206 or response.headers.get("Content-Range") != expected:
                        raise RuntimeError("Server returned an unexpected byte range.")
                    with part.open("wb") as target:
                        while block := response.read(1024 * 1024):
                            target.write(block)
                if part.stat().st_size != end - start + 1:
                    raise RuntimeError("Incomplete byte range.")
                return index
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)

    print(f"Downloading {total:,} bytes in {chunks} ranges", flush=True)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(fetch, index) for index in range(chunks)]
        for done, future in enumerate(as_completed(futures), 1):
            future.result()
            if done % 8 == 0 or done == chunks:
                print(f"Ranges: {done}/{chunks}", flush=True)
    temporary = output.with_name(output.name + ".assembling")
    with temporary.open("wb") as target:
        for index in range(chunks):
            with (parts / f"{index:05}.part").open("rb") as source:
                while block := source.read(4 * 1024 * 1024):
                    target.write(block)
    if temporary.stat().st_size != total:
        raise RuntimeError("Assembled file size does not match the server.")
    os.replace(temporary, output)
    print(f"Saved {output}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    download(args.url, args.output, args.workers)
