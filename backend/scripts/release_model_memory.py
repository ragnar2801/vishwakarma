"""Release cached models between the geometry and texture stages."""

import json
from urllib.request import Request, urlopen

queue = json.load(urlopen("http://127.0.0.1:8188/queue", timeout=10))
if queue.get("queue_running") or queue.get("queue_pending"):
    raise SystemExit("Wait for the current generation to finish before releasing models.")
request = Request("http://127.0.0.1:8188/free", data=json.dumps({"unload_models": True, "free_memory": True}).encode(), headers={"Content-Type": "application/json"})
with urlopen(request, timeout=10) as response:
    print("Released cached models. Your saved GLB files are unchanged.")
