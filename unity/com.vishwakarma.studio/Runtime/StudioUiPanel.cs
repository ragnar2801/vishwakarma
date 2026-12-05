using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UIElements;

namespace Vishwakarma.Studio
{
    /// <summary>
    /// Crisp, theme-independent UI Toolkit studio inspector (<see cref="UIDocument"/> + runtime
    /// <see cref="PanelSettings"/>) providing model/weapon/clip steppers, playback &amp; combat controls,
    /// camera presets, live numeric telemetry, and real-time transform/weapon override nudging.
    /// </summary>
    public sealed class StudioUiPanel : MonoBehaviour
    {
        private StudioController _ctrl;
        private UIDocument _doc;
        private PanelSettings _panelSettings;
        private VisualElement _root;
        private int _lastScreenW;
        private int _lastScreenH;

        private Label _modelValueLabel;
        private Label _weaponValueLabel;
        private Label _clipValueLabel;
        private Label _speedLabel;
        private StudioActionBtn _pauseBtn;
        private StudioActionBtn _adsBtn;
        private StudioActionBtn _fireHoldBtn;
        private StudioActionBtn _gizmoBtn;
        private StudioActionBtn _bonesBtn;
        private readonly Label[] _telLines = new Label[7];
        private VisualElement _statusBox;
        private readonly Label[] _warnLines = new Label[3];
        private Label _ovLineYaw;
        private Label _ovLineWpnPos;
        private Label _ovLineWpnRot;
        private Label _statusToast;

        private readonly Dictionary<StudioAnimState, StudioActionBtn> _stateButtons = new Dictionary<StudioAnimState, StudioActionBtn>();
        private readonly List<string> _modelIds = new List<string>();
        private readonly List<string> _weaponIds = new List<string>();
        private readonly List<string> _clipChoices = new List<string>();

        public void Initialize(StudioController controller)
        {
            _ctrl = controller;

            _doc = gameObject.AddComponent<UIDocument>();
            UIDocument existingDoc = FindAnyObjectByType<UIDocument>();
            if (existingDoc != null && existingDoc != _doc && existingDoc.panelSettings != null)
            {
                _panelSettings = Instantiate(existingDoc.panelSettings);
                _panelSettings.name = "VishwakarmaStudioPanelSettings";
            }
            else
            {
                _panelSettings = ScriptableObject.CreateInstance<PanelSettings>();
            }

            StudioUiStyleHelper.ApplyResponsiveScale(_panelSettings);
            _panelSettings.sortingOrder = 90f;
            _doc.panelSettings = _panelSettings;
            _doc.sortingOrder = 90f;

            BuildUiTree();
            RebuildAssetLists();
        }

        private void Update()
        {
            if (_panelSettings != null && (Screen.width != _lastScreenW || Screen.height != _lastScreenH))
            {
                _lastScreenW = Screen.width;
                _lastScreenH = Screen.height;
                StudioUiStyleHelper.ApplyResponsiveScale(_panelSettings);
            }
        }

        private void OnDestroy() { if (_panelSettings != null) Destroy(_panelSettings); }

        public void SetVisible(bool visible) { if (_root != null) _root.style.display = visible ? DisplayStyle.Flex : DisplayStyle.None; }

        public bool IsPointerOverUi(Vector2 screenPos)
        {
            if (_doc == null || _doc.rootVisualElement == null || _root == null || _root.style.display == DisplayStyle.None)
                return false;
            IPanel panel = _doc.rootVisualElement.panel;
            if (panel == null) return false;
            Vector2 topOrigin = new Vector2(screenPos.x, Screen.height - screenPos.y);
            Vector2 panelPos = RuntimePanelUtils.ScreenToPanel(panel, topOrigin);
            VisualElement picked = panel.Pick(panelPos);
            return picked != null && picked != panel.visualTree && picked != _doc.rootVisualElement && picked != _root;
        }

