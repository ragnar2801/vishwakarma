using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;

namespace Vishwakarma.Studio
{
    /// <summary>
    /// URP &amp; WebGL-safe runtime 3D gizmo renderer:
    /// uses a 1px <see cref="MeshTopology.Lines"/> circular floor grid (zero thick billboard ribbons)
    /// plus per-color unlit directional rays, grip/muzzle markers, and an optional skeleton bone overlay.
    /// </summary>
    public sealed class StudioGizmoRenderer : MonoBehaviour
    {
        private readonly List<LineRenderer> _lines = new List<LineRenderer>();
        private readonly Dictionary<string, MeshRenderer> _markers = new Dictionary<string, MeshRenderer>();
        private readonly Dictionary<Color32, Material> _colorMats = new Dictionary<Color32, Material>();

        private Transform _gridRoot;
        private Transform _dynamicRoot;
        private Material _gridMeshMat;
        private Mesh _gridMesh;
        private Mesh _sphereMesh;
        private Shader _unlitShader;
        private bool _visible = true;

        public bool ShowBones { get; set; }

        public bool Visible
        {
            get => _visible;
            set
            {
                _visible = value;
                if (_gridRoot != null) _gridRoot.gameObject.SetActive(value);
                if (_dynamicRoot != null) _dynamicRoot.gameObject.SetActive(value);
            }
        }

        public void Initialize(Transform parent)
        {
            transform.SetParent(parent, false);
            _unlitShader = Shader.Find("Universal Render Pipeline/Unlit") ?? Shader.Find("Unlit/Color") ?? Shader.Find("Sprites/Default");

            GameObject tempSphere = GameObject.CreatePrimitive(PrimitiveType.Sphere);
            _sphereMesh = tempSphere.GetComponent<MeshFilter>().sharedMesh;
            Destroy(tempSphere);

            var gridGo = new GameObject("StudioFloorGrid");
            gridGo.transform.SetParent(transform, false);
            _gridRoot = gridGo.transform;

            var dynGo = new GameObject("StudioDynamicGizmos");
            dynGo.transform.SetParent(transform, false);
            _dynamicRoot = dynGo.transform;

            BuildCircularWireFloorGrid();
        }

        private void OnDestroy()
        {
            if (_gridMesh != null) Destroy(_gridMesh);
            if (_gridMeshMat != null) Destroy(_gridMeshMat);
            foreach (var kv in _colorMats)
            {
                if (kv.Value != null) Destroy(kv.Value);
            }
            _colorMats.Clear();
            foreach (var kv in _markers)
            {
                if (kv.Value != null) _markers[kv.Key] = null;
            }
            _markers.Clear();
        }

        private void BuildCircularWireFloorGrid()
        {
            const float radius = 4.25f;
            const float step = 0.5f;
            const float y = 0.004f;

            var verts = new List<Vector3>(256);
            var cols = new List<Color>(256);
            var indices = new List<int>(256);

            Color minorCol = new Color(0.28f, 0.38f, 0.52f, 0.42f);
            Color majorCol = new Color(0.42f, 0.56f, 0.74f, 0.68f);

            int steps = Mathf.FloorToInt(radius / step);
            for (int i = -steps; i <= steps; i++)
            {
                float d = i * step;
                float chord = Mathf.Sqrt(Mathf.Max(0f, radius * radius - d * d));
                if (chord < 0.05f) continue;
                Color c = (i % 2 == 0) ? majorCol : minorCol;
                AddWireSegment(verts, cols, indices, new Vector3(-chord, y, d), new Vector3(chord, y, d), c);
                AddWireSegment(verts, cols, indices, new Vector3(d, y, -chord), new Vector3(d, y, chord), c);
            }

            // Crisp perimeter ring on turntable
            const int ringSegs = 64;
            Color ringCol = new Color(0.55f, 0.72f, 0.92f, 0.75f);
            for (int s = 0; s < ringSegs; s++)
            {
                float a0 = (s / (float)ringSegs) * Mathf.PI * 2f;
                float a1 = ((s + 1) / (float)ringSegs) * Mathf.PI * 2f;
                AddWireSegment(verts, cols, indices,
                    new Vector3(Mathf.Cos(a0) * radius, y, Mathf.Sin(a0) * radius),
                    new Vector3(Mathf.Cos(a1) * radius, y, Mathf.Sin(a1) * radius),
                    ringCol);
            }

            // Floor +X (coral) and +Z forward (cyan) axis ticks
            Color xCol = new Color(0.95f, 0.34f, 0.34f, 0.95f);
            Color zCol = new Color(0.20f, 0.86f, 1.0f, 0.95f);
            AddWireSegment(verts, cols, indices, new Vector3(0f, y + 0.002f, 0f), new Vector3(0.85f, y + 0.002f, 0f), xCol);
            AddWireSegment(verts, cols, indices, new Vector3(0f, y + 0.002f, 0f), new Vector3(0f, y + 0.002f, 1.15f), zCol);
            AddWireSegment(verts, cols, indices, new Vector3(0f, y + 0.002f, 1.15f), new Vector3(-0.09f, y + 0.002f, 0.98f), zCol);
            AddWireSegment(verts, cols, indices, new Vector3(0f, y + 0.002f, 1.15f), new Vector3(0.09f, y + 0.002f, 0.98f), zCol);

            _gridMesh = new Mesh { name = "StudioWireFloorGrid", hideFlags = HideFlags.DontSave };
            _gridMesh.SetVertices(verts);
            _gridMesh.SetColors(cols);
            _gridMesh.SetIndices(indices, MeshTopology.Lines, 0);
            _gridMesh.RecalculateBounds();

            Shader wireShader = Shader.Find("Universal Render Pipeline/Particles/Unlit") ?? Shader.Find("Sprites/Default") ?? _unlitShader;
            _gridMeshMat = new Material(wireShader) { hideFlags = HideFlags.DontSave };
            if (_gridMeshMat.HasProperty("_BaseColor")) _gridMeshMat.SetColor("_BaseColor", new Color(0.55f, 0.70f, 0.88f, 0.65f));
            if (_gridMeshMat.HasProperty("_Surface")) _gridMeshMat.SetFloat("_Surface", 1f);
            if (_gridMeshMat.HasProperty("_SrcBlend")) _gridMeshMat.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha);
            if (_gridMeshMat.HasProperty("_DstBlend")) _gridMeshMat.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
            if (_gridMeshMat.HasProperty("_ZWrite")) _gridMeshMat.SetFloat("_ZWrite", 0f);
            _gridMeshMat.renderQueue = (int)RenderQueue.Transparent;

