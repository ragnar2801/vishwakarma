"""Verification suite for com.vishwakarma.unity UPM package, C# Roslyn compilation, and Unity skills."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from vishwakarma.models import ColliderRecommendation
from vishwakarma.postprocess.metadata import build_asset_metadata, save_asset_metadata

REPO_ROOT = Path(__file__).resolve().parents[1]
UNITY_PKG_DIR = REPO_ROOT / "unity" / "com.vishwakarma.unity"


_UNITY_STUBS_CS = r"""
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text.Json;

namespace UnityEngine
{
    [AttributeUsage(AttributeTargets.Class)]
    public sealed class DisallowMultipleComponent : Attribute {}

    [AttributeUsage(AttributeTargets.Field)]
    public sealed class HeaderAttribute : Attribute { public HeaderAttribute(string _) {} }

    [AttributeUsage(AttributeTargets.Field)]
    public sealed class TooltipAttribute : Attribute { public TooltipAttribute(string _) {} }

    [AttributeUsage(AttributeTargets.Field)]
    public sealed class RangeAttribute : Attribute { public RangeAttribute(float _, float __) {} }

    [AttributeUsage(AttributeTargets.Field)]
    public sealed class SerializeField : Attribute {}

    public struct Vector2
    {
        public float x, y;
        public Vector2(float x, float y) { this.x = x; this.y = y; }
    }

    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
        public static Vector3 zero => new Vector3(0f, 0f, 0f);
        public static Vector3 one => new Vector3(1f, 1f, 1f);
        public static Vector3 up => new Vector3(0f, 1f, 0f);
        public static Vector3 forward => new Vector3(0f, 0f, 1f);
        public static Vector3 operator +(Vector3 a, Vector3 b) => new Vector3(a.x + b.x, a.y + b.y, a.z + b.z);
        public static Vector3 operator -(Vector3 a, Vector3 b) => new Vector3(a.x - b.x, a.y - b.y, a.z - b.z);
        public static Vector3 operator *(Vector3 a, float s) => new Vector3(a.x * s, a.y * s, a.z * s);
        public static Vector3 Lerp(Vector3 a, Vector3 b, float t) =>
            new Vector3(Mathf.Lerp(a.x, b.x, t), Mathf.Lerp(a.y, b.y, t), Mathf.Lerp(a.z, b.z, t));
    }

    public struct Quaternion
    {
        public float x, y, z, w;
        public static Quaternion identity => new Quaternion { w = 1f };
        public static Quaternion Euler(float x, float y, float z) => new Quaternion { x = x, y = y, z = z, w = 1f };
        public static Quaternion Euler(Vector3 e) => Euler(e.x, e.y, e.z);
        public static Quaternion Inverse(Quaternion q) => q;
        public static Quaternion operator *(Quaternion a, Quaternion b) => b;
    }

    public struct Color
    {
        public float r, g, b, a;
        public Color(float r, float g, float b, float a = 1f) { this.r = r; this.g = g; this.b = b; this.a = a; }
        public static Color white => new Color(1f, 1f, 1f, 1f);
    }

    public struct Matrix4x4
    {
        public Vector3 MultiplyPoint3x4(Vector3 p) => p;
    }

    public struct Bounds
    {
        public Vector3 center;
        public Vector3 size;
        public Vector3 extents => size * 0.5f;
        public Vector3 min => center - extents;
        public Vector3 max => center + extents;
        public Bounds(Vector3 center, Vector3 size) { this.center = center; this.size = size; }
        public void Encapsulate(Vector3 p)
        {
            Vector3 newMin = new Vector3(Math.Min(min.x, p.x), Math.Min(min.y, p.y), Math.Min(min.z, p.z));
            Vector3 newMax = new Vector3(Math.Max(max.x, p.x), Math.Max(max.y, p.y), Math.Max(max.z, p.z));
            size = newMax - newMin;
            center = (newMin + newMax) * 0.5f;
        }
    }

    public static class Mathf
    {
        public static float Max(float a, float b) => a > b ? a : b;
        public static float Clamp01(float v) => v < 0f ? 0f : (v > 1f ? 1f : v);
        public static float Lerp(float a, float b, float t) => a + (b - a) * Clamp01(t);
        public static float Exp(float power) => (float)Math.Exp(power);
    }

    public static class Time
    {
        public static float deltaTime = 1f / 60f;
    }

    public static class Application
    {
        public static bool isPlaying = true;
        public static string dataPath = ".";
    }

    public static class Debug
    {
        public static void Log(object msg) {}
        public static void LogWarning(object msg, Object ctx = null) => Console.Error.WriteLine($"WARN: {msg}");
        public static void LogError(object msg) => Console.Error.WriteLine($"ERR: {msg}");
    }

    public static class Gizmos
    {
        public static Color color;
        public static void DrawWireSphere(Vector3 center, float radius) {}
        public static void DrawRay(Vector3 from, Vector3 direction) {}
    }

    public class Object
    {
        public string name = "";
        public static void Destroy(Object o) {}
        public static void DestroyImmediate(Object o) {}
        public static T Instantiate<T>(T original, Transform parent, bool worldPositionStays) where T : Component
        {
            var go = new GameObject(original.name);
            go.sceneValid = true;
            go.transform.SetParent(parent, worldPositionStays);
            return (T)(object)go.AddComponent(typeof(T));
        }
    }

    public struct SceneStub
    {
        private readonly bool _valid;
        public SceneStub(bool v) { _valid = v; }
        public bool IsValid() => _valid;
    }

    public class GameObject : Object
    {
        public Transform transform;
        public bool sceneValid = true;
        public SceneStub scene => new SceneStub(sceneValid);
        private readonly List<Component> _components = new List<Component>();

        public GameObject(string name = "GameObject")
        {
            this.name = name;
            this.transform = new Transform { gameObject = this, name = name };
            _components.Add(this.transform);
        }

        public T GetComponent<T>() where T : class
        {
            foreach (var c in _components)
                if (c is T t) return t;
            return null;
        }

        public T AddComponent<T>() where T : Component
        {
            var c = Activator.CreateInstance<T>();
            c.gameObject = this;
            _components.Add(c);
            return c;
        }

        public Component AddComponent(Type t)
        {
            var c = (Component)Activator.CreateInstance(t);
            c.gameObject = this;
            _components.Add(c);
            return c;
        }

        public T[] GetComponentsInChildren<T>(bool includeInactive = false) where T : class
        {
            var list = new List<T>();
            Collect(transform, list);
            return list.ToArray();
        }

        private static void Collect<T>(Transform tr, List<T> acc) where T : class
        {
            foreach (var c in tr.gameObject._components)
                if (c is T match) acc.Add(match);
            foreach (var child in tr.Children)
                Collect(child, acc);
        }
    }

    public class Component : Object
    {
        public GameObject gameObject;
        public Transform transform => gameObject?.transform;
        public T GetComponent<T>() where T : class => gameObject?.GetComponent<T>();
    }

    public class Transform : Component
    {
        public Transform parent;
        public readonly List<Transform> Children = new List<Transform>();
        public Vector3 position;
        public Vector3 localPosition;
        public Quaternion rotation = Quaternion.identity;
        public Quaternion localRotation = Quaternion.identity;
        public Vector3 localScale = Vector3.one;
        public Vector3 up => Vector3.up;
        public Vector3 forward => Vector3.forward;
        public Matrix4x4 worldToLocalMatrix => new Matrix4x4();

        public void SetParent(Transform newParent, bool worldPositionStays)
        {
            parent?.Children.Remove(this);
            parent = newParent;
            newParent?.Children.Add(this);
        }

        public Transform Find(string childName)
        {
            foreach (var c in Children)
                if (c.gameObject.name == childName) return c;
            return null;
        }

        public Vector3 InverseTransformPoint(Vector3 worldPos) => worldPos - position;
    }

    public class Behaviour : Component { public bool enabled = true; }
    public class MonoBehaviour : Behaviour {}

    public class Collider : Component {}
    public class BoxCollider : Collider { public Vector3 center; public Vector3 size; }
    public class CapsuleCollider : Collider { public Vector3 center; public int direction; public float radius; public float height; }
    public class SphereCollider : Collider { public Vector3 center; public float radius; }

    public class Renderer : Component { public Bounds bounds = new Bounds(Vector3.zero, new Vector3(0.08f, 0.22f, 0.72f)); }

    public enum HumanBodyBones
    {
        Hips, Spine, Chest, UpperChest, Neck, Head,
        LeftUpperArm, LeftLowerArm, LeftHand,
        RightUpperArm, RightLowerArm, RightHand
    }

    public class Avatar : Object { public bool isHuman = true; }

    public class Animator : Behaviour
    {
        public Avatar avatar;
        public Dictionary<HumanBodyBones, Transform> BoneMap = new Dictionary<HumanBodyBones, Transform>();
        public Transform GetBoneTransform(HumanBodyBones bone) =>
            BoneMap.TryGetValue(bone, out var tr) ? tr : null;
    }

    public class Texture : Object {}
    public class Shader : Object
    {
        public static Shader Find(string shaderName) => new Shader { name = shaderName };
    }

    public class Material : Object
    {
        public Shader shader = new Shader { name = "Standard" };
        public readonly Dictionary<string, float> Floats = new Dictionary<string, float>();
        public readonly Dictionary<string, Color> Colors = new Dictionary<string, Color>();
        public readonly Dictionary<string, Texture> Textures = new Dictionary<string, Texture>();
        public readonly HashSet<string> Properties = new HashSet<string>
        {
            "_MainTex", "_BaseMap", "_Color", "_BaseColor", "_Metallic", "_Smoothness", "_Glossiness", "_Cull"
        };

        public bool HasProperty(string prop) => Properties.Contains(prop);
        public Texture GetTexture(string prop) => Textures.TryGetValue(prop, out var t) ? t : null;
        public void SetTexture(string prop, Texture tex) => Textures[prop] = tex;
        public Color GetColor(string prop) => Colors.TryGetValue(prop, out var c) ? c : Color.white;
        public void SetColor(string prop, Color col) => Colors[prop] = col;
        public void SetFloat(string prop, float val) => Floats[prop] = val;
    }

    public sealed class UnityFloatConverter : System.Text.Json.Serialization.JsonConverter<float>
    {
        public override float Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) =>
            reader.TokenType == JsonTokenType.Null ? 0f : reader.GetSingle();
        public override void Write(Utf8JsonWriter writer, float value, JsonSerializerOptions options) =>
            writer.WriteNumberValue(value);
    }

    public static class JsonUtility
    {
        public static T FromJson<T>(string json)
        {
            var opts = new JsonSerializerOptions { IncludeFields = true };
            opts.Converters.Add(new UnityFloatConverter());
            return JsonSerializer.Deserialize<T>(json, opts);
        }
    }
}

