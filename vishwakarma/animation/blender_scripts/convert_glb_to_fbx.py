"""Headless Blender script converting a normalized `.glb` into a Unity-ready `.fbx`."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import bpy

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from fbx_common import export_unity_fbx  # noqa: E402


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1 :]
    cfg_path = Path(args[0]).resolve()
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    in_glb = Path(cfg["in_glb"]).resolve()
    out_fbx = Path(cfg["out_fbx"]).resolve()
    tex_dir = Path(cfg["tex_dir"]).resolve()
    asset_name = str(cfg.get("asset_name") or out_fbx.stem)
    bake_anim = bool(cfg.get("bake_anim", False))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(in_glb))

    has_armature = any(obj.type == "ARMATURE" for obj in bpy.context.scene.objects)
    for obj in list(bpy.context.scene.objects):
        if obj.type not in ("ARMATURE", "MESH", "EMPTY"):
            bpy.data.objects.remove(obj, do_unlink=True)

    if not has_armature:
        bpy.ops.object.select_all(action="DESELECT")
        meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
        for m_obj in meshes:
            mw = m_obj.matrix_world.copy()
            m_obj.parent = None
            m_obj.matrix_world = mw
            m_obj.select_set(True)
        for e_obj in list(bpy.context.scene.objects):
            if e_obj.type == "EMPTY" and len(e_obj.children) == 0:
                bpy.data.objects.remove(e_obj, do_unlink=True)
        if meshes:
            bpy.context.view_layer.objects.active = meshes[0]
            bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    stats = export_unity_fbx(
        out_fbx,
        tex_dir=tex_dir,
        asset_name=asset_name,
        bake_anim=bake_anim and has_armature,
    )
    if cfg.get("report_path"):
        Path(cfg["report_path"]).write_text(json.dumps(stats, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