        public void RebuildAssetLists()
        {
            if (_ctrl == null) return;
            _modelIds.Clear();
            for (int i = 0; i < _ctrl.Models.Count; i++) _modelIds.Add(_ctrl.Models[i].id);

            _weaponIds.Clear();
            _weaponIds.Add(string.Empty);
            for (int i = 0; i < _ctrl.Weapons.Count; i++) _weaponIds.Add(_ctrl.Weapons[i].id);

            SyncControlsFromState();
        }

        public void SyncControlsFromState()
        {
            if (_ctrl == null || _root == null) return;

            if (_ctrl.CurrentSubject != null)
            {
                int mIdx = _modelIds.IndexOf(_ctrl.CurrentSubject.modelId);
                string countTag = mIdx >= 0 ? $"{mIdx + 1}/{_modelIds.Count} " : string.Empty;
                _modelValueLabel.text = countTag + _ctrl.CurrentSubject.modelId;

                string wId = _ctrl.CurrentSubject.weaponId;
                _weaponValueLabel.text = string.IsNullOrEmpty(wId) ? "(No Weapon)" : wId;

                _clipChoices.Clear();
                _clipChoices.Add(string.Empty);
                if (_ctrl.CurrentSubject.availableClips != null) _clipChoices.AddRange(_ctrl.CurrentSubject.availableClips);
                _clipValueLabel.text = string.IsNullOrEmpty(_ctrl.Playback.clipOverrideName)
                    ? "(Auto State)"
                    : _ctrl.Playback.clipOverrideName;
            }

            foreach (var kv in _stateButtons)
            {
                kv.Value.SetAccent(kv.Key == _ctrl.Playback.animState);
            }

            _speedLabel.text = $"{_ctrl.Playback.speedMultiplier:F2}x";
            _pauseBtn.Text = _ctrl.Playback.paused ? "Resume" : "Pause";
            _pauseBtn.SetAccent(_ctrl.Playback.paused, new Color(0.75f, 0.48f, 0.14f, 0.96f));

            _adsBtn.Text = _ctrl.Playback.aimingDownSights ? "ADS: ON" : "ADS: OFF";
            _adsBtn.SetAccent(_ctrl.Playback.aimingDownSights);

            _fireHoldBtn.Text = _ctrl.Playback.firing ? "Fire: ON" : "Fire: OFF";
            _fireHoldBtn.SetAccent(_ctrl.Playback.firing, new Color(0.78f, 0.25f, 0.22f, 0.96f));

            _gizmoBtn.Text = _ctrl.GizmosVisible ? "Grid: ON" : "Grid: OFF";
            _gizmoBtn.SetAccent(_ctrl.GizmosVisible);

            _bonesBtn.Text = _ctrl.BonesVisible ? "Bones: ON" : "Bones: OFF";
            _bonesBtn.SetAccent(_ctrl.BonesVisible);

            if (_ovLineYaw != null && _ctrl.LiveOverride != null)
            {
                StudioLiveOverride ov = _ctrl.LiveOverride;
                _ovLineYaw.text = $"Yaw: {ov.eulerOffset.y:F0}°   PosY: {ov.positionOffset.y:+0.00;-0.00;0.00}m";
                _ovLineWpnPos.text = $"WpnPos: ({ov.weaponOffset.x:F2}, {ov.weaponOffset.y:F2}, {ov.weaponOffset.z:F2})";
                _ovLineWpnRot.text = $"WpnRot: ({ov.weaponEulerOffset.x:F0}°, {ov.weaponEulerOffset.y:F0}°, {ov.weaponEulerOffset.z:F0}°)";
            }
        }

