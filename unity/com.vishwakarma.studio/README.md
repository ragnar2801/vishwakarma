# Vishwakarma Runtime Model & Animation Studio (`com.vishwakarma.studio`)

A self-contained, project-agnostic Unity Package Manager (UPM) runtime studio for inspecting and live-tuning 3D models, Mecanim/Legacy animations, and procedural Weapon IK directly inside your Unity game (Editor Play Mode, Desktop, Mobile, and WebGL).

## Features
- **100% Ground-Truth Unity Rendering**: Runs inside the actual Unity engine using your real URP/HDRP shaders, `AnimatorController` blend trees, Legacy `Animation` clips, and `com.unity.animation.rigging` constraints.
- **3D Debug Gizmos**: Ground meter grid, model Forward (`+Z`), simulated move vector (instantly flags backwards-walking rigs), skeleton bones, `RightHandGrip` / `LeftHandGrip` / `Muzzle` / `AimTarget` markers, and hand-to-grip error lines.
- **Live Override Tweaker & JSON Export**: Adjust root yaw/position/scale, weapon hip/aimed offsets, grip positions/rotations, and IK weights live and copy/export JSON overrides without rebuilding.
- **WebGL Agent Bridge (`window.ModelStudio`)**: Exposes a JavaScript API + URL query launcher (`?studio=1&model=...&weapon=...&state=Run`) so automated tools and AI agents (via `Tools/studio_inspect.py` + Playwright) can script poses, capture filmstrips, read numeric telemetry, and test JSON overrides live.

## Integrating into Any Unity Project
1. Add `"com.vishwakarma.studio"` to `Packages/manifest.json` via UPM Git URL so updates in `ragnar2801/vishwakarma` can be pulled directly through Unity Package Manager:
   ```json
   "com.vishwakarma.studio": "https://github.com/ragnar2801/vishwakarma.git?path=/unity/com.vishwakarma.studio#main"
   ```
   *(Or install locally via `.\install-integrations.ps1 -TargetProject <YourUnityProject> -IncludeStudio`.)*
2. Implement `Vishwakarma.Studio.IStudioAssetProvider` to connect your project's model catalog, weapon catalog, and animation driver.
3. Call `StudioController.EnsureInstance(provider)` on scene load (for `F9` / `?studio=1`) and `studio.OpenStudio(modelId, weaponId)` from a button or menu.
4. For headless WebGL QA & telemetry inspection, run `Tools/studio_inspect.py` against your WebGL build (requires Python + Playwright).
