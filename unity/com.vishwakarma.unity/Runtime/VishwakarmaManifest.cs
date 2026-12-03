using System;
using System.Collections.Generic;
using UnityEngine;

namespace Vishwakarma.Unity
{
    /// <summary>
    /// JsonUtility-compatible contract matching Vishwakarma's &lt;asset&gt;.meta.json (schema v1.2).
    /// </summary>
    [Serializable]
    public sealed class VishwakarmaAssetManifest
    {
        public string schema_version;
        public string name;
        public string glb_file;
        public string fbx_file;
        public string meta_file;
        public string preview_file;
        public string export_format;
        public string pivot;
        public float[] origin_m;
        public DimensionsMeters dimensions_m;
        public float[] bounds_min_m;
        public float[] bounds_max_m;
        public GeometrySummary geometry;
        public List<MaterialEntry> materials;
        public ColliderSpec collider;
        public string[] animations;
        public List<AnimationClipSpec> animation_clips;
        public RigSpec rig;
        public EngineIntegrationSpec engine_integration;

        /// <summary>
        /// True when the manifest describes a skeletal rig (guards against JsonUtility instantiating empty nested objects).
        /// </summary>
        public bool HasRig =>
            rig != null &&
            (!string.IsNullOrEmpty(rig.mode) || !string.IsNullOrEmpty(rig.rig_type) || rig.bone_count > 0);

        public string GetUnityAnimationType()
        {
            string explicitType = engine_integration?.unity?.animation_type;
            if (!string.IsNullOrEmpty(explicitType))
            {
                return explicitType;
            }

            if (HasRig)
            {
                if (string.Equals(rig.mode, "humanoid_rig", StringComparison.OrdinalIgnoreCase) ||
                    string.Equals(rig.mode, "humanoid", StringComparison.OrdinalIgnoreCase) ||
                    (rig.rig_type != null && rig.rig_type.StartsWith("mixamo", StringComparison.OrdinalIgnoreCase)))
                {
                    return "Humanoid";
                }

                return "Generic";
            }

            return "None";
        }

        public bool HasAnimationClips =>
            (animation_clips != null && animation_clips.Count > 0) ||
            (animations != null && animations.Length > 0);

        public static VishwakarmaAssetManifest FromJson(string jsonText)
        {
            if (string.IsNullOrWhiteSpace(jsonText))
            {
                return null;
            }

            return JsonUtility.FromJson<VishwakarmaAssetManifest>(jsonText);
        }
    }

    [Serializable]
    public sealed class DimensionsMeters
    {
        public float x;
        public float y;
        public float z;

        public Vector3 ToVector3() => new Vector3(x, y, z);
    }

    [Serializable]
    public sealed class GeometrySummary
    {
        public int vertices;
        public int triangles;
        public bool watertight;
    }

    [Serializable]
    public sealed class MaterialEntry
    {
        public int index;
        public string name;
        public float metallic_factor = 0.0f;
        public float roughness_factor = 0.8f;
        public bool has_base_color_texture = true;
        public bool double_sided;
    }

    [Serializable]
    public sealed class ColliderSpec
    {
        public string shape;
        public float[] center_m;
        public float[] size_m;
        public float radius_m;
        public float height_m;
        public string rationale;

        public Vector3 GetCenter() =>
            center_m != null && center_m.Length >= 3
                ? new Vector3(center_m[0], center_m[1], center_m[2])
                : Vector3.zero;

        public Vector3 GetSize() =>
            size_m != null && size_m.Length >= 3
                ? new Vector3(
                    Mathf.Max(0.01f, size_m[0]),
                    Mathf.Max(0.01f, size_m[1]),
                    Mathf.Max(0.01f, size_m[2]))
                : Vector3.one;
    }

    [Serializable]
    public sealed class AnimationClipSpec
    {
        public string name;
        public int frames;
        public float fps;
        public float duration_s;
        public bool loop;
        public float estimated_stride_m;

        public float RecommendedMoveSpeedMetersPerSecond =>
            duration_s > 0.0001f && estimated_stride_m > 0.0001f
                ? estimated_stride_m / duration_s
                : 0.0f;
    }

    [Serializable]
    public sealed class RigSpec
    {
        public string mode;
        public string rig_type;
        public int bone_count;
        public string[] bones;
        public RigSockets sockets;
    }

    [Serializable]
    public sealed class RigSockets
    {
        public string hand_r;
        public string hand_l;
        public string head;
        public string chest;
        public string back;
        public string hips;
        public string foot_r;
        public string foot_l;
        public string tail;
    }

    [Serializable]
    public sealed class EngineIntegrationSpec
    {
        public UnityIntegrationSpec unity;
    }

    [Serializable]
    public sealed class UnityIntegrationSpec
    {
        public string importer;
        public string file;
        public float[] scale;
        public float scale_factor = 1.0f;
        public bool convert_units = true;
        public bool bake_axis_conversion = true;
        public string animation_type;
        public float ground_placement_y;
        public string notes;
    }
}