        public void RefreshTelemetryView(StudioTelemetrySnapshot snap)
        {
            if (_telLines[0] == null || snap == null) return;

            string rigText = snap.isHumanoid
                ? "Humanoid + IK"
                : (snap.availableClips != null && snap.availableClips.Length > 0 ? "Legacy Rig" : "Static Prop");
            SetTelLine(0, $"Rig   : {rigText}");
            SetTelLine(1, $"State : {snap.animState} -> {(string.IsNullOrEmpty(snap.activeClip) ? "-" : snap.activeClip)}");
            SetTelLine(2, snap.boundsSize != null ? $"Size  : {snap.boundsSize.x:F2} x {snap.boundsSize.y:F2} x {snap.boundsSize.z:F2} m" : null);
            SetTelLine(3, snap.boundsSize != null ? $"Floor : MinY {snap.feetMinY:+0.000;-0.000;0.000} m" : null);
            SetTelLine(4, snap.isHumanoid ? $"Facing: Toes {snap.toesFacingDot:+0.00;-0.00}  Chest {snap.chestFacingDot:+0.00;-0.00}" : null);
            SetTelLine(5, snap.hasWeaponTelemetry && snap.isHumanoid ? $"Grips : R {snap.rightHandToGripDistM * 100f:F1}cm   L {snap.leftHandToGripDistM * 100f:F1}cm" : null);
            SetTelLine(6, snap.hasWeaponTelemetry ? $"Muzzle: {snap.muzzleAimAngleDeg:F1}° err" : null);

            bool hasWarn = snap.warnings != null && snap.warnings.Count > 0;
            _statusBox.style.backgroundColor = hasWarn ? new Color(0.28f, 0.08f, 0.08f, 0.90f) : new Color(0.06f, 0.22f, 0.14f, 0.90f);
            StudioUiStyleHelper.SetBorder(_statusBox, 1f, hasWarn ? new Color(0.90f, 0.32f, 0.28f, 0.70f) : new Color(0.22f, 0.78f, 0.48f, 0.65f));
            if (hasWarn)
            {
                Color red = new Color(1f, 0.56f, 0.50f, 1f);
                for (int i = 0; i < _warnLines.Length; i++)
                {
                    bool vis = i < snap.warnings.Count;
                    _warnLines[i].style.display = vis ? DisplayStyle.Flex : DisplayStyle.None;
                    if (!vis) continue;
                    _warnLines[i].text = i == 0 ? ("WARN: " + snap.warnings[i]) : ("• " + snap.warnings[i]);
                    _warnLines[i].style.color = red;
                }
            }
            else
            {
                _warnLines[0].text = "PASS · Facing, floor & IK verified";
                _warnLines[0].style.color = new Color(0.45f, 0.96f, 0.64f, 1f);
                _warnLines[0].style.display = DisplayStyle.Flex;
                for (int i = 1; i < _warnLines.Length; i++) _warnLines[i].style.display = DisplayStyle.None;
            }
        }

        private void SetTelLine(int idx, string text)
        {
            Label lbl = _telLines[idx];
            if (lbl == null) return;
            bool show = !string.IsNullOrEmpty(text);
            lbl.style.display = show ? DisplayStyle.Flex : DisplayStyle.None;
            if (show) lbl.text = text;
        }

        private void BuildUiTree()
        {
            VisualElement docRoot = _doc.rootVisualElement;
            docRoot.Clear();
            docRoot.pickingMode = PickingMode.Ignore;
            docRoot.style.flexGrow = 1f;
            docRoot.style.width = Length.Percent(100f);
            docRoot.style.height = Length.Percent(100f);
            StudioUiStyleHelper.ApplyRootFont(docRoot);

            _root = new VisualElement { pickingMode = PickingMode.Ignore };
            _root.style.position = Position.Absolute;
            _root.style.left = 0; _root.style.right = 0; _root.style.top = 0; _root.style.bottom = 0;
            _root.style.width = Length.Percent(100f);
            _root.style.height = Length.Percent(100f);
            _root.style.flexDirection = FlexDirection.Column;
            StudioUiStyleHelper.ApplyRootFont(_root);
            docRoot.Add(_root);

            BuildTopBar();

            var bodyRow = new VisualElement { pickingMode = PickingMode.Ignore };
            bodyRow.style.flexGrow = 1;
            bodyRow.style.flexDirection = FlexDirection.Row;
            bodyRow.style.justifyContent = Justify.SpaceBetween;
            bodyRow.style.alignItems = Align.FlexStart;
            StudioUiStyleHelper.SetPadding(bodyRow, 10f, 12f);
            _root.Add(bodyRow);

            BuildLeftPlaybackPanel(bodyRow);
            BuildRightDiagnosticsPanel(bodyRow);
        }

