"""Pure geometric transformations and UV-preserving mesh decimation."""

from __future__ import annotations

import math
from pathlib import Path
import tempfile
from typing import Any

from model_designer.exceptions import AssetProcessingError
from model_designer.models import PivotMode, PostProcessSpec, ScaleAxis


def load_glb_scene(glb_path: Path) -> Any:
    """Load a GLB file as a `trimesh.Scene` without losing submesh materials."""
    import trimesh

    if not glb_path.exists():
        raise AssetProcessingError(f"GLB file does not exist: {glb_path}")
    try:
        loaded = trimesh.load(str(glb_path), force="scene", process=False)
    except Exception as exc:
        raise AssetProcessingError(f"Failed to load GLB {glb_path}: {exc}") from exc

    if isinstance(loaded, trimesh.Trimesh):
        scene = trimesh.Scene()
        scene.add_geometry(loaded)
        return scene

    if not loaded.geometry:
        raise AssetProcessingError(f"GLB contains no mesh geometry: {glb_path}")
    return loaded


def count_scene_topology(scene: Any) -> tuple[int, int, bool]:
    """Return `(total_vertices, total_faces, all_watertight)` across a scene."""
    merged = scene.to_geometry()
    verts = int(len(merged.vertices))
    faces = int(len(merged.faces))
    watertight = bool(merged.is_watertight) if faces > 0 else False
    return verts, faces, watertight


def compute_scene_bounds(scene: Any) -> tuple[list[float], list[float], list[float]]:
    """Return `(bounds_min, bounds_max, extents)` in meters."""
    bounds = scene.bounds
    if bounds is None:
        raise AssetProcessingError("Mesh scene has empty bounding box.")
    b_min = [float(x) for x in bounds[0].tolist()]
    b_max = [float(x) for x in bounds[1].tolist()]
    extents = [b_max[i] - b_min[i] for i in range(3)]
    return b_min, b_max, extents


def apply_postprocess_geometry(scene: Any, spec: PostProcessSpec) -> Any:
    """Apply optional decimation, Euler rotation, meter scaling, and pivot alignment."""
    import numpy as np
    import trimesh.transformations as tf

    working = scene.copy()
    _, current_faces, _ = count_scene_topology(working)

    if spec.target_faces is not None and current_faces > int(spec.target_faces * 1.05):
        working = _decimate_scene_preserving_uvs(working, spec.target_faces)

    # 1. Orientation adjustment (Rx -> Rz -> Ry so yaw rotates cleanly around world +Y)
    if spec.pitch_degrees or spec.roll_degrees or spec.yaw_degrees:
        rx = tf.rotation_matrix(math.radians(spec.pitch_degrees), [1.0, 0.0, 0.0])
        rz = tf.rotation_matrix(math.radians(spec.roll_degrees), [0.0, 0.0, 1.0])
        ry = tf.rotation_matrix(math.radians(spec.yaw_degrees), [0.0, 1.0, 0.0])
        rot = tf.concatenate_matrices(ry, rz, rx)
        working.apply_transform(rot)

    # 2. Uniform real-world meter scaling
    if spec.target_size_meters is not None:
        _, _, extents = compute_scene_bounds(working)
        reference = _select_axis_extent(extents, spec.scale_axis)
        if reference <= 1e-8:
            raise AssetProcessingError(
                f"Cannot scale degenerate mesh with zero extent along {spec.scale_axis.value}."
            )
        scale_factor = float(spec.target_size_meters) / reference
        scale_mat = np.diag([scale_factor, scale_factor, scale_factor, 1.0])
        working.apply_transform(scale_mat)

    # 3. Deterministic pivot/origin placement at (0, 0, 0)
    if spec.pivot != PivotMode.KEEP:
        b_min, b_max, _ = compute_scene_bounds(working)
        cx = 0.5 * (b_min[0] + b_max[0])
        cy = 0.5 * (b_min[1] + b_max[1])
        cz = 0.5 * (b_min[2] + b_max[2])
        if spec.pivot == PivotMode.BOTTOM_CENTER:
            offset = [-cx, -b_min[1], -cz]
        else:
            offset = [-cx, -cy, -cz]
        working.apply_transform(tf.translation_matrix(offset))

    return working


def _select_axis_extent(extents: list[float], axis: ScaleAxis) -> float:
    if axis == ScaleAxis.WIDTH:
        return extents[0]
    if axis == ScaleAxis.HEIGHT:
        return extents[1]
    if axis == ScaleAxis.DEPTH:
        return extents[2]
    return max(extents)


def _decimate_scene_preserving_uvs(scene: Any, target_faces: int) -> Any:
    """Decimate mesh geometry via PyMeshLab while preserving UV coordinates and texture."""
    import numpy as np
    import pymeshlab
    import trimesh

    mesh = scene.to_geometry()
    has_uv = (
        hasattr(mesh.visual, "uv")
        and mesh.visual.uv is not None
        and len(mesh.visual.uv) == len(mesh.vertices)
    )
    saved_material = getattr(mesh.visual, "material", None)

    with tempfile.TemporaryDirectory(prefix="md_decimate_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        ms = pymeshlab.MeshSet()

        if has_uv:
            # Export via OBJ inside an isolated temp folder so PyMeshLab loads wedge UVs
            # and runs its texture-aware quadric edge collapse filter cleanly.
            obj_in = tmp_path / "in.obj"
            obj_out = tmp_path / "out.obj"
            mesh.export(str(obj_in), file_type="obj")
            ms.load_new_mesh(str(obj_in))
            try:
                ms.apply_filter(
                    "meshing_decimation_quadric_edge_collapse_with_texture",
                    targetfacenum=int(target_faces),
                    qualitythr=1.0,
                    preserveboundary=True,
                    boundaryweight=3.0,
                    preservenormal=True,
                    planarquadric=True,
                )
            except Exception:
                ms.apply_filter(
                    "meshing_decimation_quadric_edge_collapse",
                    targetfacenum=int(target_faces),
                    qualitythr=1.0,
                    preserveboundary=True,
                    preservenormal=True,
                    preservetopology=True,
                    autoclean=True,
                )
            ms.save_current_mesh(str(obj_out))
            reduced = trimesh.load(str(obj_out), force="mesh", process=False)
            if saved_material is not None and hasattr(reduced.visual, "uv") and reduced.visual.uv is not None:
                reduced.visual = trimesh.visual.TextureVisuals(
                    uv=np.asarray(reduced.visual.uv, dtype=np.float32),
                    material=saved_material,
                )
        else:
            pm = pymeshlab.Mesh(
                vertex_matrix=np.asarray(mesh.vertices, dtype=np.float64),
                face_matrix=np.asarray(mesh.faces, dtype=np.int32),
            )
            ms.add_mesh(pm, "mesh")
            ms.apply_filter(
                "meshing_decimation_quadric_edge_collapse",
                targetfacenum=int(target_faces),
                qualitythr=1.0,
                preserveboundary=True,
                preservenormal=True,
                preservetopology=True,
                autoclean=True,
            )
            cur = ms.current_mesh()
            reduced = trimesh.Trimesh(
                vertices=cur.vertex_matrix(),
                faces=cur.face_matrix(),
                process=False,
            )

    out_scene = trimesh.Scene()
    out_scene.add_geometry(reduced)
    return out_scene
