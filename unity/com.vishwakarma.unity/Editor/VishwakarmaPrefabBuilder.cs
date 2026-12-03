using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;
#if VISHWAKARMA_ANIMATION_RIGGING
using UnityEngine.Animations.Rigging;
#endif

namespace Vishwakarma.Unity.Editor
{
    /// <summary>
    /// Editor menu commands and public C# APIs (callable via Unity Editor UI or live Unity MCP)
    /// to assemble Prefabs with calibrated colliders, weapon grip anchors, and Humanoid
    /// <c>com.unity.animation.rigging</c> procedural weapon IK rigs.
    /// </summary>
    public static class VishwakarmaPrefabBuilder
    {
        [MenuItem("Tools/Vishwakarma/Build Prefabs From Selected FBXs", false, 10)]
        public static void MenuBuildPrefabsFromSelection()
        {
            int count = 0;
            foreach (UnityEngine.Object obj in Selection.objects)
            {
                string path = AssetDatabase.GetAssetPath(obj);
                if (VishwakarmaAssetPostprocessor.IsFbxAsset(path))
                {
                    if (BuildPrefabForFbx(path) != null)
                    {
                        count++;
                    }
                }
            }

            if (count == 0)
            {
                Debug.LogWarning("[Vishwakarma] Select one or more imported .fbx assets in the Project window first.");
            }
            else
            {
                AssetDatabase.SaveAssets();
                Debug.Log($"[Vishwakarma] Built {count} prefab(s) from selected FBX assets.");
            }
        }

        [MenuItem("Tools/Vishwakarma/Setup Weapon Grips on Selected Object or Prefab", false, 30)]
        public static void MenuSetupWeaponGrips()
        {
            GameObject active = Selection.activeGameObject;
            if (active == null)
            {
                Debug.LogWarning("[Vishwakarma] Select a weapon GameObject in the Scene or Prefab Mode first.");
                return;
            }

            SetupWeaponAnchors(active, isTwoHanded: true);
        }

        [MenuItem("Tools/Vishwakarma/Setup Humanoid Weapon IK Rig on Selected Character", false, 31)]
        public static void MenuSetupHumanoidWeaponIK()
        {
            GameObject active = Selection.activeGameObject;
            if (active == null)
            {
                Debug.LogWarning("[Vishwakarma] Select a Humanoid character GameObject in the Scene or Prefab Mode first.");
                return;
            }

            SetupHumanoidWeaponIK(active);
        }

        /// <summary>
        /// Builds (or updates) a Unity Prefab next to <paramref name="fbxAssetPath"/> with exact physics collider
        /// dimensions from <c>&lt;asset&gt;.meta.json</c>, and automatically adds Humanoid Weapon IK if Humanoid.
        /// </summary>
        public static GameObject BuildPrefabForFbx(
            string fbxAssetPath,
            string outputPrefabAssetPath = null,
            bool setupWeaponRigIfHumanoid = true)
        {
            var modelPrefab = AssetDatabase.LoadAssetAtPath<GameObject>(fbxAssetPath);
            if (modelPrefab == null)
            {
                Debug.LogError($"[Vishwakarma] Could not load FBX GameObject at '{fbxAssetPath}'.");
                return null;
            }

            VishwakarmaAssetPostprocessor.TryLoadSiblingManifest(fbxAssetPath, out VishwakarmaAssetManifest manifest, out _);

            if (string.IsNullOrEmpty(outputPrefabAssetPath))
            {
                string fbxDir = Path.GetDirectoryName(fbxAssetPath)?.Replace('\\', '/') ?? "Assets";
                string prefabsDir = $"{fbxDir}/Prefabs";
                EnsureAssetFolderExists(prefabsDir);
                string stem = Path.GetFileNameWithoutExtension(fbxAssetPath);
                outputPrefabAssetPath = $"{prefabsDir}/{stem}.prefab";
            }

            var instance = (GameObject)PrefabUtility.InstantiatePrefab(modelPrefab);
            try
            {
                instance.transform.position = Vector3.zero;
                instance.transform.rotation = Quaternion.identity;
                instance.transform.localScale = Vector3.one;

                if (manifest?.collider != null)
                {
                    AttachColliderFromManifest(instance, manifest.collider);
                }

                if (setupWeaponRigIfHumanoid &&
                    manifest != null &&
                    string.Equals(manifest.GetUnityAnimationType(), "Humanoid", StringComparison.OrdinalIgnoreCase))
                {
                    SetupHumanoidWeaponIK(instance);
                }

                GameObject saved = PrefabUtility.SaveAsPrefabAsset(instance, outputPrefabAssetPath);
                Debug.Log($"[Vishwakarma] Saved Prefab -> {outputPrefabAssetPath}");
                return saved;
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(instance);
            }
        }

