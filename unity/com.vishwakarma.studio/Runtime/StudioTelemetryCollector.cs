using System;
using System.Collections.Generic;
using UnityEngine;

namespace Vishwakarma.Studio
{
    /// <summary>
    /// Computes mathematical ground-truth diagnostics on a spawned 3D model, skeleton, animation pose,
    /// and weapon IK rig so both humans (HUD) and AI agents (<c>window.ModelStudio.getTelemetry()</c>)
    /// immediately spot backwards facing, inverted bones, detached hands, or off-axis barrels.
    /// </summary>
    public static class StudioTelemetryCollector
    {
        private static readonly HumanBodyBones[] KeyHumanBones =
        {
            HumanBodyBones.Hips,
            HumanBodyBones.Spine,
            HumanBodyBones.Chest,
            HumanBodyBones.UpperChest,
            HumanBodyBones.Head,
            HumanBodyBones.RightUpperArm,
            HumanBodyBones.RightLowerArm,
            HumanBodyBones.RightHand,
            HumanBodyBones.LeftUpperArm,
            HumanBodyBones.LeftLowerArm,
            HumanBodyBones.LeftHand,
            HumanBodyBones.RightFoot,
            HumanBodyBones.RightToes,
            HumanBodyBones.LeftFoot,
            HumanBodyBones.LeftToes
        };

