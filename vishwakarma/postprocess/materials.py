"""GLB PBR material normalization for Unity and standard glTF compatibility."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vishwakarma.exceptions import AssetProcessingError
from vishwakarma.models import PostProcessSpec


def normalize_glb_materials(
    glb_path: Path,
    *,
    asset_name: str,
    spec: PostProcessSpec,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Patch exported GLB PBR material factors and return `(materials_info, animations)`."""
    import pygltflib

    try:
        gltf = pygltflib.GLTF2().load(str(glb_path))
    except Exception as exc:
        raise AssetProcessingError(f"Failed to parse GLB binary {glb_path}: {exc}") from exc

    if not gltf.materials:
        gltf.materials = [
            pygltflib.Material(
                name=f"{asset_name}_mat_0",
                doubleSided=spec.double_sided,
                pbrMetallicRoughness=pygltflib.PbrMetallicRoughness(
                    baseColorFactor=[1.0, 1.0, 1.0, 1.0],
                    metallicFactor=spec.metallic_factor,
                    roughnessFactor=spec.roughness_factor,
                ),
            )
        ]
        for mesh in gltf.meshes or []:
            for prim in mesh.primitives or []:
                if prim.material is None:
                    prim.material = 0
    else:
        for idx, mat in enumerate(gltf.materials):
            if not mat.name:
                mat.name = f"{asset_name}_mat_{idx}"
            mat.doubleSided = bool(spec.double_sided)
            if mat.pbrMetallicRoughness is None:
                mat.pbrMetallicRoughness = pygltflib.PbrMetallicRoughness()
            pbr = mat.pbrMetallicRoughness
            if not pbr.baseColorFactor:
                pbr.baseColorFactor = [1.0, 1.0, 1.0, 1.0]
            # Critical fix: trimesh defaults metallicFactor to 1.0 when exporting textured
            # meshes, causing dark non-metal diffuse shading without a reflection probe/envMap.
            pbr.metallicFactor = float(spec.metallic_factor)
            pbr.roughnessFactor = float(spec.roughness_factor)

    gltf.save_binary(str(glb_path))

    materials_summary: list[dict[str, Any]] = []
    for idx, mat in enumerate(gltf.materials or []):
        pbr = mat.pbrMetallicRoughness
        has_base_tex = bool(pbr and pbr.baseColorTexture is not None)
        materials_summary.append(
            {
                "index": idx,
                "name": mat.name,
                "metallic_factor": pbr.metallicFactor if pbr else None,
                "roughness_factor": pbr.roughnessFactor if pbr else None,
                "has_base_color_texture": has_base_tex,
                "double_sided": bool(mat.doubleSided),
            }
        )

    animations = [
        anim.name or f"clip_{idx}"
        for idx, anim in enumerate(gltf.animations or [])
    ]
    return materials_summary, animations


def inspect_glb_materials_and_animations(
    glb_path: Path,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Read-only inspection of materials and animation clips inside a GLB."""
    import pygltflib

    gltf = pygltflib.GLTF2().load(str(glb_path))
    materials_summary: list[dict[str, Any]] = []
    for idx, mat in enumerate(gltf.materials or []):
        pbr = mat.pbrMetallicRoughness
        materials_summary.append(
            {
                "index": idx,
                "name": mat.name or f"mat_{idx}",
                "metallic_factor": pbr.metallicFactor if pbr else None,
                "roughness_factor": pbr.roughnessFactor if pbr else None,
                "has_base_color_texture": bool(pbr and pbr.baseColorTexture is not None),
                "double_sided": bool(mat.doubleSided),
            }
        )
    animations = [
        anim.name or f"clip_{idx}"
        for idx, anim in enumerate(gltf.animations or [])
    ]
    return materials_summary, animations


def inspect_glb_rig_and_clips(
    glb_path: Path,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Extract skeleton skin/socket info and per-clip timing metadata from any GLB."""
    import pygltflib

    gltf = pygltflib.GLTF2().load(str(glb_path))
    nodes = gltf.nodes or []
    accessors = gltf.accessors or []

    rig_info: dict[str, Any] | None = None
    if gltf.skins:
        skin = gltf.skins[0]
        bone_names = [
            nodes[j].name or f"joint_{j}"
            for j in (skin.joints or [])
            if 0 <= j < len(nodes)
        ]
        sockets: dict[str, str] = {}
        socket_candidates = {
            "hand_r": ("mixamorig:RightHand", "DEF-hand.R", "hand_r", "hand.R", "RightHand"),
            "hand_l": ("mixamorig:LeftHand", "DEF-hand.L", "hand_l", "hand.L", "LeftHand"),
            "head": ("mixamorig:Head", "DEF-head", "head", "Head"),
            "chest": ("mixamorig:Spine2", "DEF-spine.003", "chest", "spine2", "Spine2"),
            "hips": ("mixamorig:Hips", "DEF-hips", "hips", "pelvis", "root", "Hips"),
        }
        bone_set = set(bone_names)
        for sock_key, candidates in socket_candidates.items():
            for cand in candidates:
                if cand in bone_set:
                    sockets[sock_key] = cand
                    break
        rig_info = {
            "skin_name": skin.name or "Armature",
            "bone_count": len(bone_names),
            "bones": bone_names,
            "sockets": sockets,
        }

    clip_details: list[dict[str, Any]] = []
    for idx, anim in enumerate(gltf.animations or []):
        min_t: float | None = None
        max_t: float | None = None
        max_keys = 0
        for sampler in anim.samplers or []:
            if sampler.input is not None and 0 <= sampler.input < len(accessors):
                acc = accessors[sampler.input]
                max_keys = max(max_keys, int(acc.count or 0))
                if acc.min:
                    t0 = float(acc.min[0])
                    min_t = t0 if min_t is None else min(min_t, t0)
                if acc.max:
                    t1 = float(acc.max[0])
                    max_t = t1 if max_t is None else max(max_t, t1)
        duration_s = round(max(0.0, (max_t or 0.0) - (min_t or 0.0)), 4)
        cname = anim.name or f"clip_{idx}"
        clip_details.append(
            {
                "name": cname,
                "keyframes": max_keys,
                "duration_s": duration_s,
                "loop": any(
                    tok in cname.lower()
                    for tok in ("idle", "walk", "run", "jog", "sprint", "trot", "gallop", "swim", "dance", "loop", "drive", "crouch_fwd", "crouch_walk")
                ),
            }
        )
    return rig_info, clip_details