        private void BuildTopBar()
        {
            VisualElement bar = StudioUiStyleHelper.MakePanel(FlexDirection.Column);
            bar.style.height = 64f; bar.style.minHeight = 64f;
            bar.style.paddingLeft = 12; bar.style.paddingRight = 12;
            bar.style.paddingTop = 6; bar.style.paddingBottom = 6;
            bar.style.borderBottomWidth = 1.5f;
            bar.style.borderBottomColor = new Color(0.95f, 0.72f, 0.22f, 0.55f);
            _root.Add(bar);

            VisualElement row1 = StudioUiStyleHelper.MakeRow(0f, 24f);
            row1.style.justifyContent = Justify.SpaceBetween;
            bar.Add(row1);

            VisualElement leftCluster = StudioUiStyleHelper.MakeRow(0f, 24f);
            Label title = StudioUiStyleHelper.MakeLabel("MODEL STUDIO", 13, StudioUiStyleHelper.Gold, bold: true);
            title.style.marginRight = 10;
            leftCluster.Add(title);
            StudioUiStyleHelper.AddStepper(leftCluster, "Model", 210f, 26f, () => StepModel(-1), () => StepModel(1), out _modelValueLabel);

            Label wLbl = StudioUiStyleHelper.MakeLabel("WPN", 10, StudioUiStyleHelper.TextMuted, bold: true);
            wLbl.style.marginLeft = 8; wLbl.style.marginRight = 4;
            leftCluster.Add(wLbl);
            StudioUiStyleHelper.AddStepper(leftCluster, "(No Weapon)", 172f, 24f, () => StepWeapon(-1), () => StepWeapon(1), out _weaponValueLabel, lastMarginRight: 0f);
            row1.Add(leftCluster);

            VisualElement rightCluster = StudioUiStyleHelper.MakeRow(0f, 24f);
            _gizmoBtn = StudioUiStyleHelper.MakeBtn("Grid: ON", () => _ctrl.SetGizmosVisible(!_ctrl.GizmosVisible), 82f);
            _bonesBtn = StudioUiStyleHelper.MakeBtn("Bones: OFF", () => _ctrl.SetBonesVisible(!_ctrl.BonesVisible), 88f);
            rightCluster.Add(_gizmoBtn.Root);
            rightCluster.Add(_bonesBtn.Root);
            rightCluster.Add(StudioUiStyleHelper.MakeBtn("Close [F9]", () => _ctrl.CloseStudio(), 84f, new Color(0.62f, 0.18f, 0.18f, 0.95f), marginRight: 0f).Root);
            row1.Add(rightCluster);

            VisualElement row2 = StudioUiStyleHelper.MakeRow(4f, 24f);
            Label camLbl = StudioUiStyleHelper.MakeLabel("CAMERA", 10, StudioUiStyleHelper.TextMuted, bold: true);
            camLbl.style.marginRight = 8;
            row2.Add(camLbl);
            string[] presets = { "Front", "3/4", "Right", "Back", "Weapon", "TPS" };
            string[] keys = { "front", "threequarter", "right", "back", "weapon", "tps" };
            float[] widths = { 56f, 46f, 56f, 54f, 68f, 48f };
            for (int i = 0; i < presets.Length; i++)
            {
                string key = keys[i];
                row2.Add(StudioUiStyleHelper.MakeBtn(presets[i], () => _ctrl.ApplyCameraPreset(key), widths[i]).Root);
            }
            Label hintLbl = StudioUiStyleHelper.MakeLabel("LMB/RMB Orbit · MMB Pan · Wheel Zoom", 10, StudioUiStyleHelper.TextMuted);
            hintLbl.style.marginLeft = 14;
            row2.Add(hintLbl);
            bar.Add(row2);
        }

