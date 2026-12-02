"""Pure ComfyUI API workflow graph builders for Hunyuan3D 2.0 & Paint 2.0."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vishwakarma.exceptions import WorkflowExecutionError
from vishwakarma.models import QualityProfile


def build_geometry_workflow(
    *,
    comfy_image_name: str,
    remove_background: bool,
    seed: int,
    profile: QualityProfile,
    filename_prefix: str,
    model_filename: str = "hunyuan3d-dit-v2-0-fp16.safetensors",
    scheduler: str = "FlowMatchEulerDiscreteScheduler",
    guidance_scale: float = 5.5,
) -> dict[str, Any]:
    """Construct the Hunyuan3D geometry API graph for the selected checkpoint."""
    return {
        "1": {
            "class_type": "LoadImage",
            "inputs": {"image": comfy_image_name},
        },
        "2": {
            "class_type": "PrepareHunyuanImage",
            "inputs": {
                "image": ["1", 0],
                "mask": ["1", 1],
                "remove_background": remove_background,
            },
        },
        "3": {
            "class_type": "Hy3DModelLoader",
            "inputs": {
                "model": model_filename,
                "attention_mode": "sdpa",
                "cublas_ops": False,
            },
        },
        "4": {
            "class_type": "Hy3DGenerateMesh",
            "inputs": {
                "pipeline": ["3", 0],
                "image": ["2", 0],
                "mask": ["2", 1],
                "guidance_scale": guidance_scale,
                "steps": profile.geometry_steps,
                "seed": seed,
                "scheduler": scheduler,
                "force_offload": False,
            },
        },
        "5": {
            "class_type": "Hy3DVAEDecode",
            "inputs": {
                "vae": ["3", 1],
                "latents": ["4", 0],
                "box_v": 1.01,
                "octree_resolution": profile.octree_resolution,
                "num_chunks": profile.num_chunks,
                "mc_level": 0,
                "mc_algo": "mc",
                "enable_flash_vdm": True,
                "force_offload": True,
            },
        },
        "6": {
            "class_type": "Hy3DPostprocessMesh",
            "inputs": {
                "trimesh": ["5", 0],
                "remove_floaters": True,
                "remove_degenerate_faces": True,
                "reduce_faces": True,
                "max_facenum": profile.initial_max_faces,
                "smooth_normals": False,
            },
        },
        "7": {
            "class_type": "Hy3DExportMesh",
            "inputs": {
                "trimesh": ["6", 0],
                "filename_prefix": filename_prefix,
                "file_format": "glb",
                "save_file": True,
            },
        },
        "9": {
            "class_type": "Preview3D",
            "inputs": {"model_file": ["7", 0]},
        },
    }


def build_texture_workflow(
    *,
    comfy_image_name: str,
    geometry_glb_path: Path,
    remove_background: bool,
    seed: int,
    profile: QualityProfile,
    sequential_offload: bool,
    filename_prefix: str,
    atlas_prefix: str,
    paint_model: str = "hunyuan3d-paint-v2-0",
) -> dict[str, Any]:
    """Construct the Hunyuan3D Paint API graph using direct `Hy3DLoadMesh`."""
    return {
        "1": {
            "class_type": "LoadImage",
            "inputs": {"image": comfy_image_name},
        },
        "2": {
            "class_type": "PrepareHunyuanImage",
            "inputs": {
                "remove_background": remove_background,
                "image": ["1", 0],
                "mask": ["1", 1],
            },
        },
        "3": {
            "class_type": "Hy3DLoadMesh",
            "inputs": {"glb_path": str(geometry_glb_path)},
        },
        "4": {
            "class_type": "Hy3DMeshUVWrap",
            "inputs": {"trimesh": ["3", 0]},
        },
        "5": {
            "class_type": "Hy3DRenderMultiView",
            "inputs": {
                "render_size": profile.view_size,
                "texture_size": profile.texture_size,
                "normal_space": "world",
                "trimesh": ["4", 0],
            },
        },
        "6": {
            "class_type": "LocalHy3DPaintModel",
            "inputs": {
                "model": paint_model,
                "sequential_offload": sequential_offload,
            },
        },
        "7": {
            "class_type": "Hy3DSampleMultiView",
            "inputs": {
                "view_size": profile.view_size,
                "steps": profile.paint_steps,
                "seed": seed,
                "denoise_strength": 1.0,
                "pipeline": ["6", 0],
                "ref_image": ["2", 0],
                "normal_maps": ["5", 0],
                "position_maps": ["5", 1],
            },
        },
        "8": {
            "class_type": "Hy3DBakeFromMultiview",
            "inputs": {
                "images": ["7", 0],
                "renderer": ["5", 2],
            },
        },
        "9": {
            "class_type": "CV2InpaintTexture",
            "inputs": {
                "inpaint_radius": 3,
                "inpaint_method": "ns",
                "texture": ["8", 0],
                "mask": ["8", 1],
            },
        },
        "10": {
            "class_type": "Hy3DApplyTexture",
            "inputs": {
                "texture": ["9", 0],
                "renderer": ["8", 2],
            },
        },
        "11": {
            "class_type": "Hy3DExportMesh",
            "inputs": {
                "filename_prefix": filename_prefix,
                "file_format": "glb",
                "save_file": True,
                "trimesh": ["10", 0],
            },
        },
        "12": {
            "class_type": "Preview3D",
            "inputs": {"model_file": ["11", 0]},
        },
        "13": {
            "class_type": "SaveImage",
            "inputs": {
                "filename_prefix": atlas_prefix,
                "images": ["9", 0],
            },
        },
    }


def extract_exported_glb_path(
    history_entry: dict[str, Any],
    *,
    preview_node_id: str,
    comfy_output_dir: Path,
) -> Path:
    """Resolve the saved GLB path reported by a `Preview3D` output node."""
    outputs = history_entry.get("outputs") or {}
    node_output = outputs.get(preview_node_id) or {}
    result = node_output.get("result")
    if not result or not result[0]:
        raise WorkflowExecutionError(
            f"ComfyUI output node {preview_node_id!r} did not report a saved GLB file.",
            details={"outputs": outputs},
        )
    rel_path = Path(str(result[0]).replace("\\", "/"))
    resolved = (comfy_output_dir / rel_path).resolve()
    if not resolved.exists():
        raise WorkflowExecutionError(
            f"Exported GLB file reported by ComfyUI was not found at {resolved}."
        )
    return resolved


def extract_saved_atlas_path(
    history_entry: dict[str, Any],
    *,
    save_image_node_id: str,
    comfy_output_dir: Path,
) -> Path | None:
    """Resolve the optional PNG texture atlas saved by `SaveImage`."""
    outputs = history_entry.get("outputs") or {}
    images = (outputs.get(save_image_node_id) or {}).get("images") or []
    if not images:
        return None
    first = images[0]
    subfolder = first.get("subfolder") or ""
    filename = first.get("filename")
    if not filename:
        return None
    candidate = (comfy_output_dir / subfolder / filename).resolve()
    return candidate if candidate.exists() else None