namespace UnityEngine.Rendering
{
    public class RenderPipelineAsset : UnityEngine.Object {}
    public class UniversalRenderPipelineAsset : RenderPipelineAsset {}
    public static class GraphicsSettings
    {
        public static RenderPipelineAsset currentRenderPipeline;
    }
}

namespace UnityEditor
{
    using UnityEngine;

    [AttributeUsage(AttributeTargets.Method)]
    public sealed class MenuItem : Attribute
    {
        public MenuItem(string itemName, bool isValidateFunction = false, int priority = 1000) {}
    }

    public static class Selection
    {
        public static UnityEngine.Object[] objects = Array.Empty<UnityEngine.Object>();
        public static GameObject activeGameObject;
    }

    public static class Undo
    {
        public static void RegisterFullObjectHierarchyUndo(UnityEngine.Object obj, string name) {}
    }

    public static class EditorUtility
    {
        public static void SetDirty(UnityEngine.Object obj) {}
    }

    public enum ImportAssetOptions { Default = 0, ForceUpdate = 1 }
    public enum ModelImporterAnimationType { None = 0, Legacy = 1, Generic = 2, Humanoid = 3 }
    public enum ModelImporterAvatarSetup { NoAvatar = 0, CreateFromThisModel = 1, CopyFromOther = 2 }
    public enum ModelImporterMaterialImportMode { None = 0, ImportViaMaterialDescription = 1, ImportStandard = 2 }
    public enum ModelImporterMaterialLocation { External = 0, InPrefab = 1 }

