using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.Rendering;

namespace Vishwakarma.Studio
{
    /// <summary>
    /// Root runtime controller for the Vishwakarma Model &amp; Animation Studio.
    /// Hosts an isolated 3-point lit turntable stage, drives any <see cref="IStudioAssetProvider"/>,
    /// renders 3D debug gizmos, collects live numeric telemetry after IK evaluation, hosts the UI Toolkit inspector,
    /// and exposes the WebGL <c>window.ModelStudio</c> bridge.
    /// </summary>
    [DefaultExecutionOrder(200)]
    public sealed class StudioController : MonoBehaviour
    {
        public static StudioController Instance { get; private set; }

        public const string HostObjectName = "VishwakarmaStudioHost";
        private static readonly Vector3 StageWorldAnchor = new Vector3(0f, -240f, 0f);

        private IStudioAssetProvider _provider;
        private Transform _stageRoot;
        private Transform _subjectAnchor;
        private StudioGizmoRenderer _gizmos;
        private StudioUiPanel _uiPanel;
        private StudioWebBridge _webBridge;

        private readonly List<StudioAssetInfo> _models = new List<StudioAssetInfo>();
        private readonly List<StudioAssetInfo> _weapons = new List<StudioAssetInfo>();

        private StudioSpawnedSubject _subject;
        private StudioLiveOverride _liveOverride = new StudioLiveOverride();
        private StudioTelemetrySnapshot _lastTelemetry;
        private float _telemetryRefreshAccum;
        private int _pendingStepFrames;
        private bool _uiVisible = true;
        private bool _pendingStartupQuery;
        private bool _forceTelemetryNextLateUpdate;

        public bool IsOpen { get; private set; }
        public IStudioAssetProvider Provider => _provider;
        public IReadOnlyList<StudioAssetInfo> Models => _models;
        public IReadOnlyList<StudioAssetInfo> Weapons => _weapons;
        public StudioSpawnedSubject CurrentSubject => _subject;
        public StudioPlaybackState Playback { get; } = new StudioPlaybackState();
        public StudioOrbitCamera OrbitCamera { get; } = new StudioOrbitCamera();
        public StudioLiveOverride LiveOverride => _liveOverride;
        public StudioTelemetrySnapshot LastTelemetry => _lastTelemetry;
        public Vector3 StageOriginPosition => _subjectAnchor != null ? _subjectAnchor.position : StageWorldAnchor;
        public bool GizmosVisible => _gizmos != null && _gizmos.Visible;
        public bool BonesVisible => _gizmos != null && _gizmos.ShowBones;

        public static StudioController EnsureInstance(IStudioAssetProvider provider)
        {
            if (Instance == null)
            {
                var go = new GameObject(HostObjectName);
                DontDestroyOnLoad(go);
                Instance = go.AddComponent<StudioController>();
                Instance.InitializeInternal();
            }
            if (provider != null)
            {
                Instance.SetProvider(provider);
            }
            return Instance;
        }

        private void InitializeInternal()
        {
            var stageGo = new GameObject("StudioStageRoot");
            stageGo.transform.SetParent(transform, false);
            stageGo.transform.position = StageWorldAnchor;
            _stageRoot = stageGo.transform;

            var anchorGo = new GameObject("SubjectAnchor");
            anchorGo.transform.SetParent(_stageRoot, false);
            _subjectAnchor = anchorGo.transform;

            BuildStudioStageEnvironment();

            var gizmoGo = new GameObject("StudioGizmoRenderer");
            _gizmos = gizmoGo.AddComponent<StudioGizmoRenderer>();
            _gizmos.Initialize(_stageRoot);

            _uiPanel = gameObject.AddComponent<StudioUiPanel>();
            _uiPanel.Initialize(this);

            _webBridge = gameObject.AddComponent<StudioWebBridge>();
            _webBridge.Initialize(this);

            _stageRoot.gameObject.SetActive(false);
            _uiPanel.SetVisible(false);
        }

