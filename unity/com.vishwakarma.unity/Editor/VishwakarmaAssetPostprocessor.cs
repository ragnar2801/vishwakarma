using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace Vishwakarma.Unity.Editor
{
    /// <summary>
    /// Automatically configures Unity's native <see cref="ModelImporter"/> whenever a Vishwakarma
    /// <c>&lt;asset&gt;.fbx</c> + <c>&lt;asset&gt;.meta.json</c> pair lands inside <c>Assets/</c>.
    /// Eliminates brittle headless <c>-batchmode</c> import scripts.
    /// </summary>
    public sealed class VishwakarmaAssetPostprocessor : AssetPostprocessor
    {
        public const string UserDataPrefix = "vishwakarma:meta-sha1=";

        private void OnPreprocessModel()
        {
            if (!IsFbxAsset(assetPath))
            {
                return;
            }

            if (!TryLoadSiblingManifest(assetPath, out VishwakarmaAssetManifest manifest, out string manifestHash))
            {
                return;
            }

            var importer = (ModelImporter)assetImporter;

            UnityIntegrationSpec unitySpec = manifest.engine_integration?.unity;
            importer.globalScale = unitySpec != null && unitySpec.scale_factor > 0.0001f ? unitySpec.scale_factor : 1.0f;
            importer.useFileUnits = unitySpec == null || unitySpec.convert_units;
            importer.bakeAxisConversion = unitySpec == null || unitySpec.bake_axis_conversion;
            importer.importCameras = false;
            importer.importLights = false;
            importer.importBlendShapes = true;
            importer.isReadable = false;

            string animType = manifest.GetUnityAnimationType();
            if (string.Equals(animType, "Humanoid", StringComparison.OrdinalIgnoreCase))
            {
                importer.animationType = ModelImporterAnimationType.Humanoid;
                importer.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
            }
            else if (string.Equals(animType, "Generic", StringComparison.OrdinalIgnoreCase))
            {
                importer.animationType = ModelImporterAnimationType.Generic;
                importer.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
            }
            else
            {
                importer.animationType = ModelImporterAnimationType.None;
            }

            importer.importAnimation = manifest.HasAnimationClips;
            importer.materialImportMode = ModelImporterMaterialImportMode.ImportStandard;
            importer.materialLocation = ModelImporterMaterialLocation.InPrefab;

            importer.userData = UserDataPrefix + manifestHash;
        }

        private void OnPreprocessAnimation()
        {
            if (!IsFbxAsset(assetPath))
            {
                return;
            }

            if (!TryLoadSiblingManifest(assetPath, out VishwakarmaAssetManifest manifest, out _) ||
                manifest.animation_clips == null ||
                manifest.animation_clips.Count == 0)
            {
                return;
            }

            var importer = (ModelImporter)assetImporter;
            ModelImporterClipAnimation[] clips = importer.clipAnimations;
            if (clips == null || clips.Length == 0)
            {
                clips = importer.defaultClipAnimations;
            }

            if (clips == null || clips.Length == 0)
            {
                return;
            }

            var loopByClipName = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            foreach (AnimationClipSpec spec in manifest.animation_clips)
            {
                if (!string.IsNullOrEmpty(spec.name))
                {
                    loopByClipName[spec.name] = spec.loop;
                }
            }

            bool isHumanoid = importer.animationType == ModelImporterAnimationType.Humanoid;
            for (int i = 0; i < clips.Length; i++)
            {
                ModelImporterClipAnimation clip = clips[i];
                string cleanName = NormalizeClipName(clip.name);
                clip.name = cleanName;

                if (loopByClipName.TryGetValue(cleanName, out bool shouldLoop))
                {
                    clip.loopTime = shouldLoop;
                    if (shouldLoop && isHumanoid)
                    {
                        clip.loopPose = true;
                        clip.lockRootHeightY = true;
                        clip.keepOriginalPositionY = true;
                    }
                }

                clips[i] = clip;
            }

            importer.clipAnimations = clips;
        }

        private void OnPostprocessMaterial(Material material)
        {
            if (material == null || !IsFbxAsset(assetPath))
            {
                return;
            }

            if (!TryLoadSiblingManifest(assetPath, out VishwakarmaAssetManifest manifest, out _))
            {
                return;
            }

            float metallic = 0.0f;
            float roughness = 0.8f;
            bool doubleSided = false;

            if (manifest.materials != null && manifest.materials.Count > 0)
            {
                MaterialEntry match = manifest.materials[0];
                foreach (MaterialEntry entry in manifest.materials)
                {
                    if (!string.IsNullOrEmpty(entry.name) &&
                        string.Equals(entry.name, material.name, StringComparison.OrdinalIgnoreCase))
                    {
                        match = entry;
                        break;
                    }
                }

                metallic = Mathf.Clamp01(match.metallic_factor);
                roughness = Mathf.Clamp01(match.roughness_factor);
                doubleSided = match.double_sided;
            }

            float smoothness = 1.0f - roughness;
            UpgradeAndNormalizeShader(material, metallic, smoothness, doubleSided);
        }

        /// <summary>
        /// Handles sequential downloads (e.g. Remote Mode curl writing &lt;name&gt;.fbx slightly before &lt;name&gt;.meta.json).
        /// Reimports the sibling FBX once if its ModelImporter.userData hash does not match the manifest on disk.
        /// </summary>
        private static void OnPostprocessAllAssets(
            string[] importedAssets,
            string[] deletedAssets,
            string[] movedAssets,
            string[] movedFromAssetPaths)
        {
            if (importedAssets == null || importedAssets.Length == 0)
            {
                return;
            }

            foreach (string imported in importedAssets)
            {
                if (!imported.EndsWith(".meta.json", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                string stemPath = imported.Substring(0, imported.Length - ".meta.json".Length);
                string siblingFbx = stemPath + ".fbx";
                if (!File.Exists(ToFullProjectPath(siblingFbx)))
                {
                    continue;
                }

                if (!TryLoadSiblingManifest(siblingFbx, out _, out string manifestHash))
                {
                    continue;
                }

                var modelImporter = AssetImporter.GetAtPath(siblingFbx) as ModelImporter;
                string expectedTag = UserDataPrefix + manifestHash;
                if (modelImporter != null && !string.Equals(modelImporter.userData, expectedTag, StringComparison.Ordinal))
                {
                    AssetDatabase.ImportAsset(siblingFbx, ImportAssetOptions.ForceUpdate);
                }
            }
        }

        public static bool IsFbxAsset(string path) =>
            !string.IsNullOrEmpty(path) && path.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase);

        public static string GetSiblingManifestAssetPath(string fbxAssetPath)
        {
            string dir = Path.GetDirectoryName(fbxAssetPath)?.Replace('\\', '/') ?? string.Empty;
            string stem = Path.GetFileNameWithoutExtension(fbxAssetPath);
            return string.IsNullOrEmpty(dir) ? $"{stem}.meta.json" : $"{dir}/{stem}.meta.json";
        }

        public static bool TryLoadSiblingManifest(
            string fbxAssetPath,
            out VishwakarmaAssetManifest manifest,
            out string sha1Hex)
        {
            manifest = null;
            sha1Hex = string.Empty;

            string manifestAssetPath = GetSiblingManifestAssetPath(fbxAssetPath);
            string fullPath = ToFullProjectPath(manifestAssetPath);
            if (!File.Exists(fullPath))
            {
                return false;
            }

            try
            {
                string json = File.ReadAllText(fullPath, Encoding.UTF8);
                manifest = VishwakarmaAssetManifest.FromJson(json);
                if (manifest == null)
                {
                    return false;
                }

                sha1Hex = ComputeSha1Hex(json);
                return true;
            }
            catch (Exception ex)
            {
                Debug.LogWarning($"[Vishwakarma] Failed to parse manifest '{manifestAssetPath}': {ex.Message}");
                return false;
            }
        }

        private static void UpgradeAndNormalizeShader(Material material, float metallic, float smoothness, bool doubleSided)
        {
            RenderPipelineAsset activeRp = GraphicsSettings.currentRenderPipeline;
            string rpTypeName = activeRp != null ? activeRp.GetType().Name : string.Empty;
            bool isUrp = rpTypeName.IndexOf("UniversalRenderPipelineAsset", StringComparison.OrdinalIgnoreCase) >= 0;

            Texture mainTex = material.HasProperty("_BaseMap") ? material.GetTexture("_BaseMap") : null;
            if (mainTex == null && material.HasProperty("_MainTex"))
            {
                mainTex = material.GetTexture("_MainTex");
            }

            Color baseColor = material.HasProperty("_BaseColor")
                ? material.GetColor("_BaseColor")
                : (material.HasProperty("_Color") ? material.GetColor("_Color") : Color.white);

            if (isUrp && material.shader != null && material.shader.name == "Standard")
            {
                Shader urpLit = Shader.Find("Universal Render Pipeline/Lit");
                if (urpLit != null)
                {
                    material.shader = urpLit;
                }
            }

            if (material.HasProperty("_BaseMap") && mainTex != null)
            {
                material.SetTexture("_BaseMap", mainTex);
            }
            if (material.HasProperty("_MainTex") && mainTex != null)
            {
                material.SetTexture("_MainTex", mainTex);
            }

            if (material.HasProperty("_BaseColor"))
            {
                material.SetColor("_BaseColor", baseColor);
            }
            if (material.HasProperty("_Color"))
            {
                material.SetColor("_Color", baseColor);
            }

            if (material.HasProperty("_Metallic"))
            {
                material.SetFloat("_Metallic", metallic);
            }
            if (material.HasProperty("_Smoothness"))
            {
                material.SetFloat("_Smoothness", smoothness);
            }
            if (material.HasProperty("_Glossiness"))
            {
                material.SetFloat("_Glossiness", smoothness);
            }

            if (doubleSided && material.HasProperty("_Cull"))
            {
                material.SetFloat("_Cull", 0.0f);
            }
        }

        private static string NormalizeClipName(string rawClipName)
        {
            if (string.IsNullOrEmpty(rawClipName))
            {
                return rawClipName;
            }

            int pipeIdx = rawClipName.LastIndexOf('|');
            return pipeIdx >= 0 && pipeIdx + 1 < rawClipName.Length
                ? rawClipName.Substring(pipeIdx + 1)
                : rawClipName;
        }

        private static string ToFullProjectPath(string assetPath)
        {
            string projectRoot = Path.GetDirectoryName(Application.dataPath) ?? ".";
            return Path.GetFullPath(Path.Combine(projectRoot, assetPath));
        }

        private static string ComputeSha1Hex(string content)
        {
            using SHA1 sha1 = SHA1.Create();
            byte[] bytes = sha1.ComputeHash(Encoding.UTF8.GetBytes(content));
            var sb = new StringBuilder(bytes.Length * 2);
            foreach (byte b in bytes)
            {
                sb.Append(b.ToString("x2"));
            }
            return sb.ToString();
        }
    }
}