    public class ModelImporterClipAnimation
    {
        public string name;
        public bool loopTime;
        public bool loopPose;
        public bool lockRootHeightY;
        public bool keepOriginalPositionY;
    }

    public class AssetImporter : UnityEngine.Object
    {
        public string userData = "";
        public static Dictionary<string, AssetImporter> Registry = new Dictionary<string, AssetImporter>();
        public static AssetImporter GetAtPath(string path) => Registry.TryGetValue(path, out var imp) ? imp : null;
    }

    public class ModelImporter : AssetImporter
    {
        public float globalScale = 1f;
        public bool useFileUnits = true;
        public bool bakeAxisConversion;
        public bool importCameras = true;
        public bool importLights = true;
        public bool importBlendShapes = true;
        public bool isReadable = true;
        public bool importAnimation = true;
        public ModelImporterAnimationType animationType;
        public ModelImporterAvatarSetup avatarSetup;
        public ModelImporterMaterialImportMode materialImportMode;
        public ModelImporterMaterialLocation materialLocation;
        public ModelImporterClipAnimation[] clipAnimations = Array.Empty<ModelImporterClipAnimation>();
        public ModelImporterClipAnimation[] defaultClipAnimations = Array.Empty<ModelImporterClipAnimation>();
    }

    public class AssetPostprocessor
    {
        public string assetPath = "";
        public AssetImporter assetImporter;
    }

