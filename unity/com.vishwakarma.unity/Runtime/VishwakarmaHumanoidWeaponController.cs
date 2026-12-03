using UnityEngine;
#if VISHWAKARMA_ANIMATION_RIGGING
using UnityEngine.Animations.Rigging;
#endif

namespace Vishwakarma.Unity
{
    /// <summary>
    /// Runtime procedural firearm/weapon controller for any Unity Mecanim Humanoid character
    /// (including Vishwakarma's T-pose <c>vishwakarma rig</c> / <c>humanoid_rig</c> FBX exports).
    /// Drives chest/head/weapon aim and 1H/2H hand placement via <c>com.unity.animation.rigging</c>
    /// on top of any standard shared Humanoid locomotion AnimatorController — zero weapon clips required.
    /// </summary>
    [DisallowMultipleComponent]
    public sealed class VishwakarmaHumanoidWeaponController : MonoBehaviour
    {
        [Header("Scene / Rig References (Auto-Wired by VishwakarmaPrefabBuilder)")]
        public Animator animator;
        public Transform aimTarget;
        public Transform weaponPivot;
        public Transform weaponHoldOffset;
        public Transform rightHandTarget;
        public Transform leftHandTarget;

#if VISHWAKARMA_ANIMATION_RIGGING
        public RigBuilder rigBuilder;
        public Rig weaponRig;
        public MultiAimConstraint chestAimConstraint;
        public MultiAimConstraint headAimConstraint;
        public MultiAimConstraint weaponAimConstraint;
        public TwoBoneIKConstraint rightHandIK;
        public TwoBoneIKConstraint leftHandIK;
#endif

        [Header("Weapon Loadout")]
        [Tooltip("Optional weapon prefab or child instance equipped automatically in Start().")]
        public VishwakarmaWeaponAnchors startingWeapon;

        [SerializeField]
        private VishwakarmaWeaponAnchors equippedWeapon;

        [Header("Stance & Aim Blending")]
        [Range(0f, 1f)]
        [Tooltip("Master rig weight (0 = pure unarmed Animator locomotion, 1 = weapon equipped).")]
        public float equippedWeight = 1.0f;

        [Range(0f, 1f)]
        [Tooltip("0 = lowered hip stance, 1 = sights raised and locked onto AimTarget.")]
        public float aimWeight = 1.0f;

        [Tooltip("Temporarily set true during reload/melee states so the left support hand releases the foregrip.")]
        public bool releaseLeftHand;

        [Tooltip("Smoothing speed for IK and stance weight transitions.")]
        public float weightBlendSpeed = 12.0f;

        [Tooltip("Return speed for procedural recoil recovery.")]
        public float recoilReturnSpeed = 16.0f;

        private float _currentRightHandWeight;
        private float _currentLeftHandWeight;
        private float _currentAimWeight;
        private Vector3 _recoilOffsetPos;
        private Vector3 _recoilOffsetEuler;

        public VishwakarmaWeaponAnchors EquippedWeapon => equippedWeapon;

        public Transform Muzzle => equippedWeapon != null ? equippedWeapon.muzzle : null;

        private void Awake()
        {
            if (animator == null)
            {
                animator = GetComponent<Animator>();
            }
        }

        private void Start()
        {
            if (equippedWeapon != null)
            {
                BindWeaponAnchors(equippedWeapon);
            }
            else if (startingWeapon != null)
            {
                EquipWeapon(startingWeapon);
            }
        }

        /// <summary>
        /// Updates the world-space point that chest, head, and weapon barrel aim toward.
        /// Call from your player camera raycast or AI target tracker in Update().
        /// </summary>
        public void SetAimWorldPosition(Vector3 worldPosition)
        {
            if (aimTarget != null)
            {
                aimTarget.position = worldPosition;
            }
        }

        /// <summary>
        /// Equips either a weapon Prefab asset (instantiates it) or an existing scene weapon instance.
        /// Updates RightHandTarget and LeftHandTarget in WeaponHoldOffset local space without rebuilding PlayableGraph.
        /// </summary>
        public VishwakarmaWeaponAnchors EquipWeapon(VishwakarmaWeaponAnchors weaponPrefabOrInstance, bool destroyPrevious = true)
        {
            if (weaponPrefabOrInstance == null)
            {
                UnequipWeapon(destroyPrevious);
                return null;
            }

            if (equippedWeapon != null && equippedWeapon != weaponPrefabOrInstance)
            {
                UnequipWeapon(destroyPrevious);
            }

            Transform mountParent = weaponHoldOffset != null ? weaponHoldOffset : weaponPivot;
            if (mountParent == null)
            {
                Debug.LogWarning("[Vishwakarma] Cannot equip weapon: weaponHoldOffset/weaponPivot is not assigned.", this);
                return null;
            }

            VishwakarmaWeaponAnchors instance = weaponPrefabOrInstance;
            if (!weaponPrefabOrInstance.gameObject.scene.IsValid())
            {
                instance = Instantiate(weaponPrefabOrInstance, mountParent, false);
                instance.name = weaponPrefabOrInstance.name;
            }
            else
            {
                instance.transform.SetParent(mountParent, false);
            }

            BindWeaponAnchors(instance);
            equippedWeight = 1.0f;
            return instance;
        }

