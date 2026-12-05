using System;
using UnityEngine;
using UnityEngine.InputSystem;

namespace Vishwakarma.Studio
{
    /// <summary>
    /// InputSystem-only orbit/pan/zoom turntable camera for <see cref="StudioController"/>.
    /// Supports mouse drag orbit (LMB/RMB), middle-drag pan, scroll zoom, and 3D bounds-aware camera presets
    /// for automated agent inspection (<c>front</c>, <c>back</c>, <c>left</c>, <c>right</c>, <c>threequarter</c>, <c>weapon</c>, <c>tps</c>).
    /// </summary>
    public sealed class StudioOrbitCamera
    {
        public float YawDeg { get; set; } = 32f;
        public float PitchDeg { get; set; } = 16f;
        public float Distance { get; set; } = 2.4f;
        public Vector3 TargetOffset { get; set; } = new Vector3(0f, 0.52f, 0f);

        private Vector3 _savedPos;
        private Quaternion _savedRot;
        private float _savedFov;
        private CameraClearFlags _savedClearFlags;
        private Color _savedBgColor;
        private bool _hasSavedCamera;

        public void CaptureOriginalCamera(Camera cam)
        {
            if (cam == null || _hasSavedCamera) return;
            _savedPos = cam.transform.position;
            _savedRot = cam.transform.rotation;
            _savedFov = cam.fieldOfView;
            _savedClearFlags = cam.clearFlags;
            _savedBgColor = cam.backgroundColor;
            _hasSavedCamera = true;
        }

        public void RestoreOriginalCamera(Camera cam)
        {
            if (cam == null || !_hasSavedCamera) return;
            cam.transform.position = _savedPos;
            cam.transform.rotation = _savedRot;
            cam.fieldOfView = _savedFov;
            cam.clearFlags = _savedClearFlags;
            cam.backgroundColor = _savedBgColor;
            _hasSavedCamera = false;
        }

        public void ApplyPreset(string presetName, float subjectHeight = 0.85f)
        {
            float h = Mathf.Max(0.25f, subjectHeight);
            ApplyPreset(presetName, new Bounds(new Vector3(0f, h * 0.5f, 0f), new Vector3(h * 0.6f, h, h * 0.6f)));
        }

        public void ApplyPreset(string presetName, Bounds localBounds)
        {
            float sizeY = Mathf.Max(0.22f, localBounds.size.y);
            float horizSpan = Mathf.Max(localBounds.size.x, localBounds.size.z);
            float framingSpan = Mathf.Max(sizeY, horizSpan * 0.92f);

            float midY = Mathf.Clamp(localBounds.center.y, 0.16f, 3.6f);
            float baseDist = Mathf.Clamp(framingSpan * 2.35f + 0.35f, 1.25f, 11.5f);
            TargetOffset = new Vector3(0f, midY, 0f);

            switch ((presetName ?? string.Empty).Trim().ToLowerInvariant())
            {
                case "front":
                    YawDeg = 0f; PitchDeg = 12f; Distance = baseDist;
                    break;
                case "back":
                case "rear":
                    YawDeg = 180f; PitchDeg = 15f; Distance = baseDist;
                    break;
                case "right":
                case "side_right":
                    YawDeg = 90f; PitchDeg = 12f; Distance = baseDist;
                    break;
                case "left":
                case "side_left":
                    YawDeg = -90f; PitchDeg = 12f; Distance = baseDist;
                    break;
                case "top":
                    YawDeg = 0f; PitchDeg = 68f; Distance = baseDist * 1.15f;
                    break;
                case "weapon":
                case "closeup":
                    YawDeg = 38f; PitchDeg = 11f;
                    Distance = Mathf.Clamp(sizeY * 1.25f, 0.72f, 2.5f);
                    TargetOffset = new Vector3(0.04f, localBounds.min.y + sizeY * 0.66f, 0.05f);
                    break;
                case "tps":
                    YawDeg = 165f; PitchDeg = 16f; Distance = baseDist * 1.15f;
                    TargetOffset = new Vector3(0.16f, localBounds.min.y + sizeY * 0.72f, 0f);
                    break;
                default: // threequarter
                    YawDeg = 34f; PitchDeg = 16f; Distance = baseDist;
                    break;
            }
        }

        public void Tick(Camera cam, Vector3 stageOrigin, Func<Vector2, bool> isPointerOverUi)
        {
            if (cam == null) return;

            Mouse mouse = Mouse.current;
            if (mouse != null)
            {
                Vector2 pointerPos = mouse.position.ReadValue();
                bool overUi = isPointerOverUi != null && isPointerOverUi(pointerPos);
                if (!overUi)
                {
                    Vector2 delta = mouse.delta.ReadValue();
                    if (mouse.leftButton.isPressed || mouse.rightButton.isPressed)
                    {
                        YawDeg += delta.x * 0.38f;
                        PitchDeg = Mathf.Clamp(PitchDeg - delta.y * 0.32f, 2f, 82f);
                    }
                    else if (mouse.middleButton.isPressed)
                    {
                        Vector3 right = cam.transform.right;
                        Vector3 up = cam.transform.up;
                        float panScale = Distance * 0.0018f;
                        TargetOffset -= (right * delta.x + up * delta.y) * panScale;
                    }

                    float scrollY = mouse.scroll.ReadValue().y;
                    if (Mathf.Abs(scrollY) > 0.01f)
                    {
                        float factor = scrollY > 0f ? 0.88f : 1.14f;
                        Distance = Mathf.Clamp(Distance * factor, 0.40f, 20f);
                    }
                }
            }

            ApplyToCamera(cam, stageOrigin);
        }

        public void ApplyToCamera(Camera cam, Vector3 stageOrigin)
        {
            if (cam == null) return;
            cam.clearFlags = CameraClearFlags.SolidColor;
            cam.backgroundColor = new Color(0.07f, 0.10f, 0.15f, 1f);
            cam.fieldOfView = 36f;

            Vector3 pivot = stageOrigin + TargetOffset;
            Quaternion rot = Quaternion.Euler(-PitchDeg, YawDeg, 0f);
            Vector3 offset = rot * new Vector3(0f, 0f, Distance);
            Vector3 camPos = pivot + offset;
            camPos.y = Mathf.Max(camPos.y, stageOrigin.y + 0.08f);
            cam.transform.position = camPos;
            cam.transform.LookAt(pivot, Vector3.up);
        }
    }
}