        /// <summary>
        /// Attaches a BoxCollider, CapsuleCollider, or SphereCollider matching Vishwakarma's meter-calibrated bounds.
        /// </summary>
        public static Collider AttachColliderFromManifest(GameObject target, ColliderSpec spec)
        {
            if (target == null || spec == null)
            {
                return null;
            }

            Vector3 center = spec.GetCenter();
            Vector3 size = spec.GetSize();
            string shape = (spec.shape ?? "box").ToLowerInvariant();

            if (shape == "capsule")
            {
                var capsule = GetOrAddComponent<CapsuleCollider>(target);
                capsule.center = center;
                capsule.direction = 1; // Y-axis
                capsule.radius = spec.radius_m > 0.001f ? spec.radius_m : Mathf.Max(size.x, size.z) * 0.5f;
                capsule.height = spec.height_m > 0.001f ? spec.height_m : size.y;
                return capsule;
            }

            if (shape == "sphere")
            {
                var sphere = GetOrAddComponent<SphereCollider>(target);
                sphere.center = center;
                sphere.radius = spec.radius_m > 0.001f
                    ? spec.radius_m
                    : Mathf.Max(size.x, Mathf.Max(size.y, size.z)) * 0.5f;
                return sphere;
            }

            var box = GetOrAddComponent<BoxCollider>(target);
            box.center = center;
            box.size = size;
            return box;
        }

        /// <summary>
        /// Creates heuristic <c>RightHandGrip</c>, <c>LeftHandGrip</c>, and <c>Muzzle</c> child transforms
        /// on a static +Z-forward weapon hierarchy and wires <see cref="VishwakarmaWeaponAnchors"/>.
        /// </summary>
        public static VishwakarmaWeaponAnchors SetupWeaponAnchors(GameObject weaponRoot, bool isTwoHanded = true)
        {
            if (weaponRoot == null)
            {
                return null;
            }

            Undo.RegisterFullObjectHierarchyUndo(weaponRoot, "Setup Vishwakarma Weapon Grips");

            Bounds localBounds = ComputeLocalRendererBounds(weaponRoot);
            Vector3 min = localBounds.min;
            Vector3 max = localBounds.max;
            Vector3 center = localBounds.center;
            float lengthZ = Mathf.Max(0.15f, localBounds.size.z);

            var anchors = GetOrAddComponent<VishwakarmaWeaponAnchors>(weaponRoot);
            anchors.isTwoHanded = isTwoHanded;

            Transform rightGrip = FindOrCreateChild(weaponRoot.transform, "RightHandGrip");
            rightGrip.localPosition = new Vector3(
                center.x,
                Mathf.Lerp(min.y, center.y, 0.45f),
                Mathf.Lerp(min.z, max.z, isTwoHanded ? 0.30f : 0.25f));
            rightGrip.localRotation = Quaternion.Euler(0f, 0f, -90f);

            Transform leftGrip = FindOrCreateChild(weaponRoot.transform, "LeftHandGrip");
            leftGrip.localPosition = new Vector3(
                center.x,
                Mathf.Lerp(min.y, center.y, 0.55f),
                Mathf.Lerp(min.z, max.z, 0.68f));
            leftGrip.localRotation = Quaternion.Euler(0f, 90f, -90f);

            Transform muzzle = FindOrCreateChild(weaponRoot.transform, "Muzzle");
            muzzle.localPosition = new Vector3(center.x, Mathf.Lerp(center.y, max.y, 0.35f), min.z + lengthZ);
            muzzle.localRotation = Quaternion.identity;

            anchors.rightHandGrip = rightGrip;
            anchors.leftHandGrip = leftGrip;
            anchors.muzzle = muzzle;

            EditorUtility.SetDirty(weaponRoot);
            return anchors;
        }

