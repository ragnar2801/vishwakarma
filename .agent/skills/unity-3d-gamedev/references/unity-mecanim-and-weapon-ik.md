# Unity Mecanim Locomotion & Procedural Weapon IK Patterns

Reference C# patterns for driving Vishwakarma Humanoid characters and weapons in Unity.

---

## 1. Driving Aim, Firing Recoil, Reload Release, and Weapon Swaps

Attach a lightweight gameplay driver alongside `VishwakarmaHumanoidWeaponController`:

```csharp
using UnityEngine;
using Vishwakarma.Unity;

[RequireComponent(typeof(VishwakarmaHumanoidWeaponController))]
public sealed class ShooterCombatDriver : MonoBehaviour
{
    public Camera playerCamera;
    public LayerMask aimMask = ~0;
    public float maxAimDistance = 120f;

    private VishwakarmaHumanoidWeaponController _weaponController;
    private Animator _animator;
    private static readonly int SpeedHash = Animator.StringToHash("MoveSpeed");

    private void Awake()
    {
        _weaponController = GetComponent<VishwakarmaHumanoidWeaponController>();
        _animator = GetComponent<Animator>();
        if (playerCamera == null)
        {
            playerCamera = Camera.main;
        }
    }

    private void Update()
    {
        // 1. Update AimTarget from center-screen camera ray
        if (playerCamera != null)
        {
            Ray ray = playerCamera.ViewportPointToRay(new Vector3(0.5f, 0.5f, 0f));
            Vector3 targetPoint = Physics.Raycast(ray, out RaycastHit hit, maxAimDistance, aimMask, QueryTriggerInteraction.Ignore)
                ? hit.point
                : ray.GetPoint(maxAimDistance);
            _weaponController.SetAimWorldPosition(targetPoint);
        }

        // 2. Hip-fire (0.35) vs Aim-Down-Sights (1.0)
        bool isAiming = Input.GetMouseButton(1);
        _weaponController.aimWeight = isAiming ? 1.0f : 0.35f;

        // 3. Fire + procedural kickback (zero firearm animation clips needed)
        if (Input.GetMouseButtonDown(0) && _weaponController.EquippedWeapon != null)
        {
            _weaponController.FireRecoil(isAiming ? 0.7f : 1.0f);
            Transform muzzle = _weaponController.Muzzle;
            if (muzzle != null)
            {
                Debug.DrawRay(muzzle.position, muzzle.forward * 25f, Color.yellow, 0.15f);
            }
        }
    }

    // Call from reload coroutine or Animator StateMachineBehaviour:
    // releasing LeftHandIK lets a standard upper-body reload AvatarMask clip move the left hand freely
    // while RightHandIK keeps holding the rifle grip!
    public void SetReloading(bool isReloading)
    {
        _weaponController.releaseLeftHand = isReloading;
    }

    public void EquipNewWeaponPrefab(VishwakarmaWeaponAnchors weaponPrefab)
    {
        _weaponController.EquipWeapon(weaponPrefab);
    }

    public void UpdateLocomotionSpeed(float planarSpeedMetersPerSecond)
    {
        if (_animator != null)
        {
            _animator.SetFloat(SpeedHash, planarSpeedMetersPerSecond, 0.08f, Time.deltaTime);
        }
    }
}
```

---

## 2. Shared Mecanim `Humanoid` `AnimatorController` Architecture

1. **Base Layer (`Weight = 1.0`, Full Body):**
   - Use a 1D or 2D `BlendTree` driven by `MoveSpeed` (m/s) or `(MoveX, MoveZ)`:
     - `0.0 m/s` → `Idle` (`Humanoid` `.fbx` clip)
     - `1.7 m/s` → `Walk` (`Humanoid` `.fbx` clip)
     - `4.8 m/s` → `Run` / `Jog` (`Humanoid` `.fbx` clip)
     - `6.8 m/s` → `Sprint` (`Humanoid` `.fbx` clip)
   - Plus `Jump` / `Jump_Air` / `Jump_Land` transitions.
   - **Zero weapon states in the Base Layer!** Because `RigBuilder` (`WeaponRig`) runs *after* the `Animator` in Unity's `PlayableGraph`, `ChestAim` + `WeaponAim` + `RightHandIK` + `LeftHandIK` automatically layer rifle/pistol aiming on top of `Idle`, `Walk`, `Run`, `Crouch`, and `Jump`!
2. **Optional UpperBody Reload/Melee Layer (`Weight = 1.0`, `AvatarMask` = UpperBody):**
   - Default state: `Empty` (Write Defaults = Off / passthrough).
   - `Reload` state: plays a generic reload clip while setting `weaponController.releaseLeftHand = true` on enter and `false` on exit.

---

## 3. Non-Humanoid Creatures, Turrets, & Hinged Props (`mode="custom_dsl"`)

For quadrupeds, spiders, drones, vehicles, or chests generated with `animate_3d_asset(mode="custom_dsl")`:
- `VishwakarmaAssetPostprocessor` automatically reads `<name>.meta.json` and imports `<name>.fbx` as **`AnimationType.Generic`** with `importAnimation = true` and `clip.loopTime` pre-configured for every clip (`Idle`, `Trot`, `Attack`, `Open`, etc.).
- Create a simple `AnimatorController` dragging the imported sub-clips from `<name>.fbx` into states, or play clips directly via `Playables` / `AnimatorOverrideController`.

---

## 4. Automating Prefab Assembly from Live Unity MCP

Instead of spawning headless Unity processes, call `VishwakarmaPrefabBuilder` inside the already-open Editor:
- Menu items (via Unity MCP `execute_menu_item`):
  - `Tools/Vishwakarma/Build Prefabs From Selected FBXs`
  - `Tools/Vishwakarma/Setup Weapon Grips on Selected Object or Prefab`
  - `Tools/Vishwakarma/Setup Humanoid Weapon IK Rig on Selected Character`
- Direct C# APIs:
  ```csharp
  using Vishwakarma.Unity.Editor;

  // 1. Build weapon prefab + auto-place RightHandGrip, LeftHandGrip, and Muzzle
  var riflePrefab = VishwakarmaPrefabBuilder.BuildPrefabForFbx("Assets/Art/Weapons/scifi_rifle/scifi_rifle.fbx");
  VishwakarmaPrefabBuilder.SetupWeaponAnchors(riflePrefab, isTwoHanded: true);

  // 2. Build character prefab with CapsuleCollider + full RigBuilder/TwoBoneIK/MultiAim hierarchy
  var heroPrefab = VishwakarmaPrefabBuilder.BuildPrefabForFbx("Assets/Art/Characters/soldier/soldier.fbx");
  ```
