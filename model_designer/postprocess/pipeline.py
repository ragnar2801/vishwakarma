"""Coordinates mesh geometry normalization, PBR fixing, preview rendering, and metadata."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from model_designer.models import (
    AssetMetadata,
    PipelineResult,
    PostProcessSpec,
    sanitize_asset_name,
)
from model_designer.postprocess.collider import recommend_collider
from model_designer.postprocess.geometry import (
    apply_postprocess_geometry,
    compute_scene_bounds,
    count_scene_topology,
    load_glb_scene,
)
from model_designer.postprocess.materials import (
    inspect_glb_materials_and_animations,
    inspect_glb_rig_and_clips,
    normalize_glb_materials,
)
from model_designer.postprocess.metadata import build_asset_metadata, save_asset_metadata
from model_designer.preview.renderer import PreviewRenderer


class AssetPostProcessor:
    """Deterministic post-processing pipeline producing `.glb` + `.preview.png` + `.meta.json`."""

    def __init__(self, preview_renderer: PreviewRenderer) -> None:
        self._preview_renderer = preview_renderer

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

        out_glb = (output_dir / f"{safe_name}.glb").resolve()
        out_meta = (output_dir / f"{safe_name}.meta.json").resolve()
        out_preview = (output_dir / f"{safe_name}.preview.png").resolve()

        scene = load_glb_scene(source_glb_path)
        transformed = apply_postprocess_geometry(scene, spec)
        transformed.export(str(out_glb), file_type="glb")

        materials_info, animations = normalize_glb_materials(
            out_glb, asset_name=safe_name, spec=spec
        )
        verts, tris, watertight = count_scene_topology(transformed)
        b_min, b_max, _ = compute_scene_bounds(transformed)
        collider = recommend_collider(b_min, b_max)

        rendered_preview: Path | None = None
        if spec.render_preview:
            rendered_preview = self._preview_renderer.render_contact_sheet(
                glb_path=out_glb,
                output_png_path=out_preview,
                tile_size=spec.preview_tile_size,
                asset_label=safe_name,
            )

        metadata = build_asset_metadata(
            asset_name=safe_name,
            glb_path=out_glb,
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
            glb_path=out_glb,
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
