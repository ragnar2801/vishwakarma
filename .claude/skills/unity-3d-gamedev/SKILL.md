---
name: unity-3d-gamedev
description: Standard local Unity 3D character, prop, and procedural firearm workflow pairing Vishwakarma (.fbx + .meta.json + T-pose humanoid_rig) with com.vishwakarma.unity (AssetPostprocessor), shared Mecanim Humanoid AnimatorControllers, com.unity.animation.rigging procedural Weapon IK, and live Unity MCP. Use whenever importing 3D models into Unity, rigging characters or guns in Unity, setting up AnimatorControllers, or wiring third-person / first-person shooter weapon handling.
---

# Unity 3D Game Asset, Mecanim & Procedural Weapon IK Workflow

Use this skill alongside the **`vishwakarma`** skill whenever building or updating a 3D **Unity** game with Vishwakarma assets.

---

## 1. Golden Rules (Never Violate!)

1. **NEVER run headless `Unity.exe -batchmode` to import `.fbx` models or build prefabs.**
   - Headless `-batchmode` fights an already-open Unity Editor lockfile, triggers full shader/library re-imports, and is fragile across render pipelines.
   - Instead, install `com.vishwakarma.unity` (`.\install-integrations.ps1 -TargetProject <UnityProjectPath>`), write `<name>.fbx` + `<name>.meta.json` directly into `Assets/Art/...`, let **`VishwakarmaAssetPostprocessor`** configure `ModelImporter` automatically on asset refresh, and drive scene/prefab assembly via **live Unity MCP** (or `Tools > Vishwakarma > ...`).
2. **NEVER bake AI or per-character firearm clips into character `.fbx` files.**
   - Export characters in clean **T-pose with zero baked clips** via `vishwakarma rig` (`mode="humanoid_rig"`, 22-bone `mixamorig:` hierarchy, `FBX_SCALE_UNITS`, `add_leaf_bones=False`).
   - Drive locomotion (`Idle`, `Walk`, `Run`, `Sprint`, `Crouch`, `Jump`) from **one shared Unity `AnimatorController`** using standard Mecanim `Humanoid` `Avatar` retargeting (free Mixamo / Unity Starter Assets / Quaternius Humanoid `.fbx` clips).
   - Drive **all weapon holding, aiming, 1H/2H grip switching, reload hand release, and recoil** procedurally at runtime via **`com.unity.animation.rigging`** (`VishwakarmaHumanoidWeaponController` + `VishwakarmaWeaponAnchors`).
3. **Generate characters and weapons as SEPARATE assets.**
   - Characters: unarmed symmetric A-pose → `vishwakarma rig` → `Assets/Art/Characters/<hero>/<hero>.fbx` + `<hero>.meta.json`.
   - Weapons: isolated side/3-4 concept → `vishwakarma generate` → `vishwakarma postprocess` so barrel points strictly along **`+Z` (`FRONT (+Z)`)** and grip points **`-Y`** → `Assets/Art/Weapons/<gun>/<gun>.fbx` + `<gun>.meta.json`.

---

## 2. End-to-End Pipeline: Concept → Vishwakarma → Unity Playable Character

### Step 1 — Ensure `com.vishwakarma.unity` Is Installed in the Unity Project
Check `<UnityProject>/Packages/com.vishwakarma.unity/package.json`. If missing, run from `vishwakarma`:
```powershell
.\install-integrations.ps1 -TargetProject "C:\path\to\YourUnityProject"
```
This embeds `com.vishwakarma.unity` into `Packages/`, which automatically pulls Unity's official `com.unity.animation.rigging` (`1.3.0`) package.

### Step 2 — Generate & Rig into `Assets/Art/...`
1. **Character (`Humanoid` T-pose, 0 clips):**
   - Generate static mesh (`size=1.75`, `pivot="bottom-center"`, `target_faces=6000`), verify `FRONT (+Z)` in `<hero>.preview.png`, then run `vishwakarma rig` (`animate_3d_asset(mode="humanoid_rig", export_format="both")`) into `Assets/Art/Characters/<hero>/`.
2. **Weapon (`Static` `.fbx`, barrel `+Z`):**
   - Generate static mesh (`size=0.75` rifle / `0.24` pistol, `scale_axis="max"`, `pivot="center"`, `target_faces=4500`).
   - Inspect `<gun>.preview.png`: if the barrel points along `+X` or `-X` instead of `FRONT (+Z)`, run `postprocess` with `--yaw 90` or `--yaw -90` (`target_faces=0`) until the muzzle points dead-on `FRONT (+Z)`. Copy `<gun>.fbx` + `<gun>.meta.json` into `Assets/Art/Weapons/<gun>/`.

### Step 3 — Automatic `ModelImporter` Pass (`VishwakarmaAssetPostprocessor`)
Trigger an AssetDatabase refresh in the live Unity Editor (via Unity MCP refresh tool or focusing Unity). `VishwakarmaAssetPostprocessor` automatically:
- Sets `Scale Factor = 1`, `Convert Units = true`, `Bake Axis Conversion = true`.
- Sets `Animation Type = Humanoid` (`CreateFromThisModel`, `importAnimation = false`) on `<hero>.fbx`, and `Animation Type = None` on `<gun>.fbx`.
- Upgrades `Standard` materials to `Universal Render Pipeline/Lit` when URP is active and applies `metallic_factor` (`0.0`) + `smoothness` (`1 - roughness_factor = 0.2`) from `<name>.meta.json` (no pink shaders or glossy plastic artifacts).
- Even if `<name>.meta.json` finishes downloading slightly after `<name>.fbx` in Remote Mode, `OnPostprocessAllAssets` detects the new `.meta.json` hash and reimports `<name>.fbx` once automatically.

