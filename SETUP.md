# Vishwakarma — ComfyUI Agentic Orchestrator & New PC Setup Guide

`Vishwakarma` acts as an **Agentic Game-Asset Orchestrator on top of ComfyUI**:
* **ComfyUI** handles 3D model execution & GPU hardware (AMD Radeon via ZLUDA/ROCm/DirectML, NVIDIA RTX, Apple MPS, or Cloud API nodes).
* **Vishwakarma** ships parameterized 3D workflows (`workflows/*.api.json`), provisions missing weights/node packs into plain ComfyUI installs, and runs the **game-engine pipeline** (decimation, meter scaling, `+Z` alignment, PBR fix, physics colliders, 4-view QA sheets, Make-It-Animatable + 46 CC0 humanoid clips, Blender `custom_dsl` rigging, and Local/Remote MCP).

---

## 1. Using With an Existing Plain ComfyUI Installation (Recommended)

If the PC **already has ComfyUI installed** (ComfyUI Desktop, ComfyUI Portable, Stability Matrix, ComfyUI-Zluda on AMD RX 9070 XT, etc.) — even with **zero 3D workflows or custom nodes** — point `setup-pc.ps1` at it:

```powershell
# Attaches to your existing ComfyUI + downloads Microsoft TRELLIS.2 weights (uses 100% built-in vanilla ComfyUI nodes!)
.\setup-pc.ps1 -ComfyDir "C:\path\to\ComfyUI" -Model trellis2 -WithRemoteTunnel -InstallGlobalMcp

# Lower-VRAM INT8 TRELLIS.2 (~6 GB download, zero custom nodes needed)
.\setup-pc.ps1 -ComfyDir "C:\path\to\ComfyUI" -Model trellis2-int8 -WithRemoteTunnel -InstallGlobalMcp

# Or Hunyuan3D 2.0 Turbo + Paint 2.0 (auto-installs ComfyUI-Hunyuan3DWrapper into your ComfyUI if missing)
.\setup-pc.ps1 -ComfyDir "C:\path\to\ComfyUI" -Model hunyuan3d-2.0-turbo -WithRemoteTunnel -InstallGlobalMcp
```

If ComfyUI is **not** installed on the PC yet, omit `-ComfyDir` and `setup-pc.ps1` will install a clean ComfyUI into `backend\ComfyUI` automatically:

```powershell
.\setup-pc.ps1 -Model trellis2 -WithRemoteTunnel -InstallGlobalMcp
```

You can also switch or re-bind your ComfyUI path/URL anytime after setup:
```powershell
.\vishwakarma.cmd server configure --comfy-dir "C:\path\to\ComfyUI" --comfy-url "http://127.0.0.1:8188"
```

---

## 2. Shipped 3D Workflow & Model Catalog

A plain ComfyUI v0.41+ installation **already includes native core nodes** for `trellis2`, `trellis2-int8`, `hunyuan3d-2.1`, and `tripo-api` — zero custom node compilation required! For wrapper-based recipes (`hunyuan3d-2.0*`, `sf3d`), `vishwakarma models download <id>` automatically clones the required node pack into `<ComfyUI>/custom_nodes/` and downloads all weights.

