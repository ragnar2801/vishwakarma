"""CPU image preparation and Paint loader nodes for Vishwakarma ComfyUI workflows."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from PIL import Image
import torch


class PrepareHunyuanImage:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE",),
                "mask": ("MASK",),
                "remove_background": ("BOOLEAN", {"default": True}),
            }
        }

    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("image", "foreground_mask")
    FUNCTION = "prepare"
    CATEGORY = "Hunyuan3DWrapper"

    def prepare(self, image, mask, remove_background=True):
        if image.shape[0] != 1:
            raise ValueError("Use one input image at a time.")
        pixels = (image[0].cpu().numpy().clip(0, 1) * 255).astype(np.uint8)
        picture = Image.fromarray(pixels).convert("RGBA")
        input_mask = mask[0].cpu().numpy()
        has_alpha = input_mask.shape == pixels.shape[:2] and np.any(input_mask > 0)
        if has_alpha:
            picture.putalpha(
                Image.fromarray(((1 - input_mask).clip(0, 1) * 255).astype(np.uint8))
            )
        elif remove_background:
            from rembg import new_session, remove

            cache = Path(__file__).resolve().parents[3] / ".cache" / "rembg"
            cache.mkdir(parents=True, exist_ok=True)
            os.environ["U2NET_HOME"] = str(cache)
            if not hasattr(self, "session"):
                self.session = new_session("u2net", providers=["CPUExecutionProvider"])
            picture = remove(picture, session=self.session)

        bounds = picture.getchannel("A").getbbox()
        if bounds is None:
            raise ValueError(
                "No foreground was found. Try a clearer image or disable background removal."
            )
        picture = picture.crop(bounds)
        scale = 435 / max(picture.size)
        size = tuple(max(1, round(length * scale)) for length in picture.size)
        picture = picture.resize(size, Image.Resampling.LANCZOS)
        position = tuple((512 - length) // 2 for length in size)
        canvas = Image.new("RGBA", (512, 512), (255, 255, 255, 0))
        canvas.paste(picture, position)
        foreground = np.asarray(canvas.getchannel("A"), dtype=np.float32) / 255
        background = Image.new("RGBA", canvas.size, (255, 255, 255, 255))
        prepared = Image.alpha_composite(background, canvas).convert("RGB")
        pixels = np.asarray(prepared, dtype=np.float32) / 255
        return (
            torch.from_numpy(pixels.copy()).unsqueeze(0),
            torch.from_numpy(foreground.copy()).unsqueeze(0),
        )


from .paint import LocalHy3DPaintModel

NODE_CLASS_MAPPINGS = {
    "PrepareHunyuanImage": PrepareHunyuanImage,
    "LocalHy3DPaintModel": LocalHy3DPaintModel,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "PrepareHunyuanImage": "Prepare Image for Hunyuan3D (CPU)",
    "LocalHy3DPaintModel": "Hunyuan3D Paint Loader",
}