        private void BuildStudioStageEnvironment()
        {
            GameObject floor = GameObject.CreatePrimitive(PrimitiveType.Cylinder);
            floor.name = "StudioTurntableFloor";
            floor.transform.SetParent(_stageRoot, false);
            floor.transform.localPosition = new Vector3(0f, -0.04f, 0f);
            floor.transform.localScale = new Vector3(8.7f, 0.04f, 8.7f);
            Collider col = floor.GetComponent<Collider>();
            if (col != null) Destroy(col);

            MeshRenderer mr = floor.GetComponent<MeshRenderer>();
            if (mr != null)
            {
                Shader lit = Shader.Find("Universal Render Pipeline/Lit") ?? Shader.Find("Standard");
                var mat = new Material(lit) { hideFlags = HideFlags.DontSave };
                if (mat.HasProperty("_BaseColor")) mat.SetColor("_BaseColor", new Color(0.11f, 0.14f, 0.19f, 1f));
                if (mat.HasProperty("_Smoothness")) mat.SetFloat("_Smoothness", 0.22f);
                mr.sharedMaterial = mat;
                mr.shadowCastingMode = ShadowCastingMode.Off;
            }

            CreateStudioLight("StudioKeyLight", new Vector3(38f, -32f, 0f), new Color(1f, 0.96f, 0.90f), 1.65f, LightShadows.Soft);
            CreateStudioLight("StudioFillLight", new Vector3(22f, 125f, 0f), new Color(0.68f, 0.80f, 1f), 0.75f, LightShadows.None);
            CreateStudioLight("StudioRimLight", new Vector3(18f, 205f, 0f), new Color(1f, 0.88f, 0.72f), 0.58f, LightShadows.None);
        }

        private void CreateStudioLight(string lightName, Vector3 euler, Color color, float intensity, LightShadows shadows)
        {
            var go = new GameObject(lightName);
            go.transform.SetParent(_stageRoot, false);
            go.transform.localRotation = Quaternion.Euler(euler);
            var light = go.AddComponent<Light>();
            light.type = LightType.Directional;
            light.color = color;
            light.intensity = intensity;
            light.shadows = shadows;
        }

        public void SetProvider(IStudioAssetProvider provider)
        {
            _provider = provider;
            _models.Clear();
            _weapons.Clear();
            if (_provider != null)
            {
                IReadOnlyList<StudioAssetInfo> m = _provider.GetModels();
                if (m != null) _models.AddRange(m);
                IReadOnlyList<StudioAssetInfo> w = _provider.GetWeapons();
                if (w != null) _weapons.AddRange(w);
            }
            _webBridge?.PushAssets(_models, _weapons);
            _uiPanel?.RebuildAssetLists();
        }

        public void QueueStartupQueryCheck() => _pendingStartupQuery = true;

        private void Start()
        {
            if (_pendingStartupQuery)
            {
                _pendingStartupQuery = false;
                TryHandleStartupQuery();
            }
        }

        public void TryHandleStartupQuery()
        {
            Dictionary<string, string> q = StudioWebBridge.ReadStartupQueryParams();
            if (!q.TryGetValue("studio", out string flag) || flag == "0" || flag.Equals("false", StringComparison.OrdinalIgnoreCase))
            {
                return;
            }

            q.TryGetValue("model", out string modelId);
            q.TryGetValue("weapon", out string weaponId);
            OpenStudio(modelId, weaponId);

            if (q.TryGetValue("state", out string st) && Enum.TryParse(st, true, out StudioAnimState parsedState)) Playback.animState = parsedState;
            if (q.TryGetValue("ads", out string adsStr) && IsTruthy(adsStr)) Playback.aimingDownSights = true;
            if (q.TryGetValue("preset", out string preset)) ApplyCameraPreset(preset);
            if (q.TryGetValue("ui", out string uiStr) && !IsTruthy(uiStr)) SetUiVisible(false);
            if (q.TryGetValue("gizmos", out string gzStr) && !IsTruthy(gzStr)) SetGizmosVisible(false);
            if (q.TryGetValue("bones", out string bnStr) && IsTruthy(bnStr)) SetBonesVisible(true);
            RefreshUiAndTelemetry();
        }

        private static bool IsTruthy(string v) => v != "0" && !string.Equals(v, "false", StringComparison.OrdinalIgnoreCase);

        public void OpenStudio(string initialModelId = null, string initialWeaponId = null)
        {
            if (_provider == null)
            {
                Debug.LogWarning("[VishwakarmaStudio] Cannot open Studio: no IStudioAssetProvider registered.");
                return;
            }

            if (!IsOpen)
            {
                IsOpen = true;
                Time.timeScale = 1f;
                OrbitCamera.CaptureOriginalCamera(Camera.main);
                _provider.OnStudioVisibilityChanged(true);
                _stageRoot.gameObject.SetActive(true);
                _uiPanel.SetVisible(_uiVisible);
                _webBridge?.PushOpenState(true);
            }

            string targetModel = !string.IsNullOrEmpty(initialModelId)
                ? initialModelId
                : (_subject != null && !string.IsNullOrEmpty(_subject.modelId)
                    ? _subject.modelId
                    : (_models.Count > 0 ? _models[0].id : string.Empty));
            if (!string.IsNullOrEmpty(targetModel)) LoadModel(targetModel, initialWeaponId);
        }

