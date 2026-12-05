using System;
using UnityEngine;
using UnityEngine.UIElements;

namespace Vishwakarma.Studio
{
    internal sealed class StudioActionBtn
    {
        public readonly VisualElement Root;
        public readonly Label Label;
        private Color _normalBg;
        private Color _hoverBg;
        private bool _hovered;

        public StudioActionBtn(VisualElement root, Label label, Color normalBg, Color hoverBg)
        {
            Root = root;
            Label = label;
            _normalBg = normalBg;
            _hoverBg = hoverBg;

            Root.RegisterCallback<PointerEnterEvent>(_ =>
            {
                _hovered = true;
                Root.style.backgroundColor = _hoverBg;
            });
            Root.RegisterCallback<PointerLeaveEvent>(_ =>
            {
                _hovered = false;
                Root.style.backgroundColor = _normalBg;
            });
        }

        public string Text
        {
            get => Label.text;
            set => Label.text = value ?? string.Empty;
        }

        public void SetAccent(bool active, Color? customActiveBg = null)
        {
            _normalBg = active
                ? (customActiveBg ?? new Color(0.18f, 0.50f, 0.90f, 0.96f))
                : new Color(0.12f, 0.17f, 0.25f, 0.94f);
            _hoverBg = active
                ? new Color(Mathf.Min(1f, _normalBg.r + 0.08f), Mathf.Min(1f, _normalBg.g + 0.08f), Mathf.Min(1f, _normalBg.b + 0.08f), 0.98f)
                : new Color(0.20f, 0.28f, 0.40f, 0.98f);
            Root.style.backgroundColor = _hovered ? _hoverBg : _normalBg;
            Color border = active
                ? new Color(0.52f, 0.78f, 1f, 0.85f)
                : new Color(0.36f, 0.47f, 0.62f, 0.45f);
            StudioUiStyleHelper.SetBorder(Root, 1f, border);
        }
    }

    /// <summary>
    /// Theme-independent UI Toolkit widget &amp; font helpers for <see cref="StudioUiPanel"/>.
    /// Explicitly assigns runtime <see cref="FontDefinition"/> and avoids <see cref="Button"/>
    /// so layouts never collapse to 0px height when a project uses an empty <c>.tss</c> theme.
    /// </summary>
    internal static class StudioUiStyleHelper
    {
        public static readonly Color Gold = new Color(0.95f, 0.72f, 0.22f, 1f);
        public static readonly Color TextBright = new Color(0.95f, 0.97f, 1.0f, 1f);
        public static readonly Color TextSoft = new Color(0.76f, 0.83f, 0.91f, 1f);
        public static readonly Color TextMuted = new Color(0.56f, 0.65f, 0.76f, 1f);
        public static readonly Color PanelBg = new Color(0.05f, 0.08f, 0.13f, 0.92f);
        public static readonly Color InsetBg = new Color(0.03f, 0.05f, 0.09f, 0.94f);
        public static readonly Color BorderSubtle = new Color(0.38f, 0.50f, 0.65f, 0.40f);

        private static Font s_regular;
        private static Font s_bold;
        private static Font s_mono;
        private static bool s_loadedFonts;