        private void BuildLeftPlaybackPanel(VisualElement parent)
        {
            VisualElement col = StudioUiStyleHelper.MakePanel(FlexDirection.Column, rounded: true);
            col.style.width = 232f;
            parent.Add(col);
            col.Add(StudioUiStyleHelper.MakeLineLabel("ANIMATION & COMBAT", 11, StudioUiStyleHelper.Gold, bold: true, height: 16f));

            StudioAnimState[] states = (StudioAnimState[])Enum.GetValues(typeof(StudioAnimState));
            for (int i = 0; i < states.Length; i += 2)
            {
                VisualElement sRow = StudioUiStyleHelper.MakeRow(i == 0 ? 6f : 4f, 24f);
                StudioAnimState s0 = states[i];
                StudioActionBtn b0 = StudioUiStyleHelper.MakeBtn(s0.ToString(), () => SelectAnimState(s0), 102f, marginRight: 6f);
                _stateButtons[s0] = b0; sRow.Add(b0.Root);
                if (i + 1 < states.Length)
                {
                    StudioAnimState s1 = states[i + 1];
                    StudioActionBtn b1 = StudioUiStyleHelper.MakeBtn(s1.ToString(), () => SelectAnimState(s1), 102f, marginRight: 0f);
                    _stateButtons[s1] = b1; sRow.Add(b1.Root);
                }
                col.Add(sRow);
            }

            col.Add(StudioUiStyleHelper.MakeDivider());
            col.Add(StudioUiStyleHelper.MakeLineLabel("CLIP OVERRIDE", 10, StudioUiStyleHelper.TextMuted, bold: true, height: 15f));

            VisualElement clipRow = StudioUiStyleHelper.MakeRow(4f, 24f);
            StudioUiStyleHelper.AddStepper(clipRow, "(Auto State)", 150f, 26f, () => StepClip(-1), () => StepClip(1), out _clipValueLabel, lastMarginRight: 0f);
            col.Add(clipRow);

            VisualElement spdRow = StudioUiStyleHelper.MakeRow(5f, 24f);
            Label spdHdr = StudioUiStyleHelper.MakeLabel("SPD", 10, StudioUiStyleHelper.TextMuted, bold: true);
            spdHdr.style.width = 30f; spdHdr.style.marginRight = 4f;
            spdRow.Add(spdHdr);
            StudioUiStyleHelper.AddStepper(spdRow, "1.00x", 66f, 26f, () => AdjustSpeed(-0.25f), () => AdjustSpeed(0.25f), out _speedLabel, "-", "+");
            spdRow.Add(StudioUiStyleHelper.MakeBtn("1x", () => SetSpeed(1f), 46f, marginRight: 0f).Root);
            col.Add(spdRow);

            col.Add(StudioUiStyleHelper.MakeDivider());

            VisualElement row1 = StudioUiStyleHelper.MakeRow(2f, 24f);
            _pauseBtn = StudioUiStyleHelper.MakeBtn("Pause", () => { _ctrl.Playback.paused = !_ctrl.Playback.paused; _ctrl.RefreshUiAndTelemetry(); }, 102f, marginRight: 6f);
            row1.Add(_pauseBtn.Root);
            row1.Add(StudioUiStyleHelper.MakeBtn("Step +1f", () => _ctrl.StepFrames(1), 102f, marginRight: 0f).Root);
            col.Add(row1);

            VisualElement row2 = StudioUiStyleHelper.MakeRow(4f, 24f);
            _adsBtn = StudioUiStyleHelper.MakeBtn("ADS: OFF", () => { _ctrl.Playback.aimingDownSights = !_ctrl.Playback.aimingDownSights; _ctrl.RefreshUiAndTelemetry(); }, 102f, marginRight: 6f);
            _fireHoldBtn = StudioUiStyleHelper.MakeBtn("Fire: OFF", () => { _ctrl.Playback.firing = !_ctrl.Playback.firing; _ctrl.RefreshUiAndTelemetry(); }, 102f, marginRight: 0f);
            row2.Add(_adsBtn.Root); row2.Add(_fireHoldBtn.Root);
            col.Add(row2);

            col.Add(StudioUiStyleHelper.MakeButtonRow(4f, 4f,
                ("Recoil", 67f, () => _ctrl.TriggerPulse("fire")),
                ("Hit", 68f, () => _ctrl.TriggerPulse("hit")),
                ("Reload", 67f, () => _ctrl.TriggerPulse("reload"))));
        }