        public void UnequipWeapon(bool destroyInstance = true)
        {
            if (equippedWeapon != null)
            {
                if (destroyInstance)
                {
                    if (Application.isPlaying)
                    {
                        Destroy(equippedWeapon.gameObject);
                    }
                    else
                    {
                        DestroyImmediate(equippedWeapon.gameObject);
                    }
                }

                equippedWeapon = null;
            }

            equippedWeight = 0.0f;
        }

        /// <summary>
        /// Applies an immediate procedural kickback + muzzle climb impulse on WeaponHoldOffset.
        /// </summary>
        public void FireRecoil(float scale = 1.0f)
        {
            if (equippedWeapon == null)
            {
                return;
            }

            _recoilOffsetPos += equippedWeapon.recoilKickbackMeters * scale;
            _recoilOffsetEuler.x -= equippedWeapon.recoilPitchDegrees * scale;
        }

        public void BindWeaponAnchors(VishwakarmaWeaponAnchors weapon)
        {
            equippedWeapon = weapon;
            if (weapon == null)
            {
                return;
            }

            Transform mountParent = weaponHoldOffset != null ? weaponHoldOffset : weaponPivot;
            if (mountParent == null)
            {
                return;
            }

            weapon.transform.SetParent(mountParent, false);
            weapon.transform.localPosition = Vector3.zero;
            weapon.transform.localRotation = Quaternion.Euler(weapon.localEulerOffset);
            weapon.transform.localScale = Vector3.one;

            SyncGripTargetsInHoldSpace();
        }

        private void SyncGripTargetsInHoldSpace()
        {
            if (equippedWeapon == null || weaponHoldOffset == null)
            {
                return;
            }

            if (rightHandTarget != null && equippedWeapon.rightHandGrip != null)
            {
                rightHandTarget.localPosition = weaponHoldOffset.InverseTransformPoint(equippedWeapon.rightHandGrip.position);
                rightHandTarget.localRotation = Quaternion.Inverse(weaponHoldOffset.rotation) * equippedWeapon.rightHandGrip.rotation;
            }

            if (leftHandTarget != null && equippedWeapon.leftHandGrip != null)
            {
                leftHandTarget.localPosition = weaponHoldOffset.InverseTransformPoint(equippedWeapon.leftHandGrip.position);
                leftHandTarget.localRotation = Quaternion.Inverse(weaponHoldOffset.rotation) * equippedWeapon.leftHandGrip.rotation;
            }
        }

        private void Update()
        {
            float dt = Time.deltaTime;
            bool hasWeapon = equippedWeapon != null && equippedWeight > 0.001f;

            float desiredRight = hasWeapon && equippedWeapon.rightHandGrip != null ? equippedWeight : 0.0f;
            float desiredLeft = hasWeapon && equippedWeapon.isTwoHanded && !releaseLeftHand && equippedWeapon.leftHandGrip != null
                ? equippedWeight
                : 0.0f;
            float desiredAim = hasWeapon ? equippedWeight * aimWeight : 0.0f;

            float step = 1.0f - Mathf.Exp(-weightBlendSpeed * dt);
            _currentRightHandWeight = Mathf.Lerp(_currentRightHandWeight, desiredRight, step);
            _currentLeftHandWeight = Mathf.Lerp(_currentLeftHandWeight, desiredLeft, step);
            _currentAimWeight = Mathf.Lerp(_currentAimWeight, desiredAim, step);

            float recoilStep = 1.0f - Mathf.Exp(-recoilReturnSpeed * dt);
            _recoilOffsetPos = Vector3.Lerp(_recoilOffsetPos, Vector3.zero, recoilStep);
            _recoilOffsetEuler = Vector3.Lerp(_recoilOffsetEuler, Vector3.zero, recoilStep);

            if (weaponHoldOffset != null && equippedWeapon != null)
            {
                Vector3 baseLocalPos = Vector3.Lerp(
                    equippedWeapon.hipLocalPosition,
                    equippedWeapon.aimedLocalPosition,
                    _currentAimWeight);
                weaponHoldOffset.localPosition = baseLocalPos + _recoilOffsetPos;
                weaponHoldOffset.localRotation = Quaternion.Euler(_recoilOffsetEuler);
                SyncGripTargetsInHoldSpace();
            }

#if VISHWAKARMA_ANIMATION_RIGGING
            if (weaponRig != null)
            {
                weaponRig.weight = Mathf.Max(_currentRightHandWeight, _currentAimWeight);
            }

            if (rightHandIK != null)
            {
                rightHandIK.weight = _currentRightHandWeight;
            }

            if (leftHandIK != null)
            {
                leftHandIK.weight = _currentLeftHandWeight;
            }

            if (weaponAimConstraint != null)
            {
                weaponAimConstraint.weight = Mathf.Lerp(0.35f, 1.0f, _currentAimWeight) * _currentRightHandWeight;
            }

            if (chestAimConstraint != null)
            {
                chestAimConstraint.weight = 0.45f * _currentAimWeight;
            }

            if (headAimConstraint != null)
            {
                headAimConstraint.weight = 0.75f * _currentAimWeight;
            }
#endif
        }
    }
}