            var meshGo = new GameObject("WireGridMesh");
            meshGo.transform.SetParent(_gridRoot, false);
            meshGo.AddComponent<MeshFilter>().sharedMesh = _gridMesh;
            var mr = meshGo.AddComponent<MeshRenderer>();
            mr.sharedMaterial = _gridMeshMat;
            mr.shadowCastingMode = ShadowCastingMode.Off;
            mr.receiveShadows = false;
        }

        private static void AddWireSegment(List<Vector3> verts, List<Color> cols, List<int> idx, Vector3 a, Vector3 b, Color c)
        {
            int start = verts.Count;
            verts.Add(a); verts.Add(b);
            cols.Add(c); cols.Add(c);
            idx.Add(start); idx.Add(start + 1);
        }

        public void RenderFrame(StudioSpawnedSubject subject, StudioPlaybackState playback, Transform stageOrigin)
        {
            if (!_visible || _dynamicRoot == null) return;

            int lineCursor = 0;
            HideAllMarkers();

            if (subject == null || subject.root == null)
            {
                TrimUnusedLines(lineCursor);
                return;
            }

            Vector3 basePos = subject.root.transform.position;
            Vector3 rootFwd = subject.root.transform.forward;

            // 1. Model Root +Z forward indicator on floor (emerald green)
            Color fwdCol = new Color(0.16f, 0.94f, 0.52f, 1f);
            Vector3 fwdStart = new Vector3(basePos.x, (stageOrigin != null ? stageOrigin.position.y : basePos.y) + 0.012f, basePos.z);
            Vector3 fwdEnd = fwdStart + rootFwd * 0.95f;
            DrawLine(ref lineCursor, fwdStart, fwdEnd, fwdCol, 0.006f);

            // 2. Optional Humanoid skeleton overlay (toggled via Bones: ON)
            Animator anim = subject.humanoidAnimator;
            if (ShowBones && anim != null && anim.avatar != null && anim.avatar.isHuman)
            {
                Color spineCol = new Color(1f, 0.84f, 0.24f, 1f);
                Color rArmCol = new Color(0.98f, 0.45f, 0.28f, 1f);
                Color lArmCol = new Color(0.28f, 0.78f, 1f, 1f);
                Color legCol = new Color(0.82f, 0.88f, 0.96f, 1f);

                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.Hips, HumanBodyBones.Spine, spineCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.Spine, HumanBodyBones.Chest, spineCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.Chest, HumanBodyBones.UpperChest, spineCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.UpperChest, HumanBodyBones.Head, spineCol);

                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.UpperChest, HumanBodyBones.RightUpperArm, rArmCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.RightUpperArm, HumanBodyBones.RightLowerArm, rArmCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.RightLowerArm, HumanBodyBones.RightHand, rArmCol);

                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.UpperChest, HumanBodyBones.LeftUpperArm, lArmCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.LeftUpperArm, HumanBodyBones.LeftLowerArm, lArmCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.LeftLowerArm, HumanBodyBones.LeftHand, lArmCol);

                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.Hips, HumanBodyBones.RightUpperLeg, legCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg, legCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot, legCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.RightFoot, HumanBodyBones.RightToes, spineCol);

                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.Hips, HumanBodyBones.LeftUpperLeg, legCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, legCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot, legCol);
                DrawBoneSegment(ref lineCursor, anim, HumanBodyBones.LeftFoot, HumanBodyBones.LeftToes, spineCol);

                if (subject.rightHandGrip != null)
                {
                    PlaceMarker("RightHandGrip", subject.rightHandGrip.position, 0.018f, rArmCol);
                }
                if (subject.isTwoHandedWeapon && subject.leftHandGrip != null)
                {
                    PlaceMarker("LeftHandGrip", subject.leftHandGrip.position, 0.018f, lArmCol);
                }
                if (subject.weaponPivot != null)
                {
                    PlaceMarker("WeaponPivot", subject.weaponPivot.position, 0.020f, spineCol);
                }
            }

            // 3. Clean Muzzle sight line & AimTarget marker
            if (subject.muzzle != null && (!subject.isHumanoid || subject.isTwoHandedWeapon))
            {
                Color muzzleCol = new Color(0.22f, 0.88f, 1.0f, 1f);
                PlaceMarker("Muzzle", subject.muzzle.position, 0.016f, muzzleCol);
                DrawLine(ref lineCursor, subject.muzzle.position,
                    subject.muzzle.position + subject.muzzle.forward * 0.95f, muzzleCol, 0.0045f);
            }
            if (playback != null)
            {
                PlaceMarker("AimTarget", playback.worldAimPoint, 0.045f, new Color(0.32f, 0.98f, 0.52f, 1f));
            }

            TrimUnusedLines(lineCursor);
        }

        private void DrawBoneSegment(ref int cursor, Animator anim, HumanBodyBones a, HumanBodyBones b, Color color)
        {
            Transform ta = anim.GetBoneTransform(a);
            Transform tb = anim.GetBoneTransform(b);
            if (ta != null && tb != null)
            {
                DrawLine(ref cursor, ta.position, tb.position, color, 0.0038f);
            }
        }

        private void DrawLine(ref int cursor, Vector3 a, Vector3 b, Color color, float width)
        {
            LineRenderer lr;
            if (cursor < _lines.Count)
            {
                lr = _lines[cursor];
                if (!lr.gameObject.activeSelf) lr.gameObject.SetActive(true);
            }
            else
            {
                var go = new GameObject("GizmoLine_" + cursor);
                go.transform.SetParent(_dynamicRoot, false);
                lr = go.AddComponent<LineRenderer>();
                lr.useWorldSpace = true;
                lr.positionCount = 2;
                lr.shadowCastingMode = ShadowCastingMode.Off;
                lr.receiveShadows = false;
                lr.numCapVertices = 2;
                _lines.Add(lr);
            }

            lr.sharedMaterial = GetColorMaterial(color);
            lr.startWidth = width;
            lr.endWidth = width;
            lr.SetPosition(0, a);
            lr.SetPosition(1, b);
            cursor++;
        }

        private Material GetColorMaterial(Color color)
        {
            Color32 key = color;
            if (_colorMats.TryGetValue(key, out Material mat) && mat != null) return mat;

            mat = new Material(_unlitShader) { hideFlags = HideFlags.DontSave };
            if (mat.HasProperty("_BaseColor")) mat.SetColor("_BaseColor", color);
            if (mat.HasProperty("_Color")) mat.SetColor("_Color", color);
            _colorMats[key] = mat;
            return mat;
        }

        private void TrimUnusedLines(int usedCount)
        {
            for (int i = usedCount; i < _lines.Count; i++)
            {
                if (_lines[i] != null && _lines[i].gameObject.activeSelf) _lines[i].gameObject.SetActive(false);
            }
        }

        private void HideAllMarkers()
        {
            foreach (var kv in _markers)
            {
                if (kv.Value != null && kv.Value.gameObject.activeSelf) kv.Value.gameObject.SetActive(false);
            }
        }

        private void PlaceMarker(string key, Vector3 worldPos, float diameter, Color color)
        {
            if (!_markers.TryGetValue(key, out MeshRenderer mr) || mr == null)
            {
                var go = new GameObject("Marker_" + key);
                go.transform.SetParent(_dynamicRoot, false);
                go.AddComponent<MeshFilter>().sharedMesh = _sphereMesh;
                mr = go.AddComponent<MeshRenderer>();
                mr.shadowCastingMode = ShadowCastingMode.Off;
                mr.receiveShadows = false;
                _markers[key] = mr;
            }

            mr.sharedMaterial = GetColorMaterial(color);
            mr.gameObject.SetActive(true);
            mr.transform.position = worldPos;
            mr.transform.localScale = Vector3.one * diameter;
        }
    }
}