        private void BuildRightDiagnosticsPanel(VisualElement parent)
        {
            VisualElement col = StudioUiStyleHelper.MakePanel(FlexDirection.Column, rounded: true);
            col.style.width = 276f;
            parent.Add(col);
            col.Add(StudioUiStyleHelper.MakeLineLabel("LIVE DIAGNOSTICS", 11, StudioUiStyleHelper.Gold, bold: true, height: 16f));

            VisualElement telBox = StudioUiStyleHelper.MakeColumn(4f);
            for (int i = 0; i < _telLines.Length; i++)
            {
                _telLines[i] = StudioUiStyleHelper.MakeLineLabel(i == 0 ? "Waiting for model..." : string.Empty, 11, StudioUiStyleHelper.TextBright, mono: true, height: 16f);
                if (i > 0) _telLines[i].style.display = DisplayStyle.None;
                telBox.Add(_telLines[i]);
            }
            col.Add(telBox);

            _statusBox = StudioUiStyleHelper.MakeColumn(6f);
            StudioUiStyleHelper.SetPadding(_statusBox, 5f, 7f);
            StudioUiStyleHelper.SetRadius(_statusBox, 4f);
            for (int i = 0; i < _warnLines.Length; i++)
            {
                _warnLines[i] = StudioUiStyleHelper.MakeLineLabel(i == 0 ? "PASS" : string.Empty, 10, new Color(0.45f, 0.96f, 0.64f, 1f), bold: true, height: 15f);
                if (i > 0) _warnLines[i].style.display = DisplayStyle.None;
                _statusBox.Add(_warnLines[i]);
            }
            col.Add(_statusBox);

            col.Add(StudioUiStyleHelper.MakeDivider());
            col.Add(StudioUiStyleHelper.MakeLineLabel("LIVE OVERRIDE TWEAKER", 11, StudioUiStyleHelper.Gold, bold: true, height: 16f));

            _ovLineYaw = StudioUiStyleHelper.MakeLineLabel(string.Empty, 10, StudioUiStyleHelper.TextSoft, mono: true, height: 15f);
            _ovLineYaw.style.marginTop = 4f;
            _ovLineWpnPos = StudioUiStyleHelper.MakeLineLabel(string.Empty, 10, StudioUiStyleHelper.TextSoft, mono: true, height: 15f);
            _ovLineWpnPos.style.marginTop = 1f;
            _ovLineWpnRot = StudioUiStyleHelper.MakeLineLabel(string.Empty, 10, StudioUiStyleHelper.TextSoft, mono: true, height: 15f);
            _ovLineWpnRot.style.marginTop = 1f;
            col.Add(_ovLineYaw); col.Add(_ovLineWpnPos); col.Add(_ovLineWpnRot);

            col.Add(StudioUiStyleHelper.MakeButtonRow(6f, 4f,
                ("Yaw 0°", 62f, () => SetRootYaw(0f)), ("90°", 60f, () => SetRootYaw(90f)),
                ("180°", 60f, () => SetRootYaw(180f)), ("-90°", 60f, () => SetRootYaw(-90f))));
            col.Add(StudioUiStyleHelper.MakeButtonRow(4f, 3f,
                ("X-", 48f, () => NudgeWeaponPos(new Vector3(-0.01f, 0f, 0f))),
                ("X+", 48f, () => NudgeWeaponPos(new Vector3(0.01f, 0f, 0f))),
                ("Y-", 48f, () => NudgeWeaponPos(new Vector3(0f, -0.01f, 0f))),
                ("Y+", 48f, () => NudgeWeaponPos(new Vector3(0f, 0.01f, 0f))),
                ("Z+", 50f, () => NudgeWeaponPos(new Vector3(0f, 0f, 0.01f)))));
            col.Add(StudioUiStyleHelper.MakeButtonRow(4f, 4f,
                ("P-10", 61f, () => NudgeWeaponEuler(new Vector3(-10f, 0f, 0f))),
                ("P+10", 61f, () => NudgeWeaponEuler(new Vector3(10f, 0f, 0f))),
                ("Y+90", 60f, () => NudgeWeaponEuler(new Vector3(0f, 90f, 0f))),
                ("R+90", 60f, () => NudgeWeaponEuler(new Vector3(0f, 0f, 90f)))));
            col.Add(StudioUiStyleHelper.MakeButtonRow(6f, 6f,
                ("Copy JSON", 124f, CopyOverrideJson), ("Reset", 124f, () => _ctrl.ResetLiveOverride())));

            _statusToast = StudioUiStyleHelper.MakeLineLabel("Ready · Export override JSON anytime", 10, StudioUiStyleHelper.TextMuted, height: 15f);
            _statusToast.style.marginTop = 5f;
            col.Add(_statusToast);
        }

