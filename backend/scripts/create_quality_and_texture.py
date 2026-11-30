"""Create higher-detail geometry and separate texture workflows."""

import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def save(name, workflow, api):
    for directory in [ROOT / "workflows", ROOT / "ComfyUI/user/default/workflows"]:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{name}.json").write_text(json.dumps(workflow, indent=2))
    (ROOT / "workflows" / f"{name}-api.json").write_text(json.dumps(api, indent=2))


quality = json.loads((ROOT / "workflows/Hunyuan3D-2070Super.json").read_text())
quality_api = json.loads((ROOT / "workflows/Hunyuan3D-2070Super-api.json").read_text())
for item in quality["nodes"]:
    if item["id"] == 4:
        item["widgets_values"][1] = 30
    elif item["id"] == 5:
        item["widgets_values"][1] = 384
    elif item["id"] == 6:
        item["widgets_values"][3] = 150000
    elif item["id"] == 7:
        item["widgets_values"][0] = "3D/Hunyuan_HighDetail"
    elif item["id"] == 10:
        item["widgets_values"] = ["Higher detail: 30 steps, 384 mesh resolution, up to 150,000 faces.\nUpload one object image, then Run.\nOutput: ComfyUI/output/3D/Hunyuan_HighDetail_*.glb\nUse the separate Texture workflow to add colour.\nKeep the seed fixed when comparing settings."]
quality_api["4"]["inputs"]["steps"] = 30
quality_api["5"]["inputs"]["octree_resolution"] = 384
quality_api["6"]["inputs"]["max_facenum"] = 150000
quality_api["7"]["inputs"]["filename_prefix"] = "3D/Hunyuan_HighDetail"
save("Hunyuan3D-2070Super-HighDetail", quality, quality_api)

nodes, links, api = [], [], {}


def node(id, kind, position, widgets, inputs=(), outputs=(), values=None, size=(320, 200), title=None):
    item = {"id": id, "type": kind, "pos": list(position), "size": list(size), "flags": {}, "order": len(nodes), "mode": 0,
            "inputs": [{"name": name, "type": type, "link": None} for name, type in inputs],
            "outputs": [{"name": name, "type": type, "links": [], "slot_index": i} for i, (name, type) in enumerate(outputs)],
            "properties": {"Node name for S&R": kind}, "widgets_values": widgets}
    if title:
        item["title"] = title
    nodes.append(item)
    if kind != "Note":
        api[str(id)] = {"class_type": kind, "inputs": copy.deepcopy(values or {})}
    return item


def connect(source, slot, target, input_slot):
    link = len(links) + 1
    links.append([link, source["id"], slot, target["id"], input_slot, source["outputs"][slot]["type"]])
    source["outputs"][slot]["links"].append(link)
    target["inputs"][input_slot]["link"] = link
    name = target["inputs"][input_slot]["name"]
    api[str(target["id"])]["inputs"][name] = [str(source["id"]), slot]


