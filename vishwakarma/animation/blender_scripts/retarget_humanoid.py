"""Headless Blender 5.x script: MIA Mixamo armature + T-pose rest + CC0 Quaternius retargeting."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import time

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from fbx_common import export_unity_fbx  # noqa: E402

FINGER_KEYWORDS = ("Thumb", "Index", "Middle", "Ring", "Pinky")


def _is_finger_bone(name: str) -> bool:
    return any(k in name for k in FINGER_KEYWORDS)


def _nearest_vertex_map(query_pts: np.ndarray, ref_pts: np.ndarray) -> np.ndarray:
    n_pts = query_pts.shape[0]
    indices = np.empty(n_pts, dtype=np.int64)
    chunk = 512
    for start in range(0, n_pts, chunk):
        q = query_pts[start : start + chunk]
        diff = q[:, None, :] - ref_pts[None, :, :]
        dist_sq = np.sum(diff * diff, axis=-1)
        indices[start : start + chunk] = np.argmin(dist_sq, axis=-1)
    return indices


def _limit_and_normalize_vertex_weights(mesh_obj, max_influences: int = 4) -> None:
    vgroups = mesh_obj.vertex_groups
    for v in mesh_obj.data.vertices:
        raw = [(g.group, float(g.weight)) for g in v.groups if g.weight > 1e-5]
        if not raw:
            continue
        raw.sort(key=lambda item: item[1], reverse=True)
        kept = raw[:max_influences]
        dropped = raw[max_influences:]
        for grp_idx, _ in dropped:
            vgroups[grp_idx].remove([v.index])
        total = sum(w for _, w in kept)
        if total > 1e-8:
            for grp_idx, w in kept:
                vgroups[grp_idx].add([v.index], w / total, "REPLACE")
    mesh_obj.data.update()


def _apply_pose_to_rest(
    armature_obj,
    pose: np.ndarray,
    bones_idx_dict: dict[str, int],
    parent_indices: np.ndarray,
    input_meshes: list,
    mia_joints: np.ndarray,
    template_bone_data: dict,
    include_fingers: bool,
) -> None:
    def ortho6d_to_matrix(ortho6d: np.ndarray) -> np.ndarray:
        x_raw = ortho6d[:3]
        y_raw = ortho6d[3:6]
        x = x_raw / (np.linalg.norm(x_raw) + 1e-8)
        z = np.cross(x, y_raw)
        z = z / (np.linalg.norm(z) + 1e-8)
        y = np.cross(z, x)
        return np.column_stack([x, y, z])

    def get_rotation_about_point(rotation: np.ndarray, point: np.ndarray) -> np.ndarray:
        transform = np.eye(4)
        transform[:3, :3] = rotation
        transform[:3, 3] = point - rotation @ point
        return transform

    k_bones = pose.shape[0]
    rot_matrices = np.zeros((k_bones, 3, 3))
    for i in range(k_bones):
        rot_matrices[i] = ortho6d_to_matrix(pose[i])

    pose_global = np.zeros((k_bones, 4, 4))
    for i in range(k_bones):
        pose_global[i] = get_rotation_about_point(rot_matrices[i], mia_joints[i])

    posed_joints = mia_joints.copy()
    for i in range(1, k_bones):
        parent_idx = int(parent_indices[i])
        parent_matrix = pose_global[parent_idx]
        posed_joints[i] = parent_matrix[:3, :3] @ mia_joints[i] + parent_matrix[:3, 3]
        matrix = get_rotation_about_point(rot_matrices[i], mia_joints[i])
        matrix[:3, 3] += posed_joints[i] - mia_joints[i]
        pose_global[i] = matrix

    pose_global[0] = np.eye(4)

    bpy.context.view_layer.objects.active = armature_obj
    bpy.ops.object.mode_set(mode="POSE")
    for bone_name, idx in bones_idx_dict.items():
        pbone = armature_obj.pose.bones.get(bone_name)
        if pbone is None:
            continue
        if not include_fingers and _is_finger_bone(bone_name):
            continue
        pose_matrix = Matrix(pose_global[idx].tolist())
        pbone.matrix = pose_matrix @ pbone.bone.matrix_local
        bpy.context.view_layer.update()

    for bone_name in bones_idx_dict:
        pbone = armature_obj.pose.bones.get(bone_name)
        if pbone:
            pbone.location = (0, 0, 0)
    bpy.context.view_layer.update()
    bpy.ops.object.mode_set(mode="OBJECT")

    for mesh_obj in input_meshes:
        bpy.context.view_layer.objects.active = mesh_obj
        for mod in mesh_obj.modifiers:
            if mod.type == "ARMATURE":
                bpy.ops.object.modifier_apply(modifier=mod.name)
                break

    bpy.context.view_layer.objects.active = armature_obj
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.armature_apply(selected=False)
    bpy.ops.object.mode_set(mode="OBJECT")

    if template_bone_data:
        bpy.ops.object.mode_set(mode="EDIT")
        for bone in armature_obj.data.edit_bones:
            if bone.name in template_bone_data:
                bone.align_roll(Vector(template_bone_data[bone.name]["z_axis"]))
        bpy.ops.object.mode_set(mode="OBJECT")

    for mesh_obj in input_meshes:
        mod = mesh_obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = armature_obj
        mod.use_vertex_groups = True

    bpy.context.view_layer.objects.active = armature_obj
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.select_all(action="SELECT")
    bpy.ops.pose.transforms_clear()
    bpy.ops.object.mode_set(mode="OBJECT")


def _assign_action(arm_obj, act) -> None:
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act
    if hasattr(act, "slots") and len(act.slots) > 0:
        arm_obj.animation_data.action_slot = act.slots[0]


def _build_and_retarget(cfg: dict) -> dict:
    t0 = time.perf_counter()
    orig_glb = Path(cfg["orig_glb"])
    mia_npz = Path(cfg["mia_npz"])
    mixamo_fbx = Path(cfg["mixamo_fbx"])
    tpose_only = bool(cfg.get("tpose_only", False))
    quat_gltf = Path(cfg["quat_gltf"]) if cfg.get("quat_gltf") else None
    out_glb = Path(cfg["out_glb"])
    out_fbx = Path(cfg["out_fbx"]) if cfg.get("out_fbx") else None
    tex_dir = Path(cfg["tex_dir"]) if cfg.get("tex_dir") else (out_glb.parent / "_fbx_tex")
    asset_name = str(cfg.get("asset_name") or (out_fbx.stem if out_fbx else out_glb.stem))
    include_fingers = bool(cfg.get("include_fingers", False))
    lock_root_xz = bool(cfg.get("lock_root_xz", False))
    bone_map: dict[str, str] = dict(cfg.get("mixamo_to_quat") or {})
    clips_spec: list[dict] = list(cfg.get("clips") or [])

    npz = np.load(str(mia_npz), allow_pickle=True)
    mia_verts = npz["mia_verts"]
    global_matrix = npz["global_matrix"]
    joints = npz["joints"]
    joints_tail = npz["joints_tail"]
    bw = npz["bw"].copy()
    pose = npz["pose"]
    bone_names = [str(x) for x in npz["bone_names"].tolist()]
    parent_indices = npz["parent_indices"]
    orig_height_m = float(npz["orig_height_m"]) if "orig_height_m" in npz else 1.72
    target_height_m = float(cfg.get("target_size_meters") or orig_height_m)

    full_bones_idx = {name: i for i, name in enumerate(bone_names)}

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = 30
    bpy.ops.import_scene.fbx(filepath=str(mixamo_fbx))
    template_objs = list(bpy.context.scene.objects)
    armature = next(o for o in template_objs if o.type == "ARMATURE")
    armature.name = cfg.get("rig_name", "CharacterRig")

    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode="EDIT")
    template_bone_data = {
        b.name: {"roll": b.roll, "z_axis": tuple(b.z_axis)}
        for b in armature.data.edit_bones
    }
    bpy.ops.object.mode_set(mode="OBJECT")

    armature.animation_data_clear()
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.select_all(action="SELECT")
    bpy.ops.pose.transforms_clear()
    bpy.ops.object.mode_set(mode="OBJECT")

    for o in template_objs:
        if o.type == "MESH":
            bpy.data.objects.remove(o, do_unlink=True)

    before = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(orig_glb), merge_vertices=True)
    imported = list(set(bpy.context.scene.objects) - before)
    input_meshes = [o for o in imported if o.type == "MESH"]
    if not input_meshes:
        raise RuntimeError(f"No mesh geometry found in {orig_glb}")

    for m_obj in input_meshes:
        mw = m_obj.matrix_world.copy()
        m_obj.parent = None
        m_obj.matrix_world = mw
    for o in imported:
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)

    welded_vert_total = 0
    for m_obj in input_meshes:
        bpy.context.view_layer.objects.active = m_obj
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        bm = bmesh.new()
        bm.from_mesh(m_obj.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
        bm.to_mesh(m_obj.data)
        bm.free()
        m_obj.data.validate()
        for poly in m_obj.data.polygons:
            poly.use_smooth = True
        m_obj.data.update()
        welded_vert_total += len(m_obj.data.vertices)

    bones_idx_dict = (
        dict(full_bones_idx)
        if include_fingers
        else {k: v for k, v in full_bones_idx.items() if not _is_finger_bone(k)}
    )

    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode="EDIT")
    for b in list(armature.data.edit_bones):
        if b.name not in bones_idx_dict:
            armature.data.edit_bones.remove(b)
    bpy.ops.object.mode_set(mode="OBJECT")

    matrix_world_template = armature.matrix_world.copy()
    scaling = matrix_world_template.to_scale()[0]
    armature.matrix_world.identity()
    bpy.context.view_layer.update()

    max_nn_dist = 0.0
    for m_obj in input_meshes:
        mdata = m_obj.data
        verts_bl = np.asarray([v.co[:] for v in mdata.vertices], dtype=np.float32)
        verts_gltf = np.stack([verts_bl[:, 0], verts_bl[:, 2], -verts_bl[:, 1]], axis=-1)
        ones = np.ones((verts_gltf.shape[0], 1), dtype=np.float32)
        verts_h = np.concatenate([verts_gltf, ones], axis=-1)
        verts_mia = (verts_h @ global_matrix.T)[:, :3]

        nn_idx = _nearest_vertex_map(verts_mia, mia_verts)
        dists = np.linalg.norm(verts_mia - mia_verts[nn_idx], axis=-1)
        max_nn_dist = max(max_nn_dist, float(dists.max()))
        mesh_bw = bw[nn_idx]

        verts_arm_local = verts_mia / scaling
        for i, v in enumerate(mdata.vertices):
            v.co = verts_arm_local[i]
        mdata.update()

        m_obj.vertex_groups.clear()
        for bname, bidx in bones_idx_dict.items():
            vg = m_obj.vertex_groups.new(name=bname)
            col = mesh_bw[:, bidx]
            nonzero = np.where(col > 1e-3)[0]
            for vi in nonzero:
                vg.add([int(vi)], float(col[vi]), "REPLACE")
        _limit_and_normalize_vertex_weights(m_obj, max_influences=4)
        m_obj.data.validate()

        m_obj.parent = armature
        mod = m_obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = armature
        mod.use_vertex_groups = True

    joints_norm = joints / scaling
    joints_tail_norm = joints_tail / scaling
    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode="EDIT")
    for bone in armature.data.edit_bones:
        bone.use_connect = False
        idx = bones_idx_dict[bone.name]
        bone.head = Vector(joints_norm[idx])
        bone.tail = Vector(joints_tail_norm[idx])
        if bone.name in template_bone_data:
            bone.roll = template_bone_data[bone.name]["roll"]
    bpy.ops.object.mode_set(mode="OBJECT")

    armature.matrix_world = matrix_world_template
    bpy.context.view_layer.update()

    _apply_pose_to_rest(
        armature,
        pose,
        bones_idx_dict,
        parent_indices,
        input_meshes,
        joints_norm,
        template_bone_data,
        include_fingers,
    )

    bpy.ops.object.select_all(action="DESELECT")
    armature.select_set(True)
    for m_obj in input_meshes:
        m_obj.select_set(True)
    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.context.view_layer.update()

    all_world_verts = np.concatenate(
        [np.asarray([(m.matrix_world @ v.co)[:] for v in m.data.vertices]) for m in input_meshes],
        axis=0,
    )
    min_xyz = all_world_verts.min(axis=0)
    max_xyz = all_world_verts.max(axis=0)
    cur_height = float(max_xyz[2] - min_xyz[2])
    scale_factor = target_height_m / max(cur_height, 1e-4)
    center_x = float((min_xyz[0] + max_xyz[0]) * 0.5)
    center_y = float((min_xyz[1] + max_xyz[1]) * 0.5)
    min_z = float(min_xyz[2])

    norm_mat = Matrix.Scale(scale_factor, 4) @ Matrix.Translation(Vector((-center_x, -center_y, -min_z)))
    armature.matrix_world = norm_mat
    bpy.context.view_layer.update()
    bpy.ops.object.select_all(action="DESELECT")
    armature.select_set(True)
    for m_obj in input_meshes:
        m_obj.select_set(True)
    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.context.view_layer.update()

    for m_obj in input_meshes:
        m_obj.data.validate()

    topo_bones: list[str] = []
    clip_summaries: list[dict] = []

    if tpose_only:
        def visit_tpose_bone(b) -> None:
            topo_bones.append(b.name)
            for ch in b.children:
                visit_tpose_bone(ch)

        for root_b in armature.data.bones:
            if root_b.parent is None:
                visit_tpose_bone(root_b)

        armature.animation_data_clear()
        for pb in armature.pose.bones:
            pb.rotation_mode = "QUATERNION"
            pb.location = (0, 0, 0)
            pb.rotation_quaternion = (1, 0, 0, 0)
            pb.scale = (1, 1, 1)
        bpy.context.view_layer.update()
    else:
        if quat_gltf is None:
            raise RuntimeError("quat_gltf is required when tpose_only is False.")
        # Import Quaternius CC0 library and retarget requested clips
        before_quat = set(bpy.context.scene.objects)
        before_actions = set(bpy.data.actions)
        bpy.ops.import_scene.gltf(filepath=str(quat_gltf))
        quat_objs = list(set(bpy.context.scene.objects) - before_quat)
        quat_actions = list(set(bpy.data.actions) - before_actions)
        quat_arm = next(o for o in quat_objs if o.type == "ARMATURE")

        tpose_act = next(a for a in quat_actions if a.name == "A_TPose")
        _assign_action(quat_arm, tpose_act)
        bpy.context.scene.frame_set(0)
        bpy.context.view_layer.update()

        src_ref_rot = {}
        for mix_name, q_name in bone_map.items():
            if q_name in quat_arm.pose.bones and mix_name in armature.pose.bones:
                spb = quat_arm.pose.bones[q_name]
                src_ref_rot[mix_name] = (quat_arm.matrix_world @ spb.matrix).to_3x3().copy()
        src_hips_ref_pos = (quat_arm.matrix_world @ quat_arm.pose.bones["DEF-hips"].head).copy()

        def visit_bone(b) -> None:
            if b.name in src_ref_rot:
                topo_bones.append(b.name)
            for ch in b.children:
                visit_bone(ch)

        for root_b in armature.data.bones:
            if root_b.parent is None:
                visit_bone(root_b)

        dst_rest_local = {bn: armature.data.bones[bn].matrix_local.copy() for bn in topo_bones}
        dst_ref_rot = {bn: armature.data.bones[bn].matrix_local.to_3x3().copy() for bn in topo_bones}
        dst_parent_rel = {
            bn: armature.data.bones[bn].parent.matrix_local.inverted() @ armature.data.bones[bn].matrix_local
            for bn in topo_bones
            if armature.data.bones[bn].parent is not None
        }
        dst_hips_ref_pos = armature.data.bones["mixamorig:Hips"].head_local.copy()
        hips_scale = dst_hips_ref_pos.z / max(src_hips_ref_pos.z, 1e-4)

        retargeted_actions = []

        for cspec in clips_spec:
            out_clip_name = cspec["output_name"]
            src_clip_name = cspec["source_name"]
            is_loop = bool(cspec.get("loop", True))

            src_act = next((a for a in quat_actions if a.name == src_clip_name), None)
            if src_act is None:
                raise RuntimeError(f"Clip {src_clip_name!r} not found in Quaternius glTF.")

            _assign_action(quat_arm, src_act)
            f_start = int(round(src_act.frame_range[0]))
            f_end = int(round(src_act.frame_range[1]))

            new_act = bpy.data.actions.new(name=out_clip_name)
            new_act.use_fake_user = True
            armature.animation_data_create()
            armature.animation_data.action = new_act
            if hasattr(new_act, "slots"):
                slot = new_act.slots.new(id_type="OBJECT", name=armature.name)
                armature.animation_data.action_slot = slot

            for pb in armature.pose.bones:
                pb.rotation_mode = "QUATERNION"
                pb.location = (0, 0, 0)
                pb.rotation_quaternion = (1, 0, 0, 0)
                pb.scale = (1, 1, 1)

            foot_positions = []
            for f in range(f_start, f_end + 1):
                out_f = f - f_start
                bpy.context.scene.frame_set(f)
                bpy.context.view_layer.update()

                posed_matrices = {}
                for bname in topo_bones:
                    q_name = bone_map[bname]
                    spb = quat_arm.pose.bones[q_name]
                    r_src_cur = (quat_arm.matrix_world @ spb.matrix).to_3x3()
                    r_delta = r_src_cur @ src_ref_rot[bname].inverted()
                    r_dst_cur = r_delta @ dst_ref_rot[bname]

                    dpb = armature.pose.bones[bname]
                    if bname == "mixamorig:Hips":
                        p_src_cur = quat_arm.matrix_world @ spb.head
                        delta_pos = (p_src_cur - src_hips_ref_pos) * hips_scale
                        if lock_root_xz:
                            delta_pos.x = 0.0
                            delta_pos.y = 0.0
                        p_dst_cur = dst_hips_ref_pos + delta_pos
                        m_posed = Matrix.Translation(p_dst_cur) @ r_dst_cur.to_4x4()
                        m_basis = dst_rest_local[bname].inverted() @ m_posed
                        dpb.location = m_basis.to_translation()
                        dpb.rotation_quaternion = m_basis.to_quaternion()
                        dpb.keyframe_insert(data_path="location", frame=out_f)
                        dpb.keyframe_insert(data_path="rotation_quaternion", frame=out_f)
                        posed_matrices[bname] = m_posed
                    else:
                        parent_name = armature.data.bones[bname].parent.name
                        m_unedited = posed_matrices[parent_name] @ dst_parent_rel[bname]
                        r_basis = m_unedited.to_3x3().inverted() @ r_dst_cur
                        dpb.rotation_quaternion = r_basis.to_quaternion()
                        dpb.keyframe_insert(data_path="rotation_quaternion", frame=out_f)
                        posed_matrices[bname] = m_unedited @ r_basis.to_4x4()

                lfoot_pos = posed_matrices["mixamorig:LeftFoot"].to_translation()
                rfoot_pos = posed_matrices["mixamorig:RightFoot"].to_translation()
                foot_positions.append((float(lfoot_pos.y), float(rfoot_pos.y)))

            foot_arr = np.asarray(foot_positions)
            swing_l = float(foot_arr[:, 0].max() - foot_arr[:, 0].min())
            swing_r = float(foot_arr[:, 1].max() - foot_arr[:, 1].min())
            stride_m = round(max(swing_l, swing_r) * 2.0, 4)

            n_frames = f_end - f_start + 1
            retargeted_actions.append((out_clip_name, new_act, n_frames, stride_m))
            clip_summaries.append(
                {
                    "name": out_clip_name,
                    "source_clip": src_clip_name,
                    "frames": n_frames,
                    "fps": 30,
                    "duration_s": round(max(0, n_frames - 1) / 30.0, 4),
                    "loop": is_loop,
                    "estimated_stride_m": stride_m,
                }
            )

        for o in quat_objs:
            bpy.data.objects.remove(o, do_unlink=True)
        for a in quat_actions:
            bpy.data.actions.remove(a, do_unlink=True)

        armature.animation_data.action = None
        for clip_name, act, _, _ in retargeted_actions:
            track = armature.animation_data.nla_tracks.new()
            track.name = clip_name
            strip = track.strips.new(clip_name, 0, act)
            strip.name = clip_name
            if hasattr(strip, "action_slot") and hasattr(act, "slots") and len(act.slots) > 0:
                strip.action_slot = act.slots[0]

    out_glb.parent.mkdir(parents=True, exist_ok=True)
    export_props = set(bpy.ops.export_scene.gltf.get_rna_type().properties.keys())
    export_kwargs = dict(
        filepath=str(out_glb),
        export_format="GLB",
        export_yup=True,
        export_texcoords=True,
        export_normals=True,
        export_skins=True,
        export_animations=not tpose_only,
    )
    if not tpose_only and "export_animation_mode" in export_props:
        export_kwargs["export_animation_mode"] = "NLA_TRACKS"
    bpy.ops.export_scene.gltf(**export_kwargs)

    fbx_stats: dict = {}
    if out_fbx is not None:
        fbx_stats = export_unity_fbx(
            out_fbx,
            tex_dir=tex_dir,
            asset_name=asset_name,
            bake_anim=not tpose_only,
        )

    return {
        "tpose_only": tpose_only,
        "welded_blender_vertices": welded_vert_total,
        "bone_count": len(topo_bones),
        "bones": topo_bones,
        "max_mia_vertex_match_dist": round(max_nn_dist, 6),
        "retarget_and_export_seconds": round(time.perf_counter() - t0, 3),
        "exported_glb_size_bytes": out_glb.stat().st_size,
        **fbx_stats,
        "clips": clip_summaries,
    }


def _render_verification_frames(out_glb: Path, frames_dir: Path, build_info: dict, max_rows: int = 8) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(out_glb))

    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
    build_info["reimported_glb_vertices"] = sum(len(m.data.vertices) for m in meshes)
    build_info["reimported_glb_triangles"] = sum(len(m.data.polygons) for m in meshes)
    if not build_info.get("clips"):
        build_info["rendered_rows"] = []
        return

    verts_w = np.concatenate(
        [np.asarray([(m.matrix_world @ v.co)[:] for v in m.data.vertices]) for m in meshes],
        axis=0,
    )
    bmin, bmax = verts_w.min(axis=0), verts_w.max(axis=0)
    height = float(max(bmax[2] - bmin[2], 0.2))

    scene = bpy.context.scene
    eevee_ids = {item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items}
    scene.render.engine = (
        "BLENDER_EEVEE"
        if "BLENDER_EEVEE" in eevee_ids
        else ("BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in eevee_ids else "BLENDER_WORKBENCH")
    )
    scene.render.resolution_x = 360
    scene.render.resolution_y = 400
    scene.render.film_transparent = False

    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.94, 0.95, 0.97, 1.0)
        bg.inputs[1].default_value = 1.0

    bpy.ops.mesh.primitive_plane_add(size=height * 1.8, location=(0.0, 0.0, -0.002))
    ground = bpy.context.active_object
    gmat = bpy.data.materials.new("GroundMat")
    gmat.use_nodes = True
    bsdf = gmat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.83, 0.85, 0.89, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.95
    ground.data.materials.append(gmat)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -height * 0.16, 0.002))
    redline = bpy.context.active_object
    redline.scale = (height * 0.95, 0.008, 0.004)
    rmat = bpy.data.materials.new("RedLineMat")
    rmat.use_nodes = True
    rbsdf = rmat.node_tree.nodes.get("Principled BSDF")
    if rbsdf:
        rbsdf.inputs["Base Color"].default_value = (0.85, 0.18, 0.18, 1.0)
        if "Emission Color" in rbsdf.inputs:
            rbsdf.inputs["Emission Color"].default_value = (0.85, 0.18, 0.18, 1.0)
            rbsdf.inputs["Emission Strength"].default_value = 0.6
    redline.data.materials.append(rmat)

    for name, rot_deg, energy in [
        ("KeyLight", (55, 0, -30), 3.2),
        ("FillLight", (65, 0, 45), 1.4),
        ("RimLight", (120, 0, 160), 1.6),
    ]:
        ldata = bpy.data.lights.new(name=name, type="SUN")
        ldata.energy = energy
        lobj = bpy.data.objects.new(name=name, object_data=ldata)
        scene.collection.objects.link(lobj)
        lobj.rotation_euler = tuple(math.radians(a) for a in rot_deg)

    cam_data = bpy.data.cameras.new("StudioCam")
    cam_data.lens = 55
    cam_obj = bpy.data.objects.new("StudioCam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    target = Vector((0.0, 0.0, height * 0.51))
    cam_pos = Vector((height * 0.68, -height * 1.50, height * 0.67))
    cam_obj.location = cam_pos
    cam_obj.rotation_euler = (target - cam_pos).to_track_quat("-Z", "Y").to_euler()

    frames_dir.mkdir(parents=True, exist_ok=True)
    rendered_rows = []
    for clip_info in build_info["clips"][:max_rows]:
        cname = clip_info["name"]
        act = bpy.data.actions.get(cname) or next((a for a in bpy.data.actions if cname in a.name), None)
        if act is None:
            continue
        if arm.animation_data:
            for tr in arm.animation_data.nla_tracks:
                tr.mute = True
        _assign_action(arm, act)

        nf = int(clip_info["frames"])
        last = max(0, nf - 1)
        sample_frames = [
            0,
            int(round(last * 0.28)),
            int(round(last * 0.56)),
            int(round(last * 0.85)),
        ]
        samples = []
        for fr in sample_frames:
            scene.frame_set(fr)
            bpy.context.view_layer.update()
            fp = frames_dir / f"{cname}_f{fr:03d}.png"
            scene.render.filepath = str(fp)
            bpy.ops.render.render(write_still=True)
            samples.append({"frame": fr, "path": str(fp)})
        rendered_rows.append(
            {
                "clip": cname,
                "total_frames": nf,
                "fps": 30,
                "estimated_stride_m": clip_info.get("estimated_stride_m", 0.0),
                "samples": samples,
            }
        )

    build_info["rendered_rows"] = rendered_rows


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1 :]
    cfg_path = Path(args[0]).resolve()
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    report = _build_and_retarget(cfg)
    if cfg.get("render_preview", True):
        _render_verification_frames(
            Path(cfg["out_glb"]),
            Path(cfg["frames_dir"]),
            report,
        )
    Path(cfg["report_path"]).write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