        public void CloseStudio()
        {
            if (!IsOpen) return;
            IsOpen = false;
            ClearCurrentSubject();
            _stageRoot.gameObject.SetActive(false);
            _uiPanel.SetVisible(false);
            OrbitCamera.RestoreOriginalCamera(Camera.main);
            _provider?.OnStudioVisibilityChanged(false);
            _webBridge?.PushOpenState(false);
        }

        public void ToggleStudio() { if (IsOpen) CloseStudio(); else OpenStudio(); }

        public void LoadModel(string modelId, string weaponId = null)
        {
            if (_provider == null || string.IsNullOrEmpty(modelId)) return;

            ClearCurrentSubject();

            if (weaponId == null)
            {
                StudioAssetInfo info = FindModelInfo(modelId);
                if (info != null && info.supportsWeapons)
                {
                    weaponId = info.defaultWeaponId;
                }
            }

            _subject = _provider.SpawnModel(modelId, weaponId, _subjectAnchor);
            _liveOverride = _provider.CaptureCurrentOverride(_subject) ?? new StudioLiveOverride { modelId = modelId, weaponId = weaponId ?? string.Empty };
            _liveOverride.EnsureDefaults();

            Bounds lb = ComputeSubjectLocalBounds();
            Playback.worldAimPoint = StageOriginPosition + new Vector3(0f, Mathf.Max(0.45f, lb.min.y + lb.size.y * 0.70f), 6.0f);
            Playback.clipOverrideName = string.Empty;
            Playback.elapsedTime = 0f;

            // Tick once immediately so Humanoid / HoverPivot pose settles before initial framing & telemetry
            _provider.TickSubject(_subject, Playback, 0.016f);

            ApplyCameraPreset("threequarter");
            RefreshUiAndTelemetry();
        }

        public void EquipWeapon(string weaponId)
        {
            if (_provider == null || _subject == null) return;
            _provider.EquipWeapon(_subject, weaponId);
            _liveOverride = _provider.CaptureCurrentOverride(_subject) ?? _liveOverride;
            _liveOverride.weaponId = weaponId ?? string.Empty;
            RefreshUiAndTelemetry();
        }

        public void ApplyLiveOverride(StudioLiveOverride ov)
        {
            if (_provider == null || _subject == null || ov == null) return;
            ov.EnsureDefaults();
            _liveOverride = ov;
            _provider.ApplyLiveOverride(_subject, _liveOverride);
            RefreshUiAndTelemetry();
        }

        public void ResetLiveOverride()
        {
            if (_subject == null) return;
            LoadModel(_subject.modelId, _subject.weaponId);
        }

        public string ExportCurrentOverrideJson()
        {
            if (_provider == null || _subject == null) return "{}";
            string json = _provider.ExportOverrideJson(_subject, _liveOverride) ?? "{}";
            _webBridge?.PushExportedOverrideJson(json);
            return json;
        }

        public void ApplyCameraPreset(string preset)
        {
            OrbitCamera.ApplyPreset(preset, ComputeSubjectLocalBounds());
            OrbitCamera.ApplyToCamera(Camera.main, StageOriginPosition);
        }

        public void SetGizmosVisible(bool visible)
        {
            if (_gizmos != null) _gizmos.Visible = visible;
            _uiPanel?.SyncControlsFromState();
        }

        public void SetBonesVisible(bool visible)
        {
            if (_gizmos != null) _gizmos.ShowBones = visible;
            _uiPanel?.SyncControlsFromState();
        }

        public void SetUiVisible(bool visible)
        {
            _uiVisible = visible;
            if (IsOpen && _uiPanel != null) _uiPanel.SetVisible(visible);
        }

        public void TriggerPulse(string kind)
        {
            string k = (kind ?? string.Empty).Trim().ToLowerInvariant();
            if (k == "hit") Playback.hitPulse = true;
            else if (k == "reload") Playback.reloadPulse = true;
            else Playback.firePulse = true;
        }

