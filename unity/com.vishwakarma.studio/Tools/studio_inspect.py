#!/usr/bin/env python3
"""
Vishwakarma Studio Headless Inspector CLI (Playwright + Chromium/WebGL)
=======================================================================
Launches any Unity WebGL build with `com.vishwakarma.studio` enabled (`?studio=1`),
drives `window.ModelStudio` to inspect one or more models/weapons/animation states,
captures multi-angle PNG screenshots or animation filmstrips, applies live JSON
overrides without rebuilding Unity, and prints/saves ground-truth numeric telemetry
(facing dots, floor clearance, hand-to-grip error, muzzle aim angle error, warnings).

Usage examples:
  # Inspect one model with weapon from multiple angles + telemetry:
  python3 studio_inspect.py --webgl-dir ./webgl --out ./qa \
    --model hero_soldier --weapon scifi_rifle --state Run \
    --presets front,threequarter,right,back,weapon

  # Batch-audit multiple models (comma-separated) and produce summary.json:
  python3 studio_inspect.py --webgl-dir ./webgl --out ./qa \
    --models hero_soldier,scout_drone,heavy_mech --state Run

  # Test a live override JSON on the running WebGL build without rebuilding:
  python3 studio_inspect.py --webgl-dir ./webgl --out ./qa \
    --model hero_soldier --weapon scifi_rifle --state Idle \
    --override-json '{"eulerOffset":{"x":0,"y":180,"z":0}}'
"""
import argparse
import base64
import http.server
import json
import os
import shutil
import sys
sys.dont_write_bytecode = True
import threading
import time
from playwright.sync_api import sync_playwright


class UnityWebGLHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, directory=None, **kwargs):
        super().__init__(*args, directory=directory, **kwargs)

    def end_headers(self):
        if self.path.endswith(".unityweb") or self.path.endswith(".gz"):
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def guess_type(self, path):
        if ".wasm" in path:
            return "application/wasm"
        if ".js" in path:
            return "application/javascript"
        if ".data" in path:
            return "application/octet-stream"
        return super().guess_type(path)

    def log_message(self, *args):
        pass


def find_chrome():
    for candidate in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if os.path.exists(candidate):
            return candidate
    return shutil.which("google-chrome") or shutil.which("chromium")


def start_static_server(webgl_dir):
    def handler_factory(*args, **kwargs):
        return UnityWebGLHandler(*args, directory=webgl_dir, **kwargs)

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_factory)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


def capture_png(cdp, out_path):
    res = cdp.send("Page.captureScreenshot", {"format": "png"})
    with open(out_path, "wb") as f:
        f.write(base64.b64decode(res["data"]))


def wait_for_studio_ready(page, timeout_sec=60.0):
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        ready = page.evaluate(
            "() => !!(window.ModelStudio && window.ModelStudio.isReady && window.ModelStudio.isReady())"
        )
        if ready:
            return True
        time.sleep(0.4)
    return False


def wait_for_telemetry_update(page, prev_ts, timeout_sec=10.0):
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        ts = page.evaluate("() => window.ModelStudio ? window.ModelStudio.getLastUpdateTs() : 0")
        if ts and ts > prev_ts:
            return page.evaluate("() => window.ModelStudio.getTelemetry()")
        time.sleep(0.25)
    return page.evaluate("() => window.ModelStudio ? window.ModelStudio.getTelemetry() : null")