### Step 4 — Assemble Weapon Prefab & Character Rig Prefab
Use `VishwakarmaPrefabBuilder` (via Unity MCP menu/script execution or `Tools > Vishwakarma > ...`):

1. **Weapon Prefab (`Assets/Art/Weapons/<gun>/Prefabs/<gun>.prefab`):**
   - Build prefab via `VishwakarmaPrefabBuilder.BuildPrefabForFbx("Assets/Art/Weapons/<gun>/<gun>.fbx")`.
   - Run `VishwakarmaPrefabBuilder.SetupWeaponAnchors(weaponPrefabRoot, isTwoHanded: true)` (set `isTwoHanded: false` for pistols/SMGs/swords).
   - Fine-tune the 3 child transforms (`RightHandGrip`, `LeftHandGrip`, `Muzzle`) on `VishwakarmaWeaponAnchors` so `RightHandGrip` sits on the trigger grip, `LeftHandGrip` sits under the handguard, and `Muzzle` sits at the barrel tip (`+Z`).
2. **Character Prefab (`Assets/Art/Characters/<hero>/Prefabs/<hero>.prefab`):**
   - Call `VishwakarmaPrefabBuilder.BuildPrefabForFbx("Assets/Art/Characters/<hero>/<hero>.fbx")`, which automatically:
     - Adds a calibrated `CapsuleCollider` from `<hero>.meta.json` (`center = [0, 0.875, 0]`, `height = 1.75`).
     - Calls `SetupHumanoidWeaponIK` to build the `RigBuilder` + `WeaponRig` (`01_ChestAim` → `02_HeadAim` → `03_WeaponAim` → `04_RightHandIK` → `05_LeftHandIK`) + `WeaponPivot`/`WeaponHoldOffset`/`RightHandTarget`/`LeftHandTarget` under `UpperChest` + `VishwakarmaHumanoidWeaponController`.
   - Assign your shared Humanoid locomotion `AnimatorController` to `Animator.runtimeAnimatorController` and assign `<gun>.prefab`'s `VishwakarmaWeaponAnchors` to `startingWeapon`.

---

## 3. Why the Constraint Hierarchy Order Matters (Zero 1-Frame Lag)

Inside `WeaponRig`, `VishwakarmaPrefabBuilder.SetupHumanoidWeaponIK` creates constraints in strict top-to-bottom order:
1. `01_ChestAim` (`MultiAimConstraint`, weight `0.45`) — leans `UpperChest` (`mixamorig:Spine2`) toward `AimTarget`.
2. `02_HeadAim` (`MultiAimConstraint`, weight `0.75`) — turns `Head` toward `AimTarget`.
3. `03_WeaponAim` (`MultiAimConstraint`, weight `1.0`) — rotates `WeaponPivot` (child of `UpperChest`) so the barrel (`+Z`) aims dead-on at `AimTarget`.
4. `04_RightHandIK` (`TwoBoneIKConstraint`) — locks `RightUpperArm → RightLowerArm → RightHand` onto `RightHandTarget` (child of `WeaponHoldOffset` under `WeaponPivot`).
5. `05_LeftHandIK` (`TwoBoneIKConstraint`) — locks `LeftUpperArm → LeftLowerArm → LeftHand` onto `LeftHandTarget` (child of `WeaponHoldOffset` under `WeaponPivot`).

Because `WeaponHoldOffset`, the weapon mesh, `RightHandTarget`, and `LeftHandTarget` all live under `WeaponPivot`, they move together inside Unity's Burst `AnimationStream` **after** `ChestAim` + `WeaponAim` and **before** `RightHandIK` + `LeftHandIK`—eliminating 1-frame hand lag while sprinting and allowing instant runtime weapon swaps without calling `RigBuilder.Build()`.

For C# player controller, camera raycast aiming, reload hand-release, and stride-matching snippets, read [references/unity-mecanim-and-weapon-ik.md](references/unity-mecanim-and-weapon-ik.md).

---

## 4. Runtime Model & Animation Studio (`com.vishwakarma.studio`)

Use `com.vishwakarma.studio` to inspect models, Mecanim/Legacy animations, skeleton bones, and Weapon IK grips directly inside Unity Play Mode or WebGL:
1. Add the UPM Git URL to `Packages/manifest.json`:
   ```json
   "com.vishwakarma.studio": "https://github.com/ragnar2801/vishwakarma.git?path=/unity/com.vishwakarma.studio#main"
   ```
2. Implement `Vishwakarma.Studio.IStudioAssetProvider` in your game project and register it with `StudioController.EnsureInstance(provider)` (supports `F9` toggle and `?studio=1&model=...&weapon=...&state=Run`).
3. For headless WebGL QA, telemetry, and live JSON override testing, run `unity/com.vishwakarma.studio/Tools/studio_inspect.py` against your WebGL build.