    public static class AssetDatabase
    {
        public static Dictionary<string, GameObject> Assets = new Dictionary<string, GameObject>();
        public static HashSet<string> ValidFolders = new HashSet<string> { "Assets" };
        public static string GetAssetPath(UnityEngine.Object o) => "";
        public static T LoadAssetAtPath<T>(string path) where T : UnityEngine.Object =>
            Assets.TryGetValue(path, out var go) ? go as T : null;
        public static bool IsValidFolder(string path) => ValidFolders.Contains(path);
        public static string CreateFolder(string parent, string newFolder)
        {
            string full = $"{parent}/{newFolder}";
            ValidFolders.Add(full);
            return full;
        }
        public static void ImportAsset(string path, ImportAssetOptions opts = ImportAssetOptions.Default) {}
        public static void SaveAssets() {}
    }

    public static class PrefabUtility
    {
        public static UnityEngine.Object InstantiatePrefab(UnityEngine.Object prefab) => new GameObject(prefab.name);
        public static GameObject SaveAsPrefabAsset(GameObject instance, string assetPath) => instance;
    }
}

#if VISHWAKARMA_ANIMATION_RIGGING
namespace UnityEngine.Animations.Rigging
{
    using UnityEngine;

    public struct WeightedTransform
    {
        public Transform transform;
        public float weight;
        public WeightedTransform(Transform transform, float weight) { this.transform = transform; this.weight = weight; }
    }

    public struct WeightedTransformArray
    {
        private List<WeightedTransform> _items;
        public WeightedTransformArray(int capacity) { _items = new List<WeightedTransform>(capacity); }
        public void Add(WeightedTransform item) { (_items ??= new List<WeightedTransform>()).Add(item); }
        public int Count => _items?.Count ?? 0;
    }

    public class Rig : MonoBehaviour
    {
        public float weight = 1f;
    }

    [Serializable]
    public class RigLayer
    {
        public Rig rig;
        public bool active;
        public RigLayer(Rig rig, bool active = true) { this.rig = rig; this.active = active; }
    }