        public static void EnsureFonts()
        {
            if (s_loadedFonts && s_regular != null) return;
            s_loadedFonts = true;

            s_regular = Resources.Load<Font>("UI/Fonts/UiSansRegular");
            s_bold = Resources.Load<Font>("UI/Fonts/UiSansBold");
            s_mono = Resources.Load<Font>("UI/Fonts/UiMonoBold");

            if (s_regular == null)
            {
                try { s_regular = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf"); } catch { }
            }
            if (s_regular == null)
            {
                try { s_regular = Font.CreateDynamicFontFromOSFont("Arial", 14); } catch { }
            }
            if (s_bold == null) s_bold = s_regular;
            if (s_mono == null) s_mono = s_bold ?? s_regular;
        }

        public static void ApplyResponsiveScale(PanelSettings ps)
        {
            if (ps == null || Screen.width <= 0 || Screen.height <= 0) return;
            float sw = Screen.width;
            float sh = Screen.height;

            // Target ~1220x680 virtual canvas on compact embeds (e.g. 800x450 -> 0.66x) and crisp 1.0x/2.0x on HD/Retina
            float byW = sw / 1240f;
            float byH = sh / 700f;
            float raw = Mathf.Clamp(Mathf.Min(byW, byH), 0.60f, 2.25f);
            float snapped = Mathf.Abs(raw - 1f) <= 0.16f ? 1f
                          : (Mathf.Abs(raw - 2f) <= 0.18f ? 2f : Mathf.Round(raw * 16f) / 16f);

            if (ps.scaleMode != PanelScaleMode.ConstantPixelSize)
                ps.scaleMode = PanelScaleMode.ConstantPixelSize;
            if (Mathf.Abs(ps.scale - snapped) > 0.005f)
                ps.scale = snapped;
        }

        public static void ApplyRootFont(VisualElement el)
        {
            EnsureFonts();
            if (el != null && s_regular != null)
            {
                el.style.unityFontDefinition = FontDefinition.FromFont(s_regular);
            }
        }

        public static VisualElement MakePanel(FlexDirection dir, bool rounded = false)
        {
            var el = new VisualElement { pickingMode = PickingMode.Position };
            el.style.flexDirection = dir;
            el.style.flexShrink = 0;
            el.style.backgroundColor = PanelBg;
            SetBorder(el, 1f, BorderSubtle);
            if (rounded)
            {
                SetPadding(el, 9f, 10f);
                SetRadius(el, 6f);
            }
            return el;
        }

        public static VisualElement MakeRow(float marginTop = 4f, float height = 24f)
        {
            var row = new VisualElement { pickingMode = PickingMode.Ignore };
            row.style.flexDirection = FlexDirection.Row;
            row.style.flexWrap = Wrap.NoWrap;
            row.style.alignItems = Align.Center;
            row.style.height = height;
            row.style.minHeight = height;
            row.style.flexShrink = 0;
            row.style.marginTop = marginTop;
            return row;
        }

        public static VisualElement MakeDivider()
        {
            var div = new VisualElement { pickingMode = PickingMode.Ignore };
            div.style.height = 1f;
            div.style.flexShrink = 0;
            div.style.marginTop = 7f;
            div.style.marginBottom = 7f;
            div.style.backgroundColor = new Color(0.38f, 0.50f, 0.65f, 0.25f);
            return div;
        }

        public static Label MakeLabel(string text, int fontSize, Color color, bool bold = false, bool mono = false)
        {
            EnsureFonts();
            Font f = mono ? s_mono : (bold ? s_bold : s_regular);
            var lbl = new Label(text ?? string.Empty) { pickingMode = PickingMode.Ignore };
            if (f != null)
            {
                lbl.style.unityFontDefinition = FontDefinition.FromFont(f);
            }
            lbl.style.fontSize = Mathf.Max(10, fontSize);
            lbl.style.color = color;
            lbl.style.whiteSpace = WhiteSpace.NoWrap;
            lbl.style.flexShrink = 0;
            lbl.style.marginLeft = 0; lbl.style.marginRight = 0;
            lbl.style.marginTop = 0; lbl.style.marginBottom = 0;
            lbl.style.paddingLeft = 0; lbl.style.paddingRight = 0;
            lbl.style.paddingTop = 1; lbl.style.paddingBottom = 1;
            lbl.style.unityTextAlign = TextAnchor.MiddleLeft;
            if (bold) lbl.style.unityFontStyleAndWeight = FontStyle.Bold;
            return lbl;
        }

        public static Label MakeLineLabel(string text, int fontSize, Color color, bool bold = false, bool mono = false, float height = 16f)
        {
            Label lbl = MakeLabel(text, fontSize, color, bold, mono);
            lbl.style.height = height;
            lbl.style.minHeight = height;
            lbl.style.whiteSpace = WhiteSpace.NoWrap;
            lbl.style.overflow = Overflow.Hidden;
            return lbl;
        }

        public static VisualElement MakePillValue(string initialText, float width, out Label valueLabel, float marginRight = 4f)
        {
            var box = new VisualElement { pickingMode = PickingMode.Ignore };
            box.style.width = width;
            box.style.height = 24f;
            box.style.minHeight = 24f;
            box.style.flexShrink = 0;
            box.style.flexDirection = FlexDirection.Row;
            box.style.justifyContent = Justify.Center;
            box.style.alignItems = Align.Center;
            box.style.backgroundColor = InsetBg;
            box.style.paddingLeft = 5f; box.style.paddingRight = 5f;
            box.style.marginRight = marginRight; box.style.marginBottom = 0f;
            box.style.overflow = Overflow.Hidden;
            SetBorder(box, 1f, BorderSubtle);
            SetRadius(box, 4f);

            valueLabel = MakeLabel(initialText, 11, TextBright, bold: true, mono: true);
            valueLabel.style.unityTextAlign = TextAnchor.MiddleCenter;
            valueLabel.style.overflow = Overflow.Hidden;
            box.Add(valueLabel);
            return box;
        }

        public static StudioActionBtn MakeBtn(string text, Action onClick, float width = 0f, Color? customBg = null, float marginRight = 4f)
        {
            Color bg = customBg ?? new Color(0.12f, 0.17f, 0.25f, 0.94f);
            Color hover = new Color(Mathf.Min(1f, bg.r + 0.08f), Mathf.Min(1f, bg.g + 0.08f), Mathf.Min(1f, bg.b + 0.08f), 0.98f);

            var box = new VisualElement { pickingMode = PickingMode.Position };
            box.style.height = 24f;
            box.style.minHeight = 24f;
            box.style.flexShrink = 0;
            box.style.flexDirection = FlexDirection.Row;
            box.style.justifyContent = Justify.Center;
            box.style.alignItems = Align.Center;
            box.style.paddingLeft = 5f; box.style.paddingRight = 5f;
            if (width > 0f) box.style.width = width;
            box.style.marginRight = marginRight;
            box.style.marginBottom = 0f;
            box.style.overflow = Overflow.Hidden;
            box.style.backgroundColor = bg;
            SetBorder(box, 1f, new Color(0.36f, 0.47f, 0.62f, 0.48f));
            SetRadius(box, 4f);

            Label lbl = MakeLabel(text, 11, TextBright, bold: true);
            lbl.style.unityTextAlign = TextAnchor.MiddleCenter;
            box.Add(lbl);

            if (onClick != null)
            {
                box.RegisterCallback<ClickEvent>(evt =>
                {
                    evt.StopPropagation();
                    onClick();
                });
            }

            return new StudioActionBtn(box, lbl, bg, hover);
        }

        public static VisualElement MakeColumn(float marginTop = 0f, float width = 0f)
        {
            var col = new VisualElement { pickingMode = PickingMode.Ignore };
            col.style.flexDirection = FlexDirection.Column;
            col.style.flexShrink = 0;
            if (marginTop > 0f) col.style.marginTop = marginTop;
            if (width > 0f) col.style.width = width;
            return col;
        }

        public static VisualElement MakeButtonRow(float marginTop, float gap, params (string label, float width, Action onClick)[] items)
        {
            VisualElement row = MakeRow(marginTop, 24f);
            for (int i = 0; i < items.Length; i++)
            {
                float mr = i == items.Length - 1 ? 0f : gap;
                row.Add(MakeBtn(items[i].label, items[i].onClick, items[i].width, marginRight: mr).Root);
            }
            return row;
        }

        public static void AddStepper(
            VisualElement row, string initialText, float pillWidth, float btnWidth,
            Action onPrev, Action onNext, out Label valueLabel,
            string prevText = "<", string nextText = ">", float gap = 4f, float lastMarginRight = 4f)
        {
            row.Add(MakeBtn(prevText, onPrev, btnWidth, marginRight: gap).Root);
            row.Add(MakePillValue(initialText, pillWidth, out valueLabel, marginRight: gap));
            row.Add(MakeBtn(nextText, onNext, btnWidth, marginRight: lastMarginRight).Root);
        }

        public static void SetBorder(VisualElement el, float w, Color c)
        {
            el.style.borderLeftWidth = w; el.style.borderRightWidth = w;
            el.style.borderTopWidth = w; el.style.borderBottomWidth = w;
            el.style.borderLeftColor = c; el.style.borderRightColor = c;
            el.style.borderTopColor = c; el.style.borderBottomColor = c;
        }

        public static void SetRadius(VisualElement el, float r)
        {
            el.style.borderTopLeftRadius = r; el.style.borderTopRightRadius = r;
            el.style.borderBottomLeftRadius = r; el.style.borderBottomRightRadius = r;
        }

        public static void SetPadding(VisualElement el, float v, float h)
        {
            el.style.paddingTop = v; el.style.paddingBottom = v;
            el.style.paddingLeft = h; el.style.paddingRight = h;
        }
    }
}
