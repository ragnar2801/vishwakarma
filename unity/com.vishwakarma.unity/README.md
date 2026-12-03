# Vishwakarma Unity Integration (`com.vishwakarma.unity`)

Zero-batchmode Unity Editor & Runtime companion package for **Vishwakarma** `.fbx` + `.meta.json` game assets.

## Installation

### Option A: Automated via Vishwakarma Installer (Recommended)
From your `vishwakarma` checkout:
```powershell
.\install-integrations.ps1 -TargetProject "C:\path\to\YourUnityProject"
```
Copies `com.vishwakarma.unity` into `<YourUnityProject>/Packages/com.vishwakarma.unity` as an embedded UPM package, automatically resolving `com.unity.animation.rigging` (`1.3.0`).

### Option B: Unity Package Manager
1. Open **Window > Package Manager > `+` > Add package from disk...** and select `unity/com.vishwakarma.unity/package.json`  
   *(or **Add package from git URL...**: `https://github.com/ragnar2801/vishwakarma.git?path=/unity/com.vishwakarma.unity`)*.

---

## What It Does Automatically

1. **Zero-Click `ModelImporter` Configuration (`VishwakarmaAssetPostprocessor`)**
   - Whenever `<name>.fbx` + `<name>.meta.json` land in `Assets/...`:
     - Sets `globalScale = 1`, `useFileUnits = true`, `bakeAxisConversion = true`, disables imported cameras/lights.
     - Configures `AnimationType`:
       - `Humanoid` (`CreateFromThisModel`) for `vishwakarma rig` (`humanoid_rig`) and `humanoid` characters.
       - `Generic` (`CreateFromThisModel`) for `custom_dsl` creatures/vehicles.
       - `None` (`importAnimation = false`) for static props and firearms.
     - Upgrades `Standard` materials to `Universal Render Pipeline/Lit` when URP is active, and applies `metallic_factor` / `1 - roughness_factor` smoothness from `<name>.meta.json` so textured meshes never render pink or wet-plastic shiny.
     - Configures clip `loopTime` / `loopPose` / `lockRootHeightY` when baked clips exist, and automatically reimports if `<name>.meta.json` finishes downloading slightly after `<name>.fbx`.

2. **One-Click / Unity-MCP Prefab & Procedural Weapon IK Builder (`Tools > Vishwakarma > ...`)**
   - **Build Prefabs From Selected FBXs** (`VishwakarmaPrefabBuilder.BuildPrefabForFbx`): Creates `<fbxDir>/Prefabs/<name>.prefab` with calibrated `BoxCollider` / `CapsuleCollider` / `SphereCollider` bounds from `<name>.meta.json` (plus Humanoid Weapon IK if `Humanoid`).
   - **Setup Weapon Grips on Selected Object or Prefab** (`VishwakarmaPrefabBuilder.SetupWeaponAnchors`): Adds `VishwakarmaWeaponAnchors` + `RightHandGrip`, `LeftHandGrip`, and `Muzzle` transforms onto any `+Z`-forward static weapon model.
   - **Setup Humanoid Weapon IK Rig on Selected Character** (`VishwakarmaPrefabBuilder.SetupHumanoidWeaponIK`): Builds the full `RigBuilder` + `WeaponRig` (`01_ChestAim` → `02_HeadAim` → `03_WeaponAim` → `04_RightHandIK` → `05_LeftHandIK`) + `VishwakarmaHumanoidWeaponController` on any Humanoid character.
