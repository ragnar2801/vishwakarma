---
name: vishwakarma
description: Agentic 2D-to-3D ComfyUI orchestrator, auto-rigger, and animation pipeline (TRELLIS.2, Hunyuan3D 2.0/2.1/Turbo/Mini, SF3D, custom ComfyUI workflows + Make-It-Animatable + Headless Blender) producing normalized static, Unity Mecanim Humanoid T-pose, or multi-clip animated .fbx + .glb meshes, .preview.png / .anim.png QA sheets, and .meta.json manifests for Unity and Three.js. Use whenever generating, rigging, animating, inspecting, rescaling, rotating, or integrating 3D game models.
---

# Vishwakarma — Agentic 2D-to-3D Game Asset & Rigging Skill (`.fbx` + `.glb`)

`Vishwakarma` orchestrates **any local or external ComfyUI installation** (`trellis2`, `trellis2-int8`, `hunyuan3d-2.1`, `hunyuan3d-2.0` / `turbo` / `mini`, `sf3d`, `tripo-api`, or custom `workflows/*.json`) to convert 2D concept images into normalized, game-ready **`.fbx` (Unity native `ModelImporter`) + `.glb` (Three.js)** assets by default (`export_format="both"`), and auto-rigs **humanoids** (`mode="humanoid_rig"` T-pose with zero baked clips for Unity Mecanim, or `mode="humanoid"` with CC0 clips) and **non-humanoid creatures/props** (`mode="custom_dsl"`).

* Setup on a new PC: see `SETUP.md` (`.\setup-pc.ps1`)
* CLI entrypoint (local PC): `vishwakarma.cmd` (`generate`, `postprocess`, `rig`, `animate`, `blueprint`, `inspect`, `clips`, `models`, `server`)
* MCP server tools: `generate_3d_asset`, `postprocess_3d_asset`, `inspect_3d_asset`, `animate_3d_asset`, `render_rig_blueprint`, `list_animation_clips`, `check_generation_job`, `manage_backend_server`, `manage_models` *(plus `list_remote_assets` in Remote Mode)*

---

## 0. Local Mode vs. Remote Mode (Laptop / Cloud Agents)

Vishwakarma supports **two modes** using the exact same MCP tool names:

### Local Mode (Working directly on the GPU PC)
* Uses local stdio MCP (`mcp-server.cmd`) or CLI (`vishwakarma.cmd`). No HTTP server or tunnel is needed.
* Pass local filesystem paths directly (`image_path`, `glb_path`, `output_dir`) and inspect output PNGs on disk.

### Remote Mode (Working from a Laptop or Remote Antigravity Agent)
* The GPU PC runs `.\start-remote-mcp.ps1` (Streamable HTTP MCP over Cloudflare Tunnel with Bearer auth).
* **Detecting Remote Mode:** If `list_remote_assets` is available (or `generate_3d_asset` accepts `upload_id` / `image_url` / `image_base64`), you are connected to a **Remote Vishwakarma GPU server**—do **NOT** pass local laptop file paths like `C:\...` or `/Users/...` to the remote server.
* **Remote End-to-End Loop:**
  1. **Send the 2D concept image:** Pass `image_url`, `image_base64` (+ `image_filename`), OR upload via `curl -X POST "<base_url>/upload" -H "Authorization: Bearer <token>" -F "file=@concept.png"` and pass the returned `upload_id` to `generate_3d_asset`.
  2. **Async Polling (avoids 100s tunnel timeouts):** Remote `generate_3d_asset` defaults to `async_mode=true` and returns `{ job_id, asset_id }`. Poll `check_generation_job(job_id=...)` every `10–15s` until `status == "succeeded"`.
  3. **Visual QA (Built-in):** Completed `check_generation_job`, `postprocess_3d_asset`, `render_rig_blueprint`, and `animate_3d_asset` calls return the `.preview.png` / `.blueprint.png` / `.anim.png` directly as an inline MCP image block—inspect it immediately!
  4. **Chain Follow-up Tools via `asset_id`:** Pass `asset_id="..."` (instead of `glb_path`) to `postprocess_3d_asset`, `render_rig_blueprint`, `animate_3d_asset`, and `inspect_3d_asset`.
  5. **Download Final Game Assets into Your Workspace:** Each response includes `artifacts.fbx` (for Unity `Assets/`), `artifacts.glb` (for Three.js `public/models/`), and `artifacts.meta_json` HTTPS URLs:
     ```bash
     # Unity project (.fbx):
     curl -fL -H "Authorization: Bearer <token>" "<artifacts.fbx>" -o "Assets/Art/Models/<name>.fbx"
     # Three.js project (.glb):
     curl -fL -H "Authorization: Bearer <token>" "<artifacts.glb>" -o "public/models/<name>.glb"
     curl -fL -H "Authorization: Bearer <token>" "<artifacts.meta_json>" -o "public/models/<name>.meta.json"
     ```

