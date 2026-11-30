"""Write the project's ComfyUI canvas and matching API workflow."""

import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
nodes = []
links = []


def node(id, kind, pos, widgets, inputs=(), outputs=(), size=(320, 200), title=None):
    item = {
        "id": id, "type": kind, "pos": list(pos), "size": list(size),
        "flags": {}, "order": len(nodes), "mode": 0,
        "inputs": [{"name": name, "type": type, "link": None} for name, type in inputs],
        "outputs": [{"name": name, "type": type, "links": [], "slot_index": i} for i, (name, type) in enumerate(outputs)],
        "properties": {"Node name for S&R": kind}, "widgets_values": widgets,
    }
    if title:
        item["title"] = title
    nodes.append(item)
    return item


def connect(source, slot, target, input_slot):
    id = len(links) + 1
    type = source["outputs"][slot]["type"]
    links.append([id, source["id"], slot, target["id"], input_slot, type])
    source["outputs"][slot]["links"].append(id)
    target["inputs"][input_slot]["link"] = id


load = node(1, "LoadImage", (0, 0), ["hunyuan-demo.png", "image"], outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")], size=(320, 340))
prep = node(2, "PrepareHunyuanImage", (360, 0), [True], [("image", "IMAGE"), ("mask", "MASK")], [("image", "IMAGE"), ("foreground_mask", "MASK")], size=(320, 120))
model = node(3, "Hy3DModelLoader", (730, 0), ["hunyuan3d-dit-v2-0-fp16.safetensors", "sdpa", False], [("compile_args", "HY3DCOMPILEARGS")], [("pipeline", "HY3DMODEL"), ("vae", "HY3DVAE")], size=(340, 130))
generate = node(4, "Hy3DGenerateMesh", (730, 210), [5.5, 20, 123, "fixed", "FlowMatchEulerDiscreteScheduler", False], [("pipeline", "HY3DMODEL"), ("image", "IMAGE"), ("mask", "MASK")], [("latents", "HY3DLATENT")], size=(340, 260))
decode = node(5, "Hy3DVAEDecode", (1120, 0), [1.01, 256, 2000, 0, "mc", True, True], [("vae", "HY3DVAE"), ("latents", "HY3DLATENT")], [("trimesh", "TRIMESH")], size=(320, 280))
post = node(6, "Hy3DPostprocessMesh", (1120, 350), [True, True, True, 60000, False], [("trimesh", "TRIMESH")], [("trimesh", "TRIMESH")], size=(320, 200))
export = node(7, "Hy3DExportMesh", (1490, 0), ["3D/Hunyuan", "glb", True], [("trimesh", "TRIMESH")], [("glb_path", "STRING")], size=(320, 130))
preview_image = node(8, "PreviewImage", (360, 210), [], [("images", "IMAGE")], size=(320, 330), title="Prepared image")
preview_mesh = node(9, "Preview3D", (1490, 210), [], [("model_file", "STRING")], size=(430, 400), title="Generated mesh")
node(10, "Note", (0, 410), ["Upload one object image, then click Run.\nCPU background removal runs automatically unless the PNG already has transparency.\nDefaults: FP16, 20 steps, 256 mesh resolution.\nGLB files: ComfyUI/output/3D/\nThis workflow generates geometry without textures.\nTo improve detail, try 30 steps after the first successful run."], size=(320, 230))

for a, b, c, d in [(load, 0, prep, 0), (load, 1, prep, 1), (prep, 0, generate, 1), (prep, 1, generate, 2), (model, 0, generate, 0), (model, 1, decode, 0), (generate, 0, decode, 1), (decode, 0, post, 0), (post, 0, export, 0), (prep, 0, preview_image, 0), (export, 0, preview_mesh, 0)]:
    connect(a, b, c, d)

workflow = {"last_node_id": 10, "last_link_id": len(links), "nodes": nodes, "links": links, "groups": [], "config": {}, "extra": {"ds": {"scale": 0.7, "offset": [35, 60]}}, "version": 0.4}
api = {
    "1": {"class_type": "LoadImage", "inputs": {"image": "hunyuan-demo.png"}},
    "2": {"class_type": "PrepareHunyuanImage", "inputs": {"image": ["1", 0], "mask": ["1", 1], "remove_background": True}},
    "3": {"class_type": "Hy3DModelLoader", "inputs": {"model": "hunyuan3d-dit-v2-0-fp16.safetensors", "attention_mode": "sdpa", "cublas_ops": False}},
    # This upstream version offloads the sampling model when force_offload is False.
    "4": {"class_type": "Hy3DGenerateMesh", "inputs": {"pipeline": ["3", 0], "image": ["2", 0], "mask": ["2", 1], "guidance_scale": 5.5, "steps": 20, "seed": 123, "scheduler": "FlowMatchEulerDiscreteScheduler", "force_offload": False}},
    "5": {"class_type": "Hy3DVAEDecode", "inputs": {"vae": ["3", 1], "latents": ["4", 0], "box_v": 1.01, "octree_resolution": 256, "num_chunks": 2000, "mc_level": 0, "mc_algo": "mc", "enable_flash_vdm": True, "force_offload": True}},
    "6": {"class_type": "Hy3DPostprocessMesh", "inputs": {"trimesh": ["5", 0], "remove_floaters": True, "remove_degenerate_faces": True, "reduce_faces": True, "max_facenum": 60000, "smooth_normals": False}},
    "7": {"class_type": "Hy3DExportMesh", "inputs": {"trimesh": ["6", 0], "filename_prefix": "3D/Hunyuan", "file_format": "glb", "save_file": True}},
    "8": {"class_type": "PreviewImage", "inputs": {"images": ["2", 0]}},
    "9": {"class_type": "Preview3D", "inputs": {"model_file": ["7", 0]}},
}

for folder in [ROOT / "workflows", ROOT / "ComfyUI/user/default/workflows"]:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Hunyuan3D-2070Super.json").write_text(json.dumps(workflow, indent=2))
(ROOT / "workflows/Hunyuan3D-2070Super-api.json").write_text(json.dumps(api, indent=2))
shutil.copyfile(ROOT / "ComfyUI/custom_nodes/ComfyUI-Hunyuan3DWrapper/example_workflows/demo.png", ROOT / "ComfyUI/input/hunyuan-demo.png")
print("Created the canvas, API workflow, and demo input.")
