"""Renders 2x2 labeled contact-sheet PNGs for multimodal coding agent QA."""

from __future__ import annotations

import contextlib
import importlib
import io
from pathlib import Path
import sys
from typing import Any

from vishwakarma.config import BackendPaths


class PreviewRenderer:
    """Renders 4-view orthographic/3-quarter contact sheets from GLB files."""

    _VIEWS: tuple[tuple[str, float, float], ...] = (
        ("FRONT (+Z)", 0.0, 0.0),
        ("RIGHT (+X)", 0.0, 90.0),
        ("BACK (-Z)", 0.0, 180.0),
        ("3/4 PERSPECTIVE", 20.0, 35.0),
    )

    def __init__(self, paths: BackendPaths) -> None:
        self._paths = paths

    def render_contact_sheet(
        self,
        *,
        glb_path: Path,
        output_png_path: Path,
        tile_size: int = 384,
        asset_label: str = "",
    ) -> Path:
        """Render a 2x2 contact sheet to `output_png_path` and return its resolved path."""
        from PIL import Image, ImageDraw
        import trimesh

        loaded = trimesh.load(str(glb_path), force="mesh", process=False)
        bounds = loaded.bounds
        extents = (
            [round(float(bounds[1][i] - bounds[0][i]), 3) for i in range(3)]
            if bounds is not None
            else [0.0, 0.0, 0.0]
        )
        faces_count = int(len(loaded.faces))

        try:
            tiles = self._render_mesh_tiles(loaded, tile_size=tile_size)
        except Exception:
            tiles = self._render_cpu_fallback_tiles(loaded, tile_size=tile_size)

        header_h = 44
        sheet = Image.new("RGB", (tile_size * 2, header_h + tile_size * 2), (26, 29, 36))
        draw = ImageDraw.Draw(sheet)

        title = asset_label or glb_path.stem
        summary = (
            f"{title}  |  Dims: {extents[0]}x{extents[1]}x{extents[2]}m  "
            f"|  Tris: {faces_count:,}  |  glTF: +Y Up, +Z Front"
        )
        draw.text((14, 14), summary, fill=(235, 240, 248))

        positions = (
            (0, header_h),
            (tile_size, header_h),
            (0, header_h + tile_size),
            (tile_size, header_h + tile_size),
        )
        for (label, _, _), tile, (px, py) in zip(self._VIEWS, tiles, positions):
            tile_draw = ImageDraw.Draw(tile)
            tile_draw.rectangle((8, 8, 152, 30), fill=(26, 29, 36))
            tile_draw.text((14, 13), label, fill=(240, 244, 250))
            tile_draw.rectangle(
                (0, 0, tile_size - 1, tile_size - 1), outline=(205, 210, 220), width=1
            )
            sheet.paste(tile, (px, py))

        output_png_path.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(str(output_png_path), format="PNG", optimize=True)
        return output_png_path.resolve()

    def _render_mesh_tiles(self, mesh: Any, *, tile_size: int) -> list[Any]:
        """Render textured/shaded tiles via `MeshRender` (native GPU or pure-PyTorch rasterizer)."""
        import numpy as np
        from PIL import Image
        import torch
        import torch.nn.functional as F

        fallback_dir = str((Path(__file__).resolve().parents[1] / "rasterizer_fallback").resolve())
        comfy_str = str(self._paths.comfyui_dir)
        nodes_str = str(self._paths.custom_nodes_dir)
        for extra_path in (fallback_dir, comfy_str, nodes_str):
            if extra_path not in sys.path:
                sys.path.insert(0, extra_path)

        device_str = "cuda" if torch.cuda.is_available() else "cpu"

        # Redirect stray print() calls inside MeshRender so stdout stays clean for MCP stdio.
        with contextlib.redirect_stdout(io.StringIO()):
            module = importlib.import_module(
                "ComfyUI-Hunyuan3DWrapper.hy3dgen.texgen.differentiable_renderer.mesh_render"
            )
            renderer = module.MeshRender(
                default_resolution=tile_size,
                texture_size=1024,
                device=device_str,
            )
            renderer.load_mesh(mesh.copy())

        material = getattr(mesh.visual, "material", None)
        tex_img = None
        if material is not None:
            tex_img = getattr(material, "baseColorTexture", None) or getattr(
                material, "image", None
            )
        has_uv_tex = (
            tex_img is not None
            and renderer.vtx_uv is not None
            and renderer.uv_idx is not None
        )
        if has_uv_tex:
            renderer.set_texture(np.asarray(tex_img.convert("RGB"), dtype=np.float32) / 255.0)

        tiles: list[Image.Image] = []
        try:
            with torch.inference_mode():
                bg = torch.tensor([0.93, 0.94, 0.96], device=renderer.device)
                for _, elev, azim in self._VIEWS:
                    if has_uv_tex:
                        view = module.get_mv_matrix(
                            elev=elev,
                            azim=azim,
                            camera_distance=renderer.camera_distance,
                            center=None,
                        )
                        proj = np.matmul(renderer.camera_proj_mat, view).astype(np.float32)
                        clip = module.transform_pos(proj, renderer.vtx_pos)
                        raster, _ = renderer.raster_rasterize(
                            clip, renderer.pos_idx, [tile_size, tile_size]
                        )
                        uv, _ = renderer.raster_interpolate(
                            renderer.vtx_uv, raster, renderer.uv_idx
                        )
                        colour = F.grid_sample(
                            renderer.tex.permute(2, 0, 1).unsqueeze(0),
                            uv * 2.0 - 1.0,
                            mode="bilinear",
                            padding_mode="border",
                            align_corners=False,
                        )[0].permute(1, 2, 0)
                        mask = (raster[0, ..., -1:] > 0).float()
                        composited = colour * mask + bg * (1.0 - mask)
                        arr = (composited.clamp(0.0, 1.0).cpu().numpy() * 255.0).astype(
                            np.uint8
                        )
                        tiles.append(Image.fromarray(arr))
                    else:
                        normal_rgb, mask = renderer.render_normal(
                            elev,
                            azim,
                            bg_color=[0.93, 0.94, 0.96],
                            use_abs_coor=False,
                            return_type="th",
                        )
                        # Convert view-space normal into clean studio clay shading
                        n = normal_rgb * 2.0 - 1.0
                        n = n / (torch.norm(n, dim=-1, keepdim=True) + 1e-6)
                        light_dir = torch.tensor(
                            [0.35, 0.55, -0.75], device=n.device
                        )
                        ndotl = (
                            n[..., 0] * light_dir[0]
                            + n[..., 1] * light_dir[1]
                            + n[..., 2] * light_dir[2]
                        ).clamp(0.0, 1.0)
                        clay = (0.28 + 0.65 * ndotl).unsqueeze(-1).repeat(1, 1, 3)
                        composited = clay * mask + bg * (1.0 - mask)
                        arr = (composited.clamp(0.0, 1.0).cpu().numpy() * 255.0).astype(
                            np.uint8
                        )
                        tiles.append(Image.fromarray(arr))
        finally:
            del renderer
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

        return tiles

    def _render_cpu_fallback_tiles(self, mesh: Any, *, tile_size: int) -> list[Any]:
        """Pure-CPU painter's-algorithm shaded fallback when CUDA is unavailable."""
        import math
        import numpy as np
        from PIL import Image, ImageDraw

        verts = np.asarray(mesh.vertices, dtype=np.float32)
        faces = np.asarray(mesh.faces, dtype=np.int32)
        center = 0.5 * (verts.max(axis=0) + verts.min(axis=0))
        centered = verts - center
        radius = float(np.linalg.norm(centered, axis=1).max()) or 1.0
        norm_verts = centered / radius

        # Decimate draw list if huge so CPU fallback stays instant
        step = max(1, len(faces) // 6000)
        sample_faces = faces[::step]

        tiles: list[Image.Image] = []
        for _, elev, azim in self._VIEWS:
            ya = math.radians(-azim)
            xa = math.radians(elev)
            ry = np.array(
                [
                    [math.cos(ya), 0.0, math.sin(ya)],
                    [0.0, 1.0, 0.0],
                    [-math.sin(ya), 0.0, math.cos(ya)],
                ],
                dtype=np.float32,
            )
            rx = np.array(
                [
                    [1.0, 0.0, 0.0],
                    [0.0, math.cos(xa), -math.sin(xa)],
                    [0.0, math.sin(xa), math.cos(xa)],
                ],
                dtype=np.float32,
            )
            rot = rx @ ry
            rv = norm_verts @ rot.T

            tris = rv[sample_faces]
            v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
            normals = np.cross(v1 - v0, v2 - v0)
            norms = np.linalg.norm(normals, axis=1, keepdims=True) + 1e-8
            normals = normals / norms

            depths = tris[:, :, 2].mean(axis=1)
            order = np.argsort(depths)

            img = Image.new("RGB", (tile_size, tile_size), (237, 240, 245))
            draw = ImageDraw.Draw(img)
            half = tile_size * 0.5
            scale = tile_size * 0.40

            light = np.array([0.35, 0.55, 0.75], dtype=np.float32)
            for idx in order:
                n = normals[idx]
                if n[2] < -0.15:
                    continue
                shade = int(max(55.0, min(235.0, (0.32 + 0.65 * max(0.0, float(n @ light))) * 235.0)))
                pts = [
                    (float(half + pt[0] * scale), float(half - pt[1] * scale))
                    for pt in tris[idx]
                ]
                draw.polygon(pts, fill=(shade, shade, int(min(255, shade * 1.04))))
            tiles.append(img)

        return tiles
