"""Shared Blender 4.x/5.x helpers for Unity-compliant FBX export with embedded textures."""

from __future__ import annotations

from collections import deque
from pathlib import Path

import bpy


def _find_upstream_image_node(socket) -> object | None:
    """Walk upstream shader links from `socket` to locate a feeding `TEX_IMAGE` node."""
    visited: set[object] = set()
    queue = deque(link.from_node for link in socket.links)
    while queue:
        node = queue.popleft()
        if node in visited:
            continue
        visited.add(node)
        if getattr(node, "type", None) == "TEX_IMAGE" and getattr(node, "image", None) is not None:
            return node
        for inp in getattr(node, "inputs", ()):
            if inp.is_linked:
                for link in inp.links:
                    queue.append(link.from_node)
    return None


def prepare_materials_for_fbx_export(tex_dir: Path, asset_name: str) -> int:
    """Materialize packed GLB images as named PNGs and wire Base Color directly for `io_scene_fbx`.

    Fixes two common Blender GLB -> Unity FBX pitfalls:
      1. Prevents generic `Image_0.png` collisions across assets when extracting textures in Unity.
      2. Bypasses intermediate glTF vertex-color/factor Mix nodes that hide diffuse textures from
         Blender's `PrincipledBSDFWrapper` during FBX export.
    """
    tex_dir.mkdir(parents=True, exist_ok=True)
    exported_count = 0

    for idx, img in enumerate(list(bpy.data.images)):
        if img.name in ("Render Result", "Viewer Node"):
            continue
        if img.size[0] <= 0 or img.size[1] <= 0:
            continue

        suffix = "BaseColor" if idx == 0 else f"Tex_{idx}"
        clean_stem = f"{asset_name}_{suffix}"
        out_png = (tex_dir / f"{clean_stem}.png").resolve()

        wrote_raw_png = False
        if img.packed_file is not None:
            raw_bytes = bytes(img.packed_file.data)
            if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                out_png.write_bytes(raw_bytes)
                wrote_raw_png = True

        if not wrote_raw_png:
            img.filepath_raw = str(out_png)
            img.file_format = "PNG"
            img.save()

        if img.packed_file is not None:
            try:
                img.unpack(method="REMOVE")
            except Exception:
                pass
        img.name = clean_stem
        img.filepath = str(out_png)
        img.filepath_raw = str(out_png)
        img.reload()
        exported_count += 1

    for mat in bpy.data.materials:
        if not mat.use_nodes or mat.node_tree is None:
            continue
        nodes = mat.node_tree.nodes
        bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        base_in = bsdf.inputs.get("Base Color")
        if base_in is not None and base_in.is_linked:
            direct_node = base_in.links[0].from_node
            if direct_node.type != "TEX_IMAGE":
                tex_node = _find_upstream_image_node(base_in)
                if tex_node is not None and "Color" in tex_node.outputs:
                    mat.node_tree.links.new(tex_node.outputs["Color"], base_in)

    return exported_count


def export_unity_fbx(
    out_fbx: Path,
    *,
    tex_dir: Path,
    asset_name: str,
    bake_anim: bool,
) -> dict[str, int]:
    """Export the current Blender scene to a Unity-standard binary `.fbx`."""
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    embedded_textures = prepare_materials_for_fbx_export(tex_dir, asset_name)

    out_fbx.parent.mkdir(parents=True, exist_ok=True)
    fbx_props = set(bpy.ops.export_scene.fbx.get_rna_type().properties.keys())
    desired_kwargs = {
        "filepath": str(out_fbx),
        "use_selection": False,
        "object_types": {"ARMATURE", "MESH", "EMPTY"},
        "global_scale": 1.0,
        "apply_unit_scale": True,
        "apply_scale_options": "FBX_SCALE_UNITS",
        "axis_forward": "-Z",
        "axis_up": "Y",
        "use_space_transform": True,
        "bake_space_transform": False,
        "mesh_smooth_type": "FACE",
        "use_mesh_modifiers": True,
        "add_leaf_bones": False,
        "primary_bone_axis": "Y",
        "secondary_bone_axis": "X",
        "armature_nodetype": "NULL",
        "bake_anim": bool(bake_anim),
        "bake_anim_use_all_bones": True,
        "bake_anim_use_nla_strips": True,
        "bake_anim_use_all_actions": False,
        "bake_anim_force_startend_keying": True,
        "bake_anim_step": 1.0,
        "bake_anim_simplify_factor": 0.0,
        "path_mode": "COPY",
        "embed_textures": True,
    }
    filtered_kwargs = {k: v for k, v in desired_kwargs.items() if k in fbx_props}
    bpy.ops.export_scene.fbx(**filtered_kwargs)

    return {
        "exported_fbx_size_bytes": out_fbx.stat().st_size,
        "embedded_textures": embedded_textures,
    }
