"""Make-It-Animatable standalone inference pipeline with fixed hand-weight merging."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np
import torch
import torch.nn.functional as F
import trimesh

from .dataset_mixamo import BONES_IDX_DICT, MIXAMO_PREFIX
from .ops import ModelHandle, SequentialModelOffloader
from .utils import sample_mesh

FINGER_TOKENS = ("Thumb", "Index", "Middle", "Ring", "Pinky")


@dataclass
class InferenceData:
    """Intermediate tensor container for MIA inference."""

    mesh: trimesh.Trimesh | None = None
    is_mesh: bool = True
    verts: torch.Tensor | None = None
    verts_normal: torch.Tensor | None = None
    faces: np.ndarray | None = None
    pts: torch.Tensor | None = None
    pts_normal: torch.Tensor | None = None
    global_transform: SimpleTransform | None = None
    bw: torch.Tensor | None = None
    joints: torch.Tensor | None = None
    pose: torch.Tensor | None = None


class SimpleTransform:
    """Lightweight 4x4 homogeneous point/normal transform."""

    def __init__(self, matrix: torch.Tensor | None = None) -> None:
        self.matrix = matrix if matrix is not None else torch.eye(4).unsqueeze(0)

    def transform_points(self, points: torch.Tensor) -> torch.Tensor:
        ones = torch.ones(*points.shape[:-1], 1, device=points.device, dtype=points.dtype)
        points_h = torch.cat([points, ones], dim=-1)
        return torch.einsum("bij,bnj->bni", self.matrix, points_h)[..., :3]

    def transform_normals(self, normals: torch.Tensor) -> torch.Tensor:
        rot = self.matrix[..., :3, :3]
        return torch.einsum("bij,bnj->bni", rot, normals)

    def compose(self, other: SimpleTransform) -> SimpleTransform:
        return SimpleTransform(matrix=torch.bmm(other.matrix, self.matrix))


def get_hips_transform(hips: torch.Tensor, rightupleg: torch.Tensor, leftupleg: torch.Tensor) -> torch.Tensor:
    up = torch.tensor([0.0, 1.0, 0.0], device=hips.device, dtype=hips.dtype)
    right = rightupleg - leftupleg
    right = right / (torch.norm(right, dim=-1, keepdim=True) + 1e-8)
    forward = torch.cross(up.expand_as(right), right, dim=-1)
    forward = forward / (torch.norm(forward, dim=-1, keepdim=True) + 1e-8)
    right = torch.cross(up.expand_as(forward), forward, dim=-1)
    rotation = torch.stack([right, up.expand_as(right), forward], dim=-1)
    transform = torch.eye(4, device=hips.device, dtype=hips.dtype).unsqueeze(0).expand(hips.shape[0], -1, -1).clone()
    transform[..., :3, :3] = rotation
    return transform


def get_normalize_transform(points: torch.Tensor, keep_ratio: bool = True, recenter: bool = True) -> SimpleTransform:
    B = points.shape[0]
    device = points.device
    dtype = points.dtype
    min_vals = torch.min(points, dim=1, keepdim=True)[0]
    max_vals = torch.max(points, dim=1, keepdim=True)[0]
    scale = (2.0 / torch.max(max_vals - min_vals, dim=2, keepdim=True)[0]).squeeze(-1).squeeze(-1)
    center = ((max_vals + min_vals) / 2.0).squeeze(1) if recenter else torch.zeros(B, 3, device=device, dtype=dtype)

    matrix = torch.eye(4, device=device, dtype=dtype).unsqueeze(0).expand(B, -1, -1).clone()
    matrix[:, 0, 0] = scale
    matrix[:, 1, 1] = scale
    matrix[:, 2, 2] = scale
    matrix[:, :3, 3] = -center * scale.unsqueeze(-1)
    return SimpleTransform(matrix=matrix)


def prepare_input(
    mesh: trimesh.Trimesh,
    *,
    N: int = 32768,
) -> InferenceData:
    data = InferenceData()
    # Work on a shallow geometry copy so caller's mesh vertices are never mutated
    work_mesh = trimesh.Trimesh(
        vertices=np.array(mesh.vertices, dtype=np.float32).copy(),
        faces=np.array(mesh.faces).copy(),
        process=False,
    )
    data.mesh = work_mesh
    data.faces = work_mesh.faces
    data.is_mesh = True

    verts = np.asarray(work_mesh.vertices, dtype=np.float32)
    verts_normal = np.asarray(work_mesh.vertex_normals, dtype=np.float32)
    pts_full = sample_mesh(work_mesh, N, get_normals=True).astype(np.float32)
    pts, pts_normal = np.split(pts_full, 2, axis=-1)

    data.verts = torch.from_numpy(verts).unsqueeze(0)
    data.verts_normal = torch.from_numpy(verts_normal).unsqueeze(0)
    data.pts = torch.from_numpy(pts).unsqueeze(0)
    data.pts_normal = torch.from_numpy(pts_normal).unsqueeze(0)
    return data


def preprocess(
    data: InferenceData,
    *,
    handle_coarse: ModelHandle,
    offloader: SequentialModelOffloader,
    device: torch.device,
    dtype: torch.dtype = torch.float32,
    hands_resample_ratio: float = 0.5,
    N: int = 32768,
) -> InferenceData:
    assert data.pts is not None and data.verts is not None and data.mesh is not None
    pts = data.pts.to(dtype=dtype)
    verts = data.verts.to(dtype=dtype)
    pts_normal = data.pts_normal.to(dtype=dtype) if data.pts_normal is not None else None
    verts_normal = data.verts_normal.to(dtype=dtype) if data.verts_normal is not None else None

    norm = get_normalize_transform(pts, keep_ratio=True, recenter=True)
    pts = norm.transform_points(pts)
    verts = norm.transform_points(verts)

    offloader.activate([handle_coarse])
    with torch.no_grad():
        joints_out = handle_coarse.model(pts.to(device=device)).joints.cpu()

    joints, joints_tail = joints_out[..., :3], joints_out[..., 3:]
    hips = joints[:, BONES_IDX_DICT[f"{MIXAMO_PREFIX}Hips"]]
    rightupleg = joints[:, BONES_IDX_DICT[f"{MIXAMO_PREFIX}RightUpLeg"]]
    leftupleg = joints[:, BONES_IDX_DICT[f"{MIXAMO_PREFIX}LeftUpLeg"]]

    rotate_matrix = get_hips_transform(hips, rightupleg, leftupleg).transpose(-1, -2)
    rotate = SimpleTransform(matrix=rotate_matrix)
    global_transform = norm.compose(rotate)

    pts = rotate.transform_points(pts)
    verts = rotate.transform_points(verts)
    if pts_normal is not None and verts_normal is not None:
        pts_normal = F.normalize(rotate.transform_normals(pts_normal), dim=-1)
        verts_normal = F.normalize(rotate.transform_normals(verts_normal), dim=-1)

    data.mesh.vertices = verts.squeeze(0).float().numpy()

    if hands_resample_ratio > 0:
        joints_tail_aligned = rotate.transform_points(joints_tail).squeeze(0).float().numpy()
        hands_centers = [
            joints_tail_aligned[BONES_IDX_DICT[f"{MIXAMO_PREFIX}LeftHand"]],
            joints_tail_aligned[BONES_IDX_DICT[f"{MIXAMO_PREFIX}RightHand"]],
        ]
        pts_np = sample_mesh(
            data.mesh,
            N,
            get_normals=True,
            attn_ratio=hands_resample_ratio,
            attn_centers=hands_centers,
        ).astype(np.float32)
        pts_all = torch.from_numpy(pts_np).unsqueeze(0)
        pts, pts_normal = torch.chunk(pts_all, 2, dim=-1)
        pts = pts.to(dtype=dtype)
        pts_normal = pts_normal.to(dtype=dtype)

    data.verts = verts
    data.verts_normal = verts_normal
    data.pts = pts
    data.pts_normal = pts_normal
    data.global_transform = global_transform
    return data


def _chunked_bw(model: Any, pts_device: torch.Tensor, verts_device: torch.Tensor, chunk_size: int = 32768) -> torch.Tensor:
    n_verts = verts_device.shape[1]
    if n_verts <= chunk_size:
        return model(pts_device, verts_device).bw
    chunks = [
        model(pts_device, verts_device[:, i : i + chunk_size]).bw
        for i in range(0, n_verts, chunk_size)
    ]
    return torch.cat(chunks, dim=1)


def infer(
    data: InferenceData,
    *,
    handle_bw: ModelHandle,
    handle_joints: ModelHandle,
    handle_pose: ModelHandle,
    offloader: SequentialModelOffloader,
    device: torch.device,
    dtype: torch.dtype = torch.float32,
) -> InferenceData:
    assert data.pts is not None and data.verts is not None and data.global_transform is not None and data.mesh is not None
    pts = data.pts.to(dtype=dtype)
    verts = data.verts.to(dtype=dtype)

    norm = get_normalize_transform(pts, keep_ratio=True, recenter=False)
    pts = norm.transform_points(pts)
    verts = norm.transform_points(verts)

    with torch.no_grad():
        offloader.activate([handle_bw])
        pts_device = pts.to(device=device)
        verts_device = verts.to(device=device)
        bw = _chunked_bw(handle_bw.model, pts_device, verts_device).cpu()

        offloader.activate([handle_joints])
        joints_out = handle_joints.model(pts_device).joints.cpu()

        offloader.activate([handle_pose])
        joints_for_pose = joints_out.clone().to(device=device)
        pose = handle_pose.model(pts_device, joints=joints_for_pose).pose_trans.cpu()

    data.mesh.vertices = verts.squeeze(0).cpu().float().numpy()
    data.pts = pts
    data.verts = verts
    data.bw = bw
    data.joints = joints_out
    data.pose = pose
    data.global_transform = data.global_transform.compose(norm)
    return data


def postprocess_blend_weights(
    bw: torch.Tensor,
    bones_idx_dict: Mapping[str, int],
    *,
    above_head_mask: torch.Tensor | None = None,
    merge_fingers: bool = True,
) -> torch.Tensor:
    """Cleanly post-process 52-bone weights into glTF-ready top-4 normalized weights.

    Unlike upstream `ComfyUI-UniRig`, when `merge_fingers=True`, finger weights are
    summed directly onto `mixamorig:LeftHand` and `mixamorig:RightHand` instead of
    zeroing out finger-dominant vertices.
    """
    out = bw.clone()
    head_idx = bones_idx_dict[f"{MIXAMO_PREFIX}Head"]

    if above_head_mask is not None:
        m0 = above_head_mask[0]
        out[0, m0, :] = 0.0
        out[0, m0, head_idx] = 1.0

    if merge_fingers:
        lh_idx = bones_idx_dict[f"{MIXAMO_PREFIX}LeftHand"]
        rh_idx = bones_idx_dict[f"{MIXAMO_PREFIX}RightHand"]
        for bname, bidx in bones_idx_dict.items():
            if any(ft in bname for ft in FINGER_TOKENS):
                if "Left" in bname:
                    out[..., lh_idx] += out[..., bidx]
                elif "Right" in bname:
                    out[..., rh_idx] += out[..., bidx]
                out[..., bidx] = 0.0

    top4_vals, top4_idx = torch.topk(out, k=4, dim=-1, sorted=True)
    clean_bw = torch.zeros_like(out)
    clean_bw.scatter_(-1, top4_idx, top4_vals)
    clean_bw = clean_bw / (clean_bw.sum(dim=-1, keepdim=True) + 1e-10)
    return clean_bw
