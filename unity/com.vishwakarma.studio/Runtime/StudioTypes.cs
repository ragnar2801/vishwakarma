using System;
using System.Collections.Generic;
using UnityEngine;

namespace Vishwakarma.Studio
{
    public enum StudioAnimState
    {
        Idle = 0,
        Walk = 1,
        Run = 2,
        Sprint = 3,
        Attack = 4,
        Hit = 5,
        Reload = 6,
        Death = 7
    }

    [Serializable]
    public sealed class StudioAssetInfo
    {
        public string id;
        public string displayName;
        public string category;
        public bool supportsWeapons;
        public string defaultWeaponId;
        public float defaultPreviewScale = 1f;
    }

    [Serializable]
    public sealed class StudioPlaybackState
    {
        public StudioAnimState animState = StudioAnimState.Idle;
        public string clipOverrideName = string.Empty;
        public float speedMultiplier = 1f;
        public bool paused;
        public bool aimingDownSights;
        public bool firing;
        public bool firePulse;
        public bool hitPulse;
        public bool reloadPulse;
        public Vector3 worldAimPoint = new Vector3(0f, 0.65f, 6f);
        public Vector3 worldMoveDir = Vector3.forward;
        public float elapsedTime;
    }

    /// <summary>
    /// Live-editable override payload applied in real time inside Studio (from UI sliders or
    /// WebGL <c>window.ModelStudio.applyOverrideJson(json)</c>) and exportable back into project JSON.
    /// </summary>
    [Serializable]
    public sealed class StudioLiveOverride
    {
        public string modelId = string.Empty;
        public string weaponId = string.Empty;

        public Vector3 positionOffset = Vector3.zero;
        public Vector3 eulerOffset = Vector3.zero;
        public Vector3 scaleMultiplier = Vector3.one;

        public bool hasWeaponOverrides;
        public Vector3 weaponOffset = Vector3.zero;
        public Vector3 weaponEulerOffset = Vector3.zero;
        public Vector3 weaponHipLocalPos = Vector3.zero;
        public Vector3 weaponAimedLocalPos = Vector3.zero;
        public bool overrideWeaponPositions;

        public bool hasGripOverrides;
        public Vector3 rightHandGripPos = Vector3.zero;
        public Vector3 rightHandGripEuler = Vector3.zero;
        public Vector3 leftHandGripPos = Vector3.zero;
        public Vector3 leftHandGripEuler = Vector3.zero;
        public Vector3 muzzleLocalPos = Vector3.zero;

        public bool hasIkWeightOverrides;
        public float aimWeight = -1f;
        public float chestAimWeight = -1f;
        public float headAimWeight = -1f;
        public float weaponAimWeight = -1f;
        public bool releaseLeftHand;

        public void EnsureDefaults()
        {
            if (scaleMultiplier.sqrMagnitude < 0.00001f)
            {
                scaleMultiplier = Vector3.one;
            }
        }
    }

    [Serializable]
    public sealed class StudioSpawnedSubject
    {
        public string modelId;
        public string weaponId;
        public GameObject root;
        public GameObject weaponObject;
        public Animator humanoidAnimator;
        public Animation legacyAnimation;
        public Transform weaponPivot;
        public Transform weaponHoldOffset;
        public Transform rightHandGrip;
        public Transform leftHandGrip;
        public Transform rightHandTarget;
        public Transform leftHandTarget;
        public Transform muzzle;
        public Transform aimTarget;
        public string[] availableClips = Array.Empty<string>();
        public string activeClipName = string.Empty;
        public bool isHumanoid;
        public bool isAir;
        public bool isTwoHandedWeapon = true;
    }

    [Serializable]
    public sealed class StudioVec3
    {
        public float x;
        public float y;
        public float z;

        public StudioVec3() { }
        public StudioVec3(Vector3 v)
        {
            x = Mathf.Round(v.x * 10000f) / 10000f;
            y = Mathf.Round(v.y * 10000f) / 10000f;
            z = Mathf.Round(v.z * 10000f) / 10000f;
        }
    }

    [Serializable]
    public sealed class StudioBoneTelemetry
    {
        public string name;
        public StudioVec3 worldPos;
        public StudioVec3 worldForward;
        public StudioVec3 worldUp;
    }

    /// <summary>
    /// Machine-readable telemetry snapshot returned by <c>window.ModelStudio.getTelemetry()</c>
    /// so AI agents and automated checks can mathematically detect backwards walking,
    /// inverted bones, detached hands, or misaligned muzzles alongside screenshots.
    /// </summary>
    [Serializable]
    public sealed class StudioTelemetrySnapshot
    {
        public string modelId;
        public string weaponId;
        public string animState;
        public string activeClip;
        public bool isHumanoid;
        public bool hasWeaponRig;
        public string[] availableClips = Array.Empty<string>();

        public StudioVec3 boundsMin;
        public StudioVec3 boundsMax;
        public StudioVec3 boundsSize;
        public float feetMinY;

        public StudioVec3 rootForward;
        public StudioVec3 toesForwardDir;
        public float toesFacingDot;
        public StudioVec3 chestForwardDir;
        public float chestFacingDot;
        public StudioVec3 headForwardDir;
        public float headFacingDot;

        public bool hasWeaponTelemetry;
        public StudioVec3 muzzleWorldPos;
        public StudioVec3 muzzleWorldForward;
        public float muzzleAimAngleDeg;
        public float rightHandToGripDistM;
        public float leftHandToGripDistM;
        public StudioVec3 weaponPivotForward;
        public float weaponPivotAimAngleDeg;

        public List<StudioBoneTelemetry> keyBones = new List<StudioBoneTelemetry>();
        public List<string> warnings = new List<string>();
    }

    [Serializable]
    public sealed class StudioCommandPayload
    {
        public string modelId;
        public string weaponId;
        public string animState;
        public string clipName;
        public float speed = 1f;
        public bool paused;
        public bool ads;
        public bool firing;
        public float yawDeg = 35f;
        public float pitchDeg = 16f;
        public float distance = 2.4f;
        public float targetY = 0.55f;
        public bool showGizmos = true;
        public bool showUi = true;
        public Vector3 aimPoint = new Vector3(0f, 0.65f, 6f);
        public int stepFrames;
    }
}
