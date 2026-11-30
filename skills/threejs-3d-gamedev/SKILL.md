---
name: threejs-3d-gamedev
description: Build Three.js 3D games and interactive scenes using real generated and animated .glb models (via the model-designer pipeline) instead of procedural BoxGeometry/CylinderGeometry primitives. Activate whenever designing, prototyping, or expanding any Three.js 3D game, character, creature, enemy, vehicle, weapon, collectible, or environment prop.
---

# Three.js Agentic 3D Game & Animation Workflow

When building or extending a Three.js game across any genre (third-person RPG, platformer, shooter, action-adventure, brawler, vehicle game, stealth, cozy sim, or RTS), **do not sculpt actors, creatures, vehicles, weapons, or props out of `THREE.BoxGeometry`, `CylinderGeometry`, `ConeGeometry`, or `SphereGeometry` primitives.** Instead, generate textured—and when appropriate, **skeletally rigged & animated**—`.glb` assets locally through the `model-designer` MCP server (or CLI) and wire them cleanly using their `.meta.json` v1.1 manifests and `.preview.png` / `.anim.png` contact sheets.

Read the `model-designer` skill for full MCP/CLI parameter details, and read [threejs-gltf-patterns.md](./references/threejs-gltf-patterns.md) for copy-ready Three.js `SkeletonUtils` cloning, `CharacterAnimator` (`THREE.AnimationMixer` + zero foot-sliding stride sync), bone socket weapon attachment, lighting, and collider code.

---

## 1. Asset Triage Matrix (Animated `.glb` vs. Static `.glb` vs. Procedural Shader)

Classify every visual element upfront in `assets/manifest.json`:

| Asset Role | Build & Animation Method | Examples |
| :--- | :--- | :--- |
| **Bipedal Characters & Humanoid Enemies** | Generate unarmed A-pose `.glb` → `animate_3d_asset(mode="humanoid")` (`~7s`, 46 CC0 clips) | Player hero, knights, soldiers, zombies, goblins, mages, NPC villagers |
| **Non-Humanoid Creatures, Flyers, Vehicles & Hinged Props** | Generate `.glb` → align `+Z` → `render_rig_blueprint` → `animate_3d_asset(mode="custom_dsl")` (`~2s`) | Wolves/foxes/horses, dragons/birds/drones, spiders, wheeled cars, helicopters, opening treasure chests |
| **Handheld Equipment & Static Environment Props** | Generate static `.glb` (attach weapons to `meta.rig.sockets`; add light procedural bob/spin to pickups) | Swords, shields, pistols/rifles, staffs, trees, rocks, crates, buildings, coins/gems |
| **World Shell, Terrain & VFX** | Procedural geometry / shaders in Three.js | Heightmap terrain, water shaders, skyboxes/fog, projectiles/lasers/trails, particles, HUD |

---

## 2. Six-Phase Three.js Game Build Workflow

### Phase 1 — Asset Budget & Manifest (`assets/manifest.json`)
Before writing gameplay code or generating meshes, plan the 3D asset roster in `assets/manifest.json`:

1. **Keep Prototypes Focused (4–8 Unique `.glb` Models):** Instance environment props with `0.85x–1.25x` scale and Y-rotation variation.
2. **Separate Characters from Handheld Weapons/Tools:**
   * **Never generate a character holding a 2-handed rifle, sword, or floor-length staff** if they will be rigged—weapons fuse into the torso/legs during 3D reconstruction.
   * Instead, list the character (`mode: "humanoid"`, unarmed A-pose) and the weapon (`pivot: "center"`, static `.glb`) as **separate manifest entries**, then parent the weapon to `meta.rig.sockets.hand_r` (`mixamorig:RightHand`) in Three.js!
3. **Specify Deterministic Metrics Upfront:**
   * **Characters, creatures, vehicles, floor props:** `pivot: "bottom-center"`, `scale_axis: "height"`, realistic `target_size_meters` (`1 unit = 1 meter`).
   * **Handheld weapons & floating pickups:** `pivot: "center"`, `scale_axis: "max"`.
   * **Triangle budget (`target_faces`):** `2000–3500` pickups/small props, `4000–6000` props/vehicles, `5500–8000` rigged characters/creatures.

### Phase 2 — Rigging-Favorable 2D Concept Images (`assets/concepts/<name>.png`)
For each entry in `assets/manifest.json`, use user-supplied art or synthesize `assets/concepts/<name>.png` following strict 3D-rigging rules:

* **Common Rules:** Single isolated object with margin on all 4 sides, plain solid white/light background, clear 3D shading, **zero cast ground shadows, text, pedestals, or scenery**.
* **Humanoid Characters (`mode: "humanoid"`):**
  * **Symmetric A-pose facing straight at the camera (`0°` front view)**: arms angled **`35°–45°` away from torso** with open hands, legs **shoulder-width apart (`15°–20°`)** with clear air gap between thighs/ankles, flat soles level on the floor, **unarmed**, and **no floor-length robes/capes** bridging the legs.