        public static StudioTelemetrySnapshot Collect(
            StudioSpawnedSubject subject,
            StudioPlaybackState playback,
            Transform stageOrigin)
        {
            var snap = new StudioTelemetrySnapshot
            {
                modelId = subject?.modelId ?? string.Empty,
                weaponId = subject?.weaponId ?? string.Empty,
                animState = playback != null ? playback.animState.ToString() : "Idle",
                activeClip = subject?.activeClipName ?? string.Empty,
                isHumanoid = subject != null && subject.isHumanoid,
                hasWeaponRig = subject != null && (subject.weaponObject != null || subject.weaponPivot != null),
                availableClips = subject?.availableClips ?? Array.Empty<string>(),
                rootForward = new StudioVec3(subject?.root != null ? subject.root.transform.forward : Vector3.forward)
            };

            if (subject == null || subject.root == null)
            {
                snap.warnings.Add("No active model spawned.");
                return snap;
            }

            Vector3 originPos = stageOrigin != null ? stageOrigin.position : Vector3.zero;
            Vector3 rootFwd = subject.root.transform.forward;
            rootFwd.y = 0f;
            if (rootFwd.sqrMagnitude > 0.0001f) rootFwd.Normalize();
            else rootFwd = Vector3.forward;

            // 1. Renderer bounds relative to stage floor
            Renderer[] renderers = subject.root.GetComponentsInChildren<Renderer>(true);
            bool hasBounds = false;
            Bounds worldBounds = default;
            for (int i = 0; i < renderers.Length; i++)
            {
                Renderer r = renderers[i];
                if (r == null || !r.enabled || !r.gameObject.activeInHierarchy) continue;
                if (r is LineRenderer || r is TrailRenderer || r is ParticleSystemRenderer) continue;
                if (!hasBounds)
                {
                    worldBounds = r.bounds;
                    hasBounds = true;
                }
                else
                {
                    worldBounds.Encapsulate(r.bounds);
                }
            }

            if (hasBounds)
            {
                Vector3 relMin = worldBounds.min - originPos;
                Vector3 relMax = worldBounds.max - originPos;
                snap.boundsMin = new StudioVec3(relMin);
                snap.boundsMax = new StudioVec3(relMax);
                snap.boundsSize = new StudioVec3(worldBounds.size);
                snap.feetMinY = Mathf.Round(relMin.y * 10000f) / 10000f;
                if (relMin.y < -0.06f)
                {
                    snap.warnings.Add($"Model sinks below floor (feetMinY={relMin.y:F3}m).");
                }
                else if (!subject.isAir && relMin.y > 0.08f)
                {
                    snap.warnings.Add($"Model floats above floor (feetMinY={relMin.y:F3}m).");
                }
            }

            // 2. Humanoid bone facing & foot toe vector diagnostics
            Animator anim = subject.humanoidAnimator;
            if (anim != null && anim.avatar != null && anim.avatar.isHuman)
            {
                for (int i = 0; i < KeyHumanBones.Length; i++)
                {
                    Transform b = anim.GetBoneTransform(KeyHumanBones[i]);
                    if (b == null) continue;
                    snap.keyBones.Add(new StudioBoneTelemetry
                    {
                        name = KeyHumanBones[i].ToString(),
                        worldPos = new StudioVec3(b.position - originPos),
                        worldForward = new StudioVec3(b.forward),
                        worldUp = new StudioVec3(b.up)
                    });
                }

                Transform rf = anim.GetBoneTransform(HumanBodyBones.RightFoot);
                Transform rt = anim.GetBoneTransform(HumanBodyBones.RightToes);
                Transform lf = anim.GetBoneTransform(HumanBodyBones.LeftFoot);
                Transform lt = anim.GetBoneTransform(HumanBodyBones.LeftToes);

                Vector3 toeAccum = Vector3.zero;
                int toeSamples = 0;
                if (rf != null && rt != null)
                {
                    Vector3 d = rt.position - rf.position;
                    d.y = 0f;
                    if (d.sqrMagnitude > 0.00001f) { toeAccum += d.normalized; toeSamples++; }
                }
                if (lf != null && lt != null)
                {
                    Vector3 d = lt.position - lf.position;
                    d.y = 0f;
                    if (d.sqrMagnitude > 0.00001f) { toeAccum += d.normalized; toeSamples++; }
                }

                if (toeSamples > 0 && toeAccum.sqrMagnitude > 0.0001f)
                {
                    Vector3 toeDir = toeAccum.normalized;
                    snap.toesForwardDir = new StudioVec3(toeDir);
                    snap.toesFacingDot = Mathf.Round(Vector3.Dot(toeDir, rootFwd) * 1000f) / 1000f;
                    if (snap.toesFacingDot < 0.25f)
                    {
                        snap.warnings.Add($"BACKWARDS FACING: Toes point away from +Z root forward (dot={snap.toesFacingDot:F2}).");
                    }
                }

                Transform rShoulder = anim.GetBoneTransform(HumanBodyBones.RightUpperArm);
                Transform lShoulder = anim.GetBoneTransform(HumanBodyBones.LeftUpperArm);
                if (rShoulder != null && lShoulder != null)
                {
                    Vector3 rightAxis = rShoulder.position - lShoulder.position;
                    rightAxis.y = 0f;
                    if (rightAxis.sqrMagnitude > 0.00001f)
                    {
                        Vector3 bodyFwd = Vector3.Cross(rightAxis.normalized, Vector3.up).normalized;
                        snap.chestForwardDir = new StudioVec3(bodyFwd);
                        snap.chestFacingDot = Mathf.Round(Vector3.Dot(bodyFwd, rootFwd) * 1000f) / 1000f;
                        if (snap.chestFacingDot < 0.25f)
                        {
                            snap.warnings.Add($"TORSO BACKWARDS: Shoulders face opposite +Z forward (dot={snap.chestFacingDot:F2}).");
                        }
                    }
                }

                Transform head = anim.GetBoneTransform(HumanBodyBones.Head);
                if (head != null)
                {
                    Vector3 hf = head.forward;
                    hf.y = 0f;
                    if (hf.sqrMagnitude > 0.0001f)
                    {
                        snap.headForwardDir = new StudioVec3(hf.normalized);
                        snap.headFacingDot = Mathf.Round(Vector3.Dot(hf.normalized, rootFwd) * 1000f) / 1000f;
                    }
                }

                // 3. Weapon IK & Grip alignment telemetry
                Transform rHand = anim.GetBoneTransform(HumanBodyBones.RightHand);
                Transform lHand = anim.GetBoneTransform(HumanBodyBones.LeftHand);
                if (subject.weaponObject != null || subject.weaponPivot != null)
                {
                    snap.hasWeaponTelemetry = true;

                    if (rHand != null && subject.rightHandGrip != null)
                    {
                        snap.rightHandToGripDistM = Mathf.Round(Vector3.Distance(rHand.position, subject.rightHandGrip.position) * 10000f) / 10000f;
                        if (snap.rightHandToGripDistM > 0.08f)
                        {
                            snap.warnings.Add($"RightHand detached from RightHandGrip by {snap.rightHandToGripDistM * 100f:F1}cm.");
                        }
                    }

                    if (subject.isTwoHandedWeapon && lHand != null && subject.leftHandGrip != null)
                    {
                        snap.leftHandToGripDistM = Mathf.Round(Vector3.Distance(lHand.position, subject.leftHandGrip.position) * 10000f) / 10000f;
                        if (snap.leftHandToGripDistM > 0.12f)
                        {
                            snap.warnings.Add($"LeftHand detached from LeftHandGrip by {snap.leftHandToGripDistM * 100f:F1}cm.");
                        }
                    }

                    Vector3 aimPt = playback != null ? playback.worldAimPoint : (originPos + Vector3.up * 0.65f + Vector3.forward * 6f);
                    if (subject.muzzle != null)
                    {
                        snap.muzzleWorldPos = new StudioVec3(subject.muzzle.position - originPos);
                        snap.muzzleWorldForward = new StudioVec3(subject.muzzle.forward);
                        Vector3 desiredDir = (aimPt - subject.muzzle.position).normalized;
                        if (desiredDir.sqrMagnitude > 0.0001f)
                        {
                            snap.muzzleAimAngleDeg = Mathf.Round(Vector3.Angle(subject.muzzle.forward, desiredDir) * 10f) / 10f;
                            if (subject.isTwoHandedWeapon && snap.muzzleAimAngleDeg > 25f)
                            {
                                snap.warnings.Add($"Muzzle misaligned by {snap.muzzleAimAngleDeg:F1} deg from AimTarget.");
                            }
                        }
                    }

                    if (subject.weaponPivot != null)
                    {
                        snap.weaponPivotForward = new StudioVec3(subject.weaponPivot.forward);
                        Vector3 desiredPivot = (aimPt - subject.weaponPivot.position).normalized;
                        if (desiredPivot.sqrMagnitude > 0.0001f)
                        {
                            snap.weaponPivotAimAngleDeg = Mathf.Round(Vector3.Angle(subject.weaponPivot.forward, desiredPivot) * 10f) / 10f;
                            if (snap.weaponPivotAimAngleDeg > 25f)
                            {
                                snap.warnings.Add($"WeaponPivot misaligned by {snap.weaponPivotAimAngleDeg:F1} deg from AimTarget.");
                            }
                        }
                    }
                }
            }
            else
            {
                // Non-humanoid / Legacy rig: report root forward & muzzle alignment
                if (subject.muzzle != null)
                {
                    snap.hasWeaponTelemetry = true;
                    snap.muzzleWorldPos = new StudioVec3(subject.muzzle.position - originPos);
                    snap.muzzleWorldForward = new StudioVec3(subject.muzzle.forward);
                    snap.muzzleAimAngleDeg = Mathf.Round(Vector3.Angle(subject.muzzle.forward, rootFwd) * 10f) / 10f;
                }
            }

            return snap;
        }
    }
}