        private void SelectAnimState(StudioAnimState st) { _ctrl.Playback.animState = st; _ctrl.Playback.clipOverrideName = string.Empty; _ctrl.RefreshUiAndTelemetry(); }
        private void StepModel(int delta) => _ctrl.LoadModel(CycleChoice(_modelIds, _ctrl.CurrentSubject?.modelId, delta));
        private void StepWeapon(int delta) => _ctrl.EquipWeapon(CycleChoice(_weaponIds, _ctrl.CurrentSubject?.weaponId ?? string.Empty, delta));
        private void StepClip(int delta) { if (_clipChoices.Count == 0) return; _ctrl.Playback.clipOverrideName = CycleChoice(_clipChoices, _ctrl.Playback.clipOverrideName ?? string.Empty, delta); _ctrl.RefreshUiAndTelemetry(); }

        private static string CycleChoice(List<string> items, string current, int delta)
        {
            if (items == null || items.Count == 0) return string.Empty;
            int idx = string.IsNullOrEmpty(current) ? items.IndexOf(string.Empty) : items.IndexOf(current);
            if (idx < 0) idx = 0;
            return items[(idx + delta + items.Count) % items.Count];
        }

        private void AdjustSpeed(float delta) => SetSpeed(Mathf.Clamp(_ctrl.Playback.speedMultiplier + delta, 0f, 2f));
        private void SetSpeed(float value) { _ctrl.Playback.speedMultiplier = Mathf.Clamp(value, 0f, 2f); _ctrl.RefreshUiAndTelemetry(); }
        private void SetRootYaw(float yaw) { StudioLiveOverride ov = _ctrl.LiveOverride; ov.eulerOffset.y = yaw; _ctrl.ApplyLiveOverride(ov); }
        private void NudgeWeaponPos(Vector3 d) { StudioLiveOverride ov = _ctrl.LiveOverride; ov.hasWeaponOverrides = true; ov.weaponOffset += d; _ctrl.ApplyLiveOverride(ov); }
        private void NudgeWeaponEuler(Vector3 d) { StudioLiveOverride ov = _ctrl.LiveOverride; ov.hasWeaponOverrides = true; ov.weaponEulerOffset += d; _ctrl.ApplyLiveOverride(ov); }

        private void CopyOverrideJson()
        {
            GUIUtility.systemCopyBuffer = _ctrl.ExportCurrentOverrideJson();
            if (_statusToast != null) _statusToast.text = "Copied override JSON to clipboard!";
        }
    }
}