        public void StepFrames(int frames)
        {
            Playback.paused = true;
            _pendingStepFrames += Mathf.Max(1, frames);
        }

        public void RequestNextFrameTelemetry() => _forceTelemetryNextLateUpdate = true;

        public void RefreshUiAndTelemetry()
        {
            if (_subject != null && _subject.root != null && _subject.isHumanoid)
                _subject.root.BroadcastMessage("ForceSolveImmediate", SendMessageOptions.DontRequireReceiver);
            _forceTelemetryNextLateUpdate = true;
            _lastTelemetry = StudioTelemetryCollector.Collect(_subject, Playback, _subjectAnchor);
            _webBridge?.PushTelemetry(_lastTelemetry);
            _webBridge?.PushExportedOverrideJson(_provider != null && _subject != null
                ? _provider.ExportOverrideJson(_subject, _liveOverride)
                : string.Empty);
            _uiPanel?.SyncControlsFromState();
            _uiPanel?.RefreshTelemetryView(_lastTelemetry);
        }

        private void Update()
        {
            Keyboard kb = Keyboard.current;
            if (kb != null)
            {
                if (kb.f9Key.wasPressedThisFrame)
                {
                    ToggleStudio();
                    return;
                }
                if (IsOpen && kb.escapeKey.wasPressedThisFrame)
                {
                    CloseStudio();
                    return;
                }
            }

            if (!IsOpen || _provider == null) return;

            float dt = Mathf.Min(Time.unscaledDeltaTime, 0.05f);
            float animDt = 0f;
            if (_pendingStepFrames > 0)
            {
                animDt = (1f / 30f) * Playback.speedMultiplier;
                _pendingStepFrames--;
            }
            else if (!Playback.paused)
            {
                animDt = dt * Playback.speedMultiplier;
            }

            if (_subject != null)
            {
                Playback.elapsedTime += animDt;
                _provider.TickSubject(_subject, Playback, animDt);
                Playback.firePulse = false;
                Playback.hitPulse = false;
                Playback.reloadPulse = false;
            }
        }

        private void LateUpdate()
        {
            if (!IsOpen) return;

            OrbitCamera.Tick(Camera.main, StageOriginPosition, pos => _uiPanel != null && _uiPanel.IsPointerOverUi(pos));
            _gizmos?.RenderFrame(_subject, Playback, _subjectAnchor);

            _telemetryRefreshAccum += Time.unscaledDeltaTime;
            if (_forceTelemetryNextLateUpdate || _telemetryRefreshAccum >= 0.12f)
            {
                _forceTelemetryNextLateUpdate = false;
                _telemetryRefreshAccum = 0f;
                _lastTelemetry = StudioTelemetryCollector.Collect(_subject, Playback, _subjectAnchor);
                _webBridge?.PushTelemetry(_lastTelemetry);
                _uiPanel?.RefreshTelemetryView(_lastTelemetry);
            }
        }

        private void ClearCurrentSubject()
        {
            if (_subject != null && _subject.root != null) Destroy(_subject.root);
            _subject = null;
        }

        private StudioAssetInfo FindModelInfo(string modelId)
        {
            for (int i = 0; i < _models.Count; i++)
            {
                if (string.Equals(_models[i].id, modelId, StringComparison.OrdinalIgnoreCase)) return _models[i];
            }
            return null;
        }

        private Bounds ComputeSubjectLocalBounds()
        {
            if (_subject == null || _subject.root == null)
            {
                return new Bounds(new Vector3(0f, 0.45f, 0f), new Vector3(0.5f, 0.9f, 0.5f));
            }
            Renderer[] rs = _subject.root.GetComponentsInChildren<Renderer>(true);
            bool has = false;
            Bounds wb = default;
            for (int i = 0; i < rs.Length; i++)
            {
                if (rs[i] == null || rs[i] is LineRenderer || rs[i] is ParticleSystemRenderer) continue;
                if (!has) { wb = rs[i].bounds; has = true; }
                else wb.Encapsulate(rs[i].bounds);
            }
            if (!has || wb.size.sqrMagnitude < 0.001f)
            {
                return new Bounds(new Vector3(0f, 0.45f, 0f), new Vector3(0.5f, 0.9f, 0.5f));
            }
            return new Bounds(wb.center - StageOriginPosition, wb.size);
        }

        private void OnDestroy()
        {
            if (Instance == this) Instance = null;
        }
    }
}