---

## 1. Rigging-Favorable 2D Concept Image Rules (Read BEFORE Generating 2D Art!)

3D reconstruction + skeletal skinning quality is determined before 3D generation begins. Whenever generating or selecting a 2D concept image, apply the rules matching the asset's role:

### A. Universal Rules (All Assets)
* **Single isolated object** with generous margin on all 4 sides (never cropped).
* **Plain solid white or neutral light background**, clear 3D form shading, **no ground cast shadows, no text/logos, no floor pedestals, and no background scenery**.
* Keep `remove_background=true` (`rembg` runs on CPU using `0 MB` VRAM).

### B. Humanoids / Bipeds (`mode="humanoid_rig"` for Unity, or `mode="humanoid"` for Three.js)
* **Symmetric A-Pose Facing Straight Forward (`0°` toward camera / `+Z`):**
  * Arms angled **`35°–45°` away from the torso** with open, relaxed hands and clear air space under the armpits and between hands and thighs.
  * Legs straight and **shoulder-width apart (`15°–20°`)** with a clear gap between thighs, knees, and ankles; both soles planted flat on the same horizontal ground plane.
* **Silhouette Hygiene (Prevent Fused Geometry):**
  * **NO floor-length robes, cloaks, or trenchcoats** that bridge the gap between left and right legs (use tunics, armor plates, jackets, or short waist capes).
  * **NEVER hold 2-handed rifles/greatswords across the chest or long staffs/spears touching the floor** in the character concept—Hunyuan3D will fuse the weapon into the torso or floor! Instead, generate the character **unarmed in A-pose**, generate weapons/shields/tools as **separate static `.fbx`/`.glb` assets**, and bind hands at runtime (e.g. Unity `com.unity.animation.rigging` `TwoBoneIKConstraint` targeting empty `RightHandGrip` / `LeftHandGrip` transforms on the gun prefab).

### C. Quadrupeds, Flyers, Creatures, Vehicles & Hinged Props (`mode="custom_dsl"`)
* **Limb / Part Separation:** Ensure visible air space between all four/six/eight legs, **extended open wings** for birds/dragons/drones (never folded flat against the body), an **uncoiled tail** extending cleanly behind, and distinct wheels/turrets/lids.
* **Angle:** A clean **front three-quarter** or **side three-quarter** view works best so Hunyuan3D sees all limbs cleanly; you will align the nose/front strictly to `+Z` via `postprocess_3d_asset` before rigging.

---

## 2. End-to-End Agent Workflow

### Step 1: Generate the Normalized Static `.fbx` + `.glb` (`export_format="both"` default)
Use MCP `generate_3d_asset` (supports `export_format="both" | "fbx" | "glb"`, `model="trellis2" | "trellis2-int8" | "hunyuan3d-2.1" | "hunyuan3d-2.0" | "hunyuan3d-2.0-turbo" | "hunyuan3d-2.0-mini-turbo" | "sf3d" | "tripo-api"`, `workflow=...`, `async_mode=true` + `check_generation_job`) or CLI (**strictly 1 generation at a time**):

```powershell
.\vishwakarma.cmd generate `
  --image "path\to\concept.png" `
  --name "explorer_hero" `
  --out "path\to\output" `
  --preset game_fast `
  --size 1.75 `
  --scale-axis height `
  --pivot bottom-center `
  --target-faces 6000
```

* Triangle budget guide (`--target-faces`): `1500–3000` small pickups/crates, `4000–6000` props/weapons, `5500–8000` rigged characters/creatures (`game_fast` or `game_standard`).

### Step 2: Mandatory `<name>.preview.png` Inspection & `+Z` Alignment
**Always view `<name>.preview.png` with your multimodal file reader immediately after Step 1.**