| Recipe / Model ID | Family | Custom Nodes Needed? | Textured? | Download Size | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `trellis2` | Microsoft TRELLIS.2 | **None (Built-in ComfyUI)** | Full PBR (Color + Metal + Rough) | ~9.5 GB | Highest-quality single-pass PBR GLB |
| `trellis2-int8` | Microsoft TRELLIS.2 | **None (Built-in ComfyUI)** | Full PBR (Color + Metal + Rough) | ~6.0 GB | INT8 quantized for 8–12 GB GPUs |
| `hunyuan3d-2.1` | Tencent Hunyuan3D 2.1 | **None (Built-in ComfyUI)** | Untextured clay mesh | ~5.2 GB | Native ComfyUI checkpoint |
| `hunyuan3d-2.0` | Hunyuan3D 2.0 + Paint | Auto-cloned (`Hunyuan3DWrapper`) | Multi-view UV Paint | ~4.9 GB (+5.3 GB Paint) | Classic 2-stage 1.1B pipeline |
| `hunyuan3d-2.0-fast` | Hunyuan3D 2.0 + Paint | Auto-cloned (`Hunyuan3DWrapper`) | Multi-view UV Paint | ~4.9 GB (+5.3 GB Paint) | 10-step distilled (~2x faster) |
| `hunyuan3d-2.0-turbo` | Hunyuan3D 2.0 + Paint | Auto-cloned (`Hunyuan3DWrapper`) | Multi-view UV Paint | ~4.9 GB (+5.3 GB Paint) | 5-step distilled (~4x faster) |
| `hunyuan3d-2.0-mini` | Hunyuan3D Mini `0.6B` | Auto-cloned (`Hunyuan3DWrapper`) | Multi-view UV Paint | ~2.4 GB (+5.3 GB Paint) | Half-size 0.6B model |
| `hunyuan3d-2.0-mini-turbo` | Hunyuan3D Mini `0.6B` | Auto-cloned (`Hunyuan3DWrapper`) | Multi-view UV Paint | ~2.4 GB (+5.3 GB Paint) | Fastest 5-step lightweight model |
| `sf3d` | Stability Fast 3D | Auto-cloned (`stable-fast-3d`) | Single-pass UV | ~1.6 GB | ~1–2s feed-forward mesh (needs `HF_TOKEN`) |
| `tripo-api` | ComfyUI Cloud API | **None (Built-in ComfyUI)** | Full PBR | 0 GB | Zero local GPU VRAM (uses ComfyUI API key) |
| `trellis2-hq-textured` | Microsoft TRELLIS.2-4B | `visualbruno/ComfyUI-Trellis2` | Full PBR, 2048 texture | ~16.4 GB | Shape 512→1024 cascade, ~500k faces. Sharpest textures; ~14 min on an RX 9070 XT |
| `trellis2-hq` | Microsoft TRELLIS.2-4B | `visualbruno/ComfyUI-Trellis2` | Untextured mesh | ~16.4 GB | Shape 1024→1536 cascade, ~1M faces (the "MeshOnly_HighQuality" dragon settings); ~3.5 min |

**`trellis2-hq` / `trellis2-hq-textured` on AMD (ROCm, Windows):** the add-on needs ROCm builds of `flex_gemm`, `o_voxel`, `cumesh`, `uv_raster`, `nvdiffrast` and `triton-windows` in `backend\.venv` (the CUDA wheels shipped in the add-on's `wheels/` folder do not work on AMD), plus `meshlib open3d opencv-python plotly easydict plyfile pymeshlab`. Weights live in Hugging Face layout under `<ComfyUI>/models/microsoft/TRELLIS.2-4B` and `<ComfyUI>/models/facebook/dinov3-vitl16-pretrain-lvd1689m`. The workflows use `sdpa` attention and the `flex_gemm` sparse-conv backend. Pass `--target-faces 0` to keep the full-resolution mesh (otherwise post-processing decimates to the requested count).

### Custom Drop-In ComfyUI Workflows
To add **any** new 3D model workflow from ComfyUI:
1. Build or load the workflow in ComfyUI and click **Export (API Format)**.
2. Save it into `workflows/<my_workflow>.json`.
3. Run `.\vishwakarma.cmd generate --image concept.png --workflow <my_workflow>` (Vishwakarma auto-wires `LoadImage`, `seed`, and extracts the exported `.glb`!).

### Managing Models & Recipes via CLI or MCP
```powershell
# Inspect all recipes, weights, and live ComfyUI node readiness
.\vishwakarma.cmd models list

# Provision a new recipe (downloads all required weights + custom node pack if needed)
.\vishwakarma.cmd models download trellis2

# Switch active default
.\vishwakarma.cmd models set-default --model trellis2
```

---

## 3. Local Mode vs. Remote Mode (Laptop / Remote Agents)

* **Local Mode (on the GPU PC):** Uses stdio MCP (`mcp-server.cmd`) or CLI (`vishwakarma.cmd`). Nothing runs in the background when idle.
* **Remote Mode (working from a laptop or remote Antigravity agent):** Run `.\start-remote-mcp.ps1` on the GPU PC to expose Streamable HTTP MCP + artifact downloads over a free Cloudflare HTTPS tunnel, and paste the printed `.mcp.json` snippet onto your laptop.

---

## 4. Agent Handover Prompt for Any New PC

> Read `SETUP.md`. Check if ComfyUI is already installed on this PC (or ask me for its path), ask which 3D model recipe I want (`trellis2`, `trellis2-int8`, `hunyuan3d-2.0-turbo`, etc.), run `.\setup-pc.ps1 -WithRemoteTunnel -InstallGlobalMcp`, verify with `python setup_pc.py --check-only`, and start `.\start-remote-mcp.ps1` if I want remote access.
