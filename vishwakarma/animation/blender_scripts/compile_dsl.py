"""Headless Blender 5.x script: Declarative JSON Rig & Keyframe/Wave Animation DSL compiler."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import time

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
import numpy as np

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from fbx_common import export_unity_fbx  # noqa: E402

# Orthogonal basis mapping glTF (+X right, +Y up, +Z fwd) -> Blender (+X right, -Y fwd, +Z up)
C_GLTF_TO_BL = Matrix(
    (
        (1.0, 0.0, 0.0),
        (0.0, 0.0, -1.0),
        (0.0, 1.0, 0.0),
    )
)
C_BL_TO_GLTF = C_GLTF_TO_BL.transposed()


def _gltf_pt_to_bl(pt) -> Vector:
    return Vector((float(pt[0]), -float(pt[2]), float(pt[1])))


def _gltf_euler_deg_to_bl_rot(rx_deg: float, ry_deg: float, rz_deg: float) -> Matrix:
    r_gltf = Euler(
        (math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)),
        "XYZ",
    ).to_matrix()
    return C_GLTF_TO_BL @ r_gltf @ C_BL_TO_GLTF


def _eval_keys(keys: list, t_norm: float, interp: str = "cosine") -> np.ndarray:
    if not keys:
        return np.zeros(3, dtype=np.float64)
    pts = sorted(keys, key=lambda x: float(x[0]))
    if t_norm <= float(pts[0][0]):
        return np.asarray(pts[0][1], dtype=np.float64)
    if t_norm >= float(pts[-1][0]):
        return np.asarray(pts[-1][1], dtype=np.float64)
    use_linear = interp.strip().lower() == "linear"
    for i in range(len(pts) - 1):
        t0, v0 = float(pts[i][0]), np.asarray(pts[i][1], dtype=np.float64)
        t1, v1 = float(pts[i + 1][0]), np.asarray(pts[i + 1][1], dtype=np.float64)
        if t0 <= t_norm <= t1:
            if t1 - t0 < 1e-8:
                return v1
            u = (t_norm - t0) / (t1 - t0)
            s = u if use_linear else (0.5 - 0.5 * math.cos(math.pi * u))
            return v0 * (1.0 - s) + v1 * s
    return np.asarray(pts[-1][1], dtype=np.float64)


def _eval_waves(waves: list, t_cycle: float) -> np.ndarray:
    out = np.zeros(3, dtype=np.float64)
    axis_map = {"x": 0, "y": 1, "z": 2}
    for w in waves or []:
        ax = axis_map[w["axis"].lower()]
        amp = float(w.get("amp", 0.0))
        freq = float(w.get("freq", 1.0))
        phase = math.radians(float(w.get("phase", 0.0)))
        bias = float(w.get("bias", 0.0))
        out[ax] += bias + amp * math.sin(2.0 * math.pi * freq * t_cycle + phase)
    return out


def _point_to_segment_dist_sq(pts: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    ab_len_sq = float(np.dot(ab, ab))
    if ab_len_sq < 1e-10:
        diff = pts - a[None, :]
        return np.sum(diff * diff, axis=-1)
    t = np.clip(np.sum((pts - a[None, :]) * ab[None, :], axis=-1) / ab_len_sq, 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    diff = pts - proj
    return np.sum(diff * diff, axis=-1)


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


def _assign_rigid_skin_weights(mesh_obj, armature_obj, bone_defs: list[dict]) -> int:
    """Assign rigid mechanical weights (100% per connected island or explicit `box_zone`)."""
    mdata = mesh_obj.data
    mw = mesh_obj.matrix_world.copy()
    mesh_obj.vertex_groups.clear()

    deform_defs = [b for b in bone_defs if b.get("deform", True)]
    bone_segs = []
    for bdef in deform_defs:
        b = armature_obj.data.bones[bdef["name"]]
        h = np.asarray((armature_obj.matrix_world @ b.head_local)[:], dtype=np.float64)
        t = np.asarray((armature_obj.matrix_world @ b.tail_local)[:], dtype=np.float64)
        bone_segs.append((bdef["name"], h, t, bdef.get("box_zone")))

    verts_bl = np.asarray([(mw @ v.co)[:] for v in mdata.vertices], dtype=np.float64)
    verts_gltf = np.stack([verts_bl[:, 0], verts_bl[:, 2], -verts_bl[:, 1]], axis=-1)

    assigned = np.full(len(mdata.vertices), -1, dtype=np.int32)
    # 1. Explicit box_zone overrides (in glTF meters: [[xmin, ymin, zmin], [xmax, ymax, zmax]])
    for bi, (_, _, _, box_zone) in enumerate(bone_segs):
        if box_zone and len(box_zone) == 2:
            bmin = np.asarray(box_zone[0], dtype=np.float64)
            bmax = np.asarray(box_zone[1], dtype=np.float64)
            mask = np.all((verts_gltf >= bmin) & (verts_gltf <= bmax), axis=-1)
            assigned[mask] = bi

    # 2. Connected mesh islands -> nearest bone segment to island centroid / vertices
    bm = bmesh.new()
    bm.from_mesh(mdata)
    bm.verts.ensure_lookup_table()
    visited = set()
    dist_all = np.stack([_point_to_segment_dist_sq(verts_bl, h, t) for _, h, t, _ in bone_segs], axis=-1)

    for v in bm.verts:
        if v.index in visited:
            continue
        island = []
        stack = [v]
        visited.add(v.index)
        while stack:
            cur = stack.pop()
            island.append(cur.index)
            for e in cur.link_edges:
                nb = e.other_vert(cur)
                if nb.index not in visited:
                    visited.add(nb.index)
                    stack.append(nb)
        unassigned_island = [idx for idx in island if assigned[idx] < 0]
        if unassigned_island:
            mean_dists = dist_all[unassigned_island].mean(axis=0)
            best_bi = int(np.argmin(mean_dists))
            for idx in unassigned_island:
                assigned[idx] = best_bi
    bm.free()

    for bi, (bname, _, _, _) in enumerate(bone_segs):
        vg = mesh_obj.vertex_groups.new(name=bname)
        v_indices = np.where(assigned == bi)[0]
        for vi in v_indices:
            vg.add([int(vi)], 1.0, "REPLACE")

    mesh_obj.parent = armature_obj
    mod = mesh_obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = armature_obj
    mod.use_vertex_groups = True
    mdata.update()
    return len(mdata.vertices)


def _ensure_100pct_skin_weights(mesh_obj, armature_obj, bone_defs: list[dict]) -> int:
    """Guarantee every vertex has valid skin weights + apply optional `box_zone` overrides."""
    mdata = mesh_obj.data
    mw = mesh_obj.matrix_world.copy()
    deform_defs = [b for b in bone_defs if b.get("deform", True)]

    # Apply explicit box_zone overrides if specified on any bone
    verts_bl_all = np.asarray([(mw @ v.co)[:] for v in mdata.vertices], dtype=np.float64)
    verts_gltf_all = np.stack([verts_bl_all[:, 0], verts_bl_all[:, 2], -verts_bl_all[:, 1]], axis=-1)
    for bdef in deform_defs:
        box_zone = bdef.get("box_zone")
        if box_zone and len(box_zone) == 2:
            bmin = np.asarray(box_zone[0], dtype=np.float64)
            bmax = np.asarray(box_zone[1], dtype=np.float64)
            hit_indices = np.where(np.all((verts_gltf_all >= bmin) & (verts_gltf_all <= bmax), axis=-1))[0]
            if len(hit_indices) > 0:
                target_vg = mesh_obj.vertex_groups.get(bdef["name"]) or mesh_obj.vertex_groups.new(name=bdef["name"])
                for vi in hit_indices:
                    for vg in mesh_obj.vertex_groups:
                        vg.remove([int(vi)])
                    target_vg.add([int(vi)], 1.0, "REPLACE")

    unweighted = [
        v.index
        for v in mdata.vertices
        if sum(g.weight for g in v.groups) < 1e-3
    ]
    if not unweighted:
        return 0

    verts_world = verts_bl_all[unweighted]
    bone_segs = []
    for bdef in deform_defs:
        b = armature_obj.data.bones[bdef["name"]]
        h = np.asarray((armature_obj.matrix_world @ b.head_local)[:], dtype=np.float64)
        t = np.asarray((armature_obj.matrix_world @ b.tail_local)[:], dtype=np.float64)
        bone_segs.append((bdef["name"], h, t))

    dist_mat = np.stack([_point_to_segment_dist_sq(verts_world, h, t) for _, h, t in bone_segs], axis=-1)
    k_blend = min(2, len(bone_segs))
    topk_idx = np.argsort(dist_mat, axis=-1)[:, :k_blend]
    for row_i, vi in enumerate(unweighted):
        if k_blend == 1:
            b0 = int(topk_idx[row_i, 0])
            bname = bone_segs[b0][0]
            vg = mesh_obj.vertex_groups.get(bname) or mesh_obj.vertex_groups.new(name=bname)
            vg.add([int(vi)], 1.0, "REPLACE")
        else:
            b0, b1 = int(topk_idx[row_i, 0]), int(topk_idx[row_i, 1])
            d0 = math.sqrt(max(dist_mat[row_i, b0], 1e-10))
            d1 = math.sqrt(max(dist_mat[row_i, b1], 1e-10))
            inv0, inv1 = 1.0 / (d0 + 1e-3), 1.0 / (d1 + 1e-3)
            w0, w1 = inv0 / (inv0 + inv1), inv1 / (inv0 + inv1)
            for bi, wi in ((b0, w0), (b1, w1)):
                bname = bone_segs[bi][0]
                vg = mesh_obj.vertex_groups.get(bname) or mesh_obj.vertex_groups.new(name=bname)
                vg.add([int(vi)], float(wi), "REPLACE")
    mdata.update()
    return len(unweighted)


def _assign_action(arm_obj, act) -> None:
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act
    if hasattr(act, "slots") and len(act.slots) > 0:
        arm_obj.animation_data.action_slot = act.slots[0]


def _build_and_export_dsl(cfg: dict) -> dict:
    t0 = time.perf_counter()
    glb_path = Path(cfg["orig_glb"])
    out_glb = Path(cfg["out_glb"])
    out_fbx = Path(cfg["out_fbx"]) if cfg.get("out_fbx") else None
    tex_dir = Path(cfg["tex_dir"]) if cfg.get("tex_dir") else (out_glb.parent / "_fbx_tex")
    asset_name = str(cfg.get("asset_name") or (out_fbx.stem if out_fbx else out_glb.stem))
    spec: dict = cfg["dsl_spec"]
    fps = int(spec.get("fps", 30))
    skinning_mode = str(spec.get("skinning", "auto")).strip().lower()

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = fps

    bpy.ops.import_scene.gltf(filepath=str(glb_path), merge_vertices=True)
    imported = list(bpy.context.scene.objects)
    meshes = [o for o in imported if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(f"No mesh geometry found in {glb_path}")

    for m in meshes:
        mw = m.matrix_world.copy()
        m.parent = None
        m.matrix_world = mw
    for o in imported:
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)

    welded_verts = 0
    for m in meshes:
        bpy.context.view_layer.objects.active = m
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        bm = bmesh.new()
        bm.from_mesh(m.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
        bm.to_mesh(m.data)
        bm.free()
        m.data.validate()
        for poly in m.data.polygons:
            poly.use_smooth = True
        m.data.update()
        welded_verts += len(m.data.vertices)

    rig_name = str(spec.get("rig_name", "AssetRig"))
    arm_data = bpy.data.armatures.new(rig_name + "Data")
    arm_obj = bpy.data.objects.new(rig_name, arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")

    bone_defs = spec["bones"]
    edit_bones = {}
    for bdef in bone_defs:
        eb = arm_data.edit_bones.new(bdef["name"])
        eb.head = _gltf_pt_to_bl(bdef["head"])
        eb.tail = _gltf_pt_to_bl(bdef["tail"])
        if (eb.tail - eb.head).length < 1e-4:
            eb.tail = eb.head + Vector((0.0, 0.0, 0.03))
        eb.use_deform = bool(bdef.get("deform", True))
        eb.use_connect = False
        edit_bones[bdef["name"]] = eb

    for bdef in bone_defs:
        pname = bdef.get("parent")
        if pname and pname in edit_bones:
            edit_bones[bdef["name"]].parent = edit_bones[pname]

    bpy.ops.object.mode_set(mode="OBJECT")

    fallback_fixed = 0
    for m in meshes:
        if skinning_mode == "rigid":
            fallback_fixed += _assign_rigid_skin_weights(m, arm_obj, bone_defs)
        else:
            bpy.ops.object.select_all(action="DESELECT")
            m.select_set(True)
            arm_obj.select_set(True)
            bpy.context.view_layer.objects.active = arm_obj
            bpy.ops.object.parent_set(type="ARMATURE_AUTO")
            fallback_fixed += _ensure_100pct_skin_weights(m, arm_obj, bone_defs)
        _limit_and_normalize_vertex_weights(m, max_influences=4)
        m.data.validate()

    topo_bones: list[str] = []

    def visit(b) -> None:
        topo_bones.append(b.name)
        for ch in b.children:
            visit(ch)

    for rb in arm_obj.data.bones:
        if rb.parent is None:
            visit(rb)

    rest_local = {bn: arm_obj.data.bones[bn].matrix_local.copy() for bn in topo_bones}
    rest_rot = {bn: arm_obj.data.bones[bn].matrix_local.to_3x3().copy() for bn in topo_bones}
    parent_rel = {
        bn: arm_obj.data.bones[bn].parent.matrix_local.inverted() @ arm_obj.data.bones[bn].matrix_local
        for bn in topo_bones
        if arm_obj.data.bones[bn].parent is not None
    }
    foot_bones = [
        bn
        for bn in topo_bones
        if any(tok in bn.lower() for tok in ("foot", "paw", "ankle", "toe", "shin", "calf", "low", "hoof", "claw"))
    ]

    built_actions = []
    clip_reports = []

    for anim in spec["animations"]:
        cname = str(anim["name"])
        n_frames = max(2, int(anim.get("frames", 30)))
        is_loop = bool(anim.get("loop", True))
        ground_clamp = anim.get("ground_clamp", False)
        tracks = anim.get("tracks", {})
        root_pos_keys = anim.get("root_pos_keys", [])
        root_pos_waves = anim.get("root_pos_waves", [])
        root_interp = str(anim.get("interp", "cosine"))

        act = bpy.data.actions.new(name=cname)
        act.use_fake_user = True
        arm_obj.animation_data_create()
        arm_obj.animation_data.action = act
        if hasattr(act, "slots"):
            slot = act.slots.new(id_type="OBJECT", name=arm_obj.name)
            arm_obj.animation_data.action_slot = slot

        for pb in arm_obj.pose.bones:
            pb.rotation_mode = "QUATERNION"
            pb.location = (0, 0, 0)
            pb.rotation_quaternion = (1, 0, 0, 0)
            pb.scale = (1, 1, 1)

        foot_z_tracks = {fb: [] for fb in foot_bones}
        denom = max(n_frames - 1, 1)

        for f in range(n_frames):
            t_norm = f / denom
            root_offset_gltf = _eval_keys(root_pos_keys, t_norm, root_interp) + _eval_waves(root_pos_waves, t_norm)
            root_offset_bl = _gltf_pt_to_bl(root_offset_gltf)

            cum_rot_bl = {}
            posed_mat = {}

            for bn in topo_bones:
                tr = tracks.get(bn, {})
                tr_interp = str(tr.get("interp", "cosine"))
                eul_deg = _eval_keys(tr.get("keys", []), t_norm, tr_interp) + _eval_waves(tr.get("waves", []), t_norm)
                r_own_bl = _gltf_euler_deg_to_bl_rot(float(eul_deg[0]), float(eul_deg[1]), float(eul_deg[2]))

                parent_b = arm_obj.data.bones[bn].parent
                if parent_b is None or tr.get("space") == "world":
                    r_cum = r_own_bl
                else:
                    r_cum = cum_rot_bl[parent_b.name] @ r_own_bl
                cum_rot_bl[bn] = r_cum
                r_dst_cur = r_cum @ rest_rot[bn]

                pb = arm_obj.pose.bones[bn]
                if parent_b is None:
                    b_pos_gltf = _eval_keys(tr.get("pos_keys", []), t_norm, tr_interp) + _eval_waves(
                        tr.get("pos_waves", []), t_norm
                    )
                    p_cur = rest_local[bn].to_translation() + root_offset_bl + _gltf_pt_to_bl(b_pos_gltf)
                    m_posed = Matrix.Translation(p_cur) @ r_dst_cur.to_4x4()
                    m_basis = rest_local[bn].inverted() @ m_posed
                    pb.location = m_basis.to_translation()
                    pb.rotation_quaternion = m_basis.to_quaternion()
                    posed_mat[bn] = m_posed
                else:
                    m_unedited = posed_mat[parent_b.name] @ parent_rel[bn]
                    r_basis = m_unedited.to_3x3().inverted() @ r_dst_cur
                    pb.rotation_quaternion = r_basis.to_quaternion()
                    posed_mat[bn] = m_unedited @ r_basis.to_4x4()

                if bn in foot_z_tracks:
                    tail_posed = posed_mat[bn] @ Vector((0.0, arm_obj.data.bones[bn].length, 0.0))
                    foot_z_tracks[bn].append(-float(tail_posed.y))

            # Optional ground clamping so death/pounce/crawl poses never sink below y=0
            if ground_clamp:
                bpy.context.view_layer.update()
                depsgraph = bpy.context.evaluated_depsgraph_get()
                min_z = float("inf")
                for m in meshes:
                    m_eval = m.evaluated_get(depsgraph)
                    mw_e = m_eval.matrix_world
                    for v in m_eval.data.vertices:
                        wz = (mw_e @ v.co).z
                        if wz < min_z:
                            min_z = wz
                lift = 0.0
                if ground_clamp == "snap" and math.isfinite(min_z):
                    lift = -min_z
                elif min_z < 0.0 and math.isfinite(min_z):
                    lift = -min_z
                if abs(lift) > 1e-4:
                    for bn in topo_bones:
                        if arm_obj.data.bones[bn].parent is None:
                            pb = arm_obj.pose.bones[bn]
                            m_posed = Matrix.Translation(Vector((0.0, 0.0, lift))) @ posed_mat[bn]
                            m_basis = rest_local[bn].inverted() @ m_posed
                            pb.location = m_basis.to_translation()

            for bn in topo_bones:
                pb = arm_obj.pose.bones[bn]
                if arm_obj.data.bones[bn].parent is None:
                    pb.keyframe_insert(data_path="location", frame=f)
                pb.keyframe_insert(data_path="rotation_quaternion", frame=f)

        max_swing = 0.0
        for zs in foot_z_tracks.values():
            if zs:
                max_swing = max(max_swing, max(zs) - min(zs))
        stride_m = round(max_swing * 2.0, 4)

        built_actions.append((cname, act))
        clip_reports.append(
            {
                "name": cname,
                "frames": n_frames,
                "fps": fps,
                "duration_s": round((n_frames - 1) / fps, 4),
                "loop": is_loop,
                "estimated_stride_m": stride_m,
            }
        )

    arm_obj.animation_data.action = None
    for cname, act in built_actions:
        track = arm_obj.animation_data.nla_tracks.new()
        track.name = cname
        strip = track.strips.new(cname, 0, act)
        strip.name = cname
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
        export_animations=True,
    )
    if "export_animation_mode" in export_props:
        export_kwargs["export_animation_mode"] = "NLA_TRACKS"
    bpy.ops.export_scene.gltf(**export_kwargs)

    fbx_stats: dict = {}
    if out_fbx is not None:
        fbx_stats = export_unity_fbx(
            out_fbx,
            tex_dir=tex_dir,
            asset_name=asset_name,
            bake_anim=True,
        )

    sockets = dict(spec.get("sockets") or {})
    if not sockets:
        for cand_key, tokens in (
            ("head", ("head", "skull", "snout")),
            ("chest", ("chest", "spine2", "spine1", "torso")),
            ("hips", ("hips", "pelvis", "root", "chassis", "body")),
            ("tail", ("tail",)),
        ):
            hit = next((bn for bn in topo_bones if any(t in bn.lower() for t in tokens)), None)
            if hit:
                sockets[cand_key] = hit

    return {
        "welded_vertices": welded_verts,
        "fallback_weighted_vertices": fallback_fixed,
        "skinning_mode": skinning_mode,
        "bone_count": len(topo_bones),
        "bones": topo_bones,
        "sockets": sockets,
        "build_and_export_seconds": round(time.perf_counter() - t0, 3),
        "exported_glb_size_bytes": out_glb.stat().st_size,
        **fbx_stats,
        "clips": clip_reports,
    }


def _render_verification_frames(out_glb: Path, frames_dir: Path, report: dict, max_rows: int = 8) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(out_glb))

    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
    report["reimported_glb_vertices"] = sum(len(m.data.vertices) for m in meshes)
    report["reimported_glb_triangles"] = sum(len(m.data.polygons) for m in meshes)

    verts_w = np.concatenate(
        [np.asarray([(m.matrix_world @ v.co)[:] for v in m.data.vertices]) for m in meshes],
        axis=0,
    )
    bmin, bmax = verts_w.min(axis=0), verts_w.max(axis=0)
    span = float(max(max(bmax - bmin), 0.15))
    center_z = float((bmin[2] + bmax[2]) * 0.52)

    scene = bpy.context.scene
    eevee_ids = {item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items}
    scene.render.engine = (
        "BLENDER_EEVEE"
        if "BLENDER_EEVEE" in eevee_ids
        else ("BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in eevee_ids else "BLENDER_WORKBENCH")
    )
    scene.render.resolution_x = 380
    scene.render.resolution_y = 340
    scene.render.film_transparent = False

    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.94, 0.95, 0.97, 1.0)

    bpy.ops.mesh.primitive_plane_add(size=span * 3.0, location=(0.0, 0.0, -0.002))
    ground = bpy.context.active_object
    gmat = bpy.data.materials.new("GroundMat")
    gmat.use_nodes = True
    bsdf = gmat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.83, 0.85, 0.89, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.95
    ground.data.materials.append(gmat)

    for name, rot_deg, energy in [
        ("KeyLight", (52, 0, -35), 3.2),
        ("FillLight", (65, 0, 50), 1.5),
        ("RimLight", (120, 0, 155), 1.6),
    ]:
        ldata = bpy.data.lights.new(name=name, type="SUN")
        ldata.energy = energy
        lobj = bpy.data.objects.new(name=name, object_data=ldata)
        scene.collection.objects.link(lobj)
        lobj.rotation_euler = tuple(math.radians(a) for a in rot_deg)

    cam_data = bpy.data.cameras.new("PreviewCam")
    cam_data.lens = 65
    cam_obj = bpy.data.objects.new("PreviewCam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    center_xy = Vector((float((bmin[0] + bmax[0]) * 0.5), float((bmin[1] + bmax[1]) * 0.5), center_z + span * 0.05))
    cam_pos = center_xy + Vector((-span * 0.92, -span * 0.98, span * 0.30))
    cam_obj.location = cam_pos
    cam_obj.rotation_euler = (center_xy - cam_pos).to_track_quat("-Z", "Y").to_euler()

    frames_dir.mkdir(parents=True, exist_ok=True)
    rendered_rows = []
    for clip_info in report["clips"][:max_rows]:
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
            int(round(last * 0.25)),
            int(round(last * 0.50)),
            int(round(last * 0.75)),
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
                "fps": clip_info.get("fps", 30),
                "estimated_stride_m": clip_info.get("estimated_stride_m", 0.0),
                "samples": samples,
            }
        )

    report["rendered_rows"] = rendered_rows


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1 :]
    cfg_path = Path(args[0]).resolve()
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    report = _build_and_export_dsl(cfg)
    if cfg.get("render_preview", True):
        _render_verification_frames(
            Path(cfg["out_glb"]),
            Path(cfg["frames_dir"]),
            report,
        )
    Path(cfg["report_path"]).write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
