"""Streamable HTTP MCP + Artifact Transfer server for remote Vishwakarma agents.

Runs on the GPU PC (opt-in, separate from local stdio `mcp_server.py`) and exposes:
  - `POST /mcp`                         : Streamable HTTP MCP (JSON-RPC 2.0)
  - `DELETE /mcp`                       : Optional session termination
  - `POST /upload`                      : Multipart or raw binary upload (2D concept images / .glb)
  - `GET /artifacts/{asset_id}/{file}`  : Authenticated downloads for .glb, .meta.json, .png, .json
  - `GET /health`                       : Unauthenticated liveness probe

All endpoints except `/health` require `Authorization: Bearer <token>` (or `?token=<token>`
on `/artifacts/...` for simple download clients).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import copy
import hmac
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sys
import time
from typing import Any
from urllib.parse import quote, urlparse
import urllib.request
import uuid

from aiohttp import web

from vishwakarma import __version__
from vishwakarma.config import AppSettings
from vishwakarma.exceptions import ConfigurationError, VishwakarmaError
from vishwakarma.interfaces.mcp_server import TOOLS_MANIFEST, VishwakarmaMcpServer
from vishwakarma.models import sanitize_asset_name
from vishwakarma.services.asset_service import AssetService

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_ALLOWED_UPLOAD_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".glb", ".fbx"}
_MAX_UPLOAD_BYTES = 64 * 1024 * 1024  # 64 MB


def _build_remote_tools_manifest() -> list[dict[str, Any]]:
    """Clone base MCP tool schemas and extend them with remote-friendly handles & defaults."""
    tools = copy.deepcopy(TOOLS_MANIFEST)
    by_name = {tool["name"]: tool for tool in tools}

    # 1. generate_3d_asset: accept upload_id / image_url / image_base64 / image_path, default async_mode=True
    gen = by_name["generate_3d_asset"]
    gen_props = gen["inputSchema"]["properties"]
    gen_props["upload_id"] = {
        "type": "string",
        "description": "Handle returned by POST /upload on the remote Vishwakarma server.",
    }
    gen_props["image_url"] = {
        "type": "string",
        "description": "Public HTTP/HTTPS URL of the 2D concept image (downloaded directly by the GPU PC).",
    }
    gen_props["image_base64"] = {
        "type": "string",
        "description": "Base64-encoded 2D image bytes (optional data URI prefix accepted).",
    }
    gen_props["image_filename"] = {
        "type": "string",
        "description": "Filename hint when using image_base64 (e.g. 'hero.png').",
    }
    gen_props["include_preview_image"] = {
        "type": "boolean",
        "default": True,
        "description": "Attach .preview.png as an inline MCP image block when generation completes.",
    }
    gen_props["async_mode"]["default"] = True
    gen_props["async_mode"]["description"] = (
        "Defaults to true in remote mode to avoid Cloudflare/HTTP 100s timeouts during 75-110s "
        "3D generation. Poll check_generation_job(job_id=...) until status == 'succeeded'."
    )
    gen["inputSchema"]["required"] = []

    # 2. GLB-consuming tools: accept asset_id / upload_id / glb_url / glb_path
    for tool_name in (
        "postprocess_3d_asset",
        "inspect_3d_asset",
        "animate_3d_asset",
        "render_rig_blueprint",
    ):
        tool = by_name[tool_name]
        props = tool["inputSchema"]["properties"]
        props["asset_id"] = {
            "type": "string",
            "description": "Remote asset workspace ID returned by generate_3d_asset / check_generation_job / list_remote_assets.",
        }
        props["upload_id"] = {
            "type": "string",
            "description": "Uploaded .glb handle returned by POST /upload.",
        }
        props["glb_url"] = {
            "type": "string",
            "description": "HTTP/HTTPS URL to a .glb file to download into a remote workspace.",
        }
        props["include_preview_image"] = {
            "type": "boolean",
            "default": True,
            "description": "Attach the resulting QA PNG (.preview.png / .blueprint.png / .anim.png) as an inline MCP image block.",
        }
        tool["inputSchema"]["required"] = []

    # 3. check_generation_job: optionally attach inline preview image when succeeded
    chk = by_name["check_generation_job"]
    chk["inputSchema"]["properties"]["include_preview_image"] = {
        "type": "boolean",
        "default": True,
        "description": "Attach .preview.png as an inline MCP image block when the job has succeeded.",
    }

    # 4. list_remote_assets: discover generated assets & download URLs
    tools.append(
        {
            "name": "list_remote_assets",
            "description": (
                "List remote asset workspaces stored on the GPU PC along with their asset_id "
                "and direct artifact download URLs (.fbx, .glb, .meta.json, .preview.png, .anim.png, .blueprint.png)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "default": 20,
                        "description": "Maximum number of recent asset workspaces to return.",
                    }
                },
            },
        }
    )

    return tools


REMOTE_TOOLS_MANIFEST: list[dict[str, Any]] = _build_remote_tools_manifest()


def _validate_safe_segment(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned in (".", "..") or not _SAFE_SEGMENT_RE.match(cleaned):
        raise ConfigurationError(f"Invalid {label}: {value!r}")
    return cleaned


def _guess_extension_from_bytes(data: bytes, fallback: str = ".png") -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"glTF"):
        return ".glb"
    return fallback


def _download_remote_file(url: str, dest_dir: Path, allowed_exts: set[str], default_ext: str) -> Path:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ConfigurationError(f"Only http/https URLs are supported, got: {url!r}")

    req = urllib.request.Request(url, headers={"User-Agent": f"Vishwakarma/{__version__}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read(_MAX_UPLOAD_BYTES + 1)
        if len(data) > _MAX_UPLOAD_BYTES:
            raise ConfigurationError(f"Remote file exceeds {_MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.")

    url_name = Path(parsed.path).name
    ext = Path(url_name).suffix.lower() if url_name else ""
    if ext not in allowed_exts:
        ext = _guess_extension_from_bytes(data, fallback=default_ext)
    if ext not in allowed_exts:
        raise ConfigurationError(f"Unsupported file extension {ext!r} downloaded from {url!r}")

    stem = sanitize_asset_name(Path(url_name).stem or "remote_input")
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{stem}_{uuid.uuid4().hex[:8]}{ext}"
    target.write_bytes(data)
    return target


class RemoteAssetRegistry:
    """Manages remote upload files and per-asset output workspaces under `output/remote/`."""

    def __init__(self, output_root: Path) -> None:
        self.remote_root = (output_root / "remote").resolve()
        self.uploads_dir = (self.remote_root / "uploads").resolve()
        self.assets_dir = (self.remote_root / "assets").resolve()
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir.mkdir(parents=True, exist_ok=True)

    def save_upload(self, filename: str, data: bytes) -> dict[str, Any]:
        if len(data) > _MAX_UPLOAD_BYTES:
            raise ConfigurationError(f"Upload exceeds {_MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.")
        if not data:
            raise ConfigurationError("Uploaded file is empty.")

        raw_ext = Path(filename).suffix.lower()
        ext = raw_ext if raw_ext in _ALLOWED_UPLOAD_EXTS else _guess_extension_from_bytes(data)
        if ext not in _ALLOWED_UPLOAD_EXTS:
            raise ConfigurationError(
                f"Unsupported upload type {ext!r}. Allowed: {sorted(_ALLOWED_UPLOAD_EXTS)}"
            )

        stem = sanitize_asset_name(Path(filename).stem or "upload")
        upload_id = f"{stem}_{uuid.uuid4().hex[:10]}{ext}"
        target = (self.uploads_dir / upload_id).resolve()
        if target.parent != self.uploads_dir:
            raise ConfigurationError("Invalid upload filename.")
        target.write_bytes(data)
        return {
            "upload_id": upload_id,
            "filename": filename,
            "size_bytes": len(data),
        }

    def resolve_upload(self, upload_id: str) -> Path:
        safe = _validate_safe_segment(upload_id, "upload_id")
        candidate = (self.uploads_dir / safe).resolve()
        if candidate.parent != self.uploads_dir or not candidate.is_file():
            raise ConfigurationError(f"Upload not found: {upload_id!r}")
        return candidate

    def allocate_workspace(self, asset_name: str, existing_asset_id: str | None = None) -> tuple[str, Path]:
        if existing_asset_id:
            safe_id = _validate_safe_segment(existing_asset_id, "asset_id")
            ws = (self.assets_dir / safe_id).resolve()
            if ws.parent != self.assets_dir:
                raise ConfigurationError(f"Invalid asset_id: {existing_asset_id!r}")
            ws.mkdir(parents=True, exist_ok=True)
            return safe_id, ws

        clean_name = sanitize_asset_name(asset_name or "asset")
        asset_id = f"{clean_name}_{uuid.uuid4().hex[:8]}"
        ws = (self.assets_dir / asset_id).resolve()
        ws.mkdir(parents=True, exist_ok=True)
        return asset_id, ws

    def resolve_asset_dir(self, asset_id: str) -> Path:
        safe_id = _validate_safe_segment(asset_id, "asset_id")
        ws = (self.assets_dir / safe_id).resolve()
        if ws.parent != self.assets_dir or not ws.is_dir():
            raise ConfigurationError(f"Remote asset workspace not found: {asset_id!r}")
        return ws

    def resolve_asset_glb(self, asset_id: str) -> Path:
        ws = self.resolve_asset_dir(asset_id)
        glbs = sorted(ws.glob("*.glb"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not glbs:
            raise ConfigurationError(f"No .glb file found in remote asset workspace {asset_id!r}")
        return glbs[0]

    def resolve_artifact_file(self, asset_id: str, filename: str) -> Path:
        ws = self.resolve_asset_dir(asset_id)
        safe_file = _validate_safe_segment(filename, "filename")
        target = (ws / safe_file).resolve()
        if target.parent != ws or not target.is_file():
            raise web.HTTPNotFound(text=f"Artifact not found: {asset_id}/{filename}")
        return target

    def infer_asset_id_for_path(self, path_str: str | None) -> str | None:
        if not path_str:
            return None
        try:
            p = Path(path_str).resolve()
            rel = p.relative_to(self.assets_dir)
            return rel.parts[0] if rel.parts else None
        except Exception:
            return None

    def describe_workspace_artifacts(self, asset_id: str, public_base_url: str) -> dict[str, str]:
        ws = self.resolve_asset_dir(asset_id)
        base = public_base_url.rstrip("/")
        artifacts: dict[str, str] = {}
        for item in sorted(ws.iterdir()):
            if not item.is_file():
                continue
            url = f"{base}/artifacts/{quote(asset_id)}/{quote(item.name)}"
            artifacts[item.name] = url
            if item.name.endswith(".fbx"):
                artifacts["fbx"] = url
            elif item.name.endswith(".glb"):
                artifacts["glb"] = url
            elif item.name.endswith(".meta.json"):
                artifacts["meta_json"] = url
            elif item.name.endswith(".preview.png"):
                artifacts["preview_png"] = url
            elif item.name.endswith(".anim.png"):
                artifacts["anim_png"] = url
            elif item.name.endswith(".blueprint.png"):
                artifacts["blueprint_png"] = url
            elif item.name.endswith(".blueprint.json"):
                artifacts["blueprint_json"] = url
        return artifacts

    def list_assets(self, public_base_url: str, limit: int = 20) -> list[dict[str, Any]]:
        dirs = [d for d in self.assets_dir.iterdir() if d.is_dir()]
        dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
        items: list[dict[str, Any]] = []
        for d in dirs[: max(1, min(limit, 100))]:
            items.append(
                {
                    "asset_id": d.name,
                    "modified_unix": int(d.stat().st_mtime),
                    "artifacts": self.describe_workspace_artifacts(d.name, public_base_url),
                }
            )
        return items


class RemoteVishwakarmaMcpServer:
    """Remote-aware MCP handler wrapping `VishwakarmaMcpServer` + `RemoteAssetRegistry`."""

    def __init__(
        self,
        service: AssetService | None = None,
        *,
        public_url_override: str | None = None,
    ) -> None:
        self._service = service
        self._local_mcp: VishwakarmaMcpServer | None = (
            VishwakarmaMcpServer(service) if service is not None else None
        )
        output_root = (
            service.settings.paths.default_output_dir
            if service is not None
            else AppSettings.load().paths.default_output_dir
        )
        self.registry = RemoteAssetRegistry(output_root)
        self._public_url_override = (public_url_override or "").strip().rstrip("/") or None

    @property
    def service(self) -> AssetService:
        if self._service is None:
            self._service = AssetService.create_default()
        return self._service

    @property
    def local_mcp(self) -> VishwakarmaMcpServer:
        if self._local_mcp is None:
            self._local_mcp = VishwakarmaMcpServer(self.service)
        return self._local_mcp

    def resolve_public_base_url(self, request: web.Request) -> str:
        if self._public_url_override:
            return self._public_url_override
        proto = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0].strip()
        host = request.headers.get("X-Forwarded-Host", request.host).split(",")[0].strip()
        return f"{proto}://{host}"

    def handle_request(
        self,
        message: dict[str, Any],
        *,
        public_base_url: str,
    ) -> dict[str, Any] | None:
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}

        if msg_id is None:
            return None

        try:
            if method == "initialize":
                client_version = params.get("protocolVersion") or "2025-03-26"
                return self._ok(
                    msg_id,
                    {
                        "protocolVersion": client_version,
                        "capabilities": {"tools": {}},
                        "serverInfo": {
                            "name": "vishwakarma-remote",
                            "version": __version__,
                        },
                    },
                )
            if method == "ping":
                return self._ok(msg_id, {})
            if method == "tools/list":
                return self._ok(msg_id, {"tools": REMOTE_TOOLS_MANIFEST})
            if method == "tools/call":
                return self._ok(msg_id, self._call_tool(params, public_base_url=public_base_url))
            if method == "resources/list":
                return self._ok(msg_id, {"resources": []})
            if method == "prompts/list":
                return self._ok(msg_id, {"prompts": []})
            return self._error(msg_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            return self._error(msg_id, -32603, f"Internal MCP error: {exc}")

    def _call_tool(self, params: dict[str, Any], *, public_base_url: str) -> dict[str, Any]:
        name = params.get("name")
        args = dict(params.get("arguments") or {})
        include_preview = bool(args.get("include_preview_image", True))

        try:
            inline_image_path: Path | None = None

            if name == "list_remote_assets":
                limit = int(args.get("limit", 20))
                payload: dict[str, Any] = {
                    "assets": self.registry.list_assets(public_base_url, limit=limit),
                    "upload_endpoint": f"{public_base_url.rstrip('/')}/upload",
                }
            elif name == "generate_3d_asset":
                payload, inline_image_path = self._remote_generate(args, public_base_url)
            elif name == "postprocess_3d_asset":
                payload, inline_image_path = self._remote_glb_tool(
                    "postprocess", args, public_base_url
                )
            elif name == "inspect_3d_asset":
                payload, inline_image_path = self._remote_glb_tool(
                    "inspect", args, public_base_url
                )
            elif name == "animate_3d_asset":
                payload, inline_image_path = self._remote_glb_tool(
                    "animate", args, public_base_url
                )
            elif name == "render_rig_blueprint":
                payload, inline_image_path = self._remote_glb_tool(
                    "blueprint", args, public_base_url
                )
            elif name == "check_generation_job":
                payload, inline_image_path = self._remote_check_job(args, public_base_url)
            elif name == "list_animation_clips":
                payload = self.service.list_humanoid_clips()
            elif name == "manage_backend_server":
                srv_act = str(args["action"])
                if srv_act == "configure":
                    payload = self.service.configure_comfy(
                        comfy_dir=str(args["comfy_dir"]) if args.get("comfy_dir") else None,
                        comfy_url=str(args["comfy_url"]) if args.get("comfy_url") else None,
                    )
                else:
                    payload = self.service.manage_server(srv_act)
            elif name == "manage_models":
                m_action = str(args.get("action", "list"))
                if m_action == "list":
                    payload = self.service.list_models()
                elif m_action == "download":
                    payload = self.service.download_model(
                        str(args["model"]),
                        set_default=bool(args.get("set_default", True)),
                        include_paint=bool(args.get("include_paint", False)),
                    )
                elif m_action == "set_default":
                    payload = self.service.set_default_model(
                        model=str(args["model"]) if args.get("model") else None,
                        paint_model=str(args["paint_model"]) if args.get("paint_model") else None,
                    )
                else:
                    raise ConfigurationError(f"Unsupported manage_models action: {m_action!r}")
            else:
                return {
                    "content": [{"type": "text", "text": f"Unknown tool: {name!r}"}],
                    "isError": True,
                }

            content: list[dict[str, Any]] = [
                {"type": "text", "text": json.dumps(payload, indent=2)}
            ]
            if include_preview and inline_image_path and inline_image_path.is_file():
                b64 = base64.b64encode(inline_image_path.read_bytes()).decode("ascii")
                content.append(
                    {
                        "type": "image",
                        "data": b64,
                        "mimeType": "image/png",
                    }
                )

            return {"content": content, "isError": False}
        except VishwakarmaError as exc:
            return {
                "content": [{"type": "text", "text": json.dumps(exc.to_dict(), indent=2)}],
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

    def _resolve_input_image(self, args: dict[str, Any]) -> Path:
        if args.get("upload_id"):
            return self.registry.resolve_upload(str(args["upload_id"]))
        if args.get("image_base64"):
            raw_b64 = str(args["image_base64"]).strip()
            if "," in raw_b64 and raw_b64.lower().startswith("data:"):
                raw_b64 = raw_b64.split(",", 1)[1]
            data = base64.b64decode(raw_b64)
            filename = str(args.get("image_filename") or "concept.png")
            info = self.registry.save_upload(filename, data)
            return self.registry.resolve_upload(info["upload_id"])
        if args.get("image_url"):
            return _download_remote_file(
                str(args["image_url"]),
                self.registry.uploads_dir,
                {".png", ".jpg", ".jpeg", ".webp"},
                default_ext=".png",
            )
        if args.get("image_path"):
            return Path(str(args["image_path"])).resolve()
        raise ConfigurationError(
            "Provide one of: 'upload_id', 'image_url', 'image_base64', or 'image_path'."
        )

    def _resolve_input_glb(self, args: dict[str, Any]) -> tuple[Path, str | None]:
        if args.get("asset_id"):
            asset_id = str(args["asset_id"])
            return self.registry.resolve_asset_glb(asset_id), asset_id
        if args.get("upload_id"):
            glb_path = self.registry.resolve_upload(str(args["upload_id"]))
            asset_id, _ = self.registry.allocate_workspace(
                str(args.get("asset_name") or glb_path.stem)
            )
            return glb_path, asset_id
        if args.get("glb_url"):
            glb_path = _download_remote_file(
                str(args["glb_url"]),
                self.registry.uploads_dir,
                {".glb"},
                default_ext=".glb",
            )
            asset_id, _ = self.registry.allocate_workspace(
                str(args.get("asset_name") or glb_path.stem)
            )
            return glb_path, asset_id
        if args.get("glb_path"):
            glb_path = Path(str(args["glb_path"])).resolve()
            inferred = self.registry.infer_asset_id_for_path(str(glb_path))
            return glb_path, inferred
        raise ConfigurationError(
            "Provide one of: 'asset_id', 'upload_id', 'glb_url', or 'glb_path'."
        )

    def _remote_generate(
        self, args: dict[str, Any], public_base_url: str
    ) -> tuple[dict[str, Any], Path | None]:
        image_path = self._resolve_input_image(args)
        raw_name = str(args.get("asset_name") or image_path.stem)
        asset_name = sanitize_asset_name(raw_name)

        asset_id, ws_dir = self.registry.allocate_workspace(asset_name)
        local_args = dict(args)
        local_args["image_path"] = str(image_path)
        local_args["asset_name"] = asset_name
        local_args["output_dir"] = str(ws_dir)
        # Default to async_mode=True in remote mode to avoid 100s tunnel timeouts
        if "async_mode" not in local_args:
            local_args["async_mode"] = True

        result = self.local_mcp._tool_generate(local_args)
        result["asset_id"] = asset_id
        if local_args["async_mode"]:
            result["poll_hint"] = (
                f"Call check_generation_job(job_id={result.get('job_id')!r}) every 10-15s "
                "until status == 'succeeded'."
            )
            return result, None

        return self._attach_artifact_urls(result, asset_id, public_base_url, "preview_path")

    def _remote_glb_tool(
        self, kind: str, args: dict[str, Any], public_base_url: str
    ) -> tuple[dict[str, Any], Path | None]:
        source_glb, existing_asset_id = self._resolve_input_glb(args)
        raw_name = str(args.get("asset_name") or source_glb.stem)
        asset_name = sanitize_asset_name(raw_name)
        asset_id, ws_dir = self.registry.allocate_workspace(
            asset_name, existing_asset_id=existing_asset_id
        )

        local_args = dict(args)
        local_args["glb_path"] = str(source_glb)
        local_args["output_dir"] = str(ws_dir)
        if kind in ("postprocess", "animate", "blueprint"):
            local_args["asset_name"] = asset_name

        if kind == "postprocess":
            result = self.local_mcp._tool_postprocess(local_args)
            image_key = "preview_path"
        elif kind == "inspect":
            result = self.local_mcp._tool_inspect(local_args)
            image_key = "preview_path"
        elif kind == "animate":
            result = self.local_mcp._tool_animate(local_args)
            image_key = "anim_preview_path"
        elif kind == "blueprint":
            result = self.local_mcp._tool_blueprint(local_args)
            image_key = "blueprint_image_path"
        else:
            raise ConfigurationError(f"Unsupported tool kind: {kind}")

        return self._attach_artifact_urls(result, asset_id, public_base_url, image_key)

    def _remote_check_job(
        self, args: dict[str, Any], public_base_url: str
    ) -> tuple[dict[str, Any], Path | None]:
        job_id = args.get("job_id")
        if not job_id:
            return {"jobs": self.service.list_jobs()}, None

        record = copy.deepcopy(self.service.get_job_status(str(job_id)))
        preview_path: Path | None = None
        if record.get("status") == "succeeded" and isinstance(record.get("result"), dict):
            res = record["result"]
            asset_id = self.registry.infer_asset_id_for_path(
                res.get("glb_path") or res.get("fbx_path") or res.get("meta_path")
            )
            if asset_id:
                enriched, preview_path = self._attach_artifact_urls(
                    res, asset_id, public_base_url, "preview_path"
                )
                record["result"] = enriched
                record["asset_id"] = asset_id
                record["artifacts"] = enriched.get("artifacts", {})
        return record, preview_path

    def _attach_artifact_urls(
        self,
        payload: dict[str, Any],
        asset_id: str,
        public_base_url: str,
        primary_image_key: str,
    ) -> tuple[dict[str, Any], Path | None]:
        enriched = dict(payload)
        enriched["asset_id"] = asset_id
        enriched["artifacts"] = self.registry.describe_workspace_artifacts(
            asset_id, public_base_url
        )

        image_path: Path | None = None
        raw_img = enriched.get(primary_image_key) or enriched.get("preview_path")
        if raw_img:
            candidate = Path(str(raw_img))
            if candidate.is_file():
                image_path = candidate
        return enriched, image_path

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


_ACTIVITY_ARG_KEYS = ("name", "asset_name", "model", "preset", "target_faces", "upload_id", "asset_id", "job_id")


def _activity(event: str) -> None:
    """One timestamped line per remote event on stderr (backend/logs/remote-mcp-stderr.log)."""
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {event}", file=sys.stderr, flush=True)


def _client_label(request: web.Request) -> str:
    return request.headers.get("CF-Connecting-IP") or request.remote or "?"


def _describe_tool_call(msg: dict[str, Any]) -> str:
    params = msg.get("params") or {}
    args = params.get("arguments") or {}
    shown = ", ".join(f"{k}={args[k]}" for k in _ACTIVITY_ARG_KEYS if k in args)
    return f"{params.get('name', '?')}({shown})"


def create_http_app(
    *,
    api_token: str,
    public_url: str | None = None,
    service: AssetService | None = None,
) -> web.Application:
    """Build the aiohttp web application for Streamable HTTP MCP + artifact transfers."""
    remote_mcp = RemoteVishwakarmaMcpServer(
        service=service,
        public_url_override=public_url,
    )
    sessions: set[str] = set()

    def _is_authorized(request: web.Request, *, allow_query_token: bool = False) -> bool:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            candidate = auth[7:].strip()
            if hmac.compare_digest(candidate, api_token):
                return True
        if allow_query_token:
            q_tok = request.query.get("token", "").strip()
            if q_tok and hmac.compare_digest(q_tok, api_token):
                return True
        return False

    @web.middleware
    async def auth_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
        if request.method == "OPTIONS":
            return web.Response(
                status=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type, Mcp-Session-Id, X-Filename",
                },
            )
        if request.path == "/health":
            return await handler(request)

        allow_query = request.path.startswith("/artifacts/")
        if not _is_authorized(request, allow_query_token=allow_query):
            _activity(f"REJECTED  {request.method} {request.path} from {_client_label(request)} (missing or wrong token)")
            return web.json_response(
                {"error": "Unauthorized. Supply 'Authorization: Bearer <token>'."},
                status=401,
            )
        return await handler(request)

    async def handle_health(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "service": "vishwakarma-remote-mcp",
                "version": __version__,
            }
        )

    async def _dispatch(msg: dict[str, Any], public_base_url: str, client: str) -> dict[str, Any] | None:
        method = msg.get("method")
        if method == "initialize":
            info = (msg.get("params") or {}).get("clientInfo") or {}
            _activity(f"CONNECT   {info.get('name', 'client')} {info.get('version', '')} from {client}".rstrip())
        elif method == "tools/call":
            _activity(f"TOOL      {_describe_tool_call(msg)} started")
        started = time.monotonic()
        resp = await asyncio.to_thread(remote_mcp.handle_request, msg, public_base_url=public_base_url)
        if method == "tools/call":
            failed = resp is None or "error" in resp or bool((resp.get("result") or {}).get("isError"))
            _activity(
                f"TOOL      {_describe_tool_call(msg)} {'FAILED' if failed else 'done'} "
                f"in {time.monotonic() - started:.1f}s"
            )
        return resp

    async def handle_mcp_post(request: web.Request) -> web.Response:
        client = _client_label(request)
        try:
            body = await request.json()
        except Exception:
            return web.json_response(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error: invalid JSON"},
                },
                status=400,
            )

        public_base_url = remote_mcp.resolve_public_base_url(request)
        session_id = request.headers.get("Mcp-Session-Id")
        response_headers: dict[str, str] = {}

        if isinstance(body, list):
            responses = []
            for msg in body:
                if not isinstance(msg, dict):
                    continue
                if msg.get("method") == "initialize" and not session_id:
                    session_id = uuid.uuid4().hex
                    sessions.add(session_id)
                resp = await _dispatch(msg, public_base_url, client)
                if resp is not None:
                    responses.append(resp)
            if session_id:
                response_headers["Mcp-Session-Id"] = session_id
            if not responses:
                return web.Response(status=202, headers=response_headers)
            return web.json_response(responses, headers=response_headers)

        if not isinstance(body, dict):
            return web.json_response(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                },
                status=400,
            )

        if body.get("method") == "initialize":
            session_id = session_id or uuid.uuid4().hex
            sessions.add(session_id)
        if session_id:
            response_headers["Mcp-Session-Id"] = session_id

        resp = await _dispatch(body, public_base_url, client)
        if resp is None:
            return web.Response(status=202, headers=response_headers)
        return web.json_response(resp, headers=response_headers)

    async def handle_mcp_get(_request: web.Request) -> web.Response:
        return web.Response(
            status=405,
            headers={"Allow": "POST, DELETE"},
            text="Streamable HTTP MCP server: use POST /mcp for JSON-RPC requests.",
        )

    async def handle_mcp_delete(request: web.Request) -> web.Response:
        session_id = request.headers.get("Mcp-Session-Id")
        if session_id:
            sessions.discard(session_id)
        return web.json_response({"closed": True})

    async def handle_upload(request: web.Request) -> web.Response:
        content_type = request.headers.get("Content-Type", "")
        filename = request.headers.get("X-Filename", "concept.png")
        data = b""

        try:
            if content_type.startswith("multipart/"):
                reader = await request.multipart()
                while True:
                    part = await reader.next()
                    if part is None:
                        break
                    if part.name in ("file", "image", "glb") or part.filename:
                        filename = part.filename or filename
                        chunks = bytearray()
                        while True:
                            chunk = await part.read_chunk(65536)
                            if not chunk:
                                break
                            chunks.extend(chunk)
                            if len(chunks) > _MAX_UPLOAD_BYTES:
                                raise ConfigurationError(
                                    f"Upload exceeds {_MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit."
                                )
                        data = bytes(chunks)
                        break
            else:
                data = await request.read()

            info = await asyncio.to_thread(remote_mcp.registry.save_upload, filename, data)
            _activity(f"UPLOAD    {filename} ({len(data) // 1024} KB) from {_client_label(request)}")
            return web.json_response(info, status=201)
        except VishwakarmaError as exc:
            return web.json_response(exc.to_dict(), status=400)
        except Exception as exc:
            return web.json_response(
                {"error_type": type(exc).__name__, "message": str(exc)}, status=500
            )

    async def handle_artifact_download(request: web.Request) -> web.StreamResponse:
        asset_id = request.match_info["asset_id"]
        filename = request.match_info["filename"]
        try:
            target = remote_mcp.registry.resolve_artifact_file(asset_id, filename)
        except ConfigurationError as exc:
            return web.json_response(exc.to_dict(), status=400)

        _activity(f"DOWNLOAD  {asset_id}/{filename} by {_client_label(request)}")
        ctype, _ = mimetypes.guess_type(target.name)
        if target.suffix.lower() == ".glb":
            ctype = "model/gltf-binary"
        elif target.suffix.lower() == ".json":
            ctype = "application/json"
        return web.FileResponse(
            path=target,
            headers={"Content-Type": ctype or "application/octet-stream"},
        )

    app = web.Application(
        middlewares=[auth_middleware],
        client_max_size=_MAX_UPLOAD_BYTES + 1024 * 1024,
    )
    app.router.add_get("/health", handle_health)
    app.router.add_post("/mcp", handle_mcp_post)
    app.router.add_get("/mcp", handle_mcp_get)
    app.router.add_delete("/mcp", handle_mcp_delete)
    app.router.add_post("/upload", handle_upload)
    app.router.add_get("/artifacts/{asset_id}/{filename}", handle_artifact_download)
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vishwakarma-remote-mcp",
        description="Run Vishwakarma Streamable HTTP MCP + Artifact server for remote agents.",
    )
    parser.add_argument("--host", default=os.environ.get("VISHWAKARMA_REMOTE_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("VISHWAKARMA_REMOTE_PORT", "8765"))
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("VISHWAKARMA_API_TOKEN", ""),
        help="Bearer token for authentication (auto-generated if omitted).",
    )
    parser.add_argument(
        "--public-url",
        default=os.environ.get("VISHWAKARMA_PUBLIC_URL", ""),
        help="Optional public base URL override (auto-detected from tunnel headers if omitted).",
    )
    args = parser.parse_args(argv)

    token = args.token.strip() or secrets.token_urlsafe(32)
    app = create_http_app(api_token=token, public_url=args.public_url or None)

    print(
        f"[vishwakarma-remote-mcp] Listening on http://{args.host}:{args.port} "
        f"(MCP: /mcp, Upload: /upload, Artifacts: /artifacts/<asset_id>/<file>, Health: /health)",
        file=sys.stderr,
        flush=True,
    )
    web.run_app(app, host=args.host, port=args.port, print=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