def main():
    parser = argparse.ArgumentParser(description="Vishwakarma Unity WebGL Studio Headless Inspector")
    parser.add_argument("--webgl-dir", help="Local directory containing Unity WebGL index.html + Build/")
    parser.add_argument("--url", help="Already-hosted WebGL URL (alternative to --webgl-dir)")
    parser.add_argument("--out", required=True, help="Output directory for PNG screenshots & telemetry JSON")
    parser.add_argument("--model", help="Single model ID to inspect")
    parser.add_argument("--models", help="Comma-separated list of model IDs to batch inspect")
    parser.add_argument("--weapon", default="", help="Optional weapon ID to equip")
    parser.add_argument("--state", default="Run", help="Animation state (Idle, Walk, Run, Sprint, Attack, Hit, Reload, Death)")
    parser.add_argument("--ads", action="store_true", help="Enable Aim Down Sights")
    parser.add_argument("--firing", action="store_true", help="Enable firing stance")
    parser.add_argument("--presets", default="threequarter,front,right,back", help="Comma-separated camera presets")
    parser.add_argument("--filmstrip", type=int, default=0, help="If >0, capture N stepped frames of the active state")
    parser.add_argument("--step-frames", type=int, default=6, help="Animation frames to advance between filmstrip shots")
    parser.add_argument("--show-ui", action="store_true", help="Keep Studio UI panels visible in screenshots")
    parser.add_argument("--show-bones", action="store_true", help="Show skeleton bone chain overlay")
    parser.add_argument("--no-gizmos", action="store_true", help="Hide 3D debug gizmos")
    parser.add_argument("--override-json", default="", help="Live override JSON string or path to .json file")
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--height", type=int, default=540)
    parser.add_argument("--settle-sec", type=float, default=1.2, help="Seconds to let SwiftShader settle after state change")
    args = parser.parse_args()

    if not args.webgl_dir and not args.url:
        parser.error("Must supply either --webgl-dir or --url")

    os.makedirs(args.out, exist_ok=True)
    httpd = None
    if args.webgl_dir:
        httpd, port = start_static_server(os.path.abspath(args.webgl_dir))
        base_url = f"http://127.0.0.1:{port}/"
    else:
        base_url = args.url

    model_list = []
    if args.models:
        model_list.extend([m.strip() for m in args.models.split(",") if m.strip()])
    if args.model and args.model not in model_list:
        model_list.insert(0, args.model)

    presets = [p.strip() for p in args.presets.split(",") if p.strip()]
    override_obj = None
    if args.override_json:
        if os.path.isfile(args.override_json):
            with open(args.override_json, "r", encoding="utf-8") as f:
                override_obj = json.load(f)
        else:
            override_obj = json.loads(args.override_json)

    query = f"?studio=1&state={args.state}&ui={'1' if args.show_ui else '0'}&gizmos={'0' if args.no_gizmos else '1'}&bones={'1' if args.show_bones else '0'}"
    if model_list:
        query += f"&model={model_list[0]}"
    if args.weapon:
        query += f"&weapon={args.weapon}"
    if args.ads:
        query += "&ads=1"
    target_url = base_url + query

    chrome_path = find_chrome()
    launch_kwargs = {
        "headless": True,
        "args": ["--use-gl=angle", "--use-angle=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist", "--no-sandbox"],
    }
    if chrome_path:
        launch_kwargs["executable_path"] = chrome_path

    report = {"url": target_url, "models": []}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            ctx = browser.new_context(viewport={"width": args.width, "height": args.height}, device_scale_factor=1)
            page = ctx.new_page()
            cdp = ctx.new_cdp_session(page)
            page.on("pageerror", lambda e: print(f"[pageerror] {e}", file=sys.stderr, flush=True))

            print(f"[studio_inspect] Opening {target_url}", flush=True)
            page.goto(target_url, wait_until="domcontentloaded")
            if not wait_for_studio_ready(page, timeout_sec=75.0):
                raise RuntimeError("Timed out waiting for window.ModelStudio.isReady()")
            print("[studio_inspect] Studio bridge ready! Waiting 2.4s for WebGL splash fade...", flush=True)
            time.sleep(2.4)

            if not model_list:
                discovered = page.evaluate(
                    "() => ((window.ModelStudio && window.ModelStudio.getAssets && window.ModelStudio.getAssets()?.models) || []).map(m => m.id).filter(Boolean)"
                )
                model_list = [discovered[0]] if discovered else [""]

            for model_id in model_list:
                model_label = model_id or "default"
                prev_ts = page.evaluate("() => window.ModelStudio.getLastUpdateTs()")
                if model_id:
                    page.evaluate(
                        "([m, w]) => window.ModelStudio.load(m, w)",
                        [model_id, args.weapon],
                    )
                page.evaluate(
                    "([st, ads, firing]) => window.ModelStudio.setState({ animState: st, ads: ads, firing: firing, speed: 1.0, paused: false })",
                    [args.state, bool(args.ads), bool(args.firing)],
                )
                page.evaluate(
                    "([gz, bn, ui]) => window.ModelStudio.setOptions({ showGizmos: gz, showBones: bn, showUi: ui })",
                    [not args.no_gizmos, bool(args.show_bones), bool(args.show_ui)],
                )
                if override_obj is not None:
                    page.evaluate("(ov) => window.ModelStudio.applyOverride(ov)", override_obj)

                time.sleep(args.settle_sec)
                page.evaluate("() => window.ModelStudio.refreshTelemetry()")
                telemetry = wait_for_telemetry_update(page, prev_ts, timeout_sec=6.0)

                entry = {"modelId": model_id, "weaponId": args.weapon, "state": args.state, "telemetry": telemetry, "shots": []}
                for preset in presets:
                    page.evaluate("(pr) => window.ModelStudio.setCameraPreset(pr)", preset)
                    time.sleep(max(0.45, args.settle_sec * 0.5))
                    fname = f"{model_label}_{args.state}_{preset}.png"
                    out_png = os.path.join(args.out, fname)
                    capture_png(cdp, out_png)
                    entry["shots"].append(fname)
                    print(f"  saved {fname}", flush=True)

                if args.filmstrip > 0:
                    page.evaluate("(pr) => window.ModelStudio.setCameraPreset(pr)", presets[0] if presets else "right")
                    page.evaluate("() => window.ModelStudio.setState({ paused: true })")
                    for fi in range(args.filmstrip):
                        if fi > 0:
                            page.evaluate("(n) => window.ModelStudio.stepFrames(n)", args.step_frames)
                            time.sleep(0.45)
                        fname = f"{model_label}_{args.state}_frame{fi:02d}.png"
                        capture_png(cdp, os.path.join(args.out, fname))
                        entry["shots"].append(fname)
                        print(f"  saved {fname}", flush=True)

                if telemetry:
                    warns = telemetry.get("warnings") or []
                    print(
                        f"  telemetry: toesDot={telemetry.get('toesFacingDot')} chestDot={telemetry.get('chestFacingDot')} "
                        f"rHandErr={telemetry.get('rightHandToGripDistM')}m muzzleErr={telemetry.get('muzzleAimAngleDeg')}deg "
                        f"warnings={warns}",
                        flush=True,
                    )
                report["models"].append(entry)

            browser.close()
    finally:
        if httpd is not None:
            httpd.shutdown()

    summary_path = os.path.join(args.out, "studio_report.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"[studio_inspect] Report written to {summary_path}", flush=True)


if __name__ == "__main__":
    main()
