"""Run the configured image-to-3D workflow through the local ComfyUI server."""

import argparse
import json
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def request(path, payload=None, timeout=30):
    data = None if payload is None else json.dumps(payload).encode()
    req = Request("http://127.0.0.1:8188" + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(error.read().decode()) from error


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="hunyuan-demo.png", help="An image filename inside ComfyUI/input")
    parser.add_argument("--workflow", default="Hunyuan3D-2070Super", help="Workflow filename stem in workflows/")
    parser.add_argument("--steps", type=int)
    parser.add_argument("--resolution", type=int)
    parser.add_argument("--prompt-id", help="Resume monitoring an already queued generation")
    args = parser.parse_args()
    prompt = json.loads((ROOT / "workflows" / f"{args.workflow}-api.json").read_text())
    prompt["1"]["inputs"]["image"] = args.image
    if args.steps is not None:
        target = "7" if "Texture" in args.workflow else "4"
        prompt[target]["inputs"]["steps"] = args.steps
    if args.resolution is not None:
        prompt["5"]["inputs"]["octree_resolution"] = args.resolution
    if args.prompt_id:
        id = args.prompt_id
    else:
        result = request("/prompt", {"prompt": prompt, "client_id": "local-hunyuan-cli"})
        if result.get("node_errors"):
            raise RuntimeError(json.dumps(result["node_errors"], indent=2))
        id = result["prompt_id"]
    print(f"Queued {id}", flush=True)
    started = time.monotonic()
    connection_failures = 0
    while True:
        try:
            history = request("/history/" + id, timeout=10)
            connection_failures = 0
        except (TimeoutError, URLError):
            connection_failures += 1
            if connection_failures >= 30:
                raise
            if connection_failures == 1:
                print("Waiting for the server during model loading or UV preparation...", flush=True)
            time.sleep(3)
            continue
        if id in history:
            item = history[id]
            directory = ROOT / "verification"
            directory.mkdir(exist_ok=True)
            (directory / "last-run.json").write_text(json.dumps(item, indent=2))
            (directory / f"{args.workflow}-run.json").write_text(json.dumps(item, indent=2))
            status = item["status"]
            print(json.dumps({"status": status, "outputs": item.get("outputs"), "elapsed_seconds": round(time.monotonic() - started, 1)}, indent=2), flush=True)
            if status.get("status_str") != "success":
                raise SystemExit(1)
            break
        time.sleep(3)
