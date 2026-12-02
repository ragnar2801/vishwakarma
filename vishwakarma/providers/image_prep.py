"""Host-side 2D reference image isolation so plain ComfyUI needs zero custom prep nodes."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image

_REMBG_SESSION = None


def prepare_reference_image(
    source_image: Path,
    *,
    remove_background: bool,
    cache_dir: Path,
    canvas_size: int = 512,
    white_background: bool = False,
) -> Path:
    """Isolate foreground on CPU (via `rembg` if enabled) and frame cleanly into a temp PNG.

    When `white_background=False` (default), writes an RGBA PNG with transparent background
    so ComfyUI's built-in `LoadImage` node emits BOTH the RGB image and the alpha `MASK`!
    """
    global _REMBG_SESSION

    picture = Image.open(source_image).convert("RGBA")
    alpha = np.asarray(picture.getchannel("A"))
    has_meaningful_alpha = bool(np.any(alpha < 250) and np.any(alpha > 5))

    if remove_background and not has_meaningful_alpha:
        try:
            from rembg import new_session, remove

            rembg_cache = cache_dir / "rembg"
            rembg_cache.mkdir(parents=True, exist_ok=True)
            os.environ["U2NET_HOME"] = str(rembg_cache)
            if _REMBG_SESSION is None:
                _REMBG_SESSION = new_session("u2net", providers=["CPUExecutionProvider"])
            picture = remove(picture, session=_REMBG_SESSION)
            has_meaningful_alpha = True
        except Exception:
            # If rembg is unavailable, proceed with the original image cleanly.
            pass

    if has_meaningful_alpha:
        bounds = picture.getchannel("A").getbbox()
        if bounds is not None:
            picture = picture.crop(bounds)

    margin_target = round(canvas_size * 0.85)
    scale = margin_target / max(1, max(picture.size))
    resized_wh = tuple(max(1, round(dim * scale)) for dim in picture.size)
    picture = picture.resize(resized_wh, Image.Resampling.LANCZOS)

    offset = tuple((canvas_size - dim) // 2 for dim in resized_wh)
    fg_canvas = Image.new("RGBA", (canvas_size, canvas_size), (255, 255, 255, 0))
    fg_canvas.paste(picture, offset, mask=picture if picture.mode == "RGBA" else None)

    # Composite RGB cleanly over white so `LoadImage[0]` has zero dark background fringe,
    # while preserving exact alpha in `LoadImage[1]` (unless `white_background=True`).
    white_bg = Image.new("RGBA", (canvas_size, canvas_size), (255, 255, 255, 255))
    rgb_clean = Image.alpha_composite(white_bg, fg_canvas).convert("RGB")
    if white_background:
        canvas = rgb_clean
    else:
        canvas = rgb_clean.copy()
        canvas.putalpha(fg_canvas.getchannel("A"))

    tmp_dir = cache_dir / "staged_inputs"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="vk_prep_", suffix=".png", dir=str(tmp_dir))
    os.close(fd)
    out_path = Path(tmp_name)
    canvas.save(str(out_path), format="PNG")
    return out_path