        /// <summary>
        /// Builds the complete <c>com.unity.animation.rigging</c> procedural weapon hierarchy on a Humanoid character:
        /// <list type="bullet">
        /// <item><c>WeaponPivot</c> + <c>WeaponHoldOffset</c> + <c>RightHandTarget</c> + <c>LeftHandTarget</c> under UpperChest/Chest</item>
        /// <item><c>AimTarget</c> in front of chest (+Z)</item>
        /// <item><c>WeaponRig</c> ordered top-to-bottom: <c>ChestAim</c> → <c>HeadAim</c> → <c>WeaponAim</c> → <c>RightHandIK</c> → <c>LeftHandIK</c></item>
        /// <item><see cref="VishwakarmaHumanoidWeaponController"/> bound on character root</item>
        /// </list>
        /// </summary>
        public static VishwakarmaHumanoidWeaponController SetupHumanoidWeaponIK(GameObject characterRoot)
        {
            if (characterRoot == null)
            {
                return null;
            }

            var animator = characterRoot.GetComponent<Animator>();
            if (animator == null || animator.avatar == null || !animator.avatar.isHuman)
            {
                Debug.LogError(
                    $"[Vishwakarma] '{characterRoot.name}' requires an Animator with a valid Humanoid Avatar. " +
                    "Ensure the FBX was generated via 'vishwakarma rig' and imported as Humanoid.");
                return null;
            }

#if !VISHWAKARMA_ANIMATION_RIGGING
            Debug.LogError(
                "[Vishwakarma] Package 'com.unity.animation.rigging' is not installed yet. " +
                "Install 'Animation Rigging' in Window > Package Manager, then re-run SetupHumanoidWeaponIK.");
            return null;
#else
            Undo.RegisterFullObjectHierarchyUndo(characterRoot, "Setup Vishwakarma Humanoid Weapon IK");

            Transform chestBone = animator.GetBoneTransform(HumanBodyBones.UpperChest);
            if (chestBone == null)
            {
                chestBone = animator.GetBoneTransform(HumanBodyBones.Chest);
            }
            if (chestBone == null)
            {
                chestBone = animator.GetBoneTransform(HumanBodyBones.Spine);
            }

            Transform headBone = animator.GetBoneTransform(HumanBodyBones.Head);
            Transform rightUpperArm = animator.GetBoneTransform(HumanBodyBones.RightUpperArm);
            Transform rightLowerArm = animator.GetBoneTransform(HumanBodyBones.RightLowerArm);
            Transform rightHand = animator.GetBoneTransform(HumanBodyBones.RightHand);
            Transform leftUpperArm = animator.GetBoneTransform(HumanBodyBones.LeftUpperArm);
            Transform leftLowerArm = animator.GetBoneTransform(HumanBodyBones.LeftLowerArm);
            Transform leftHand = animator.GetBoneTransform(HumanBodyBones.LeftHand);

            if (chestBone == null || rightUpperArm == null || rightLowerArm == null || rightHand == null ||
                leftUpperArm == null || leftLowerArm == null || leftHand == null)
            {
                Debug.LogError($"[Vishwakarma] Humanoid Avatar on '{characterRoot.name}' is missing required chest or arm bones.");
                return null;
            }

            // 1. AimTarget under character root (+Z forward at chest height)
            Transform aimTarget = FindOrCreateChild(characterRoot.transform, "AimTarget");
            Vector3 chestLocalInRoot = characterRoot.transform.InverseTransformPoint(chestBone.position);
            aimTarget.localPosition = new Vector3(0.0f, chestLocalInRoot.y + 0.08f, 6.0f);
            aimTarget.localRotation = Quaternion.identity;

            // 2. WeaponPivot -> WeaponHoldOffset -> RightHandTarget & LeftHandTarget under chestBone
            //    so weapon + hand targets move together in AnimationStream space with zero 1-frame lag.
            Transform weaponPivot = FindOrCreateChild(chestBone, "WeaponPivot");
            weaponPivot.position = chestBone.position + characterRoot.transform.up * 0.06f;
            weaponPivot.rotation = characterRoot.transform.rotation;

            Transform weaponHoldOffset = FindOrCreateChild(weaponPivot, "WeaponHoldOffset");
            weaponHoldOffset.localPosition = new Vector3(0.16f, -0.04f, 0.34f);
            weaponHoldOffset.localRotation = Quaternion.identity;

            Transform rightHandTarget = FindOrCreateChild(weaponHoldOffset, "RightHandTarget");
            rightHandTarget.localPosition = new Vector3(0.0f, -0.06f, -0.08f);
            rightHandTarget.localRotation = Quaternion.Euler(0f, 0f, -90f);

            Transform leftHandTarget = FindOrCreateChild(weaponHoldOffset, "LeftHandTarget");
            leftHandTarget.localPosition = new Vector3(0.0f, -0.03f, 0.22f);
            leftHandTarget.localRotation = Quaternion.Euler(0f, 90f, -90f);

            // 3. Elbow pole hints under WeaponPivot (natural downward-outward elbow bend)
            Transform rightElbowHint = FindOrCreateChild(weaponPivot, "RightElbowHint");
            rightElbowHint.localPosition = new Vector3(0.36f, -0.28f, -0.18f);

            Transform leftElbowHint = FindOrCreateChild(weaponPivot, "LeftElbowHint");
            leftElbowHint.localPosition = new Vector3(-0.36f, -0.28f, -0.10f);

            // 4. RigBuilder + WeaponRig container
            var rigBuilder = GetOrAddComponent<RigBuilder>(characterRoot);
            Transform weaponRigTransform = FindOrCreateChild(characterRoot.transform, "WeaponRig");
            weaponRigTransform.localPosition = Vector3.zero;
            weaponRigTransform.localRotation = Quaternion.identity;
            var weaponRig = GetOrAddComponent<Rig>(weaponRigTransform.gameObject);
            weaponRig.weight = 1.0f;

            // Strict top-to-bottom evaluation order inside WeaponRig:
            //   [0] ChestAim -> [1] HeadAim -> [2] WeaponAim -> [3] RightHandIK -> [4] LeftHandIK
            MultiAimConstraint chestAim = ConfigureAimConstraint(
                FindOrCreateChild(weaponRigTransform, "01_ChestAim"),
                constrained: chestBone,
                aimTarget: aimTarget,
                weight: 0.45f,
                maintainOffset: true,
                limits: new Vector2(-55f, 55f));

            MultiAimConstraint headAim = null;
            if (headBone != null)
            {
                headAim = ConfigureAimConstraint(
                    FindOrCreateChild(weaponRigTransform, "02_HeadAim"),
                    constrained: headBone,
                    aimTarget: aimTarget,
                    weight: 0.75f,
                    maintainOffset: true,
                    limits: new Vector2(-70f, 70f));
            }

            MultiAimConstraint weaponAim = ConfigureAimConstraint(
                FindOrCreateChild(weaponRigTransform, "03_WeaponAim"),
                constrained: weaponPivot,
                aimTarget: aimTarget,
                weight: 1.0f,
                maintainOffset: false,
                limits: new Vector2(-85f, 85f));

            TwoBoneIKConstraint rightIK = ConfigureTwoBoneIK(
                FindOrCreateChild(weaponRigTransform, "04_RightHandIK"),
                root: rightUpperArm,
                mid: rightLowerArm,
                tip: rightHand,
                target: rightHandTarget,
                hint: rightElbowHint);

            TwoBoneIKConstraint leftIK = ConfigureTwoBoneIK(
                FindOrCreateChild(weaponRigTransform, "05_LeftHandIK"),
                root: leftUpperArm,
                mid: leftLowerArm,
                tip: leftHand,
                target: leftHandTarget,
                hint: leftElbowHint);

            // Ensure WeaponRig is registered in RigBuilder.layers without duplicating
            if (rigBuilder.layers == null)
            {
                rigBuilder.layers = new List<RigLayer>();
            }

            bool hasLayer = false;
            foreach (RigLayer layer in rigBuilder.layers)
            {
                if (layer != null && layer.rig == weaponRig)
                {
                    layer.active = true;
                    hasLayer = true;
                    break;
                }
            }
            if (!hasLayer)
            {
                rigBuilder.layers.Add(new RigLayer(weaponRig, true));
            }

            // 5. Runtime controller component
            var controller = GetOrAddComponent<VishwakarmaHumanoidWeaponController>(characterRoot);
            controller.animator = animator;
            controller.aimTarget = aimTarget;
            controller.weaponPivot = weaponPivot;
            controller.weaponHoldOffset = weaponHoldOffset;
            controller.rightHandTarget = rightHandTarget;
            controller.leftHandTarget = leftHandTarget;
            controller.rigBuilder = rigBuilder;
            controller.weaponRig = weaponRig;
            controller.chestAimConstraint = chestAim;
            controller.headAimConstraint = headAim;
            controller.weaponAimConstraint = weaponAim;
            controller.rightHandIK = rightIK;
            controller.leftHandIK = leftIK;

            EditorUtility.SetDirty(characterRoot);
            return controller;
#endif
        }

#if VISHWAKARMA_ANIMATION_RIGGING
        private static MultiAimConstraint ConfigureAimConstraint(
            Transform holder,
            Transform constrained,
            Transform aimTarget,
            float weight,
            bool maintainOffset,
            Vector2 limits)
        {
            var constraint = GetOrAddComponent<MultiAimConstraint>(holder.gameObject);
            MultiAimConstraintData data = constraint.data;
            data.SetDefaultValues();
            data.constrainedObject = constrained;
            data.aimAxis = MultiAimConstraintData.Axis.Z;
            data.upAxis = MultiAimConstraintData.Axis.Y;
            data.worldUpType = MultiAimConstraintData.WorldUpType.SceneUp;
            data.maintainOffset = maintainOffset;
            data.constrainedXAxis = true;
            data.constrainedYAxis = true;
            data.constrainedZAxis = false;
            data.limits = limits;

            var sources = new WeightedTransformArray(0);
            sources.Add(new WeightedTransform(aimTarget, 1.0f));
            data.sourceObjects = sources;

            constraint.data = data;
            constraint.weight = weight;
            return constraint;
        }

