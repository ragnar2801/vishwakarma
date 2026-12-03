# Vishwakarma

Universal **local & remote Image-to-3D & Animation game asset pipeline** supporting **AMD Radeon, NVIDIA RTX, Apple Silicon, and CPU** with **selectable 3D checkpoints** + Headless Blender, built for agentic workflows across **Claude Code** and **Antigravity** targeting **Three.js** and **Unity**.

> **Setting up on a new PC?** Hand the repo to an agent and point it at **[SETUP.md](SETUP.md)** (`.\setup-pc.ps1`).

---

## Architecture & Separation of Concerns

```text
vishwakarma/
├── backend/                          # Self-contained local GPU engine (gitignored binaries/weights)
│   ├── .python/                      # Portable CPython 3.12.13
│   ├── .venv/                        # Standalone PyTorch 2.8+cu128, sm_75 CUDA rasterizer, trimesh, pymeshlab, pygltflib
│   ├── .cache/                       # Offline CPU rembg (u2net) + model caches
│   ├── models/mia/                   # Make-It-Animatable neural auto-rigging weights + Mixamo rest template
│   ├── assets/animations/quaternius/ # 46-clip CC0 Quaternius Universal Animation Library (.gltf/.bin)
│   └── ComfyUI/                      # Headless ComfyUI + Hunyuan3D 2.0 (FP16) + Hunyuan3D Paint 2.0
│
├── vishwakarma/                      # Modular Python package (strict SRP & layered architecture)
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
│   ├── vishwakarma/SKILL.md          # End-to-end 2D concept -> 3D GLB -> Rigging & Animation workflow
│   └── threejs-3d-gamedev/           # Three.js game workflow + SkeletonUtils/AnimationMixer reference patterns
├── vishwakarma.cmd                   # Zero-setup CLI wrapper
├── mcp-server.cmd                    # Zero-setup MCP stdio wrapper
├── .mcp.json.example                 # Ready-to-use MCP server definition
└── install-integrations.ps1          # One-command installer for any Three.js / Unity project or global config
```

---

## Quick Start (CLI)

### 1. Generate a Game-Ready 3D Asset from a 2D Image (`.fbx` + `.glb` by default)
```powershell
.\vishwakarma.cmd generate `
  --image backend\samples\scifi_gun.jpg `
  --name scifi_gun `
  --out output `
  --preset game_fast `
  --size 0.65 `
  --scale-axis max `
  --pivot center `
  --target-faces 5000
```
Outputs inside `output\` (pass `--format both|fbx|glb`, default `both`):
* `<name>.fbx` — Unity-native binary FBX (`FBX_SCALE_UNITS`, `-Z` forward / `Y` up, embedded `<name>_BaseColor.png` texture, zero leaf bones).
* `<name>.glb` — Low-poly, meter-scaled, PBR-fixed glTF 2.0 binary (`~300–600 KB`) for Three.js & fast `<3s` re-runs.
* `<name>.preview.png` — 2x2 labeled contact sheet (`FRONT (+Z)`, `RIGHT (+X)`, `BACK (-Z)`, `3/4 PERSPECTIVE`).
* `<name>.meta.json` — Exact bounding box, triangle count, pivot, forward axis, PBR summary, Unity `ModelImporter` settings, and collider dimensions.

### 2. Re-Orient, Rescale, or Adjust PBR Without Regenerating (`<3s`)
```powershell
.\vishwakarma.cmd postprocess `
  --glb output\scifi_gun.glb `
  --out output `
  --name scifi_gun `
  --yaw 90 `
  --size 0.65 `
  --scale-axis max `
  --pivot center `
  --target-faces 0
```

### 3A. Auto-Rig a Humanoid into a Clean Unity Mecanim T-Pose `.fbx` (Zero Baked Clips, `~4s`)
```powershell
# Recommended for Unity: T-pose Mixamo rig (.fbx + .glb) with ZERO baked clips —
# pair in Unity with shared Humanoid AnimatorController + com.unity.animation.rigging weapon IK
.\vishwakarma.cmd rig `
  --glb output\explorer_hero.glb `
  --out output `
  --name explorer_hero
```

### 3B. Rig & Retarget CC0 Humanoid Clips (`~7s`, `<1 GB` VRAM, 46 CC0 Clips)
```powershell
# View all 46 CC0 humanoid clips, 9 genre presets, and standard attachment sockets
.\vishwakarma.cmd clips

# Auto-rig via Make-It-Animatable + retarget an Action-RPG clip bundle (.fbx + .glb)
.\vishwakarma.cmd animate `
  --glb output\explorer_hero.glb `
  --mode humanoid `
  --clip-preset action_rpg `
  --out output `
  --name explorer_hero
```
Emits animated `explorer_hero.fbx` + `explorer_hero.glb`, frame-progression QA sheet `explorer_hero.anim.png`, `explorer_hero.preview.png`, and `explorer_hero.meta.json` v1.2 (`animation_clips`, `estimated_stride_m`, `rig.sockets`).

### 4. Rig & Animate Any Non-Humanoid Creature, Vehicle, or Hinged Prop (`~2s`, `0 MB` VRAM)
```powershell
# Step A: Render calibrated 3-view orthographic meter blueprint + mesh slice/foot telemetry
.\vishwakarma.cmd blueprint --glb output\adventure_fox.glb --out output

# Step B: Compile declarative JSON rig & keyframe/wave animation spec
.\vishwakarma.cmd animate `
  --glb output\adventure_fox.glb `
  --mode custom_dsl `
  --spec path\to\fox_dsl.json `
  --out output `
  --name adventure_fox
```

### 5. Inspect Any Static or Animated `.glb`
```powershell
.\vishwakarma.cmd inspect --glb path\to\external_model.glb
```

### 6. Manage the Headless GPU Server
```powershell
.\vishwakarma.cmd server status
.\vishwakarma.cmd server start
.\vishwakarma.cmd server free
.\vishwakarma.cmd server stop
```

---

## Using Universally in Claude Code & Antigravity

### Option A: Per-Project Setup (Recommended)
Run from `vishwakarma`:
```powershell
.\install-integrations.ps1 -TargetProject C:\path\to\your-threejs-game
```
Installs both `vishwakarma` and `threejs-3d-gamedev` into `.agent/skills/` and `.claude/skills/`, plus `.mcp.json`.

### Option B: Global Setup (All Workspaces)
Run once to register global skills and the global MCP server for both Claude Code and Antigravity:
```powershell
.\install-integrations.ps1 -Global
```