* **Creatures, Flyers & Vehicles (`mode: "custom_dsl"`):**
  * Clear air separation between all legs, **open extended wings** (never folded flush), uncoiled tail, and distinct wheels/rotors/lids. Front `3/4` view is ideal for depth cues.
* **Static Props & Weapons:** Clean front `3/4` view showing full silhouette.

### Phase 3 — Sequential GPU Generation + Parallel Game Scaffolding
On the **8 GB RTX 2070 Super**, each `game_fast` model takes `~80–95s`:

* **STRICT GPU RULE: Never run two `generate_3d_asset` calls concurrently.** Run strictly **one GPU generation at a time**.
* **Interleave smartly:** Launch asset #1 via `generate_3d_asset(..., output_dir="<game>/public/models", async_mode=true)` while building the Three.js core (`Scene`, `Camera`, `Lighting`, `AssetRegistry`, `CharacterAnimator`, `Input`, `GameLoop`), polling `check_generation_job` between tasks.

### Phase 4 — Mandatory Orientation QA (`<name>.preview.png`)
Before rigging OR loading in Three.js, **always view `<name>.preview.png` with your image reader**:

1. Verify **`FRONT (+Z)`** shows the true front (face/chest/nose/bumper) of the model.
2. If `FRONT (+Z)` is rotated (common when the 2D concept was `3/4` or side-view), call `postprocess_3d_asset` (`yaw_degrees`, `target_faces: 0`) in `<3s`—**never regenerate on GPU for rotation/scale/PBR fixes**—and re-verify `<name>.preview.png`.

### Phase 5 — Local Rigging, Animation & `<name>.anim.png` Visual QA
Animate every character, creature, or articulated vehicle/prop right inside `<game>/public/models`:

1. **Humanoids (`~7s`, `<1 GB` VRAM):**
   * Call `animate_3d_asset(glb_path=..., mode="humanoid", clip_preset="action_rpg")` (or `platformer`, `shooter`, `brawler`, `adventure_sim`, `stealth`, `rts_unit`, or custom `clips=[...]`).
2. **Non-Humanoids / Vehicles / Hinged Props (`~2s`, `0 MB` VRAM):**
   * Call `render_rig_blueprint(glb_path=...)`, **view `<name>.blueprint.png` AND read `<name>.blueprint.json`** (`ground_contact_clusters` + meter gridlines), then call `animate_3d_asset(glb_path=..., mode="custom_dsl", dsl_spec={...})` using `"skinning": "auto"` for organic creatures or `"skinning": "rigid"` (+ optional `box_zone`) for mechanical wheels/rotors/turrets/chests.
3. **Mandatory `<name>.anim.png` Multimodal Check:**
   * **Always view `<name>.anim.png`** to confirm smooth frame progression, clean limb/wheel separation, and proper floor contact (`y = 0`) before moving on.

### Phase 6 — Three.js Integration, Stride Sync & VRAM Cleanup
1. **Clone Skinned Meshes Properly (`SkeletonUtils.clone`):**
   * **CRITICAL THREE.JS RULE:** Calling `gltf.scene.clone(true)` on a rigged `.glb` **breaks `THREE.SkinnedMesh` skeleton bindings** (all instances freeze or deform together!). Always clone animated templates with `SkeletonUtils.clone(template.scene)` from `three/addons/utils/SkeletonUtils.js`.
2. **Drive Clips via `THREE.AnimationMixer` & Prevent Foot Sliding:**
   * Read `meta.animation_clips` from `<name>.meta.json`.
   * Cross-fade locomotion states (`Idle` ↔ `Walk` ↔ `Run`) smoothly (`0.15–0.22s`), configure one-shot clips (`Jump`, `Sword_Attack`, `Roll`, `Death`) with `THREE.LoopOnce` + `clampWhenFinished = true`, and scale locomotion playback rate using `estimated_stride_m`:
     `naturalSpeed = clipMeta.estimated_stride_m / clipMeta.duration_s` → `action.timeScale = entitySpeedMps / naturalSpeed`.
3. **Attach Separate Weapons/Gear to `meta.rig.sockets`:**
   * Look up bone names from `meta.rig.sockets` (e.g. `const handBone = entity.visual.getObjectByName(meta.rig.sockets.hand_r)`) and `handBone.add(swordInstance)`.
4. **Free GPU VRAM Before Browser Playtesting:**
   * Call `manage_backend_server(action="free_vram")` (or `"stop"`) once asset generation finishes so WebGL/Three.js has full 8 GB VRAM headroom.
