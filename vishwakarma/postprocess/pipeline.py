"""Coordinates mesh geometry normalization, PBR fixing, preview rendering, and metadata."""

from __future__ import annotations

from pathlib import Path
import tempfile
from typing import Any

from vishwakarma.config import BackendPaths
from vishwakarma.models import (
    AssetMetadata,
    ExportFormat,
    PipelineResult,
    PostProcessSpec,
    sanitize_asset_name,
)
from vishwakarma.postprocess.collider import recommend_collider
from vishwakarma.postprocess.fbx_exporter import convert_glb_to_unity_fbx
from vishwakarma.postprocess.geometry import (
    apply_postprocess_geometry,
    compute_scene_bounds,
    count_scene_topology,
    load_glb_scene,
)
from vishwakarma.postprocess.materials import (
    inspect_glb_materials_and_animations,
    inspect_glb_rig_and_clips,
    normalize_glb_materials,
)
from vishwakarma.postprocess.metadata import build_asset_metadata, save_asset_metadata
from vishwakarma.preview.renderer import PreviewRenderer


class AssetPostProcessor:
    """Deterministic post-processing pipeline producing `.fbx` + `.glb` + `.preview.png` + `.meta.json`."""

    def __init__(
        self,
        preview_renderer: PreviewRenderer,
        paths: BackendPaths | None = None,
    ) -> None:
        self._preview_renderer = preview_renderer
        self._paths = paths or BackendPaths.from_root()

    def process(
        self,
        *,
        source_glb_path: Path,
        output_dir: Path,
        asset_name: str,
        spec: PostProcessSpec,
        provenance: dict[str, Any] | None = None,
    ) -> PipelineResult:
        """Transform `source_glb_path` into a game-ready asset bundle inside `output_dir`."""
        spec.validate()
        safe_name = sanitize_asset_name(asset_name)
        output_dir.mkdir(parents=True, exist_ok=True)

        want_glb = spec.export_format in (ExportFormat.BOTH, ExportFormat.GLB)
        want_fbx = spec.export_format in (ExportFormat.BOTH, ExportFormat.FBX)

        out_glb = (output_dir / f"{safe_name}.glb").resolve()
        out_fbx = (output_dir / f"{safe_name}.fbx").resolve()
        out_meta = (output_dir / f"{safe_name}.meta.json").resolve()
        out_preview = (output_dir / f"{safe_name}.preview.png").resolve()

        scene = load_glb_scene(source_glb_path)
        transformed = apply_postprocess_geometry(scene, spec)
        verts, tris, watertight = count_scene_topology(transformed)
        b_min, b_max, _ = compute_scene_bounds(transformed)
        collider = recommend_collider(b_min, b_max)

        with tempfile.TemporaryDirectory(prefix="vk_post_") as tmp_str:
            working_glb = out_glb if want_glb else (Path(tmp_str) / f"{safe_name}.glb")
            transformed.export(str(working_glb), file_type="glb")

            materials_info, animations = normalize_glb_materials(
                working_glb, asset_name=safe_name, spec=spec
            )

            rendered_preview: Path | None = None
            if spec.render_preview:
                rendered_preview = self._preview_renderer.render_contact_sheet(
                    glb_path=working_glb,
                    output_png_path=out_preview,
                    tile_size=spec.preview_tile_size,
                    asset_label=safe_name,
                )

            final_fbx: Path | None = None
            if want_fbx:
                blender_exe = self._paths.require_blender_exe()
                convert_glb_to_unity_fbx(
                    blender_exe=blender_exe,
                    in_glb_path=working_glb,
                    out_fbx_path=out_fbx,
                    asset_name=safe_name,
                    bake_anim=bool(animations),
                )
                final_fbx = out_fbx

            final_glb = out_glb if want_glb else None
            metadata = build_asset_metadata(
                asset_name=safe_name,
                glb_path=final_glb,
                fbx_path=final_fbx,
                export_format=spec.export_format.value,
                meta_path=out_meta,
                preview_path=rendered_preview,
                pivot=spec.pivot.value,
                bounds_min=b_min,
                bounds_max=b_max,
                vertices=verts,
                triangles=tris,
                watertight=watertight,
                materials=materials_info,
                animations=animations,
                collider=collider,
                provenance=provenance or {},
            )

        save_asset_metadata(metadata, out_meta)

        return PipelineResult(
            glb_path=final_glb,
            fbx_path=final_fbx,
            meta_path=out_meta,
            preview_path=rendered_preview,
            metadata=metadata,
        )

    def inspect(
        self,
        *,
        glb_path: Path,
        output_dir: Path | None = None,
        render_preview: bool = True,
        preview_tile_size: int = 384,
    ) -> PipelineResult:
        """Inspect an existing GLB without modifying it, emitting `.meta.json` and `.preview.png`."""
        resolved_glb = glb_path.resolve()
        safe_name = sanitize_asset_name(resolved_glb.stem)
        target_dir = (output_dir or resolved_glb.parent).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)

        out_meta = (target_dir / f"{safe_name}.meta.json").resolve()
        out_preview = (target_dir / f"{safe_name}.preview.png").resolve()
        sibling_fbx = (resolved_glb.parent / f"{safe_name}.fbx").resolve()
        final_fbx = sibling_fbx if sibling_fbx.is_file() else None

        scene = load_glb_scene(resolved_glb)
        verts, tris, watertight = count_scene_topology(scene)
        b_min, b_max, _ = compute_scene_bounds(scene)
        materials_info, animations = inspect_glb_materials_and_animations(resolved_glb)
        rig_info, clip_details = inspect_glb_rig_and_clips(resolved_glb)
        collider = recommend_collider(b_min, b_max)

        pivot_detected = self._detect_pivot_convention(b_min, b_max)

        rendered_preview: Path | None = None
        if render_preview:
            rendered_preview = self._preview_renderer.render_contact_sheet(
                glb_path=resolved_glb,
                output_png_path=out_preview,
                tile_size=preview_tile_size,
                asset_label=safe_name,
            )

        existing_anim_preview = target_dir / f"{safe_name}.anim.png"
        metadata = build_asset_metadata(
            asset_name=safe_name,
            glb_path=resolved_glb,
            fbx_path=final_fbx,
            export_format="both" if final_fbx else "glb",
            meta_path=out_meta,
            preview_path=rendered_preview,
            pivot=pivot_detected,
            bounds_min=b_min,
            bounds_max=b_max,
            vertices=verts,
            triangles=tris,
            watertight=watertight,
            materials=materials_info,
            animations=animations,
            collider=collider,
            provenance={"mode": "inspect_only"},
            anim_preview_path=existing_anim_preview if existing_anim_preview.is_file() else None,
            animation_clips=clip_details,
            rig=rig_info,
        )
        save_asset_metadata(metadata, out_meta)

        return PipelineResult(
            glb_path=resolved_glb,
            fbx_path=final_fbx,
            meta_path=out_meta,
            preview_path=rendered_preview,
            metadata=metadata,
        )

    @staticmethod
    def _detect_pivot_convention(
        bounds_min: list[float], bounds_max: list[float]
    ) -> str:
        cx = 0.5 * (bounds_min[0] + bounds_max[0])
        cy = 0.5 * (bounds_min[1] + bounds_max[1])
        cz = 0.5 * (bounds_min[2] + bounds_max[2])
        tol = 0.02 * max(
            1e-3,
            bounds_max[0] - bounds_min[0],
            bounds_max[1] - bounds_min[1],
            bounds_max[2] - bounds_min[2],
        )
        if abs(cx) <= tol and abs(cz) <= tol and abs(bounds_min[1]) <= tol:
            return "bottom-center"
        if abs(cx) <= tol and abs(cy) <= tol and abs(cz) <= tol:
            return "center"
        return "custom"
