"""High-level Make-It-Animatable auto-rigger with lazy model caching & <1 GB VRAM peak."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any
import urllib.request

import numpy as np
import torch
import trimesh

from model_designer.exceptions import AssetProcessingError, ConfigurationError

from .dataset_mixamo import BONES_IDX_DICT, JOINTS_NUM, KINEMATIC_TREE
from .model import PCAE
from .ops import ModelHandle, SequentialModelOffloader
from .pipeline import infer, postprocess_blend_weights, prepare_input, preprocess

_HF_MIA_BASE = "https://huggingface.co/jasongzy/Make-It-Animatable/resolve/main/output/best/new"
_MIA_CHECKPOINT_URLS: dict[str, str] = {
    "joints_coarse.pth": f"{_HF_MIA_BASE}/joints_coarse/joints_coarse.pth",
    "bw.pth": f"{_HF_MIA_BASE}/bw/bw.pth",
    "joints.pth": f"{_HF_MIA_BASE}/joints/joints.pth",
    "pose.pth": f"{_HF_MIA_BASE}/pose/pose.pth",
    "mixamo.fbx": "https://huggingface.co/jasongzy/Make-It-Animatable/resolve/main/data/Mixamo/character/Ch01_nonPBR.fbx",
}


def _load_glb_as_single_trimesh(glb_path: Path) -> trimesh.Trimesh:
    try:
        scene_or_mesh = trimesh.load(str(glb_path), force="mesh", process=False)
    except Exception as exc:
        raise AssetProcessingError(f"Failed to load GLB mesh {glb_path}: {exc}") from exc

    if isinstance(scene_or_mesh, trimesh.Scene):
        meshes = [g for g in scene_or_mesh.geometry.values() if isinstance(g, trimesh.Trimesh)]
        if not meshes:
            raise AssetProcessingError(f"No triangle geometry found in {glb_path}")
        return trimesh.util.concatenate(meshes)
    if isinstance(scene_or_mesh, trimesh.Trimesh):
        return scene_or_mesh
    raise AssetProcessingError(f"Unsupported geometry type in {glb_path}: {type(scene_or_mesh)}")


class MiaAutoRigger:
    """Runs Make-It-Animatable neural rigging in ~3s on GPU (~900 MB peak VRAM)."""

    N_SAMPLES = 32768
    HANDS_RESAMPLE_RATIO = 0.5

    def __init__(self, models_dir: Path, *, auto_download: bool = True) -> None:
        self._models_dir = models_dir
        self._auto_download = auto_download
        self._handles: dict[str, ModelHandle] | None = None
        self._offloader = SequentialModelOffloader()
        self._device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    @property
    def mixamo_template_fbx(self) -> Path:
        self.ensure_assets()
        return self._models_dir / "mixamo.fbx"

    def ensure_assets(self) -> None:
        """Verify local MIA checkpoints exist (auto-downloading on fresh setups if enabled)."""
        self._models_dir.mkdir(parents=True, exist_ok=True)
        missing: list[str] = []
        for filename, url in _MIA_CHECKPOINT_URLS.items():
            dest = self._models_dir / filename
            if dest.is_file() and dest.stat().st_size > 1024:
                continue
            if not self._auto_download:
                missing.append(str(dest))
                continue
            tmp = dest.with_suffix(dest.suffix + ".part")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "ModelDesigner/1.0"})
                with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as fh:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        fh.write(chunk)
                tmp.replace(dest)
            except Exception as exc:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
                raise ConfigurationError(
                    f"Failed to download MIA checkpoint {filename} from {url}: {exc}",
                    details={"target_path": str(dest)},
                ) from exc

        if missing:
            raise ConfigurationError(
                "Missing Make-It-Animatable model files.",
                details={"missing": missing},
            )

    def _ensure_loaded(self) -> dict[str, ModelHandle]:
        if self._handles is not None:
            return self._handles

        self.ensure_assets()
        dtype = torch.float32
        n_pts = self.N_SAMPLES
        hr = self.HANDS_RESAMPLE_RATIO

        def _build(kwargs: dict[str, Any], ckpt_name: str) -> ModelHandle:
            net = PCAE(**kwargs)
            net.load(str(self._models_dir / ckpt_name))
            net.to(dtype=dtype).eval()
            return ModelHandle(net, load_device=self._device, offload_device=torch.device("cpu"))

        self._handles = {
            "coarse": _build(
                dict(
                    N=n_pts,
                    input_normal=False,
                    deterministic=True,
                    output_dim=JOINTS_NUM,
                    predict_bw=False,
                    predict_joints=True,
                    predict_joints_tail=True,
                ),
                "joints_coarse.pth",
            ),
            "bw": _build(
                dict(
                    N=n_pts,
                    input_normal=False,
                    input_attention=False,
                    deterministic=True,
                    hierarchical_ratio=hr,
                ),
                "bw.pth",
            ),
            "joints": _build(
                dict(
                    N=n_pts,
                    input_normal=False,
                    deterministic=True,
                    hierarchical_ratio=hr,
                    output_dim=JOINTS_NUM,
                    kinematic_tree=KINEMATIC_TREE,
                    predict_bw=False,
                    predict_joints=True,
                    predict_joints_tail=True,
                    joints_attn_causal=True,
                ),
                "joints.pth",
            ),
            "pose": _build(
                dict(
                    N=n_pts,
                    input_normal=False,
                    deterministic=True,
                    hierarchical_ratio=hr,
                    output_dim=JOINTS_NUM,
                    kinematic_tree=KINEMATIC_TREE,
                    predict_bw=False,
                    predict_pose_trans=True,
                    pose_mode="ortho6d",
                    pose_input_joints=True,
                    pose_attn_causal=True,
                ),
                "pose.pth",
            ),
        }
        return self._handles

    def predict_to_npz(
        self,
        *,
        glb_path: Path,
        out_npz_path: Path,
        merge_fingers: bool = True,
        seed: int = 42,
    ) -> dict[str, Any]:
        """Predict 52 Mixamo joints, skin weights, and T-pose delta, saving compressed `.npz`."""
        t0 = time.perf_counter()
        handles = self._ensure_loaded()
        t_load = time.perf_counter() - t0

        mesh = _load_glb_as_single_trimesh(glb_path)
        orig_verts = np.asarray(mesh.vertices, dtype=np.float32).copy()
        orig_height_m = float(orig_verts[:, 1].max() - orig_verts[:, 1].min())

        if self._device.type == "cuda":
            torch.cuda.reset_peak_memory_stats()

        t_infer0 = time.perf_counter()
        np.random.seed(seed)
        torch.manual_seed(seed)

        try:
            data = prepare_input(mesh, N=self.N_SAMPLES)
            data = preprocess(
                data,
                handle_coarse=handles["coarse"],
                offloader=self._offloader,
                device=self._device,
                dtype=torch.float32,
                hands_resample_ratio=self.HANDS_RESAMPLE_RATIO,
                N=self.N_SAMPLES,
            )
            data = infer(
                data,
                handle_bw=handles["bw"],
                handle_joints=handles["joints"],
                handle_pose=handles["pose"],
                offloader=self._offloader,
                device=self._device,
                dtype=torch.float32,
            )
            assert (
                data.joints is not None
                and data.verts is not None
                and data.bw is not None
                and data.pose is not None
                and data.global_transform is not None
            )

            head_idx = BONES_IDX_DICT["mixamorig:Head"]
            head_y = data.joints[..., head_idx, 4]
            above_head_mask = data.verts[..., 1] >= head_y

            clean_bw = postprocess_blend_weights(
                data.bw,
                BONES_IDX_DICT,
                above_head_mask=above_head_mask,
                merge_fingers=merge_fingers,
            )
            if self._device.type == "cuda":
                torch.cuda.synchronize()
        finally:
            self._offloader.offload_all()

        t_infer = time.perf_counter() - t_infer0
        peak_vram_mb = (
            torch.cuda.max_memory_allocated() / (1024.0 * 1024.0)
            if self._device.type == "cuda"
            else 0.0
        )

        joints_np = data.joints.squeeze(0).float().numpy()
        mia_verts_np = data.verts.squeeze(0).cpu().float().numpy()
        global_matrix_np = data.global_transform.matrix.squeeze(0).cpu().float().numpy()
        bw_np = clean_bw.squeeze(0).float().numpy()
        pose_np = data.pose.squeeze(0).float().numpy()
        bone_names = list(BONES_IDX_DICT.keys())
        parent_indices = np.asarray(KINEMATIC_TREE.parent_indices, dtype=np.int32)

        out_npz_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            out_npz_path,
            orig_verts=orig_verts,
            orig_height_m=np.float32(orig_height_m),
            mia_verts=mia_verts_np,
            global_matrix=global_matrix_np,
            joints=joints_np[:, :3],
            joints_tail=joints_np[:, 3:],
            bw=bw_np,
            pose=pose_np,
            bone_names=np.asarray(bone_names),
            parent_indices=parent_indices,
        )

        return {
            "device": torch.cuda.get_device_name(0) if self._device.type == "cuda" else "cpu",
            "input_vertices": int(len(orig_verts)),
            "input_faces": int(len(mesh.faces)),
            "orig_height_m": round(orig_height_m, 4),
            "load_seconds": round(t_load, 3),
            "inference_seconds": round(t_infer, 3),
            "peak_allocated_vram_mb": round(peak_vram_mb, 2),
            "active_bones_nonzero": int((bw_np.max(axis=0) > 1e-3).sum()),
        }
