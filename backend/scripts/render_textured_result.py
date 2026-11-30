"""Render a saved textured GLB through the same CUDA mesh renderer."""

import importlib
from pathlib import Path
import sys

import numpy as np
from PIL import Image
import torch
import torch.nn.functional as F
import trimesh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ComfyUI"))
sys.path.insert(0, str(ROOT / "ComfyUI/custom_nodes"))
module = importlib.import_module("ComfyUI-Hunyuan3DWrapper.hy3dgen.texgen.differentiable_renderer.mesh_render")
mesh = trimesh.load(ROOT / "ComfyUI/output/3D/Hunyuan_Textured_00001_.glb", force="mesh")
material = mesh.visual.material
texture = material.baseColorTexture if hasattr(material, "baseColorTexture") else material.image
renderer = module.MeshRender(default_resolution=768, texture_size=1024)
renderer.load_mesh(mesh)
renderer.set_texture(np.asarray(texture.convert("RGB"), dtype=np.float32) / 255)
with torch.inference_mode():
    view = module.get_mv_matrix(elev=15, azim=30, camera_distance=renderer.camera_distance, center=None)
    projection = np.matmul(renderer.camera_proj_mat, view).astype(np.float32)
    clip = module.transform_pos(projection, renderer.vtx_pos)
    raster, _ = renderer.raster_rasterize(clip, renderer.pos_idx, [768, 768])
    uv, _ = renderer.raster_interpolate(renderer.vtx_uv, raster, renderer.uv_idx)
    colour = F.grid_sample(renderer.tex.permute(2, 0, 1).unsqueeze(0), uv * 2 - 1,
                           mode="bilinear", padding_mode="border", align_corners=False)
    colour = colour[0].permute(1, 2, 0)
    mask = (raster[0, ..., -1:] > 0).float()
    background = torch.tensor([0.93, 0.94, 0.96], device=colour.device)
    colour = colour * mask + background * (1 - mask)
    rendered = Image.fromarray((colour.clamp(0, 1).cpu().numpy() * 255).astype(np.uint8))
rendered.save(ROOT / "verification/textured-preview.png")
print("Saved verification/textured-preview.png")