    public class RigBuilder : MonoBehaviour
    {
        public List<RigLayer> layers = new List<RigLayer>();
    }

    public struct MultiAimConstraintData
    {
        public enum Axis { X, X_NEG, Y, Y_NEG, Z, Z_NEG }
        public enum WorldUpType { None, SceneUp, ObjectUp, ObjectRotationUp, Vector }

        public Transform constrainedObject;
        public Axis aimAxis;
        public Axis upAxis;
        public WorldUpType worldUpType;
        public bool maintainOffset;
        public bool constrainedXAxis;
        public bool constrainedYAxis;
        public bool constrainedZAxis;
        public Vector2 limits;
        public WeightedTransformArray sourceObjects;

        public void SetDefaultValues()
        {
            aimAxis = Axis.Z;
            upAxis = Axis.Y;
            worldUpType = WorldUpType.SceneUp;
            constrainedXAxis = constrainedYAxis = constrainedZAxis = true;
            limits = new Vector2(-180f, 180f);
        }
    }

    public class MultiAimConstraint : MonoBehaviour
    {
        public float weight = 1f;
        public MultiAimConstraintData data;
    }

    public struct TwoBoneIKConstraintData
    {
        public Transform root;
        public Transform mid;
        public Transform tip;
        public Transform target;
        public Transform hint;
        public float targetPositionWeight;
        public float targetRotationWeight;
        public float hintWeight;
        public bool maintainTargetPositionOffset;
        public bool maintainTargetRotationOffset;

        public void SetDefaultValues()
        {
            targetPositionWeight = 1f;
            targetRotationWeight = 1f;
            hintWeight = 1f;
        }
    }

    public class TwoBoneIKConstraint : MonoBehaviour
    {
        public float weight = 1f;
        public TwoBoneIKConstraintData data;
    }
}
#endif
"""

_HARNESS_PROGRAM_CS = r"""
using System;
using System.IO;
using System.Reflection;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using Vishwakarma.Unity;
using Vishwakarma.Unity.Editor;