        private static TwoBoneIKConstraint ConfigureTwoBoneIK(
            Transform holder,
            Transform root,
            Transform mid,
            Transform tip,
            Transform target,
            Transform hint)
        {
            var constraint = GetOrAddComponent<TwoBoneIKConstraint>(holder.gameObject);
            TwoBoneIKConstraintData data = constraint.data;
            data.SetDefaultValues();
            data.root = root;
            data.mid = mid;
            data.tip = tip;
            data.target = target;
            data.hint = hint;
            data.targetPositionWeight = 1.0f;
            data.targetRotationWeight = 1.0f;
            data.hintWeight = 0.85f;
            data.maintainTargetPositionOffset = false;
            data.maintainTargetRotationOffset = false;

            constraint.data = data;
            constraint.weight = 1.0f;
            return constraint;
        }
#endif

        private static Bounds ComputeLocalRendererBounds(GameObject root)
        {
            Renderer[] renderers = root.GetComponentsInChildren<Renderer>(true);
            if (renderers == null || renderers.Length == 0)
            {
                return new Bounds(Vector3.zero, new Vector3(0.08f, 0.20f, 0.65f));
            }

            Matrix4x4 worldToRoot = root.transform.worldToLocalMatrix;
            bool initialized = false;
            Bounds localBounds = default;

            foreach (Renderer r in renderers)
            {
                Bounds wb = r.bounds;
                Vector3 c = wb.center;
                Vector3 e = wb.extents;

                for (int ix = -1; ix <= 1; ix += 2)
                {
                    for (int iy = -1; iy <= 1; iy += 2)
                    {
                        for (int iz = -1; iz <= 1; iz += 2)
                        {
                            Vector3 cornerLocal = worldToRoot.MultiplyPoint3x4(
                                c + new Vector3(e.x * ix, e.y * iy, e.z * iz));
                            if (!initialized)
                            {
                                localBounds = new Bounds(cornerLocal, Vector3.zero);
                                initialized = true;
                            }
                            else
                            {
                                localBounds.Encapsulate(cornerLocal);
                            }
                        }
                    }
                }
            }

            return localBounds;
        }

        private static Transform FindOrCreateChild(Transform parent, string childName)
        {
            Transform existing = parent.Find(childName);
            if (existing != null)
            {
                return existing;
            }

            var go = new GameObject(childName);
            go.transform.SetParent(parent, false);
            return go.transform;
        }

        private static T GetOrAddComponent<T>(GameObject go) where T : Component
        {
            T existing = go.GetComponent<T>();
            return existing != null ? existing : go.AddComponent<T>();
        }

        private static void EnsureAssetFolderExists(string assetFolderPath)
        {
            string[] parts = assetFolderPath.Split('/');
            if (parts.Length == 0 || parts[0] != "Assets")
            {
                return;
            }

            string current = "Assets";
            for (int i = 1; i < parts.Length; i++)
            {
                string next = $"{current}/{parts[i]}";
                if (!AssetDatabase.IsValidFolder(next))
                {
                    AssetDatabase.CreateFolder(current, parts[i]);
                }
                current = next;
            }
        }
    }
}
