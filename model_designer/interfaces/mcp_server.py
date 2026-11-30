"""Universal stdio Model Context Protocol (MCP) server for Claude Code & Antigravity."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any, BinaryIO

from model_designer import __version__
from model_designer.exceptions import ModelDesignerError
from model_designer.models import (
    AnimationMode,
    AnimationSpec,
    GenerationSpec,
    PivotMode,
    PostProcessSpec,
    QualityPreset,
    ScaleAxis,
    sanitize_asset_name,
)
from model_designer.services.asset_service import AssetService

TOOLS_MANIFEST: list[dict[str, Any]] = [
    {
        "name": "generate_3d_asset",
        "description": (
            "Generate a game-ready 3D .glb asset (+ .meta.json sidecar + 4-view .preview.png "
            "contact sheet) locally from a 2D reference image using Hunyuan3D 2.0 + Paint 2.0. "
            "Automatically removes background, decimates to game polygon budget, normalizes PBR "
            "metallic/roughness for Three.js & Unity, snaps pivot to bottom-center (0,0,0), "
            "scales to real-world meters, and frees GPU VRAM afterward."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "image_path": {
                    "type": "string",
                    "description": "Absolute path to the 2D input reference image (PNG, JPG, WEBP).",
                },
                "asset_name": {
                    "type": "string",
                    "description": "Output filename stem (e.g. 'wooden_chest'). Defaults to image stem.",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Destination directory for .glb, .meta.json, and .preview.png (e.g. '<game>/public/models').",
                },
                "preset": {
                    "type": "string",
                    "enum": ["draft", "game_fast", "game_standard", "high_detail"],
                    "default": "game_fast",
                    "description": "Quality/speed preset tuned for 8 GB VRAM. Use 'game_fast' for most game props.",
                },
                "target_size_meters": {
                    "type": "number",
                    "default": 1.0,
                    "description": "Target real-world size in meters along scale_axis (1 unit = 1 meter).",
                },
                "scale_axis": {
                    "type": "string",
                    "enum": ["height", "width", "depth", "max"],
                    "default": "height",
                    "description": "Axis normalized to target_size_meters ('height' for standing props/characters, 'max' for flat/long items).",
                },
                "pivot": {
                    "type": "string",
                    "enum": ["bottom-center", "center", "keep"],
                    "default": "bottom-center",
                    "description": "Origin placement ('bottom-center' places base at y=0; 'center' centers at 0,0,0).",
                },
                "target_faces": {
                    "type": "integer",
                    "default": 5000,
                    "description": "Triangle budget (2000-8000 recommended for Three.js/Unity simple props).",
                },
                "yaw_degrees": {
                    "type": "number",
                    "default": 0.0,
                    "description": "Optional rotation around +Y in degrees to align forward axis to +Z.",
                },
                "textured": {
                    "type": "boolean",
                    "default": True,
                    "description": "Generate embedded 1024x1024 diffuse texture via Hunyuan3D Paint.",
                },
                "remove_background": {
                    "type": "boolean",
                    "default": True,
                    "description": "Automatically isolate foreground object on CPU via rembg.",
                },
                "metallic_factor": {
                    "type": "number",
                    "default": 0.0,
                    "description": "PBR metallicFactor [0..1] (0.0 for non-metals; 0.7-0.9 for metal weapons/armor).",
                },
                "roughness_factor": {
                    "type": "number",
                    "default": 0.8,
                    "description": "PBR roughnessFactor [0..1].",
                },
                "seed": {
                    "type": "integer",
                    "default": 123,
                    "description": "Deterministic generation seed.",
                },
                "async_mode": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, launches generation in background and returns job_id immediately (poll via check_generation_job).",
                },
            },
            "required": ["image_path"],
        },
    },
    {
        "name": "postprocess_3d_asset",
        "description": (
            "Fast (<3s, no GPU regeneration) transform of an existing .glb file: rotate yaw/pitch/roll "
            "(e.g. yaw_degrees=90 when preview shows front pointing along +X/-X instead of +Z), "
            "re-scale to meters, snap pivot, decimate triangles, fix PBR metallic/roughness, "
            "and re-render the 4-view .preview.png + .meta.json."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "glb_path": {
                    "type": "string",
                    "description": "Absolute path to the source .glb file.",
                },
                "asset_name": {
                    "type": "string",
                    "description": "Output filename stem (defaults to source GLB stem).",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Output directory (can match source directory to overwrite cleanly).",
                },
                "target_size_meters": {
                    "type": "number",
                    "default": 1.0,
                    "description": "Target real-world size in meters (pass 0 to preserve current scale).",
                },
                "scale_axis": {
                    "type": "string",
                    "enum": ["height", "width", "depth", "max"],
                    "default": "height",
                },
                "pivot": {
                    "type": "string",
                    "enum": ["bottom-center", "center", "keep"],
                    "default": "bottom-center",
                },
                "target_faces": {
                    "type": "integer",
                    "default": 5000,
                    "description": "Target max triangle count (pass 0 to skip decimation).",
                },
                "yaw_degrees": {
                    "type": "number",
                    "default": 0.0,
                    "description": "Yaw rotation in degrees around +Y.",
                },
                "pitch_degrees": {"type": "number", "default": 0.0},
                "roll_degrees": {"type": "number", "default": 0.0},
                "metallic_factor": {"type": "number", "default": 0.0},
                "roughness_factor": {"type": "number", "default": 0.8},
                "double_sided": {"type": "boolean", "default": False},
            },
            "required": ["glb_path"],
        },
    },
    {
        "name": "inspect_3d_asset",
        "description": (
            "Inspect any existing .glb file without modifying it. Produces a .meta.json manifest "
            "(exact meter dimensions, bounds, pivot, triangle count, materials, collider hint, "
            "skeleton bones/sockets, and animation clip durations) and a labeled 4-view .preview.png contact sheet."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "glb_path": {
                    "type": "string",
                    "description": "Absolute path to the .glb file to inspect.",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Optional directory for .meta.json and .preview.png (defaults to GLB directory).",
                },
                "render_preview": {
                    "type": "boolean",
                    "default": True,
                    "description": "Render the 2x2 labeled .preview.png contact sheet.",
                },
            },
            "required": ["glb_path"],
        },
    },
    {
        "name": "animate_3d_asset",
        "description": (
            "Rig and animate a static .glb locally (~1-8s, <1 GB VRAM), outputting a multi-clip animated .glb, "
            "a labeled <name>.anim.png frame-progression contact sheet for visual QA, <name>.preview.png, "
            "and <name>.meta.json v1.1 (with animation_clips, estimated_stride_m, and rig.sockets). "
            "Use mode='humanoid' for bipeds (Make-It-Animatable neural auto-rigging + 46 CC0 Quaternius clips "
            "across platformer, RPG, shooter, adventure, brawler, stealth, and RTS genres). "
            "Use mode='custom_dsl' (after calling render_rig_blueprint) to compile a declarative JSON skeleton & "
            "keyframe/wave animation spec for quadrupeds, birds/flyers, arachnids, serpents, vehicles, or hinged props."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "glb_path": {
                    "type": "string",
                    "description": "Absolute path to the normalized static .glb file (facing +Z, base at y=0).",
                },
                "mode": {
                    "type": "string",
                    "enum": ["humanoid", "custom_dsl"],
                    "default": "humanoid",
                    "description": "'humanoid' for neural Mixamo rigging + CC0 retargeting; 'custom_dsl' for arbitrary skeletons.",
                },
                "asset_name": {
                    "type": "string",
                    "description": "Output filename stem (defaults to input GLB stem).",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Destination directory for animated .glb, .anim.png, and .meta.json (defaults to GLB directory).",
                },
                "clip_preset": {
                    "type": "string",
                    "enum": [
                        "locomotion_basic",
                        "platformer",
                        "action_rpg",
                        "shooter",
                        "brawler",
                        "adventure_sim",
                        "stealth",
                        "rts_unit",
                        "all",
                    ],
                    "description": "Pre-curated humanoid clip bundle for a genre (used when mode='humanoid').",
                },
                "clips": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Explicit humanoid clip names/aliases to export (e.g. ['Idle', 'Walk', 'Run', 'Jump', 'Sword_Attack', 'Death'] "
                        "or custom output mappings like 'Attack=Sword_Attack'). Can be combined with clip_preset."
                    ),
                },
                "dsl_spec": {
                    "type": "object",
                    "description": "Inline JSON rig & animation DSL object (bones + animations in glTF meter coordinates) for mode='custom_dsl'.",
                },
                "dsl_spec_path": {
                    "type": "string",
                    "description": "Path to a .json rig & animation DSL file on disk (alternative to inline dsl_spec).",
                },
                "target_size_meters": {
                    "type": "number",
                    "default": 0.0,
                    "description": "Optional height override in meters for humanoid mode (0 preserves the input GLB's exact height).",
                },
                "include_fingers": {
                    "type": "boolean",
                    "default": False,
                    "description": "False (default) builds a clean 22-bone game rig with merged hand weights; True keeps all 52 body+finger bones.",
                },
                "lock_root_xz": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, locks horizontal XZ Hips translation to zero during humanoid retargeting.",
                },
                "render_preview": {
                    "type": "boolean",
                    "default": True,
                    "description": "Render <name>.anim.png multi-clip contact sheet for visual inspection.",
                },
            },
            "required": ["glb_path"],
        },
    },
    {
        "name": "render_rig_blueprint",
        "description": (
            "Render a calibrated 3-view orthographic blueprint (<name>.blueprint.png: FRONT +Z, SIDE -Z->+Z, TOP +Y "
            "with exact glTF meter coordinate gridlines) and mesh telemetry (<name>.blueprint.json: bounds, "
            "welded component count, 10 height slices, and ground-contact foot/wheel clusters) for any non-humanoid "
            "3D mesh so you can author an accurate 'custom_dsl' rig and animation spec."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "glb_path": {
                    "type": "string",
                    "description": "Absolute path to the aligned static .glb file (ensure forward spine/nose points along +Z first).",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Optional directory for .blueprint.png and .blueprint.json (defaults to GLB directory).",
                },
                "asset_name": {
                    "type": "string",
                    "description": "Optional stem name override.",
                },
            },
            "required": ["glb_path"],
        },
    },
    {
        "name": "list_animation_clips",
        "description": (
            "List all 46 bundled CC0 humanoid animation clips, genre presets, and named attachment bone sockets "
            "available for animate_3d_asset(mode='humanoid')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "check_generation_job",
        "description": "Check the status and result of an async 3D generation job, or list recent jobs if job_id is omitted.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "Optional job_id returned by generate_3d_asset(async_mode=true).",
                }
            },
        },
    },
    {
        "name": "manage_backend_server",
        "description": "Inspect, pre-warm, flush GPU VRAM on, or stop the local ComfyUI 3D backend process.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "start", "free_vram", "stop"],
                    "description": "Server lifecycle action.",
                }
            },
            "required": ["action"],
        },
    },
]


class StdioJsonRpcTransport:
    """Supports both MCP standard newline-delimited JSON and Content-Length framing."""

    def __init__(self, reader: BinaryIO, writer: BinaryIO) -> None:
        self._reader = reader
        self._writer = writer
        self._use_content_length = False

    def read_message(self) -> dict[str, Any] | None:
        while True:
            line = self._reader.readline()
            if not line:
                return None
            stripped = line.strip()
            if not stripped:
                continue

            if stripped.lower().startswith(b"content-length:"):
                self._use_content_length = True
                length = int(stripped.split(b":", 1)[1].strip())
                # Consume remaining headers up to blank line
                while True:
                    hdr = self._reader.readline()
                    if not hdr or not hdr.strip():
                        break
                payload = self._reader.read(length)
                if not payload:
                    return None
                return json.loads(payload.decode("utf-8"))

            self._use_content_length = False
            return json.loads(stripped.decode("utf-8"))

    def write_message(self, message: dict[str, Any]) -> None:
        encoded = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
        if self._use_content_length:
            header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
            self._writer.write(header + encoded)
        else:
            self._writer.write(encoded + b"\n")
        self._writer.flush()


class ModelDesignerMcpServer:
    """Protocol handler translating MCP JSON-RPC calls to `AssetService` operations."""

    def __init__(self, service: AssetService | None = None) -> None:
        self._service = service

    @property
    def service(self) -> AssetService:
        if self._service is None:
            self._service = AssetService.create_default()
        return self._service

    def handle_request(self, message: dict[str, Any]) -> dict[str, Any] | None:
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}

        # JSON-RPC notifications do not carry an `id` and expect no reply.
        if msg_id is None:
            return None

        try:
            if method == "initialize":
                client_version = params.get("protocolVersion") or "2024-11-05"
                return self._ok(
                    msg_id,
                    {
                        "protocolVersion": client_version,
                        "capabilities": {"tools": {}},
                        "serverInfo": {
                            "name": "model-designer",
                            "version": __version__,
                        },
                    },
                )
            if method == "ping":
                return self._ok(msg_id, {})
            if method == "tools/list":
                return self._ok(msg_id, {"tools": TOOLS_MANIFEST})
            if method == "tools/call":
                return self._ok(msg_id, self._call_tool(params))
            if method in ("resources/list",):
                return self._ok(msg_id, {"resources": []})
            if method in ("prompts/list",):
                return self._ok(msg_id, {"prompts": []})

            return self._error(msg_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            return self._error(msg_id, -32603, f"Internal MCP error: {exc}")

    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}

        try:
            if name == "generate_3d_asset":
                payload = self._tool_generate(args)
            elif name == "postprocess_3d_asset":
                payload = self._tool_postprocess(args)
            elif name == "inspect_3d_asset":
                payload = self._tool_inspect(args)
            elif name == "animate_3d_asset":
                payload = self._tool_animate(args)
            elif name == "render_rig_blueprint":
                payload = self._tool_blueprint(args)
            elif name == "list_animation_clips":
                payload = self.service.list_humanoid_clips()
            elif name == "check_generation_job":
                job_id = args.get("job_id")
                payload = (
                    self.service.get_job_status(str(job_id))
                    if job_id
                    else {"jobs": self.service.list_jobs()}
                )
            elif name == "manage_backend_server":
                payload = self.service.manage_server(str(args["action"]))
            else:
                return {
                    "content": [
                        {"type": "text", "text": f"Unknown tool: {name!r}"}
                    ],
                    "isError": True,
                }

            return {
                "content": [
                    {"type": "text", "text": json.dumps(payload, indent=2)}
                ],
                "isError": False,
            }
        except ModelDesignerError as exc:
            return {
                "content": [
                    {"type": "text", "text": json.dumps(exc.to_dict(), indent=2)}
                ],
                "isError": True,
            }
        except Exception as exc:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"error_type": type(exc).__name__, "message": str(exc)},
                            indent=2,
                        ),
                    }
                ],
                "isError": True,
            }

    def _tool_generate(self, args: dict[str, Any]) -> dict[str, Any]:
        image_path = Path(str(args["image_path"])).resolve()
        raw_name = args.get("asset_name") or image_path.stem
        asset_name = sanitize_asset_name(str(raw_name))
        out_dir = (
            Path(str(args["output_dir"])).resolve()
            if args.get("output_dir")
            else self.service.settings.paths.default_output_dir
        )

        raw_size = float(args.get("target_size_meters", 1.0))
        raw_faces = int(args.get("target_faces", 5000))
        post_spec = PostProcessSpec(
            target_faces=None if raw_faces <= 0 else raw_faces,
            target_size_meters=None if raw_size <= 0 else raw_size,
            scale_axis=ScaleAxis(str(args.get("scale_axis", "height"))),
            pivot=PivotMode(str(args.get("pivot", "bottom-center"))),
            yaw_degrees=float(args.get("yaw_degrees", 0.0)),
            metallic_factor=float(args.get("metallic_factor", 0.0)),
            roughness_factor=float(args.get("roughness_factor", 0.8)),
        )
        gen_spec = GenerationSpec(
            image_path=image_path,
            asset_name=asset_name,
            output_dir=out_dir,
            preset=QualityPreset(str(args.get("preset", "game_fast"))),
            textured=bool(args.get("textured", True)),
            remove_background=bool(args.get("remove_background", True)),
            seed=int(args.get("seed", 123)),
        )

        if bool(args.get("async_mode", False)):
            return self.service.start_async_generation(gen_spec, post_spec)
        return self.service.generate_asset(gen_spec, post_spec).to_dict()

    def _tool_postprocess(self, args: dict[str, Any]) -> dict[str, Any]:
        source_glb = Path(str(args["glb_path"])).resolve()
        raw_name = args.get("asset_name") or source_glb.stem
        asset_name = sanitize_asset_name(str(raw_name))
        out_dir = (
            Path(str(args["output_dir"])).resolve()
            if args.get("output_dir")
            else self.service.settings.paths.default_output_dir
        )
        raw_size = float(args.get("target_size_meters", 1.0))
        raw_faces = int(args.get("target_faces", 5000))
        spec = PostProcessSpec(
            target_faces=None if raw_faces <= 0 else raw_faces,
            target_size_meters=None if raw_size <= 0 else raw_size,
            scale_axis=ScaleAxis(str(args.get("scale_axis", "height"))),
            pivot=PivotMode(str(args.get("pivot", "bottom-center"))),
            yaw_degrees=float(args.get("yaw_degrees", 0.0)),
            pitch_degrees=float(args.get("pitch_degrees", 0.0)),
            roll_degrees=float(args.get("roll_degrees", 0.0)),
            metallic_factor=float(args.get("metallic_factor", 0.0)),
            roughness_factor=float(args.get("roughness_factor", 0.8)),
            double_sided=bool(args.get("double_sided", False)),
        )
        return self.service.postprocess_asset(
            source_glb_path=source_glb,
            output_dir=out_dir,
            asset_name=asset_name,
            spec=spec,
        ).to_dict()

    def _tool_inspect(self, args: dict[str, Any]) -> dict[str, Any]:
        glb_path = Path(str(args["glb_path"])).resolve()
        out_dir = (
            Path(str(args["output_dir"])).resolve()
            if args.get("output_dir")
            else None
        )
        render_preview = bool(args.get("render_preview", True))
        return self.service.inspect_asset(
            glb_path=glb_path,
            output_dir=out_dir,
            render_preview=render_preview,
        ).to_dict()

    def _tool_animate(self, args: dict[str, Any]) -> dict[str, Any]:
        source_glb = Path(str(args["glb_path"])).resolve()
        raw_name = args.get("asset_name") or source_glb.stem
        asset_name = sanitize_asset_name(str(raw_name))
        out_dir = (
            Path(str(args["output_dir"])).resolve()
            if args.get("output_dir")
            else source_glb.parent
        )
        raw_size = float(args.get("target_size_meters", 0.0) or 0.0)
        dsl_spec_path = (
            Path(str(args["dsl_spec_path"])).resolve()
            if args.get("dsl_spec_path")
            else None
        )
        spec = AnimationSpec(
            glb_path=source_glb,
            output_dir=out_dir,
            asset_name=asset_name,
            mode=AnimationMode(str(args.get("mode", "humanoid"))),
            clips=args.get("clips"),
            clip_preset=str(args["clip_preset"]) if args.get("clip_preset") else None,
            dsl_spec=args.get("dsl_spec"),
            dsl_spec_path=dsl_spec_path,
            target_size_meters=None if raw_size <= 0 else raw_size,
            include_fingers=bool(args.get("include_fingers", False)),
            lock_root_xz=bool(args.get("lock_root_xz", False)),
            render_preview=bool(args.get("render_preview", True)),
        )
        return self.service.animate_asset(spec).to_dict()

    def _tool_blueprint(self, args: dict[str, Any]) -> dict[str, Any]:
        glb_path = Path(str(args["glb_path"])).resolve()
        out_dir = (
            Path(str(args["output_dir"])).resolve()
            if args.get("output_dir")
            else None
        )
        asset_name = str(args["asset_name"]) if args.get("asset_name") else None
        return self.service.render_rig_blueprint(
            glb_path=glb_path,
            output_dir=out_dir,
            asset_name=asset_name,
        ).to_dict()

    @staticmethod
    def _ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": code, "message": message},
        }


def main() -> int:
    """Run the stdio MCP loop with strict OS-level stdout isolation."""
    # Duplicate fd 1 for exclusive JSON-RPC framing, then point fd 1 & sys.stdout
    # to stderr so C++/CUDA extensions or library print() calls never corrupt MCP frames.
    rpc_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    rpc_writer = os.fdopen(rpc_fd, "wb", buffering=0)
    transport = StdioJsonRpcTransport(sys.stdin.buffer, rpc_writer)
    server = ModelDesignerMcpServer()

    try:
        while True:
            request = transport.read_message()
            if request is None:
                break
            response = server.handle_request(request)
            if response is not None:
                transport.write_message(response)
    except KeyboardInterrupt:
        pass
    finally:
        rpc_writer.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