public static class Program
{
    public static int Main(string[] args)
    {
        string projectRoot = args[0];
        Application.dataPath = Path.Combine(projectRoot, "Assets");

        // 1. Verify AssetPostprocessor configures Humanoid T-pose FBX (0 clips -> importAnimation=false)
        var heroImporter = new ModelImporter();
        var post = new VishwakarmaAssetPostprocessor
        {
            assetPath = "Assets/Art/Characters/explorer_hero.fbx",
            assetImporter = heroImporter
        };

        typeof(VishwakarmaAssetPostprocessor)
            .GetMethod("OnPreprocessModel", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(post, null);

        if (heroImporter.animationType != ModelImporterAnimationType.Humanoid)
            throw new Exception($"Expected Humanoid, got {heroImporter.animationType}");
        if (!heroImporter.bakeAxisConversion)
            throw new Exception("Expected bakeAxisConversion == true");
        if (heroImporter.importAnimation)
            throw new Exception("Expected importAnimation == false on 0-clip T-pose humanoid_rig FBX");
        if (!heroImporter.userData.StartsWith(VishwakarmaAssetPostprocessor.UserDataPrefix))
            throw new Exception("Expected userData manifest hash stamp");

        // 2. Verify URP Standard -> Universal Render Pipeline/Lit material upgrade & roughness normalization
        GraphicsSettings.currentRenderPipeline = new UniversalRenderPipelineAsset();
        var mat = new Material { name = "explorer_hero_mat_0" };
        mat.SetTexture("_MainTex", new Texture { name = "explorer_hero_BaseColor" });
        typeof(VishwakarmaAssetPostprocessor)
            .GetMethod("OnPostprocessMaterial", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(post, new object[] { mat });

        if (mat.shader.name != "Universal Render Pipeline/Lit")
            throw new Exception($"Expected URP Lit shader upgrade, got {mat.shader.name}");
        if (Math.Abs(mat.Floats["_Metallic"] - 0.0f) > 1e-4f)
            throw new Exception($"Expected _Metallic == 0.0, got {mat.Floats["_Metallic"]}");
        if (Math.Abs(mat.Floats["_Smoothness"] - 0.2f) > 1e-4f)
            throw new Exception($"Expected _Smoothness == 0.2, got {mat.Floats["_Smoothness"]}");

        // 3. Verify static weapon FBX imports as AnimationType.None and SetupWeaponAnchors creates grips/muzzle
        var gunImporter = new ModelImporter();
        var gunPost = new VishwakarmaAssetPostprocessor
        {
            assetPath = "Assets/Art/Weapons/scifi_rifle.fbx",
            assetImporter = gunImporter
        };
        typeof(VishwakarmaAssetPostprocessor)
            .GetMethod("OnPreprocessModel", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(gunPost, null);
        if (gunImporter.animationType != ModelImporterAnimationType.None)
            throw new Exception($"Expected None for static weapon, got {gunImporter.animationType}");

        var weaponGo = new GameObject("scifi_rifle") { sceneValid = true };
        weaponGo.AddComponent<Renderer>();
        VishwakarmaWeaponAnchors anchors = VishwakarmaPrefabBuilder.SetupWeaponAnchors(weaponGo, isTwoHanded: true);
        if (anchors.rightHandGrip == null || anchors.leftHandGrip == null || anchors.muzzle == null)
            throw new Exception("Weapon anchors missing RightHandGrip, LeftHandGrip, or Muzzle");

        // 4. Verify Humanoid Weapon IK Rig hierarchy & runtime EquipWeapon + FireRecoil
#if VISHWAKARMA_ANIMATION_RIGGING
        var charGo = new GameObject("explorer_hero");
        var anim = charGo.AddComponent<Animator>();
        anim.avatar = new Avatar { isHuman = true };
        foreach (HumanBodyBones bone in Enum.GetValues(typeof(HumanBodyBones)))
        {
            var boneGo = new GameObject($"mixamorig:{bone}");
            boneGo.transform.SetParent(charGo.transform, false);
            anim.BoneMap[bone] = boneGo.transform;
        }

        VishwakarmaHumanoidWeaponController ctrl = VishwakarmaPrefabBuilder.SetupHumanoidWeaponIK(charGo);
        if (ctrl == null || ctrl.rigBuilder == null || ctrl.rigBuilder.layers.Count != 1)
            throw new Exception("RigBuilder layer not registered");
        if (ctrl.weaponRig.transform.Children.Count != 5)
            throw new Exception($"Expected 5 ordered constraints under WeaponRig, got {ctrl.weaponRig.transform.Children.Count}");
        if (ctrl.weaponRig.transform.Children[2].gameObject.name != "03_WeaponAim" ||
            ctrl.weaponRig.transform.Children[3].gameObject.name != "04_RightHandIK" ||
            ctrl.weaponRig.transform.Children[4].gameObject.name != "05_LeftHandIK")
            throw new Exception("WeaponAim must evaluate before RightHandIK and LeftHandIK");

        var spawned = ctrl.EquipWeapon(anchors);
        if (spawned == null || ctrl.EquippedWeapon == null)
            throw new Exception("EquipWeapon failed to instantiate weapon prefab");
        ctrl.SetAimWorldPosition(new Vector3(2f, 1.5f, 10f));
        ctrl.FireRecoil();
        typeof(VishwakarmaHumanoidWeaponController)
            .GetMethod("Update", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(ctrl, null);
        if (ctrl.rightHandIK.weight <= 0f || ctrl.leftHandIK.weight <= 0f)
            throw new Exception("Expected non-zero 2-handed IK weights after Update()");

        ctrl.releaseLeftHand = true;
        for (int i = 0; i < 60; i++)
        {
            typeof(VishwakarmaHumanoidWeaponController)
                .GetMethod("Update", BindingFlags.Instance | BindingFlags.NonPublic)!
                .Invoke(ctrl, null);
        }
        if (ctrl.leftHandIK.weight > 0.01f || ctrl.rightHandIK.weight < 0.95f)
            throw new Exception("Expected releaseLeftHand to blend LeftHandIK to ~0 while keeping RightHandIK locked");
#endif

        Console.WriteLine("UNITY_COMPANION_OK");
        return 0;
    }
}
"""


def test_upm_package_and_skill_manifests_are_valid_and_synced() -> None:
    pkg_json_path = UNITY_PKG_DIR / "package.json"
    assert pkg_json_path.is_file()
    pkg = json.loads(pkg_json_path.read_text(encoding="utf-8"))
    assert pkg["name"] == "com.vishwakarma.unity"
    assert "com.unity.animation.rigging" in pkg["dependencies"]

    rt_asmdef = json.loads(
        (UNITY_PKG_DIR / "Runtime" / "Vishwakarma.Unity.Runtime.asmdef").read_text(encoding="utf-8")
    )
    ed_asmdef = json.loads(
        (UNITY_PKG_DIR / "Editor" / "Vishwakarma.Unity.Editor.asmdef").read_text(encoding="utf-8")
    )
    assert "Unity.Animation.Rigging" in rt_asmdef["references"]
    assert "Vishwakarma.Unity.Runtime" in ed_asmdef["references"]
    assert ed_asmdef["includePlatforms"] == ["Editor"]
    for asmdef in (rt_asmdef, ed_asmdef):
        assert any(
            vd["name"] == "com.unity.animation.rigging"
            and vd["define"] == "VISHWAKARMA_ANIMATION_RIGGING"
            for vd in asmdef["versionDefines"]
        )

    canonical_skill = (REPO_ROOT / "skills" / "unity-3d-gamedev" / "SKILL.md").read_text(encoding="utf-8")
    assert canonical_skill == (REPO_ROOT / ".agent" / "skills" / "unity-3d-gamedev" / "SKILL.md").read_text(encoding="utf-8")
    assert canonical_skill == (REPO_ROOT / ".claude" / "skills" / "unity-3d-gamedev" / "SKILL.md").read_text(encoding="utf-8")

    canonical_ref = (
        REPO_ROOT / "skills" / "unity-3d-gamedev" / "references" / "unity-mecanim-and-weapon-ik.md"
    ).read_text(encoding="utf-8")
    assert canonical_ref == (
        REPO_ROOT / ".agent" / "skills" / "unity-3d-gamedev" / "references" / "unity-mecanim-and-weapon-ik.md"
    ).read_text(encoding="utf-8")
    assert canonical_ref == (
        REPO_ROOT / ".claude" / "skills" / "unity-3d-gamedev" / "references" / "unity-mecanim-and-weapon-ik.md"
    ).read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("dotnet") is None, reason="dotnet SDK not installed")
@pytest.mark.parametrize("with_animation_rigging", [True, False])
def test_unity_csharp_scripts_compile_and_execute_against_real_manifests(
    tmp_path: Path,
    with_animation_rigging: bool,
) -> None:
    # 1. Create a simulated Unity project with real Vishwakarma .meta.json v1.2 manifests
    unity_proj = tmp_path / "UnityProj"
    char_dir = unity_proj / "Assets" / "Art" / "Characters"
    weap_dir = unity_proj / "Assets" / "Art" / "Weapons"
    char_dir.mkdir(parents=True)
    weap_dir.mkdir(parents=True)

    hero_fbx = char_dir / "explorer_hero.fbx"
    hero_fbx.write_bytes(b"FBX")
    hero_meta_path = char_dir / "explorer_hero.meta.json"
    hero_meta = build_asset_metadata(
        asset_name="explorer_hero",
        glb_path=None,
        fbx_path=hero_fbx,
        export_format="fbx",
        meta_path=hero_meta_path,
        preview_path=None,
        pivot="bottom-center",
        bounds_min=[-0.28, 0.0, -0.16],
        bounds_max=[0.28, 1.75, 0.16],
        vertices=3100,
        triangles=5800,
        watertight=True,
        materials=[
            {
                "index": 0,
                "name": "explorer_hero_mat_0",
                "metallic_factor": 0.0,
                "roughness_factor": 0.8,
                "has_base_color_texture": True,
                "double_sided": False,
            }
        ],
        animations=[],
        animation_clips=[],
        rig={
            "mode": "humanoid_rig",
            "rig_type": "mixamo_22",
            "bone_count": 22,
            "bones": ["mixamorig:Hips", "mixamorig:Spine2", "mixamorig:RightHand", "mixamorig:LeftHand"],
            "sockets": {"hand_r": "mixamorig:RightHand", "hand_l": "mixamorig:LeftHand"},
        },
        collider=ColliderRecommendation(
            shape="capsule",
            center_m=[0.0, 0.875, 0.0],
            size_m=[0.56, 1.75, 0.32],
            radius_m=0.28,
            height_m=1.75,
            rationale="Humanoid capsule",
        ),
        provenance={"provider": "test"},
    )
    save_asset_metadata(hero_meta, hero_meta_path)

    gun_fbx = weap_dir / "scifi_rifle.fbx"
    gun_fbx.write_bytes(b"FBX")
    gun_meta_path = weap_dir / "scifi_rifle.meta.json"
    gun_meta = build_asset_metadata(
        asset_name="scifi_rifle",
        glb_path=None,
        fbx_path=gun_fbx,
        export_format="fbx",
        meta_path=gun_meta_path,
        preview_path=None,
        pivot="center",
        bounds_min=[-0.04, -0.11, -0.36],
        bounds_max=[0.04, 0.11, 0.36],
        vertices=1800,
        triangles=3400,
        watertight=True,
        materials=[
            {
                "index": 0,
                "name": "scifi_rifle_mat_0",
                "metallic_factor": 0.25,
                "roughness_factor": 0.55,
                "has_base_color_texture": True,
                "double_sided": False,
            }
        ],
        animations=[],
        collider=ColliderRecommendation(
            shape="box",
            center_m=[0.0, 0.0, 0.0],
            size_m=[0.08, 0.22, 0.72],
            rationale="Weapon box",
        ),
        provenance={"provider": "test"},
    )
    save_asset_metadata(gun_meta, gun_meta_path)

    # 2. Build & run all production C# scripts via Roslyn (`dotnet run`)
    cs_dir = tmp_path / "cs_verify"
    cs_dir.mkdir(parents=True)
    for cs_file in (UNITY_PKG_DIR / "Runtime").glob("*.cs"):
        shutil.copy2(cs_file, cs_dir / cs_file.name)
    for cs_file in (UNITY_PKG_DIR / "Editor").glob("*.cs"):
        shutil.copy2(cs_file, cs_dir / cs_file.name)

    (cs_dir / "UnityStubs.cs").write_text(_UNITY_STUBS_CS, encoding="utf-8")
    (cs_dir / "Program.cs").write_text(_HARNESS_PROGRAM_CS, encoding="utf-8")

    define_block = (
        "<DefineConstants>$(DefineConstants);VISHWAKARMA_ANIMATION_RIGGING</DefineConstants>"
        if with_animation_rigging
        else ""
    )
    csproj = f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <ImplicitUsings>disable</ImplicitUsings>
    <Nullable>disable</Nullable>
    <TreatWarningsAsErrors>false</TreatWarningsAsErrors>
    {define_block}
  </PropertyGroup>
</Project>
"""
    (cs_dir / "VerifyUnity.csproj").write_text(csproj, encoding="utf-8")

    import os

    env = {**os.environ, "DOTNET_NOLOGO": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
    res = subprocess.run(
        ["dotnet", "run", "--project", str(cs_dir / "VerifyUnity.csproj"), "--", str(unity_proj)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert res.returncode == 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "UNITY_COMPANION_OK" in res.stdout
