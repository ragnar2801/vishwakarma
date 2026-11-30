"""Headless Blender 5.x script: renders calibrated 3-view orthographic tiles + mesh telemetry."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np


def _setup_ortho_lighting(scene) -> None:
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.film_transparent = True
    for name, rot_deg, energy in [
        ("SunFrontTop", (45, 0, -25), 2.8),
        ("SunBackSide", (55, 0, 145), 1.8),
        ("SunBottomFill", (135, 0, 20), 1.0),
    ]:
        ldata = bpy.data.lights.new(name=name, type="SUN")
        ldata.energy = energy
        lobj = bpy.data.objects.new(name=name, object_data=ldata)
        scene.collection.objects.link(lobj)
        lobj.rotation_euler = tuple(math.radians(a) for a in rot_deg)


def _cluster_ground_contacts(verts_gltf: np.ndarray, y_tol: float, merge_radius: float) -> list[dict]:
    ground_pts = verts_gltf[verts_gltf[:, 1] <= y_tol]
    if len(ground_pts) == 0:
        return []
    remaining = ground_pts.copy()
    clusters = []
    while len(remaining) > 0:
        seed = remaining[0]
        dists = np.linalg.norm(remaining[:, [0, 2]] - seed[[0, 2]], axis=-1)
        pts_c = remaining[dists <= merge_radius]
        centroid = pts_c.mean(axis=0)
        dists2 = np.linalg.norm(remaining[:, [0, 2]] - centroid[[0, 2]], axis=-1)
        mask2 = dists2 <= merge_radius
        c_final = remaining[mask2].mean(axis=0)
        clusters.append(
            {
                "center_gltf_m": [
                    round(float(c_final[0]), 4),
                    round(float(c_final[1]), 4),
                    round(float(c_final[2]), 4),
                ],
                "vertex_count": int(mask2.sum()),
            }
        )
        remaining = remaining[~mask2]
    clusters.sort(key=lambda c: (-c["center_gltf_m"][2], c["center_gltf_m"][0]))
    return clusters


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1 :]
    glb_path = Path(args[0]).resolve()
    tiles_dir = Path(args[1]).resolve()
    telemetry_out = Path(args[2]).resolve()
    tiles_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb_path), merge_vertices=True)

    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(f"No mesh geometry found in {glb_path}")

    all_verts_bl = []
    welded_components = 0
    total_verts = 0
    total_faces = 0

    for m in meshes:
        mw = m.matrix_world.copy()
        bm = bmesh.new()
        bm.from_mesh(m.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
        bm.verts.ensure_lookup_table()
        visited = set()
        for v in bm.verts:
            if v.index in visited:
                continue
            welded_components += 1
            stack = [v]
            visited.add(v.index)
            while stack:
                cur = stack.pop()
                for e in cur.link_edges:
                    nb = e.other_vert(cur)
                    if nb.index not in visited:
                        visited.add(nb.index)
                        stack.append(nb)
        for v in bm.verts:
            co_w = mw @ v.co
            all_verts_bl.append((co_w.x, co_w.y, co_w.z))
        total_verts += len(bm.verts)
        total_faces += len(bm.faces)
        bm.free()

    verts_bl = np.asarray(all_verts_bl, dtype=np.float32)
    # Blender (+X, -Y_fwd, +Z_up) -> glTF (+X, +Y_up, +Z_fwd)
    verts_gltf = np.stack([verts_bl[:, 0], verts_bl[:, 2], -verts_bl[:, 1]], axis=-1)

    bmin = verts_gltf.min(axis=0)
    bmax = verts_gltf.max(axis=0)
    dims = bmax - bmin
    center_gltf = (bmin + bmax) * 0.5
    max_span = float(max(dims[0], dims[1], dims[2], 1e-3) * 1.24)
    center_bl = Vector((float(center_gltf[0]), float(-center_gltf[2]), float(center_gltf[1])))

    tile_px = 560
    scene = bpy.context.scene
    scene.render.resolution_x = tile_px
    scene.render.resolution_y = tile_px
    _setup_ortho_lighting(scene)

    cam_data = bpy.data.cameras.new("OrthoCam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = max_span
    cam_obj = bpy.data.objects.new("OrthoCam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    dist = max_span * 2.5
    views = [
        ("front", Vector((1, 0, 0)), Vector((0, 0, 1)), Vector((0, -1, 0)), float(center_gltf[0]), float(center_gltf[1])),
        ("side", Vector((0, -1, 0)), Vector((0, 0, 1)), Vector((-1, 0, 0)), float(center_gltf[2]), float(center_gltf[1])),
        ("top", Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)), float(center_gltf[0]), float(-center_gltf[2])),
    ]

    rendered_tiles = {}
    for vname, rx_v, ry_v, rz_v, uc, vc in views:
        rot_m = Matrix(
            (
                (rx_v.x, ry_v.x, rz_v.x, 0.0),
                (rx_v.y, ry_v.y, rz_v.y, 0.0),
                (rx_v.z, ry_v.z, rz_v.z, 0.0),
                (0.0, 0.0, 0.0, 1.0),
            )
        )
        cam_pos = center_bl + rz_v * dist
        cam_obj.matrix_world = Matrix.Translation(cam_pos) @ rot_m
        bpy.context.view_layer.update()
        out_png = tiles_dir / f"tile_{vname}.png"
        scene.render.filepath = str(out_png)
        bpy.ops.render.render(write_still=True)
        rendered_tiles[vname] = {
            "path": str(out_png),
            "u_center": round(uc, 5),
            "v_center": round(vc, 5),
            "ortho_scale": round(max_span, 5),
            "tile_px": tile_px,
        }

    slices = []
    for frac in np.linspace(0.05, 0.95, 10):
        y_val = float(bmin[1] + frac * dims[1])
        band = float(max(dims[1] * 0.045, 1e-4))
        sub = verts_gltf[np.abs(verts_gltf[:, 1] - y_val) <= band]
        if len(sub) > 0:
            slices.append(
                {
                    "y_m": round(y_val, 4),
                    "x_range_m": [round(float(sub[:, 0].min()), 4), round(float(sub[:, 0].max()), 4)],
                    "z_range_m": [round(float(sub[:, 2].min()), 4), round(float(sub[:, 2].max()), 4)],
                    "center_xz_m": [round(float(sub[:, 0].mean()), 4), round(float(sub[:, 2].mean()), 4)],
                }
            )

    ground_contacts = _cluster_ground_contacts(
        verts_gltf,
        y_tol=float(bmin[1] + max(dims[1] * 0.045, 1e-3)),
        merge_radius=float(max(dims[0], dims[2], 0.05) * 0.14),
    )

    telemetry = {
        "asset": glb_path.name,
        "coordinate_system": "glTF 2.0 meters (+X Right, +Y Up, +Z Forward)",
        "welded_vertices": total_verts,
        "faces": total_faces,
        "welded_components": welded_components,
        "bounds_min_m": [round(float(x), 4) for x in bmin],
        "bounds_max_m": [round(float(x), 4) for x in bmax],
        "dimensions_m": [round(float(x), 4) for x in dims],
        "ground_contact_clusters": ground_contacts,
        "height_slices": slices,
        "tiles": rendered_tiles,
    }
    telemetry_out.parent.mkdir(parents=True, exist_ok=True)
    telemetry_out.write_text(json.dumps(telemetry, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
