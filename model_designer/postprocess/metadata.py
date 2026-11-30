"""Constructs and persists deterministic `.meta.json` sidecar files for agents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from model_designer.models import AssetMetadata, ColliderRecommendation


def build_asset_metadata(
    *,
    asset_name: str,
    glb_path: Path,
    meta_path: Path,
    preview_path: Path | None,
    pivot: str,
    bounds_min: list[float],
    bounds_max: list[float],
    vertices: int,
    triangles: int,
    watertight: bool,
    materials: list[dict[str, Any]],
    animations: list[str],
    collider: ColliderRecommendation,
    provenance: dict[str, Any],
    anim_preview_path: Path | None = None,
    animation_clips: list[dict[str, Any]] | None = None,
    rig: dict[str, Any] | None = None,
) -> AssetMetadata:
    """Assemble the complete agent-readable sidecar manifest."""
    dx = round(bounds_max[0] - bounds_min[0], 4)
    dy = round(bounds_max[1] - bounds_min[1], 4)
    dz = round(bounds_max[2] - bounds_min[2], 4)
    b_min_rounded = [0.0 if abs(v) < 1e-9 else round(v, 4) for v in bounds_min]
    b_max_rounded = [0.0 if abs(v) < 1e-9 else round(v, 4) for v in bounds_max]

    raw_ground_y = round(-bounds_min[1], 4)
    ground_y_offset = 0.0 if abs(raw_ground_y) < 1e-9 else raw_ground_y

    is_animated = bool(animations or animation_clips or rig)
    threejs_info: dict[str, Any] = {
        "loader": "THREE.GLTFLoader",
        "scale": [1.0, 1.0, 1.0],
        "ground_placement_y": ground_y_offset,
        "forward_vector": [0, 0, 1],
        "notes": (
            "Model uses 1 unit = 1 meter, +Y up, +Z forward, metallicFactor normalized "
            "for standard directional/ambient lighting without requiring an HDRI envMap."
        ),
    }
    if is_animated:
        threejs_info["clone_helper"] = "SkeletonUtils.clone(gltf.scene)"
        threejs_info["animation_player"] = "THREE.AnimationMixer"
        threejs_info["notes"] += (
            " Skinned mesh: ALWAYS clone via SkeletonUtils.clone(gltf.scene) "
            "(never gltf.scene.clone()) and match locomotion timeScale to moveSpeed / estimated_stride_m."
        )

    return AssetMetadata(
        schema_version="1.1",
        name=asset_name,
        glb_file=glb_path.name,
        glb_path=str(glb_path.resolve()),
        meta_file=meta_path.name,
        meta_path=str(meta_path.resolve()),
        preview_file=preview_path.name if preview_path else None,
        preview_path=str(preview_path.resolve()) if preview_path else None,
        file_size_bytes=glb_path.stat().st_size,
        coordinate_system={
            "standard": "glTF 2.0",
            "handedness": "right-handed",
            "up": "+Y",
            "forward": "+Z",
            "right": "+X",
            "units": "meters",
        },
        pivot=pivot,
        origin_m=[0.0, 0.0, 0.0],
        dimensions_m={"x": dx, "y": dy, "z": dz},
        bounds_min_m=b_min_rounded,
        bounds_max_m=b_max_rounded,
        geometry={
            "vertices": vertices,
            "triangles": triangles,
            "watertight": watertight,
        },
        materials=materials,
        collider=collider.to_dict(),
        animations=animations,
        engine_integration={
            "threejs": threejs_info,
            "unity": {
                "importer": "com.unity.cloud.gltfast (glTFast)",
                "scale": [1.0, 1.0, 1.0],
                "ground_placement_y": ground_y_offset,
                "notes": (
                    "glTFast automatically converts right-handed glTF (+Z forward) into "
                    "Unity left-handed coordinates at 1 unit = 1 meter."
                ),
            },
        },
        provenance=provenance,
        anim_preview_file=anim_preview_path.name if anim_preview_path else None,
        anim_preview_path=str(anim_preview_path.resolve()) if anim_preview_path else None,
        animation_clips=animation_clips or [],
        rig=rig,
    )


def save_asset_metadata(metadata: AssetMetadata, meta_path: Path) -> None:
    """Write `AssetMetadata` as formatted UTF-8 JSON."""
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(
        json.dumps(metadata.to_dict(), indent=2),
        encoding="utf-8",
    )
