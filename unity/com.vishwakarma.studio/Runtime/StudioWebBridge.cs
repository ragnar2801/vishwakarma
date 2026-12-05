using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using UnityEngine;

namespace Vishwakarma.Studio
{
    /// <summary>
    /// Handles WebGL JS interop (<c>window.ModelStudio</c>) and URL/CLI startup query parsing
    /// (<c>?studio=1&amp;model=hero_soldier&amp;weapon=scifi_rifle&amp;state=Run&amp;ui=0</c>).
    /// </summary>
    public sealed class StudioWebBridge : MonoBehaviour
    {
        [Serializable]
        private sealed class AssetListEnvelope
        {
            public List<StudioAssetInfo> models = new List<StudioAssetInfo>();
            public List<StudioAssetInfo> weapons = new List<StudioAssetInfo>();
        }

        [Serializable]
        private sealed class OpenLoadArgs
        {
            public string modelId;
            public string weaponId;
        }

        [Serializable]
        private sealed class StateArgs
        {
            public string animState;
            public string clipName;
            public float speed = 1f;
            public bool hasSpeed;
            public bool paused;
            public bool hasPaused;
            public bool ads;
            public bool hasAds;
            public bool firing;
            public bool hasFiring;
            public Vector3 aimPoint;
            public bool hasAimPoint;
        }

        [Serializable]
        private sealed class CameraArgs
        {
            public string preset;
            public float yawDeg = 35f;
            public float pitchDeg = 16f;
            public float distance = 2.1f;
            public float targetY = 0.52f;
        }

        [Serializable]
        private sealed class OptionsArgs
        {
            public bool showGizmos = true;
            public bool showBones;
            public bool showUi = true;
        }

#if UNITY_WEBGL && !UNITY_EDITOR
        [DllImport("__Internal")] private static extern void VKStudio_Init(string goName);
        [DllImport("__Internal")] private static extern void VKStudio_SetOpenState(int isOpen);
        [DllImport("__Internal")] private static extern void VKStudio_PushAssetsJson(string json);
        [DllImport("__Internal")] private static extern void VKStudio_PushTelemetryJson(string json);
        [DllImport("__Internal")] private static extern void VKStudio_PushExportedOverrideJson(string json);
        [DllImport("__Internal")] private static extern string VKStudio_GetUrlSearch();
#endif

        private StudioController _controller;

        public void Initialize(StudioController controller)
        {
            _controller = controller;
#if UNITY_WEBGL && !UNITY_EDITOR
            try
            {
                VKStudio_Init(gameObject.name);
            }
            catch (Exception ex)
            {
                Debug.LogWarning($"[VishwakarmaStudio] WebGL bridge init warning: {ex.Message}");
            }
#endif
        }

