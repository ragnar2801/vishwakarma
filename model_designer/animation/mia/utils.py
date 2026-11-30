"""Rotation representations and dependency-free surface sampling for MIA."""

from __future__ import annotations

import os
from typing import Sequence

import numpy as np
import torch
import torch.nn.functional as F
import trimesh


def matrix_to_ortho6d(matrix: torch.Tensor) -> torch.Tensor:
    """Convert `(..., 3, 3)` rotation matrices to continuous 6D representation `(..., 6)`."""
    sh = matrix.shape
    return matrix[..., :-1].transpose(-1, -2).reshape(*sh[:-2], 6)


def ortho6d_to_matrix(ortho6d: torch.Tensor) -> torch.Tensor:
    """Convert `(..., 6)` continuous 6D rotation representation to `(..., 3, 3)` matrices."""
    x_raw = ortho6d[..., 0:3]
    y_raw = ortho6d[..., 3:6]
    x = F.normalize(x_raw, dim=-1)
    z = F.normalize(torch.cross(x, y_raw, dim=-1), dim=-1)
    y = torch.cross(z, x, dim=-1)
    return torch.stack((x, y, z), dim=-1)


def find_ckpt(ckpt_dir: str, epoch: int = -1, prefix: str = "checkpoint-", suffix: str = ".pth") -> str:
    if not os.path.exists(ckpt_dir):
        raise FileNotFoundError(os.path.abspath(ckpt_dir))
    if os.path.isfile(ckpt_dir):
        return ckpt_dir
    if not os.path.isdir(ckpt_dir):
        raise NotADirectoryError(os.path.abspath(ckpt_dir))
    if epoch >= 0:
        filepath = os.path.join(ckpt_dir, f"{prefix}{epoch}{suffix}")
        if os.path.isfile(filepath):
            return filepath
        raise FileNotFoundError(os.path.abspath(filepath))
    file_list = [p for p in os.listdir(ckpt_dir) if p.startswith(prefix) and p.endswith(suffix)]
    if not file_list:
        raise FileNotFoundError(os.path.abspath(ckpt_dir))
    file_list.sort(
        key=lambda x: (
            int(x.split(prefix)[-1].split(suffix)[0]) if x.split(prefix)[-1].split(suffix)[0].isdigit() else -99
        ),
        reverse=True,
    )
    return os.path.join(ckpt_dir, file_list[0])


def _sample_mesh(mesh: trimesh.Trimesh, num_pts: int, return_normal: bool = False) -> np.ndarray:
    if isinstance(mesh, trimesh.PointCloud):
        verts = mesh.vertices
        samples = verts[np.random.choice(verts.shape[0], size=num_pts, replace=num_pts > verts.shape[0])]
    else:
        samples, face_index = trimesh.sample.sample_surface(mesh, num_pts)
        if return_normal:
            normals = mesh.face_normals[face_index]
            samples = np.concatenate([samples, normals], axis=-1)
    return np.asarray(samples)


def sample_near_positions(
    mesh: trimesh.Trimesh,
    positions: Sequence[np.ndarray] | np.ndarray,
    num_pts: Sequence[int] | np.ndarray,
    radius: float,
    get_normals: bool = False,
) -> np.ndarray:
    """Fast triangle-centroid box filtering near hand/joint centers (zero `shapely` dependency)."""
    samples: list[np.ndarray] = []
    half_r = float(radius) * 0.5
    is_pc = isinstance(mesh, trimesh.PointCloud)
    tri_centers = None if is_pc else mesh.triangles_center

    for i, center in enumerate(positions):
        count = int(num_pts[i])
        if count <= 0:
            continue
        if is_pc:
            idx = mesh.kdtree.query_ball_point(center, radius)
            if not idx:
                continue
            sub = trimesh.PointCloud(mesh.vertices[idx])
            samples.append(_sample_mesh(sub, count, return_normal=False))
        else:
            assert tri_centers is not None
            face_mask = np.all(np.abs(tri_centers - np.asarray(center)) <= half_r, axis=-1)
            if not np.any(face_mask):
                continue
            submesh = trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces[face_mask], process=False)
            samples.append(_sample_mesh(submesh, count, return_normal=get_normals))

    return np.concatenate(samples, axis=0) if samples else np.empty((0, 6 if get_normals else 3))


def sample_mesh(
    mesh: trimesh.Trimesh,
    num_points: int,
    get_normals: bool = False,
    attn_ratio: float = 0.0,
    attn_centers: Sequence[np.ndarray] | np.ndarray | None = None,
    attn_rel_radius: float = 0.15,
    attn_geo_ratio: float = 0.0,
) -> np.ndarray:
    if attn_ratio <= 0:
        return _sample_mesh(mesh, num_points, return_normal=get_normals)

    num_pts_attn = int(num_points * attn_ratio)
    num_points_main = num_points - num_pts_attn
    pts = _sample_mesh(mesh, num_points_main, return_normal=get_normals)

    if attn_centers is None or len(attn_centers) == 0 or num_pts_attn == 0:
        pts_extra = _sample_mesh(mesh, num_points - pts.shape[0], return_normal=get_normals)
        return np.concatenate([pts, pts_extra], axis=0)

    num_pts_attn_list = [num_pts_attn // len(attn_centers)] * (len(attn_centers) - 1)
    num_pts_attn_list.append(num_pts_attn - sum(num_pts_attn_list))
    attn_radius = float(attn_rel_radius) * float(np.max(mesh.vertices) - np.min(mesh.vertices))

    pts_attn = sample_near_positions(mesh, attn_centers, num_pts_attn_list, attn_radius, get_normals=get_normals)
    pts = np.concatenate([pts, pts_attn], axis=0)
    if pts.shape[0] < num_points:
        pts_extra = _sample_mesh(mesh, num_points - pts.shape[0], return_normal=get_normals)
        pts = np.concatenate([pts, pts_extra], axis=0)
    return pts
