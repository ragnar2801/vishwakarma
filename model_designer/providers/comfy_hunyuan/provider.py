"""Orchestrates two-stage local Hunyuan3D 2.0 + Paint 2.0 generation."""

from __future__ import annotations

import shutil
import time
import uuid

from model_designer.config import AppSettings
from model_designer.models import GenerationSpec, RawGenerationArtifact
from model_designer.providers.comfy_hunyuan.client import ComfyHttpClient
from model_designer.providers.comfy_hunyuan.lifecycle import ComfyServerLifecycle
from model_designer.providers.comfy_hunyuan.workflows import (
    build_geometry_workflow,
    build_texture_workflow,
    extract_exported_glb_path,
    extract_saved_atlas_path,
)


class ComfyHunyuanProvider:
    """Local RTX 2070 Super (8 GB) Hunyuan3D 2.0 shape + Paint 2.0 provider."""

    def __init__(
        self,
        settings: AppSettings,
        client: ComfyHttpClient,
        lifecycle: ComfyServerLifecycle,
    ) -> None:
        self._settings = settings
        self._client = client
        self._lifecycle = lifecycle

    @classmethod
    def from_settings(cls, settings: AppSettings) -> ComfyHunyuanProvider:
        client = ComfyHttpClient(settings.server)
        lifecycle = ComfyServerLifecycle(settings, client)
        return cls(settings=settings, client=client, lifecycle=lifecycle)

    @property
    def name(self) -> str:
        return "comfy_hunyuan"

    @property
    def lifecycle(self) -> ComfyServerLifecycle:
        return self._lifecycle

    def generate(
        self,
        spec: GenerationSpec,
        *,
        target_faces_hint: int | None = None,
    ) -> RawGenerationArtifact:
        spec.validate()
        profile = spec.resolved_profile(target_faces_hint=target_faces_hint)
        run_tag = f"{spec.asset_name}_{uuid.uuid4().hex[:8]}"

        self._lifecycle.ensure_running()
        if self._client.is_idle():
            self._client.free_memory(unload_models=True, free_memory=True)

        staged_image_name = self._stage_input_image(spec.image_path, run_tag)
        total_start = time.monotonic()

        try:
            # Stage 1: Geometry generation (decimates prior to UV unwrapping)
            geo_start = time.monotonic()
            geo_workflow = build_geometry_workflow(
                comfy_image_name=staged_image_name,
                remove_background=spec.remove_background,
                seed=spec.seed,
                profile=profile,
                filename_prefix=f"3D/{run_tag}_geo",
            )
            geo_prompt_id = self._client.submit_prompt(
                geo_workflow, client_id=f"md-geo-{run_tag}"
            )
            geo_history = self._client.wait_for_completion(
                geo_prompt_id, stage_name="geometry"
            )
            geometry_glb = extract_exported_glb_path(
                geo_history,
                preview_node_id="9",
                comfy_output_dir=self._settings.paths.comfyui_output_dir,
            )
            geo_seconds = round(time.monotonic() - geo_start, 2)

            if not spec.textured:
                return RawGenerationArtifact(
                    raw_glb_path=geometry_glb,
                    textured=False,
                    provider_name=self.name,
                    elapsed_seconds=round(time.monotonic() - total_start, 2),
                    diagnostics={
                        "geometry_seconds": geo_seconds,
                        "profile": {
                            "geometry_steps": profile.geometry_steps,
                            "octree_resolution": profile.octree_resolution,
                            "initial_max_faces": profile.initial_max_faces,
                        },
                    },
                )

            # Critical on 8 GB VRAM + 16 GB RAM: unload shape DiT/VAE before Paint loads.
            self._client.free_memory(unload_models=True, free_memory=True)
            time.sleep(0.5)

            # Stage 2: Multi-view UV texture painting
            tex_start = time.monotonic()
            tex_workflow = build_texture_workflow(
                comfy_image_name=staged_image_name,
                geometry_glb_path=geometry_glb,
                remove_background=spec.remove_background,
                seed=spec.seed,
                profile=profile,
                sequential_offload=spec.sequential_paint_offload,
                filename_prefix=f"3D/{run_tag}_tex",
                atlas_prefix=f"3D/{run_tag}_atlas",
            )
            tex_prompt_id = self._client.submit_prompt(
                tex_workflow, client_id=f"md-tex-{run_tag}"
            )
            tex_history = self._client.wait_for_completion(
                tex_prompt_id, stage_name="texture"
            )
            textured_glb = extract_exported_glb_path(
                tex_history,
                preview_node_id="12",
                comfy_output_dir=self._settings.paths.comfyui_output_dir,
            )
            atlas_path = extract_saved_atlas_path(
                tex_history,
                save_image_node_id="13",
                comfy_output_dir=self._settings.paths.comfyui_output_dir,
            )
            tex_seconds = round(time.monotonic() - tex_start, 2)

            return RawGenerationArtifact(
                raw_glb_path=textured_glb,
                textured=True,
                provider_name=self.name,
                elapsed_seconds=round(time.monotonic() - total_start, 2),
                texture_atlas_path=atlas_path,
                diagnostics={
                    "geometry_seconds": geo_seconds,
                    "texture_seconds": tex_seconds,
                    "profile": {
                        "geometry_steps": profile.geometry_steps,
                        "octree_resolution": profile.octree_resolution,
                        "initial_max_faces": profile.initial_max_faces,
                        "paint_steps": profile.paint_steps,
                        "view_size": profile.view_size,
                        "texture_size": profile.texture_size,
                    },
                },
            )
        finally:
            # Clean up staged temporary input image and optionally free VRAM for Three.js/Unity.
            staged_file = self._settings.paths.comfyui_input_dir / staged_image_name
            staged_file.unlink(missing_ok=True)
            if spec.free_vram_after and self._client.get_system_stats() is not None:
                if self._client.is_idle():
                    self._client.free_memory(unload_models=True, free_memory=True)

    def _stage_input_image(self, source_image: Path, run_tag: str) -> str:
        input_dir = self._settings.paths.comfyui_input_dir
        input_dir.mkdir(parents=True, exist_ok=True)
        suffix = source_image.suffix.lower() or ".png"
        staged_name = f"md_input_{run_tag}{suffix}"
        shutil.copy2(source_image, input_dir / staged_name)
        return staged_name
