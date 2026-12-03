"""Unified ComfyUI workflow recipes, multi-architecture 3D model catalog, and provisioner.

Supports:
  - Vanilla ComfyUI built-in 3D models (zero custom nodes needed):
      * `trellis2` / `trellis2-int8`  (Microsoft TRELLIS.2 full PBR GLB)
      * `hunyuan3d-2.1`               (Tencent Hunyuan3D 2.1 native ComfyUI checkpoint)
      * `tripo-api`                   (ComfyUI official Tripo cloud API node)
  - `ComfyUI-Hunyuan3DWrapper` two-stage shape + UV paint models:
      * `hunyuan3d-2.0`, `hunyuan3d-2.0-fast`, `hunyuan3d-2.0-turbo`
      * `hunyuan3d-2.0-mini`, `hunyuan3d-2.0-mini-fast`, `hunyuan3d-2.0-mini-turbo`
  - `sf3d` (Stability AI Stable Fast 3D)
  - Any user-exported ComfyUI API workflow JSON dropped into `<repo>/workflows/<name>.json`!
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
from urllib.parse import quote
import urllib.request

from vishwakarma.config import BackendPaths
from vishwakarma.exceptions import ConfigurationError


@dataclass(frozen=True)
class ModelFileSpec:
    """A single weight file required inside `<ComfyUI>/models/<comfy_subfolder>/<filename>`."""

    comfy_subfolder: str  # e.g. 'diffusion_models', 'checkpoints', 'vae', 'clip_vision'
    filename: str
    hf_repo: str
    hf_path: str

    @property
    def download_url(self) -> str:
        return f"https://huggingface.co/{self.hf_repo}/resolve/main/{self.hf_path}"


@dataclass(frozen=True)
class WorkflowRecipe:
    """Complete ComfyUI workflow + model + node-pack specification for a 3D model entry."""

    id: str
    family: str
    geometry_template_path: Path
    paint_template_path: Path | None
    primary_checkpoint: str
    required_files: tuple[ModelFileSpec, ...]
    required_nodes: tuple[str, ...]
    custom_node_repo: str | None
    custom_node_folder: str | None
    scheduler: str
    guidance_scale: float
    recommended_steps: int | None
    single_stage_textured: bool
    needs_paint_pipeline: bool
    input_canvas_size: int
    approx_size_gb: float
    min_vram_gb: int
    description: str
    is_custom_dropin: bool = False


@dataclass(frozen=True)
class PaintModelInfo:
    """Metadata for a multi-view UV texture synthesis diffusers pipeline."""

    id: str
    folder_name: str
    hf_repo: str
    recommended_steps: int | None
    approx_size_gb: float
    description: str


PAINT_MODELS: dict[str, PaintModelInfo] = {
    "hunyuan3d-paint-v2-0": PaintModelInfo(
        id="hunyuan3d-paint-v2-0",
        folder_name="hunyuan3d-paint-v2-0",
        hf_repo="tencent/Hunyuan3D-2",
        recommended_steps=None,
        approx_size_gb=5.3,
        description="Standard Hunyuan3D Paint 2.0 multi-view UV texture generator.",
    ),
    "hunyuan3d-paint-v2-0-turbo": PaintModelInfo(
        id="hunyuan3d-paint-v2-0-turbo",
        folder_name="hunyuan3d-paint-v2-0-turbo",
        hf_repo="tencent/Hunyuan3D-2",
        recommended_steps=10,
        approx_size_gb=5.3,
        description="Turbo Hunyuan3D Paint 2.0 (~2x faster multi-view texture baking in ~10 steps).",
    ),
}

_BUILTIN_TEMPLATE_FILES = {
    "trellis2.api.json",
    "trellis2_hq.api.json",
    "trellis2_hq_textured.api.json",
    "hunyuan3d_native.api.json",
    "hunyuan3d_geo.api.json",
    "hunyuan3d_paint.api.json",
    "sf3d.api.json",
    "tripo_api.api.json",
}

_HY3D_WRAPPER_REPO = "https://github.com/kijai/ComfyUI-Hunyuan3DWrapper.git"
_HY3D_WRAPPER_FOLDER = "ComfyUI-Hunyuan3DWrapper"
_HY3D_WRAPPER_NODES = (
    "Hy3DModelLoader",
    "Hy3DGenerateMesh",
    "Hy3DVAEDecode",
    "Hy3DExportMesh",
    "DownloadAndLoadHy3DPaintModel",
)

_TRELLIS2_SHARED_FILES = (
    ModelFileSpec(
        comfy_subfolder="clip_vision",
        filename="dino_v3_vit_l.safetensors",
        hf_repo="Comfy-Org/TRELLIS.2",
        hf_path="clip_vision/dino_v3_vit_l.safetensors",
    ),
    ModelFileSpec(
        comfy_subfolder="vae",
        filename="trellis_2_shape_vae_bf16.safetensors",
        hf_repo="Comfy-Org/TRELLIS.2",
        hf_path="vae/trellis_2_shape_vae_bf16.safetensors",
    ),
    ModelFileSpec(
        comfy_subfolder="vae",
        filename="trellis_2_texture_vae_bf16.safetensors",
        hf_repo="Comfy-Org/TRELLIS.2",
        hf_path="vae/trellis_2_texture_vae_bf16.safetensors",
    ),
)

_TRELLIS2_NATIVE_NODES = (
    "Trellis2Conditioning",
    "EmptyTrellis2LatentStructure",
    "VaeDecodeStructureTrellis2",
    "Trellis2ShapeStage",
    "Trellis2TextureStage",
    "VaeDecodeShapeTrellis",
    "VaeDecodeTextureTrellis",
    "BakeTextureFromVoxel",
    "SaveGLB",
)

# visualbruno/ComfyUI-Trellis2 runs Microsoft's own TRELLIS.2-4B pipeline (HF folder layout under
# models/microsoft/, flex_gemm sparse conv). It reaches 1536^3 shapes on AMD ROCm where the native
# nodes' high-resolution decode does not. AMD needs the ROCm builds of flex_gemm / o_voxel / cumesh /
# uv_raster / triton-windows in the venv; see SETUP.md.
_TRELLIS2_ADDON_REPO = "https://github.com/visualbruno/ComfyUI-Trellis2.git"
_TRELLIS2_ADDON_FOLDER = "ComfyUI-Trellis2"
_TRELLIS2_ADDON_NODES = (
    "Trellis2LoadModel",
    "Trellis2LoadImageWithTransparency",
    "Trellis2PreProcessImage",
    "Trellis2ImageCondGenerator",
    "Trellis2SparseGenerator",
    "Trellis2ShapeGenerator",
    "Trellis2ShapeCascadeGenerator",
    "Trellis2DecodeLatents",
    "Trellis2ReconstructMeshWithQuad",
    "Trellis2SimplifyMesh",
    "Trellis2ExportMesh",
)
def _t2_ckpt_pair(repo: str, ckpt_stem: str, local_sub: str | None = None) -> tuple[ModelFileSpec, ModelFileSpec]:
    sub = local_sub or f"{repo}/ckpts"
    return (
        ModelFileSpec(sub, f"{ckpt_stem}.json", repo, f"ckpts/{ckpt_stem}.json"),
        ModelFileSpec(sub, f"{ckpt_stem}.safetensors", repo, f"ckpts/{ckpt_stem}.safetensors"),
    )


_TRELLIS2_4B_BASE_FILES: tuple[ModelFileSpec, ...] = (
    ModelFileSpec("microsoft/TRELLIS.2-4B", "pipeline.json", "microsoft/TRELLIS.2-4B", "pipeline.json"),
    ModelFileSpec(
        "microsoft/TRELLIS.2-4B",
        "texturing_pipeline.json",
        "microsoft/TRELLIS.2-4B",
        "texturing_pipeline.json",
    ),
    *_t2_ckpt_pair("microsoft/TRELLIS-image-large", "ss_dec_conv3d_16l8_fp16"),
    *_t2_ckpt_pair("microsoft/TRELLIS.2-4B", "ss_flow_img_dit_1_3B_64_bf16"),
    *_t2_ckpt_pair("microsoft/TRELLIS.2-4B", "shape_dec_next_dc_f16c32_fp16"),
    *_t2_ckpt_pair("microsoft/TRELLIS.2-4B", "slat_flow_img2shape_dit_1_3B_512_bf16"),
    *_t2_ckpt_pair("microsoft/TRELLIS.2-4B", "slat_flow_img2shape_dit_1_3B_1024_bf16"),
)
_TRELLIS2_4B_TEX_FILES: tuple[ModelFileSpec, ...] = (
    *_t2_ckpt_pair("microsoft/TRELLIS.2-4B", "tex_dec_next_dc_f16c32_fp16"),
    *_t2_ckpt_pair("microsoft/TRELLIS.2-4B", "slat_flow_imgshape2tex_dit_1_3B_512_bf16"),
    *_t2_ckpt_pair("microsoft/TRELLIS.2-4B", "slat_flow_imgshape2tex_dit_1_3B_1024_bf16"),
)


def _workflows_root(paths: BackendPaths) -> Path:
    return paths.project_root / "workflows"


def build_builtin_recipes(paths: BackendPaths) -> dict[str, WorkflowRecipe]:
    """Construct the built-in multi-architecture ComfyUI workflow & model catalog."""
    wf_dir = _workflows_root(paths)
    hy_geo = wf_dir / "hunyuan3d_geo.api.json"
    hy_paint = wf_dir / "hunyuan3d_paint.api.json"
    hy_native = wf_dir / "hunyuan3d_native.api.json"
    trellis_tpl = wf_dir / "trellis2.api.json"
    sf3d_tpl = wf_dir / "sf3d.api.json"
    tripo_tpl = wf_dir / "tripo_api.api.json"

    def _hy_wrapper_entry(
        model_id: str,
        filename: str,
        hf_repo: str,
        hf_path: str,
        scheduler: str,
        guidance: float,
        steps: int | None,
        size_gb: float,
        min_vram: int,
        desc: str,
    ) -> WorkflowRecipe:
        return WorkflowRecipe(
            id=model_id,
            family="hunyuan3d",
            geometry_template_path=hy_geo,
            paint_template_path=hy_paint,
            primary_checkpoint=filename,
            required_files=(
                ModelFileSpec("diffusion_models", filename, hf_repo, hf_path),
            ),
            required_nodes=_HY3D_WRAPPER_NODES,
            custom_node_repo=_HY3D_WRAPPER_REPO,
            custom_node_folder=_HY3D_WRAPPER_FOLDER,
            scheduler=scheduler,
            guidance_scale=guidance,
            recommended_steps=steps,
            single_stage_textured=False,
            needs_paint_pipeline=True,
            input_canvas_size=512,
            approx_size_gb=size_gb,
            min_vram_gb=min_vram,
            description=desc,
        )

    return {
        "trellis2": WorkflowRecipe(
            id="trellis2",
            family="trellis2",
            geometry_template_path=trellis_tpl,
            paint_template_path=None,
            primary_checkpoint="trellis_2_bf16.safetensors",
            required_files=(
                ModelFileSpec(
                    "diffusion_models",
                    "trellis_2_bf16.safetensors",
                    "Comfy-Org/TRELLIS.2",
                    "diffusion_models/trellis_2_bf16.safetensors",
                ),
                *_TRELLIS2_SHARED_FILES,
            ),
            required_nodes=_TRELLIS2_NATIVE_NODES,
            custom_node_repo=None,  # Built directly into vanilla ComfyUI v0.41+!
            custom_node_folder=None,
            scheduler="normal",
            guidance_scale=3.5,
            recommended_steps=12,
            single_stage_textured=True,
            needs_paint_pipeline=False,
            input_canvas_size=1024,
            approx_size_gb=9.5,
            min_vram_gb=10,
            description="Microsoft TRELLIS.2 BF16 (100% built-in vanilla ComfyUI nodes, full PBR BaseColor/Metallic/Roughness GLB).",
        ),
        "trellis2-int8": WorkflowRecipe(
            id="trellis2-int8",
            family="trellis2",
            geometry_template_path=trellis_tpl,
            paint_template_path=None,
            primary_checkpoint="trellis_2_int8_convrot.safetensors",
            required_files=(
                ModelFileSpec(
                    "diffusion_models",
                    "trellis_2_int8_convrot.safetensors",
                    "Comfy-Org/TRELLIS.2",
                    "diffusion_models/trellis_2_int8_convrot.safetensors",
                ),
                *_TRELLIS2_SHARED_FILES,
            ),
            required_nodes=_TRELLIS2_NATIVE_NODES,
            custom_node_repo=None,
            custom_node_folder=None,
            scheduler="normal",
            guidance_scale=3.5,
            recommended_steps=12,
            single_stage_textured=True,
            needs_paint_pipeline=False,
            input_canvas_size=1024,
            approx_size_gb=6.0,
            min_vram_gb=8,
            description="Microsoft TRELLIS.2 INT8 quantized (built-in vanilla ComfyUI nodes, lower VRAM full PBR GLB).",
        ),
        "trellis2-hq": WorkflowRecipe(
            id="trellis2-hq",
            family="trellis2",
            geometry_template_path=wf_dir / "trellis2_hq.api.json",
            paint_template_path=None,
            primary_checkpoint="microsoft/TRELLIS.2-4B",
            required_files=_TRELLIS2_4B_BASE_FILES,
            required_nodes=_TRELLIS2_ADDON_NODES,
            custom_node_repo=_TRELLIS2_ADDON_REPO,
            custom_node_folder=_TRELLIS2_ADDON_FOLDER,
            scheduler="heun",
            guidance_scale=7.5,
            recommended_steps=12,
            single_stage_textured=False,
            needs_paint_pipeline=False,
            input_canvas_size=1024,
            approx_size_gb=16.4,
            min_vram_gb=16,
            description=(
                "Microsoft TRELLIS.2-4B high quality (visualbruno/ComfyUI-Trellis2, MeshOnly_HighQuality): "
                "1024 shape cascaded to 1536, untextured (pass --target-faces 0 for ~1M faces)."
            ),
        ),
        "trellis2-hq-textured": WorkflowRecipe(
            id="trellis2-hq-textured",
            family="trellis2",
            geometry_template_path=wf_dir / "trellis2_hq_textured.api.json",
            paint_template_path=None,
            primary_checkpoint="microsoft/TRELLIS.2-4B",
            required_files=(*_TRELLIS2_4B_BASE_FILES, *_TRELLIS2_4B_TEX_FILES),
            required_nodes=_TRELLIS2_ADDON_NODES + ("Trellis2MeshTexturing",),
            custom_node_repo=_TRELLIS2_ADDON_REPO,
            custom_node_folder=_TRELLIS2_ADDON_FOLDER,
            scheduler="heun",
            guidance_scale=7.5,
            recommended_steps=12,
            single_stage_textured=True,
            needs_paint_pipeline=False,
            input_canvas_size=1024,
            approx_size_gb=22.0,
            min_vram_gb=16,
            description=(
                "Microsoft TRELLIS.2-4B high quality with texture (visualbruno/ComfyUI-Trellis2, MeshWithTexturing): "
                "512 shape cascaded to 1024 + PBR texture (simplifies on GPU via Cumesh to --target-faces, or 500k with --target-faces 0)."
            ),
        ),
        "hunyuan3d-2.1": WorkflowRecipe(
            id="hunyuan3d-2.1",
            family="hunyuan3d_native",
            geometry_template_path=hy_native,
            paint_template_path=None,
            primary_checkpoint="hunyuan_3d_v2.1.safetensors",
            required_files=(
                ModelFileSpec(
                    "checkpoints",
                    "hunyuan_3d_v2.1.safetensors",
                    "Comfy-Org/Hunyuan-3D-2.1",
                    "hunyuan_3d_v2.1.safetensors",
                ),
            ),
            required_nodes=(
                "ImageOnlyCheckpointLoader",
                "Hunyuan3Dv2Conditioning",
                "VAEDecodeHunyuan3D",
                "VoxelToMesh",
                "SaveGLB",
            ),
            custom_node_repo=None,  # Built directly into vanilla ComfyUI!
            custom_node_folder=None,
            scheduler="normal",
            guidance_scale=5.0,
            recommended_steps=25,
            single_stage_textured=False,
            needs_paint_pipeline=False,
            input_canvas_size=512,
            approx_size_gb=5.2,
            min_vram_gb=6,
            description="Hunyuan3D 2.1 Native ComfyUI checkpoint (zero custom nodes required; high-detail geometry).",
        ),
        "hunyuan3d-2.0": _hy_wrapper_entry(
            "hunyuan3d-2.0",
            "hunyuan3d-dit-v2-0-fp16.safetensors",
            "tencent/Hunyuan3D-2",
            "hunyuan3d-dit-v2-0/model.fp16.safetensors",
            "FlowMatchEulerDiscreteScheduler",
            5.5,
            None,
            4.9,
            6,
            "Full 1.1B Hunyuan3D 2.0 FP16 + Paint 2.0 UV texture pipeline.",
        ),
        "hunyuan3d-2.0-fast": _hy_wrapper_entry(
            "hunyuan3d-2.0-fast",
            "hunyuan3d-dit-v2-0-fast-fp16.safetensors",
            "tencent/Hunyuan3D-2",
            "hunyuan3d-dit-v2-0-fast/model.fp16.safetensors",
            "FlowMatchEulerDiscreteScheduler",
            5.0,
            10,
            4.9,
            6,
            "Guidance-distilled 1.1B Hunyuan3D 2.0 Fast (~2x faster geometry in ~10 steps) + Paint 2.0.",
        ),
        "hunyuan3d-2.0-turbo": _hy_wrapper_entry(
            "hunyuan3d-2.0-turbo",
            "hunyuan3d-dit-v2-0-turbo-fp16.safetensors",
            "tencent/Hunyuan3D-2",
            "hunyuan3d-dit-v2-0-turbo/model.fp16.safetensors",
            "ConsistencyFlowMatchEulerDiscreteScheduler",
            5.0,
            5,
            4.9,
            6,
            "Step-distilled 1.1B Hunyuan3D 2.0 Turbo (~4x faster geometry in 5 steps) + Paint 2.0.",
        ),
        "hunyuan3d-2.0-mini": _hy_wrapper_entry(
            "hunyuan3d-2.0-mini",
            "hunyuan3d-dit-v2-mini-fp16.safetensors",
            "tencent/Hunyuan3D-2mini",
            "hunyuan3d-dit-v2-mini/model.fp16.safetensors",
            "FlowMatchEulerDiscreteScheduler",
            5.5,
            None,
            2.4,
            4,
            "Lightweight 0.6B Hunyuan3D 2.0 Mini (~2.4 GB) + Paint 2.0.",
        ),
        "hunyuan3d-2.0-mini-fast": _hy_wrapper_entry(
            "hunyuan3d-2.0-mini-fast",
            "hunyuan3d-dit-v2-mini-fast-fp16.safetensors",
            "tencent/Hunyuan3D-2mini",
            "hunyuan3d-dit-v2-mini-fast/model.fp16.safetensors",
            "FlowMatchEulerDiscreteScheduler",
            5.0,
            10,
            2.4,
            4,
            "Lightweight 0.6B Mini Fast (~10 steps, low VRAM) + Paint 2.0.",
        ),
        "hunyuan3d-2.0-mini-turbo": _hy_wrapper_entry(
            "hunyuan3d-2.0-mini-turbo",
            "hunyuan3d-dit-v2-mini-turbo-fp16.safetensors",
            "tencent/Hunyuan3D-2mini",
            "hunyuan3d-dit-v2-mini-turbo/model.fp16.safetensors",
            "ConsistencyFlowMatchEulerDiscreteScheduler",
            5.0,
            5,
            2.4,
            4,
            "Fastest & lightest 0.6B Mini Turbo (5 steps) + Paint 2.0.",
        ),
        "sf3d": WorkflowRecipe(
            id="sf3d",
            family="sf3d",
            geometry_template_path=sf3d_tpl,
            paint_template_path=None,
            primary_checkpoint="sf3d_model.safetensors",
            required_files=(
                ModelFileSpec(
                    "checkpoints",
                    "sf3d_model.safetensors",
                    "stabilityai/stable-fast-3d",
                    "model.safetensors",
                ),
            ),
            required_nodes=("StableFast3DLoader", "StableFast3DSampler", "StableFast3DSave"),
            custom_node_repo="https://github.com/Stability-AI/stable-fast-3d.git",
            custom_node_folder="stable-fast-3d",
            scheduler="normal",
            guidance_scale=3.0,
            recommended_steps=1,
            single_stage_textured=True,
            needs_paint_pipeline=False,
            input_canvas_size=512,
            approx_size_gb=1.6,
            min_vram_gb=4,
            description="Stability AI Stable Fast 3D (~1-2s feed-forward textured GLB; requires HF_TOKEN for gated repo).",
        ),
        "tripo-api": WorkflowRecipe(
            id="tripo-api",
            family="comfy_api_node",
            geometry_template_path=tripo_tpl,
            paint_template_path=None,
            primary_checkpoint="cloud_api",
            required_files=(),
            required_nodes=("TripoImageToModelNode", "SaveGLB"),
            custom_node_repo=None,
            custom_node_folder=None,
            scheduler="normal",
            guidance_scale=1.0,
            recommended_steps=1,
            single_stage_textured=True,
            needs_paint_pipeline=False,
            input_canvas_size=1024,
            approx_size_gb=0.0,
            min_vram_gb=0,
            description="Built-in ComfyUI Official Tripo Cloud API node (zero local GPU VRAM; uses ComfyUI API account).",
        ),
    }


def discover_custom_dropin_recipes(paths: BackendPaths) -> dict[str, WorkflowRecipe]:
    """Auto-discover any user-added `.json` workflow templates inside `<repo>/workflows/`."""
    wf_dir = _workflows_root(paths)
    if not wf_dir.is_dir():
        return {}
    custom: dict[str, WorkflowRecipe] = {}
    for f in sorted(wf_dir.glob("*.json")):
        if f.name in _BUILTIN_TEMPLATE_FILES:
            continue
        stem = f.name[:-9] if f.name.endswith(".api.json") else f.stem
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        meta = data.get("_vk_meta") if isinstance(data.get("_vk_meta"), dict) else {}
        node_classes = tuple(
            sorted(
                {
                    str(v["class_type"])
                    for k, v in data.items()
                    if not str(k).startswith("_vk_")
                    and isinstance(v, dict)
                    and "class_type" in v
                }
            )
        )
        custom[stem] = WorkflowRecipe(
            id=stem,
            family="custom_workflow",
            geometry_template_path=f,
            paint_template_path=None,
            primary_checkpoint=str(meta.get("model") or f.name),
            required_files=(),
            required_nodes=node_classes,
            custom_node_repo=meta.get("custom_node_repo"),
            custom_node_folder=None,
            scheduler=str(meta.get("scheduler") or "normal"),
            guidance_scale=float(meta.get("guidance_scale") or 5.0),
            recommended_steps=int(meta["steps"]) if "steps" in meta else None,
            single_stage_textured=bool(meta.get("textured", True)),
            needs_paint_pipeline=False,
            input_canvas_size=int(meta.get("input_canvas_size") or 512),
            approx_size_gb=0.0,
            min_vram_gb=0,
            description=str(
                meta.get("description") or f"Custom user ComfyUI API workflow ({f.name})."
            ),
            is_custom_dropin=True,
        )
    return custom


def get_all_recipes(paths: BackendPaths) -> dict[str, WorkflowRecipe]:
    merged = build_builtin_recipes(paths)
    merged.update(discover_custom_dropin_recipes(paths))
    return merged


def _preferences_file(paths: BackendPaths) -> Path:
    return paths.backend_root / "model-preferences.json"


def load_model_preferences(paths: BackendPaths) -> dict[str, str]:
    pref_path = _preferences_file(paths)
    if not pref_path.is_file():
        return {}
    try:
        data = json.loads(pref_path.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v.strip()}
    except Exception:
        return {}


def save_model_preferences(
    paths: BackendPaths,
    *,
    default_model: str | None = None,
    default_paint_model: str | None = None,
) -> dict[str, str]:
    prefs = load_model_preferences(paths)
    if default_model is not None:
        prefs["default_model"] = default_model.strip()
    if default_paint_model is not None:
        prefs["default_paint_model"] = default_paint_model.strip()
    pref_path = _preferences_file(paths)
    pref_path.parent.mkdir(parents=True, exist_ok=True)
    pref_path.write_text(json.dumps(prefs, indent=2) + "\n", encoding="utf-8")
    return prefs


def _min_expected_file_bytes(filename: str) -> int:
    """Return sanity size threshold (small JSON/config files vs multi-MB model weights)."""
    lower = filename.lower()
    if lower.endswith((".json", ".yaml", ".yml", ".txt", ".cfg")):
        return 64
    return 1024 * 1024


def is_recipe_weights_installed(paths: BackendPaths, recipe: WorkflowRecipe) -> bool:
    """Check if all weight files required by `recipe` exist on disk (when ComfyUI dir is local)."""
    if not paths.comfyui_dir.is_dir():
        return False
    for spec in recipe.required_files:
        target = paths.comfyui_dir / "models" / spec.comfy_subfolder / spec.filename
        if not target.is_file() or target.stat().st_size < _min_expected_file_bytes(spec.filename):
            return False
    return True


def list_installed_paint_folders(paths: BackendPaths) -> list[str]:
    diff_dir = paths.comfyui_dir / "models" / "diffusers"
    if not diff_dir.is_dir():
        return []
    installed: list[str] = []
    for sub in sorted(diff_dir.iterdir()):
        if sub.is_dir() and (
            (sub / "model_index.json").is_file() or (sub / "unet" / "config.json").is_file()
        ):
            installed.append(sub.name)
    return installed


# Aliases so users/agents can say `--model trellis` -> `trellis2`, `--model hunyuan` -> `hunyuan3d-2.0`, etc.
_MODEL_ALIASES: dict[str, str] = {
    "trellis": "trellis2",
    "trellis.2": "trellis2",
    "trellis-int8": "trellis2-int8",
    "trellis-hq": "trellis2-hq",
    "trellis-hq-textured": "trellis2-hq-textured",
    "hunyuan": "hunyuan3d-2.0",
    "hunyuan3d": "hunyuan3d-2.0",
    "hunyuan2.1": "hunyuan3d-2.1",
    "tripo": "tripo-api",
}


def resolve_workflow_recipe(
    paths: BackendPaths,
    *,
    requested_model: str | None = None,
    requested_workflow: str | None = None,
    installed_nodes: set[str] | None = None,
) -> tuple[WorkflowRecipe, str]:
    """Resolve user/agent `model` or `workflow` choice to `(WorkflowRecipe, checkpoint_filename)`."""
    recipes = get_all_recipes(paths)
    prefs = load_model_preferences(paths)

    # Support passing a direct path to a `.json` workflow file anywhere on disk
    if requested_workflow and Path(requested_workflow).suffix.lower() == ".json":
        wf_path = Path(requested_workflow).expanduser().resolve()
        if not wf_path.is_file():
            raise ConfigurationError(f"Custom workflow JSON file not found: {wf_path}")
        ad_hoc = WorkflowRecipe(
            id=wf_path.stem,
            family="custom_workflow",
            geometry_template_path=wf_path,
            paint_template_path=None,
            primary_checkpoint=requested_model or wf_path.name,
            required_files=(),
            required_nodes=(),
            custom_node_repo=None,
            custom_node_folder=None,
            scheduler="normal",
            guidance_scale=5.0,
            recommended_steps=None,
            single_stage_textured=True,
            needs_paint_pipeline=False,
            input_canvas_size=512,
            approx_size_gb=0.0,
            min_vram_gb=0,
            description=f"External workflow JSON ({wf_path.name})",
            is_custom_dropin=True,
        )
        return ad_hoc, ad_hoc.primary_checkpoint

    raw_choice = (
        (requested_workflow or "").strip()
        or (requested_model or "").strip()
        or os.environ.get("VISHWAKARMA_DEFAULT_MODEL", "").strip()
        or prefs.get("default_model", "").strip()
    )
    if raw_choice.lower() in _MODEL_ALIASES:
        raw_choice = _MODEL_ALIASES[raw_choice.lower()]

    if not raw_choice:
        # Auto-select the first installed recipe whose nodes (if known) are present!
        preferred_order = (
            "hunyuan3d-2.0",
            "hunyuan3d-2.0-turbo",
            "trellis2",
            "trellis2-int8",
            "hunyuan3d-2.1",
            "hunyuan3d-2.0-mini-turbo",
            "sf3d",
        )
        for rid in preferred_order:
            r = recipes.get(rid)
            if r and is_recipe_weights_installed(paths, r):
                if installed_nodes is None or set(r.required_nodes).issubset(installed_nodes):
                    return r, r.primary_checkpoint
        for r in recipes.values():
            if r.required_files and is_recipe_weights_installed(paths, r):
                return r, r.primary_checkpoint
        default_r = recipes["hunyuan3d-2.0"]
        return default_r, default_r.primary_checkpoint

    if raw_choice in recipes:
        r = recipes[raw_choice]
        ckpt = (
            requested_model.strip()
            if (requested_model and requested_model.endswith((".safetensors", ".ckpt")))
            else r.primary_checkpoint
        )
        return r, ckpt

    # Match by checkpoint filename
    for r in recipes.values():
        if raw_choice == r.primary_checkpoint:
            return r, r.primary_checkpoint

    # Custom `.safetensors` filename with optional family hint
    if raw_choice.endswith((".safetensors", ".ckpt")):
        base_r = recipes["hunyuan3d-2.0"]
        return base_r, raw_choice

    raise ConfigurationError(
        f"Unknown 3D model or workflow {raw_choice!r}.",
        details={
            "available_models_and_workflows": list(recipes.keys()),
            "aliases": _MODEL_ALIASES,
            "hint": "Run 'vishwakarma models list' or drop a ComfyUI API JSON into workflows/.",
        },
    )


def resolve_paint_model(
    paths: BackendPaths, requested_paint_model: str | None = None
) -> tuple[str, PaintModelInfo | None]:
    """Resolve a paint model ID to `(folder_name, catalog_entry_or_None)`."""
    prefs = load_model_preferences(paths)
    candidate = (
        (requested_paint_model or "").strip()
        or os.environ.get("VISHWAKARMA_DEFAULT_PAINT_MODEL", "").strip()
        or prefs.get("default_paint_model", "").strip()
    )

    installed = list_installed_paint_folders(paths)
    if not candidate:
        for info in PAINT_MODELS.values():
            if info.folder_name in installed:
                return info.folder_name, info
        default_paint = PAINT_MODELS["hunyuan3d-paint-v2-0"]
        return default_paint.folder_name, default_paint

    if candidate in PAINT_MODELS:
        info = PAINT_MODELS[candidate]
        return info.folder_name, info

    if candidate in installed:
        return candidate, PAINT_MODELS.get(candidate)

    raise ConfigurationError(
        f"Unknown paint model {candidate!r}.",
        details={
            "catalog_paint_models": list(PAINT_MODELS.keys()),
            "installed_paint_models": installed,
        },
    )


def describe_models_status(
    paths: BackendPaths,
    *,
    installed_nodes: set[str] | None = None,
) -> dict[str, Any]:
    """Return all built-in + custom ComfyUI workflow recipes, weights status, and node readiness."""
    recipes = get_all_recipes(paths)
    installed_paint = set(list_installed_paint_folders(paths))
    prefs = load_model_preferences(paths)

    active_recipe, active_ckpt = resolve_workflow_recipe(paths, installed_nodes=installed_nodes)
    active_paint_folder, _ = resolve_paint_model(paths)

    recipe_entries: list[dict[str, Any]] = []
    for rid, r in recipes.items():
        weights_ok = is_recipe_weights_installed(paths, r) if r.required_files else True
        custom_node_installed = (
            True
            if not r.custom_node_folder
            else (paths.custom_nodes_dir / r.custom_node_folder).is_dir()
        )
        nodes_live_ok = (
            None
            if installed_nodes is None
            else set(r.required_nodes).issubset(installed_nodes)
        )
        recipe_entries.append(
            {
                "id": rid,
                "family": r.family,
                "primary_checkpoint": r.primary_checkpoint,
                "template": r.geometry_template_path.name,
                "requires_custom_node": r.custom_node_repo,
                "custom_node_on_disk": custom_node_installed,
                "nodes_registered_in_comfy": nodes_live_ok,
                "weights_installed": weights_ok,
                "active_default": rid == active_recipe.id,
                "approx_size_gb": r.approx_size_gb,
                "min_vram_gb": r.min_vram_gb,
                "recommended_steps": r.recommended_steps,
                "single_stage_textured": r.single_stage_textured,
                "is_custom_dropin": r.is_custom_dropin,
                "description": r.description,
            }
        )

    paint_entries = []
    for pid, pinfo in PAINT_MODELS.items():
        pe = asdict(pinfo)
        pe["installed"] = pinfo.folder_name in installed_paint
        pe["active_default"] = pinfo.folder_name == active_paint_folder
        paint_entries.append(pe)

    return {
        "comfyui_dir": str(paths.comfyui_dir),
        "workflows_dir": str(_workflows_root(paths)),
        "active_model": active_recipe.id,
        "active_checkpoint": active_ckpt,
        "active_paint_model": active_paint_folder,
        "preferences": prefs,
        "models_and_workflows": recipe_entries,
        "paint_models": paint_entries,
    }


def _stream_download_with_resume(url: str, destination: Path, label: str = "") -> Path:
    """Download a large file with HTTP Range resume and atomic `.part` rename."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    part = destination.with_suffix(destination.suffix + ".part")
    existing = part.stat().st_size if part.exists() else 0

    headers = {"User-Agent": "Vishwakarma/1.0"}
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp:
        status = getattr(resp, "status", 200)
        mode = "ab" if (existing > 0 and status == 206) else "wb"
        if mode == "wb":
            existing = 0
        content_len = resp.headers.get("Content-Length")
        total = (existing + int(content_len)) if content_len else None

        downloaded = existing
        last_pct = -1
        with open(part, mode) as fh:
            while True:
                chunk = resp.read(4 * 1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                downloaded += len(chunk)
                if total and total > 0:
                    pct = int(downloaded * 100 / total)
                    if pct >= last_pct + 10:
                        last_pct = pct
                        mb_done = downloaded / (1024 * 1024)
                        mb_tot = total / (1024 * 1024)
                        print(
                            f"[download] {label or destination.name}: {pct}% ({mb_done:.0f}/{mb_tot:.0f} MB)",
                            file=sys.stderr,
                            flush=True,
                        )

    part.replace(destination)
    return destination


def _ensure_custom_node_pack_installed(paths: BackendPaths, recipe: WorkflowRecipe) -> bool:
    """Clone a recipe's ComfyUI custom node pack (if required) and install its Python deps."""
    if not recipe.custom_node_repo or not recipe.custom_node_folder:
        return False
    if not paths.comfyui_dir.is_dir():
        raise ConfigurationError(
            f"ComfyUI directory not found at {paths.comfyui_dir}. Set VISHWAKARMA_COMFY_DIR "
            "to your ComfyUI installation path first."
        )

    target_dir = paths.custom_nodes_dir / recipe.custom_node_folder
    installed_now = False
    if not target_dir.is_dir():
        if not shutil.which("git"):
            raise ConfigurationError(
                f"Git is required to clone custom node {recipe.custom_node_repo} into {target_dir}."
            )
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        print(
            f"[vishwakarma] Cloning ComfyUI node pack {recipe.custom_node_repo} -> {target_dir}",
            file=sys.stderr,
            flush=True,
        )
        subprocess.run(
            ["git", "clone", "--depth", "1", recipe.custom_node_repo, str(target_dir)],
            check=True,
        )
        installed_now = True

    req_file = target_dir / "requirements.txt"
    comfy_py = paths.comfy_python_exe
    if installed_now and req_file.is_file() and comfy_py.is_file():
        skip_compiled_tokens = (
            "custom_rasterizer",
            "nvdiffrast",
            "flex_gemm",
            "cumesh",
            "o_voxel",
            "uv_raster",
            "spconv",
            "torchsparse",
            "flash_attn",
            "flash-attn",
            "xformers",
        )
        lines = [
            ln.strip()
            for ln in req_file.read_text(encoding="utf-8").splitlines()
            if ln.strip()
            and not ln.strip().startswith("#")
            and not any(tok in ln.lower() for tok in skip_compiled_tokens)
        ]
        if lines:
            print(
                f"[vishwakarma] Installing pure-Python dependencies for {recipe.custom_node_folder} ...",
                file=sys.stderr,
                flush=True,
            )
            subprocess.run([str(comfy_py), "-m", "pip", "install", *lines], check=True)

    return installed_now


def download_paint_model(
    paths: BackendPaths,
    paint_model_id: str = "hunyuan3d-paint-v2-0",
    *,
    set_default: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Download a Hunyuan3D Paint diffusers pipeline from HuggingFace into `<ComfyUI>/models/diffusers/`."""
    if paint_model_id not in PAINT_MODELS:
        raise ConfigurationError(
            f"Unknown catalog paint model {paint_model_id!r}.",
            details={"available": list(PAINT_MODELS.keys())},
        )
    info = PAINT_MODELS[paint_model_id]
    api_url = f"https://huggingface.co/api/models/{info.hf_repo}?blobs=true"
    req = urllib.request.Request(api_url, headers={"User-Agent": "Vishwakarma/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        metadata = json.load(resp)

    prefix = f"{info.folder_name}/"
    siblings = [e for e in metadata.get("siblings", []) if e["rfilename"].startswith(prefix)]
    all_names = {e["rfilename"] for e in siblings}
    files = [
        e
        for e in siblings
        if not (
            e["rfilename"].endswith("diffusion_pytorch_model.bin")
            and e["rfilename"].removesuffix(".bin") + ".safetensors" in all_names
        )
        and not e["rfilename"].endswith(".gitattributes")
        and "/image_encoder/" not in e["rfilename"]
    ]

    revision = metadata["sha"]
    diff_root = paths.comfyui_dir / "models" / "diffusers"

    def _fetch(entry: dict[str, Any]) -> int:
        rel = entry["rfilename"]
        dest = diff_root / rel
        expected = int(entry.get("size") or 0)
        if not force and dest.is_file() and (expected == 0 or dest.stat().st_size == expected):
            return dest.stat().st_size
        url = f"https://huggingface.co/{info.hf_repo}/resolve/{revision}/{quote(rel)}"
        _stream_download_with_resume(url, dest, label=rel)
        return dest.stat().st_size

    print(
        f"[vishwakarma] Downloading paint pipeline {info.id} ({len(files)} files) -> {diff_root / info.folder_name}",
        file=sys.stderr,
        flush=True,
    )
    with ThreadPoolExecutor(max_workers=3) as pool:
        sizes = list(pool.map(_fetch, files))

    if set_default:
        save_model_preferences(paths, default_paint_model=info.id)

    return {
        "paint_model_id": info.id,
        "folder_path": str((diff_root / info.folder_name).resolve()),
        "files_count": len(files),
        "total_bytes": sum(sizes),
        "set_as_default": set_default,
    }


def provision_recipe_or_model(
    paths: BackendPaths,
    target_id: str,
    *,
    set_default: bool = True,
    force: bool = False,
    include_paint: bool = False,
) -> dict[str, Any]:
    """Provision any model/workflow recipe (custom node pack + all required weights) into ComfyUI."""
    cleaned = _MODEL_ALIASES.get(target_id.strip().lower(), target_id.strip())
    if cleaned in PAINT_MODELS:
        return download_paint_model(paths, cleaned, set_default=set_default, force=force)

    recipes = get_all_recipes(paths)
    if cleaned not in recipes:
        raise ConfigurationError(
            f"Unknown model or workflow recipe {target_id!r}.",
            details={
                "available_recipes": list(recipes.keys()),
                "paint_models": list(PAINT_MODELS.keys()),
            },
        )

    recipe = recipes[cleaned]
    node_cloned = _ensure_custom_node_pack_installed(paths, recipe)

    downloaded_files: list[dict[str, Any]] = []
    for fspec in recipe.required_files:
        dest = paths.comfyui_dir / "models" / fspec.comfy_subfolder / fspec.filename
        min_bytes = _min_expected_file_bytes(fspec.filename)
        if not dest.is_file() or dest.stat().st_size < min_bytes or force:
            print(
                f"[vishwakarma] Downloading {fspec.filename} -> {dest}",
                file=sys.stderr,
                flush=True,
            )
            _stream_download_with_resume(
                fspec.download_url, dest, label=f"{recipe.id}:{fspec.filename}"
            )
        downloaded_files.append(
            {
                "subfolder": fspec.comfy_subfolder,
                "filename": fspec.filename,
                "path": str(dest.resolve()),
                "size_bytes": dest.stat().st_size,
            }
        )

    paint_result = None
    if include_paint and recipe.needs_paint_pipeline:
        paint_folder, _ = resolve_paint_model(paths)
        paint_result = download_paint_model(paths, paint_folder, set_default=False, force=force)

    if set_default:
        save_model_preferences(paths, default_model=recipe.id)

    return {
        "recipe_id": recipe.id,
        "family": recipe.family,
        "comfyui_dir": str(paths.comfyui_dir),
        "custom_node_installed_now": node_cloned,
        "restart_comfy_required": node_cloned,
        "files": downloaded_files,
        "paint_pipeline": paint_result,
        "set_as_default": set_default,
    }
