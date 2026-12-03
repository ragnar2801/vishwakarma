"""Constructs and persists deterministic `.meta.json` sidecar files for agents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from vishwakarma.models import AssetMetadata, ColliderRecommendation


def build_asset_metadata(
    *,
    asset_name: str,
    glb_path: Path | None,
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
    fbx_path: Path | None = None,
    export_format: str = "both",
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

    is_rigged_or_animated = bool(animations or animation_clips or rig)
    threejs_info: dict[str, Any] = {
        "loader": "THREE.GLTFLoader",
        "file": glb_path.name if glb_path else None,
        "scale": [1.0, 1.0, 1.0],
        "ground_placement_y": ground_y_offset,
        "forward_vector": [0, 0, 1],
        "notes": (
            "Model uses 1 unit = 1 meter, +Y up, +Z forward, metallicFactor normalized "
            "for standard directional/ambient lighting without requiring an HDRI envMap."
        ),
    }
    if is_rigged_or_animated:
        threejs_info["clone_helper"] = "SkeletonUtils.clone(gltf.scene)"
        threejs_info["animation_player"] = "THREE.AnimationMixer"
        threejs_info["notes"] += (
            " Skinned mesh: ALWAYS clone via SkeletonUtils.clone(gltf.scene) "
            "(never gltf.scene.clone())."
        )

    has_fbx = fbx_path is not None and fbx_path.is_file()
    has_glb = glb_path is not None and glb_path.is_file()

    if has_fbx and fbx_path is not None:
        rig_mode = str((rig or {}).get("mode") or "")
        rig_type = str((rig or {}).get("rig_type") or "")
        if rig_mode in ("humanoid_rig", "humanoid") or rig_type.startswith("mixamo"):
            unity_anim_type = "Humanoid"
            unity_notes = (
                "Exported with FBX_SCALE_UNITS, -Z forward / Y up, no leaf bones, and embedded PNG textures. "
                "In Unity ModelImporter: keep Scale Factor = 1, Convert Units = true, tick Bake Axis Conversion, "
                "set Rig -> Animation Type = Humanoid (Create From This Model), and drive runtime weapons/IK "
                "with com.unity.animation.rigging (RigBuilder + TwoBoneIKConstraint + MultiAimConstraint)."
            )
        elif rig is not None:
            unity_anim_type = "Generic"
            unity_notes = (
                "Exported as Generic rigged FBX (FBX_SCALE_UNITS, no leaf bones, embedded PNG textures). "
                "Tick Bake Axis Conversion in Unity ModelImporter and set Rig -> Animation Type = Generic."
            )
        else:
            unity_anim_type = "None"
            unity_notes = (
                "Static Unity FBX (FBX_SCALE_UNITS, 1 unit = 1 meter, embedded PNG textures). "
                "Tick Bake Axis Conversion in ModelImporter. For runtime guns/props with "
                "com.unity.animation.rigging, add empty RightHandGrip, LeftHandGrip, and Muzzle child transforms."
            )
        unity_info: dict[str, Any] = {
            "importer": "Unity Native FBX ModelImporter",
            "file": fbx_path.name,
            "scale": [1.0, 1.0, 1.0],
            "scale_factor": 1.0,
            "convert_units": True,
            "bake_axis_conversion": True,
            "animation_type": unity_anim_type,
            "ground_placement_y": ground_y_offset,
            "notes": unity_notes,
        }
    else:
        unity_info = {
            "importer": "com.unity.cloud.gltfast (glTFast)",
            "file": glb_path.name if glb_path else None,
            "scale": [1.0, 1.0, 1.0],
            "ground_placement_y": ground_y_offset,
            "notes": (
                "glTFast imports static GLBs at 1 unit = 1 meter. For Mecanim Humanoid characters, "
                "re-run with --format both or --format fbx to emit a native Unity .fbx."
            ),
        }

    fbx_size = fbx_path.stat().st_size if (has_fbx and fbx_path is not None) else None
    primary_size = (
        glb_path.stat().st_size
        if (has_glb and glb_path is not None)
        else (fbx_size or 0)
    )

    return AssetMetadata(
        schema_version="1.2",
        name=asset_name,
        glb_file=glb_path.name if (has_glb and glb_path is not None) else None,
        glb_path=str(glb_path.resolve()) if (has_glb and glb_path is not None) else None,
        meta_file=meta_path.name,
        meta_path=str(meta_path.resolve()),
        preview_file=preview_path.name if preview_path else None,
        preview_path=str(preview_path.resolve()) if preview_path else None,
        file_size_bytes=primary_size,
        coordinate_system={
            "standard": "glTF 2.0 (+Z fwd, +Y up) & Unity FBX (1 unit = 1 meter)",
            "handedness": "right-handed (GLB) / Unity ModelImporter (FBX)",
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
            "unity": unity_info,
            "threejs": threejs_info,
        },
        provenance=provenance,
        fbx_file=fbx_path.name if (has_fbx and fbx_path is not None) else None,
        fbx_path=str(fbx_path.resolve()) if (has_fbx and fbx_path is not None) else None,
        fbx_size_bytes=fbx_size,
        export_format=export_format,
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
