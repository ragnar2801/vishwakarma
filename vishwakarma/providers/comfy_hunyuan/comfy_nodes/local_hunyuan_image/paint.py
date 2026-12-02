"""Memory-friendly Hunyuan3D Paint diffusers loader supporting standard and turbo variants."""

from __future__ import annotations


class LocalHy3DPaintModel:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": (["hunyuan3d-paint-v2-0", "hunyuan3d-paint-v2-0-turbo"],),
                "sequential_offload": ("BOOLEAN", {"default": False}),
            }
        }

    RETURN_TYPES = ("HY3DDIFFUSERSPIPE",)
    RETURN_NAMES = ("pipeline",)
    FUNCTION = "load"
    CATEGORY = "Hunyuan3DWrapper"

    def load(self, model, sequential_offload=False):
        import nodes

        loader = nodes.NODE_CLASS_MAPPINGS["DownloadAndLoadHy3DPaintModel"]()
        pipeline = loader.loadmodel(model)[0]
        pipeline.enable_vae_slicing()
        pipeline.enable_vae_tiling()
        if sequential_offload:
            pipeline.remove_all_hooks()
            pipeline.enable_sequential_cpu_offload()
        return (pipeline,)
