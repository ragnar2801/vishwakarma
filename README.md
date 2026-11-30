# ModelDesigner

Universal **100% local Image-to-3D & Animation game asset pipeline** tuned for an **NVIDIA RTX 2070 Super (8 GB VRAM) + 16 GB RAM + Headless Blender 5.2**, built for agentic workflows across **Claude Code (Opus)** and **Antigravity (Carbon)** targeting **Three.js** and **Unity**.

---

## Architecture & Separation of Concerns

```text
ModelDesigner/
├── backend/                          # Self-contained local GPU engine (gitignored binaries/weights)
│   ├── .python/                      # Portable CPython 3.12.13
│   ├── .venv/                        # Standalone PyTorch 2.8+cu128, sm_75 CUDA rasterizer, trimesh, pymeshlab, pygltflib
│   ├── .cache/                       # Offline CPU rembg (u2net) + model caches
│   ├── models/mia/                   # Make-It-Animatable neural auto-rigging weights + Mixamo rest template
│   ├── assets/animations/quaternius/ # 46-clip CC0 Quaternius Universal Animation Library (.gltf/.bin)
│   └── ComfyUI/                      # Headless ComfyUI + Hunyuan3D 2.0 (FP16) + Hunyuan3D Paint 2.0
│
├── model_designer/                   # Modular Python package (strict SRP & layered architecture)
│   ├── config.py                     # Immutable path, Blender discovery, & server configuration
│   ├── models.py                     # Pure domain contracts, presets, & sidecar schemas (v1.1)
│   ├── exceptions.py                 # Typed domain/infrastructure exceptions
│   ├── providers/                    # Pluggable 3D generation Strategy/Registry
│   │   ├── base.py                   # MeshGeneratorProvider protocol & ProviderRegistry
│   │   └── comfy_hunyuan/            # HTTP client, headless process lifecycle, & API workflow builders
│   ├── postprocess/                  # Composable GLB game-readiness pipeline
│   │   ├── geometry.py               # UV-preserving decimation, Euler rotation, meter scaling, pivot snapping
│   │   ├── materials.py              # PBR material fixer + GLB skeleton/socket/clip inspector
│   │   ├── collider.py               # Physics hitbox recommender (box / capsule / sphere + center/size)
│   │   ├── metadata.py               # Deterministic <name>.meta.json v1.1 builder
│   │   └── pipeline.py               # AssetPostProcessor coordinator
│   ├── animation/                    # Dual-track local rigging & animation engine
│   │   ├── mia/                      # Pure-PyTorch Make-It-Animatable neural auto-rigger (<1 GB VRAM)
│   │   ├── blender_scripts/          # Headless Blender 5.2 scripts (blueprint, humanoid retarget, JSON DSL compiler)
│   │   ├── humanoid_library.py       # 46 CC0 Quaternius clips, 9 genre presets, & Mixamo socket registry
│   │   ├── sheets.py                 # Calibrated .blueprint.png & multi-clip .anim.png contact sheet composers
│   │   └── engine.py                 # AnimationEngine coordinator
│   ├── preview/
│   │   └── renderer.py               # Fast CUDA sm_75 4-view contact-sheet renderer (with CPU fallback)
│   ├── services/
│   │   ├── asset_service.py          # Application use-case facade
│   │   └── job_store.py              # Persistent async background job runner
│   └── interfaces/
│       ├── cli.py                    # Universal JSON-emitting CLI adapter
│       └── mcp_server.py             # Stdio JSON-RPC 2.0 MCP server (8 tools, stdout-isolated)
│
├── skills/                           # Portable Agent Skills synced to .claude/skills & .agent/skills
│   ├── model-designer/SKILL.md       # End-to-end 2D concept -> 3D GLB -> Rigging & Animation workflow
│   └── threejs-3d-gamedev/           # Three.js game workflow + SkeletonUtils/AnimationMixer reference patterns
├── model-designer.cmd                # Zero-setup CLI wrapper
├── mcp-server.cmd                    # Zero-setup MCP stdio wrapper
├── .mcp.json.example                 # Ready-to-use MCP server definition
└── install-integrations.ps1          # One-command installer for any Three.js / Unity project or global config
```

---

## Quick Start (CLI)

### 1. Generate a Game-Ready 3D Asset from a 2D Image
```powershell
.\model-designer.cmd generate `
  --image backend\samples\scifi_gun.jpg `
  --name scifi_gun `
  --out output `
  --preset game_fast `
  --size 0.65 `
  --scale-axis max `
  --pivot center `
  --target-faces 5000
```
Outputs inside `output\`:
* `<name>.glb` — Low-poly, meter-scaled, PBR-fixed glTF 2.0 binary (`~300–600 KB`).
* `<name>.preview.png` — 2x2 labeled contact sheet (`FRONT (+Z)`, `RIGHT (+X)`, `BACK (-Z)`, `3/4 PERSPECTIVE`).
* `<name>.meta.json` — Exact bounding box, triangle count, pivot, forward axis, PBR summary, and collider dimensions.

### 2. Re-Orient, Rescale, or Adjust PBR Without Regenerating (`<3s`)
```powershell
.\model-designer.cmd postprocess `
  --glb output\scifi_gun.glb `
  --out output `
  --name scifi_gun `
  --yaw 90 `
  --size 0.65 `
  --scale-axis max `
  --pivot center `
  --target-faces 0
```

### 3. Rig & Animate a Humanoid Character (`~7s`, `<1 GB` VRAM, 46 CC0 Clips)
```powershell
# View all 46 CC0 humanoid clips, 9 genre presets, and standard attachment sockets
.\model-designer.cmd clips

# Auto-rig via Make-It-Animatable + retarget an Action-RPG clip bundle
.\model-designer.cmd animate `
  --glb output\explorer_hero.glb `
  --mode humanoid `
  --clip-preset action_rpg `
  --out output `
  --name explorer_hero
```
Emits animated `explorer_hero.glb`, frame-progression QA sheet `explorer_hero.anim.png`, `explorer_hero.preview.png`, and `explorer_hero.meta.json` v1.1 (`animation_clips`, `estimated_stride_m`, `rig.sockets`).

### 4. Rig & Animate Any Non-Humanoid Creature, Vehicle, or Hinged Prop (`~2s`, `0 MB` VRAM)
```powershell
# Step A: Render calibrated 3-view orthographic meter blueprint + mesh slice/foot telemetry
.\model-designer.cmd blueprint --glb output\adventure_fox.glb --out output

# Step B: Compile declarative JSON rig & keyframe/wave animation spec
.\model-designer.cmd animate `
  --glb output\adventure_fox.glb `
  --mode custom_dsl `
  --spec path\to\fox_dsl.json `
  --out output `
  --name adventure_fox
```

### 5. Inspect Any Static or Animated `.glb`
```powershell
.\model-designer.cmd inspect --glb path\to\external_model.glb
```

### 6. Manage the Headless GPU Server
```powershell
.\model-designer.cmd server status
.\model-designer.cmd server start
.\model-designer.cmd server free
.\model-designer.cmd server stop
```

---

## Using Universally in Claude Code & Antigravity

### Option A: Per-Project Setup (Recommended)
Run from `ModelDesigner`:
```powershell
.\install-integrations.ps1 -TargetProject C:\path\to\your-threejs-game
```
Installs both `model-designer` and `threejs-3d-gamedev` into `.agent/skills/` and `.claude/skills/`, plus `.mcp.json`.

### Option B: Global Setup (All Workspaces)
Run once to register global skills and the global MCP server for both Claude Code and Antigravity:
```powershell
.\install-integrations.ps1 -Global
```