* Confirm the **`FRONT (+Z)`** panel shows the true front (face/chest/nose/bumper) of the model.
* Hunyuan3D maps the camera-facing angle of the 2D image to `+Z`. If a creature, vehicle, or weapon was drawn from a `3/4` or side profile, `FRONT (+Z)` will look diagonal or sideways.
* **Never regenerate on GPU to fix rotation, scale, or shininess.** Run `postprocess_3d_asset` / `postprocess` (`~2s`, `0 MB` VRAM)—**mandatory before rigging so skeletons align with `+Z` forward and `+X`/-`X` symmetry** (re-emits updated `.fbx` + `.glb` automatically):

```powershell
.\vishwakarma.cmd postprocess `
  --glb "path\to\output\adventure_fox.glb" `
  --out "path\to\output" `
  --name "adventure_fox" `
  --yaw 35 `
  --size 0.65 `
  --scale-axis height `
  --pivot bottom-center `
  --target-faces 0
```
*(Pass `--target-faces 0` / `target_faces=0` when rotating an already-decimated mesh so triangles aren't decimated twice. Re-view `<name>.preview.png` to confirm `FRONT (+Z)` is dead-on.)*

---

### Step 3A: Rig Humanoids (`mode="humanoid_rig"` for Unity T-Pose, or `mode="humanoid"` for Baked Clips)

* **For Unity (`mode="humanoid_rig"` / `vishwakarma rig` — RECOMMENDED):** Auto-rigs the biped via `Make-It-Animatable` into a strict **Unity Mecanim `Humanoid` T-pose `.fbx`** (`FBX_SCALE_UNITS`, `-Z` forward / `Y` up, 22 or 52 `mixamorig:` bones, zero `_end` leaf bones, embedded `<name>_BaseColor.png` texture, and **zero** baked clips). Drop `<name>.fbx` into Unity (`Animation Type = Humanoid`, `Bake Axis Conversion = true`), drive locomotion from a single shared Humanoid animation library, and handle weapons/aiming procedurally at runtime via `com.unity.animation.rigging` (`RigBuilder` + `TwoBoneIKConstraint` + `MultiAimConstraint`).
* **For Three.js / Self-Contained Clips (`mode="humanoid"`):** Also retargets clips from the **46-clip CC0 Quaternius Universal Animation Library** into `.glb` + `.fbx`.

```powershell
# Unity Recommended: Clean T-pose Mixamo Humanoid .fbx + .glb (zero baked clips, ~4s)
.\vishwakarma.cmd rig `
  --glb "path\to\output\explorer_hero.glb" `
  --out "path\to\unity\Assets\Art\Characters" `
  --name "explorer_hero"

# Three.js / Multi-Clip Bundle: Rig + retarget an Action-RPG clip preset
.\vishwakarma.cmd animate `
  --glb "path\to\game\public\models\explorer_hero.glb" `
  --mode humanoid `
  --clip-preset action_rpg `
  --out "path\to\game\public\models" `
  --name "explorer_hero"
```

#### Curated Genre Presets (`clip_preset` / `--clip-preset`)
| Preset | Exported Clips |
| :--- | :--- |
| `locomotion_basic` | `Idle`, `Walk`, `Run`, `Jump` |
| `platformer` | `Idle`, `Walk`, `Run`, `Sprint`, `Jump`, `Jump_Air`, `Jump_Land`, `Roll`, `Dance` |
| `action_rpg` | `Idle`, `Walk`, `Run`, `Sprint`, `Jump`, `Roll`, `Sword_Idle`, `Sword_Attack`, `Spell_Cast`, `Hit_Chest`, `Death` |
| `shooter` | `Idle`, `Walk`, `Run`, `Crouch_Idle`, `Crouch_Walk`, `Pistol_Idle`, `Pistol_Aim`, `Pistol_Shoot`, `Pistol_Reload`, `Hit_Chest`, `Death` |
| `brawler` | `Idle`, `Walk`, `Run`, `Combat_Stance`, `Punch_Jab`, `Punch_Cross`, `Roll`, `Hit_Chest`, `Hit_Head`, `Death` |
| `adventure_sim` | `Idle`, `Idle_Talking`, `Walk`, `Run`, `Interact`, `PickUp`, `Fix_Kneeling`, `Sit_Idle`, `Drive`, `Dance` |
| `stealth` | `Idle`, `Walk`, `Run`, `Crouch_Idle`, `Crouch_Walk`, `Interact`, `PickUp`, `Death` |
| `rts_unit` | `Idle`, `Walk`, `Run`, `Sword_Attack`, `Pistol_Shoot`, `Hit_Chest`, `Death` |
| `all` | All 45 gameplay clips (`Swim`, `Push`, `Walk_Formal`, `Idle_Torch`, `Pistol_Aim_Up/Down`, `Sit_Enter/Exit`, etc.) |

* **Custom Clip Selection & Renaming:** Pass `clips=["Idle", "Walk", "Run", "Attack=Sword_Attack", "Cast=Spell_Cast", "Death"]` (or combine `clip_preset` + extra `clips`).
* **22-Bone vs. 52-Bone Rig:** Defaults to `include_fingers=false` (`mixamo_22` game rig with finger weights cleanly merged onto `mixamorig:LeftHand`/`RightHand`, preventing mitten artifacts on 5k-tri meshes). Pass `include_fingers=true` (`--fingers`) only for high-poly close-up characters with separated fingers.
* **Named Bone Sockets (`meta.rig.sockets`):**
  * `hand_r` → `mixamorig:RightHand` | `hand_l` → `mixamorig:LeftHand`
  * `head` → `mixamorig:Head` | `chest` / `back` → `mixamorig:Spine2`
  * `hips` → `mixamorig:Hips` | `foot_r` / `foot_l` → `mixamorig:RightFoot` / `LeftFoot`

---

### Step 3B: Rig & Animate Non-Humanoids, Vehicles & Props (`mode="custom_dsl"`)
For **quadrupeds, birds/dragons, spiders/insects, snakes, mechs, wheeled vehicles, helicopters, turrets, or hinged chests/doors**, use the 2-step **Blueprint → Declarative JSON DSL** workflow (`~1–3s`, `0 MB` VRAM):

#### 3B.1 — Render the Calibrated 3-View Coordinate Blueprint
First ensure the model faces `+Z` (Step 2), then call MCP `render_rig_blueprint` or CLI `blueprint`:

```powershell
C:\Users\ragnar\Downloads\Projects\GameDesign\vishwakarma\vishwakarma.cmd blueprint `
  --glb "path\to\game\public\models\adventure_fox.glb" `
  --out "path\to\game\public\models" `
  --name "adventure_fox"
```

1. **View `<name>.blueprint.png`** (`FRONT (+Z)`, `SIDE (-Z -> +Z)`, `TOP (+Y)` orthographic projections overlaid with calibrated **glTF meter gridlines**).
2. **Read `<name>.blueprint.json`** (`bounds_gltf_m`, `welded_mesh_components`, `ground_contact_clusters` giving exact `[x, y, z]` foot/paw/wheel touchpoints, and 10 horizontal `height_slices`).

#### 3B.2 — Author the Declarative JSON Rig & Animation Spec (`dsl_spec`)
Read joint coordinates directly off `<name>.blueprint.png` + `<name>.blueprint.json` in **glTF meters** (`+X` character left / viewer right in FRONT view, `+Y` up from `0.0` floor, `+Z` forward):

```json
{
  "rig_name": "FoxRig",
  "fps": 30,
  "skinning": "auto",
  "sockets": { "head": "Head", "back": "Spine_Mid", "tail": "Tail_Mid" },
  "bones": [
    { "name": "Root_Pelvis", "parent": null, "head": [0.0, 0.34, -0.14], "tail": [0.0, 0.36, 0.02] },
    { "name": "Spine_Mid", "parent": "Root_Pelvis", "head": [0.0, 0.36, 0.02], "tail": [0.0, 0.38, 0.18] },
    { "name": "Neck", "parent": "Spine_Mid", "head": [0.0, 0.38, 0.18], "tail": [0.0, 0.46, 0.25] },
    { "name": "Head", "parent": "Neck", "head": [0.0, 0.46, 0.25], "tail": [0.0, 0.50, 0.40] },
    { "name": "Tail_Base", "parent": "Root_Pelvis", "head": [0.0, 0.35, -0.16], "tail": [0.0, 0.38, -0.32] },
    { "name": "Tail_Tip", "parent": "Tail_Base", "head": [0.0, 0.38, -0.32], "tail": [0.0, 0.42, -0.50] },
    { "name": "FL_Upper", "parent": "Spine_Mid", "head": [0.09, 0.33, 0.16], "tail": [0.09, 0.17, 0.16] },
    { "name": "FL_Paw", "parent": "FL_Upper", "head": [0.09, 0.17, 0.16], "tail": [0.09, 0.02, 0.18] },
    { "name": "FR_Upper", "parent": "Spine_Mid", "head": [-0.09, 0.33, 0.16], "tail": [-0.09, 0.17, 0.16] },
    { "name": "FR_Paw", "parent": "FR_Upper", "head": [-0.09, 0.17, 0.16], "tail": [-0.09, 0.02, 0.18] },
    { "name": "BL_Upper", "parent": "Root_Pelvis", "head": [0.10, 0.32, -0.14], "tail": [0.10, 0.17, -0.15] },
    { "name": "BL_Paw", "parent": "BL_Upper", "head": [0.10, 0.17, -0.15], "tail": [0.10, 0.02, -0.13] },
    { "name": "BR_Upper", "parent": "Root_Pelvis", "head": [-0.10, 0.32, -0.14], "tail": [-0.10, 0.17, -0.15] },
    { "name": "BR_Paw", "parent": "BR_Upper", "head": [-0.10, 0.17, -0.15], "tail": [-0.10, 0.02, -0.13] }
  ],
  "animations": [
    {
      "name": "Idle",
      "frames": 45,
      "loop": true,
      "root_pos_waves": [{ "axis": "y", "amp": 0.01, "freq": 1, "phase": 0 }],
      "tracks": {
        "Head": { "waves": [{ "axis": "x", "amp": 3.0, "freq": 1, "phase": 90 }, { "axis": "y", "amp": 4.0, "freq": 1, "phase": 0 }] },
        "Tail_Base": { "waves": [{ "axis": "y", "amp": 12.0, "freq": 1, "phase": 0 }] },
        "Tail_Tip": { "waves": [{ "axis": "y", "amp": 16.0, "freq": 1, "phase": -60 }] }
      }
    },
    {
      "name": "Trot",
      "frames": 24,
      "loop": true,
      "root_pos_waves": [{ "axis": "y", "amp": 0.02, "freq": 2, "phase": 0 }],
      "tracks": {
        "FL_Upper": { "waves": [{ "axis": "x", "amp": 28, "freq": 1, "phase": 0 }] },
        "FL_Paw":   { "waves": [{ "axis": "x", "amp": 20, "freq": 1, "phase": 90, "bias": 12 }] },
        "BR_Upper": { "waves": [{ "axis": "x", "amp": 28, "freq": 1, "phase": 0 }] },
        "BR_Paw":   { "waves": [{ "axis": "x", "amp": 20, "freq": 1, "phase": 90, "bias": 12 }] },
        "FR_Upper": { "waves": [{ "axis": "x", "amp": 28, "freq": 1, "phase": 180 }] },
        "FR_Paw":   { "waves": [{ "axis": "x", "amp": 20, "freq": 1, "phase": 270, "bias": 12 }] },
        "BL_Upper": { "waves": [{ "axis": "x", "amp": 28, "freq": 1, "phase": 180 }] },
        "BL_Paw":   { "waves": [{ "axis": "x", "amp": 20, "freq": 1, "phase": 270, "bias": 12 }] },
        "Tail_Base": { "waves": [{ "axis": "x", "amp": 8, "freq": 2, "phase": 45, "bias": -10 }] }
      }
    },
    {
      "name": "Pounce",
      "frames": 30,
      "loop": false,
      "ground_clamp": true,
      "root_pos_keys": [[0.0, [0, 0, 0]], [0.25, [0, -0.08, -0.05]], [0.55, [0, 0.22, 0.12]], [1.0, [0, 0, 0]]],
      "tracks": {
        "Spine_Mid": { "keys": [[0.0, [0,0,0]], [0.25, [14,0,0]], [0.55, [-22,0,0]], [1.0, [0,0,0]]] },
        "FL_Upper":  { "keys": [[0.0, [0,0,0]], [0.25, [25,0,0]], [0.55, [-45,0,0]], [1.0, [0,0,0]]] },
        "FR_Upper":  { "keys": [[0.0, [0,0,0]], [0.25, [25,0,0]], [0.55, [-45,0,0]], [1.0, [0,0,0]]] }
      }
    }
  ]
}
```

#### `custom_dsl` Reference & glTF Rotation Sign Cheat Sheet
* **Skinning Modes (`"skinning"`):**
  * `"auto"` *(default — organic creatures/flyers)*: Welds duplicate vertices, runs Blender Laplacian bone-heat (`ARMATURE_AUTO`), and fills any loose mesh islands via smooth inverse-distance segment blending.
  * `"rigid"` *(vehicles, robots, turrets, hinged chests)*: Assigns 100% rigid weight per connected mesh island to its nearest bone—or use `"box_zone": [[xmin, ymin, zmin], [xmax, ymax, zmax]]` on a bone to claim all vertices inside a 3D meter AABB (prevents wheels, propellers, or chest lids from stretching adjacent hull vertices!).
* **Right-Handed glTF Euler Rotations (`[rx, ry, rz]` in degrees):**
  * **`rx` (Pitch around `+X`):** **`+rx`** swings a downward-hanging leg **backward** (`-Z`) and pitches a `+Z` nose/head **down**; **`-rx`** swings a leg **forward** (`+Z`) and pitches a head **up** (e.g., treasure chest lid hinged at the back `-Z` opens upward with `-rx`!).
  * **`ry` (Yaw around `+Y`):** **`+ry`** turns a `+Z`-facing head/turret toward **`+X`** (character's left); **`-ry`** turns toward **`-X`** (character's right).
  * **`rz` (Roll around `+Z`):** **`+rz`** lifts a `+X` (left) wing **up (`+Y`)** and lowers a `-X` (right) wing **down (`-Y`)**. For symmetric wing flapping, give `Wing_L` `phase: 0` and `Wing_R` `phase: 180`!
* **Continuous `360°` Spins (Wheels / Propellers / Rotors):** Set `"interp": "linear"` on the bone track with `"keys": [[0.0, [0,0,0]], [1.0, [360,0,0]]]` (default `"interp": "cosine"` eases smoothly between poses).
* **Floor Safety (`"ground_clamp"`):** Set `"ground_clamp": true` on lunges/jumps/deaths so no deformed vertex ever sinks below `y = 0`, or `"ground_clamp": "snap"` on crawling/death clips to keep the lowest vertex resting right on `y = 0`.

Compile via MCP `animate_3d_asset(glb_path=..., mode="custom_dsl", dsl_spec={...})` or CLI:
```powershell
C:\Users\ragnar\Downloads\Projects\GameDesign\vishwakarma\vishwakarma.cmd animate `
  --glb "path\to\game\public\models\adventure_fox.glb" `
  --mode custom_dsl `
  --spec "path\to\fox_dsl.json" `
  --out "path\to\game\public\models" `
  --name "adventure_fox"
```

---

### Step 4: Mandatory `<name>.anim.png` Visual QA & `<name>.meta.json` v1.1 Binding
1. **Always view `<name>.anim.png` with your file/image reader after `animate_3d_asset`.**
   * Verify each clip row shows clear frame-to-frame motion, natural posture, clean limb separation (no stretched triangles across legs/wings/chassis), and proper ground alignment.
   * If a `custom_dsl` joint bends at the wrong height or stretches an adjacent part, tweak `head`/`tail` or add a `box_zone` in the JSON spec and re-run `animate_3d_asset` (`~2s`).
2. **Read `<name>.meta.json` (Schema v1.1) for Engine Wiring:**
   * `scale`: Always `[1, 1, 1]` (`dimensions_m` is baked in meters; `y = 0` is floor).
   * `collider`: Exact `shape`, `center_m`, and `size_m` / `radius_m` / `height_m`.
   * `animation_clips`: Array of `{ name, frames, fps, duration_s, loop, estimated_stride_m }`. Match movement speed to `estimated_stride_m / duration_s` to eliminate foot sliding!
   * `rig`: `{ mode, rig_type, bone_count, bones, sockets }` for runtime weapon/equipment attachment.

---

## 3. GPU VRAM Hygiene on 8 GB Hardware
`generate_3d_asset` automatically flushes ComfyUI models after completion, and `animate_3d_asset` peaks under `1 GB` VRAM (`0 MB` for `custom_dsl`). Before launching heavy WebGL/Three.js or Unity playtests, confirm VRAM is clear via `manage_backend_server(action="free_vram")` or CLI:

```powershell
C:\Users\ragnar\Downloads\Projects\GameDesign\vishwakarma\vishwakarma.cmd server status
C:\Users\ragnar\Downloads\Projects\GameDesign\vishwakarma\vishwakarma.cmd server free
C:\Users\ragnar\Downloads\Projects\GameDesign\vishwakarma\vishwakarma.cmd server stop
```