load = node(1, "LoadImage", (0, 0), ["hunyuan-demo.png", "image"], outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")], values={"image": "hunyuan-demo.png"}, size=(320, 330))
prep = node(2, "PrepareHunyuanImage", (0, 410), [True], [("image", "IMAGE"), ("mask", "MASK")], [("image", "IMAGE"), ("foreground_mask", "MASK")], {"remove_background": True}, (320, 120))
mesh = node(3, "Hy3DUploadMesh", (370, 0), ["hunyuan-demo-mesh.glb"], outputs=[("trimesh", "TRIMESH")], values={"mesh": "hunyuan-demo-mesh.glb"}, size=(370, 130), title="Upload 3D Model")
uv = node(4, "Hy3DMeshUVWrap", (370, 180), [], [("trimesh", "TRIMESH")], [("trimesh", "TRIMESH")], size=(320, 80))
render = node(5, "Hy3DRenderMultiView", (370, 330), [512, 1024, "world"], [("trimesh", "TRIMESH"), ("camera_config", "HY3DCAMERA")], [("normal_maps", "IMAGE"), ("position_maps", "IMAGE"), ("renderer", "MESHRENDER"), ("masks", "MASK")], {"render_size": 512, "texture_size": 1024, "normal_space": "world"}, (320, 170))
paint = node(6, "LocalHy3DPaintModel", (790, 0), ["hunyuan3d-paint-v2-0", False], outputs=[("pipeline", "HY3DDIFFUSERSPIPE")], values={"model": "hunyuan3d-paint-v2-0", "sequential_offload": False}, size=(340, 120))
sample = node(7, "Hy3DSampleMultiView", (790, 200), [512, 30, 123, "fixed", 1.0], [("pipeline", "HY3DDIFFUSERSPIPE"), ("ref_image", "IMAGE"), ("normal_maps", "IMAGE"), ("position_maps", "IMAGE"), ("camera_config", "HY3DCAMERA"), ("scheduler", "NOISESCHEDULER"), ("samples", "LATENT")], [("image", "IMAGE")], {"view_size": 512, "steps": 30, "seed": 123, "denoise_strength": 1.0}, (340, 270))
bake = node(8, "Hy3DBakeFromMultiview", (1180, 0), [], [("images", "IMAGE"), ("renderer", "MESHRENDER"), ("camera_config", "HY3DCAMERA")], [("texture", "IMAGE"), ("mask", "MASK"), ("renderer", "MESHRENDER")], size=(320, 130))
fill = node(9, "CV2InpaintTexture", (1180, 220), [3, "ns"], [("texture", "IMAGE"), ("mask", "MASK")], [("texture", "IMAGE")], {"inpaint_radius": 3, "inpaint_method": "ns"}, (320, 150))
apply = node(10, "Hy3DApplyTexture", (1180, 450), [], [("texture", "IMAGE"), ("renderer", "MESHRENDER")], [("trimesh", "TRIMESH")], size=(320, 90))
export = node(11, "Hy3DExportMesh", (1560, 0), ["3D/Hunyuan_Textured", "glb", True], [("trimesh", "TRIMESH")], [("glb_path", "STRING")], {"filename_prefix": "3D/Hunyuan_Textured", "file_format": "glb", "save_file": True}, (320, 130))
preview = node(12, "Preview3D", (1560, 220), [], [("model_file", "STRING")], size=(430, 400), title="Textured mesh")
atlas = node(13, "SaveImage", (790, 560), ["3D/Hunyuan_TextureAtlas"], [("images", "IMAGE")], values={"filename_prefix": "3D/Hunyuan_TextureAtlas"}, size=(340, 330), title="Saved texture atlas")
node(14, "Note", (0, 620), ["Texture an existing mesh.\n1. Select the reference image.\n2. Click Choose model file in Upload 3D Model and select your GLB.\n3. Double-click Release-Model-Memory.bat, then Run.\nColour is baked into a 1024px atlas.\nDefaults: 512px views, 30 paint steps.\nIf GPU memory is insufficient, enable sequential_offload in the Paint loader."], size=(340, 240))

for source, slot, target, input_slot in [(load,0,prep,0),(load,1,prep,1),(mesh,0,uv,0),(uv,0,render,0),(paint,0,sample,0),(prep,0,sample,1),(render,0,sample,2),(render,1,sample,3),(sample,0,bake,0),(render,2,bake,1),(bake,0,fill,0),(bake,1,fill,1),(fill,0,apply,0),(bake,2,apply,1),(apply,0,export,0),(export,0,preview,0),(fill,0,atlas,0)]:
    connect(source,slot,target,input_slot)
texture = {"last_node_id":14,"last_link_id":len(links),"nodes":nodes,"links":links,"groups":[],"config":{},"extra":{"ds":{"scale":0.65,"offset":[35,60]}},"version":0.4}
save("Hunyuan3D-2070Super-Texture", texture, api)
print("Created HighDetail and Texture canvas/API workflows.")