        public static Dictionary<string, string> ReadStartupQueryParams()
        {
            var dict = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            string rawSearch = string.Empty;

#if UNITY_WEBGL && !UNITY_EDITOR
            try { rawSearch = VKStudio_GetUrlSearch() ?? string.Empty; }
            catch { rawSearch = string.Empty; }
#else
            string[] args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length; i++)
            {
                if (string.Equals(args[i], "-studio", StringComparison.OrdinalIgnoreCase))
                {
                    dict["studio"] = "1";
                }
                else if (args[i].StartsWith("-studio-", StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                {
                    string key = args[i].Substring("-studio-".Length);
                    dict[key] = args[i + 1];
                }
            }
#endif
            if (!string.IsNullOrEmpty(rawSearch))
            {
                string trimmed = rawSearch.TrimStart('?');
                string[] pairs = trimmed.Split('&');
                for (int i = 0; i < pairs.Length; i++)
                {
                    if (string.IsNullOrEmpty(pairs[i])) continue;
                    int eq = pairs[i].IndexOf('=');
                    if (eq < 0)
                    {
                        dict[Uri.UnescapeDataString(pairs[i])] = "1";
                    }
                    else
                    {
                        string k = Uri.UnescapeDataString(pairs[i].Substring(0, eq));
                        string v = Uri.UnescapeDataString(pairs[i].Substring(eq + 1));
                        dict[k] = v;
                    }
                }
            }

            return dict;
        }

        public void PushOpenState(bool isOpen)
        {
#if UNITY_WEBGL && !UNITY_EDITOR
            try { VKStudio_SetOpenState(isOpen ? 1 : 0); } catch { }
#endif
        }

        public void PushAssets(IReadOnlyList<StudioAssetInfo> models, IReadOnlyList<StudioAssetInfo> weapons)
        {
#if UNITY_WEBGL && !UNITY_EDITOR
            var env = new AssetListEnvelope();
            if (models != null) env.models.AddRange(models);
            if (weapons != null) env.weapons.AddRange(weapons);
            try { VKStudio_PushAssetsJson(JsonUtility.ToJson(env)); } catch { }
#endif
        }

        public void PushTelemetry(StudioTelemetrySnapshot snapshot)
        {
#if UNITY_WEBGL && !UNITY_EDITOR
            if (snapshot == null) return;
            try { VKStudio_PushTelemetryJson(JsonUtility.ToJson(snapshot)); } catch { }
#endif
        }

        public void PushExportedOverrideJson(string json)
        {
#if UNITY_WEBGL && !UNITY_EDITOR
            try { VKStudio_PushExportedOverrideJson(json ?? string.Empty); } catch { }
#endif
        }

        // --- SendMessage targets called from window.ModelStudio ---

        public void JsOpen(string json)
        {
            if (_controller == null) return;
            var args = ParseJsonOrDefault<OpenLoadArgs>(json);
            _controller.OpenStudio(args.modelId, args.weaponId);
        }

        public void JsClose(string _)
        {
            _controller?.CloseStudio();
        }

        public void JsLoad(string json)
        {
            if (_controller == null) return;
            var args = ParseJsonOrDefault<OpenLoadArgs>(json);
            if (!_controller.IsOpen) _controller.OpenStudio(args.modelId, args.weaponId);
            else _controller.LoadModel(args.modelId, args.weaponId);
        }

        public void JsEquipWeapon(string json)
        {
            if (_controller == null) return;
            var args = ParseJsonOrDefault<OpenLoadArgs>(json);
            _controller.EquipWeapon(args.weaponId);
        }

        public void JsSetState(string json)
        {
            if (_controller == null) return;
            var args = ParseJsonOrDefault<StateArgs>(json);
            if (!string.IsNullOrEmpty(args.animState) && Enum.TryParse(args.animState, true, out StudioAnimState parsed))
            {
                _controller.Playback.animState = parsed;
            }
            if (args.clipName != null) _controller.Playback.clipOverrideName = args.clipName;
            if (args.hasSpeed || json.Contains("\"speed\"")) _controller.Playback.speedMultiplier = Mathf.Clamp(args.speed, 0f, 3f);
            if (args.hasPaused || json.Contains("\"paused\"")) _controller.Playback.paused = args.paused;
            if (args.hasAds || json.Contains("\"ads\"")) _controller.Playback.aimingDownSights = args.ads;
            if (args.hasFiring || json.Contains("\"firing\"")) _controller.Playback.firing = args.firing;
            if (args.hasAimPoint || json.Contains("\"aimPoint\""))
            {
                _controller.Playback.worldAimPoint = _controller.StageOriginPosition + args.aimPoint;
            }
            _controller.RefreshUiAndTelemetry();
        }

        public void JsSetCamera(string json)
        {
            if (_controller == null) return;
            var args = ParseJsonOrDefault<CameraArgs>(json);
            if (!string.IsNullOrEmpty(args.preset))
            {
                _controller.ApplyCameraPreset(args.preset);
            }
            else
            {
                _controller.OrbitCamera.YawDeg = args.yawDeg;
                _controller.OrbitCamera.PitchDeg = args.pitchDeg;
                _controller.OrbitCamera.Distance = Mathf.Clamp(args.distance, 0.35f, 18f);
                _controller.OrbitCamera.TargetOffset = new Vector3(0f, args.targetY, 0f);
            }
        }

        public void JsSetCameraPreset(string preset)
        {
            _controller?.ApplyCameraPreset(preset);
        }

        public void JsSetOptions(string json)
        {
            if (_controller == null) return;
            var args = ParseJsonOrDefault<OptionsArgs>(json);
            if (json.Contains("\"showGizmos\"")) _controller.SetGizmosVisible(args.showGizmos);
            if (json.Contains("\"showBones\"")) _controller.SetBonesVisible(args.showBones);
            if (json.Contains("\"showUi\"")) _controller.SetUiVisible(args.showUi);
        }

        public void JsPulse(string kind)
        {
            _controller?.TriggerPulse(kind);
        }

        public void JsStepFrames(string countStr)
        {
            if (_controller == null) return;
            int frames = int.TryParse(countStr, out int n) ? Mathf.Clamp(n, 1, 120) : 1;
            _controller.StepFrames(frames);
        }

        public void JsApplyOverride(string json)
        {
            if (_controller == null || string.IsNullOrWhiteSpace(json)) return;
            var ov = ParseJsonOrDefault<StudioLiveOverride>(json);
            ov.EnsureDefaults();
            _controller.ApplyLiveOverride(ov);
        }

        public void JsResetOverride(string _)
        {
            _controller?.ResetLiveOverride();
        }

        public void JsRefreshTelemetry(string _)
        {
            _controller?.RequestNextFrameTelemetry();
        }

        private static T ParseJsonOrDefault<T>(string json) where T : new()
        {
            if (string.IsNullOrWhiteSpace(json)) return new T();
            try
            {
                T parsed = JsonUtility.FromJson<T>(json);
                return parsed != null ? parsed : new T();
            }
            catch
            {
                return new T();
            }
        }
    }
}
