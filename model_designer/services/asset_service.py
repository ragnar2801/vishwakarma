"""Application-layer use cases decoupling CLI and MCP adapters from infrastructure."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any

from model_designer.animation.engine import AnimationEngine
from model_designer.config import AppSettings
from model_designer.exceptions import ConfigurationError, ModelDesignerError
from model_designer.models import (
    AnimationResult,
    AnimationSpec,
    BlueprintResult,
    GenerationSpec,
    PipelineResult,
    PostProcessSpec,
)
from model_designer.postprocess.pipeline import AssetPostProcessor
from model_designer.preview.renderer import PreviewRenderer
from model_designer.providers.base import ProviderRegistry, create_default_registry
from model_designer.providers.comfy_hunyuan.client import ComfyHttpClient
from model_designer.providers.comfy_hunyuan.lifecycle import ComfyServerLifecycle
from model_designer.services.job_store import JobStore


class AssetService:
    """High-level application service orchestrating generation, post-processing, animation, and inspection."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        registry: ProviderRegistry | None = None,
        post_processor: AssetPostProcessor | None = None,
        animation_engine: AnimationEngine | None = None,
        job_store: JobStore | None = None,
    ) -> None:
        self._settings = settings
        self._registry = registry or create_default_registry()
        shared_preview = PreviewRenderer(settings.paths)
        self._post_processor = post_processor or AssetPostProcessor(shared_preview)
        self._animation_engine = animation_engine or AnimationEngine(
            settings, preview_renderer=shared_preview
        )
        self._job_store = job_store or JobStore(settings)

    @classmethod
    def create_default(cls, project_root: Path | None = None) -> AssetService:
        return cls(AppSettings.load(project_root=project_root))

    @property
    def settings(self) -> AppSettings:
        return self._settings

    def generate_asset(
        self,
        gen_spec: GenerationSpec,
        post_spec: PostProcessSpec,
    ) -> PipelineResult:
        """Run full Image-to-3D generation followed by game-ready post-processing."""
        gen_spec.validate()
        post_spec.validate()

        started = time.monotonic()
        provider = self._registry.create(gen_spec.provider_name, self._settings)
        artifact = provider.generate(
            gen_spec,
            target_faces_hint=post_spec.target_faces,
        )

        provenance: dict[str, Any] = {
            "mode": "image_to_3d",
            "provider": artifact.provider_name,
            "source_image": str(gen_spec.image_path.resolve()),
            "preset": gen_spec.preset.value,
            "seed": gen_spec.seed,
            "textured": artifact.textured,
            "generation_seconds": artifact.elapsed_seconds,
            "diagnostics": artifact.diagnostics,
        }
        result = self._post_processor.process(
            source_glb_path=artifact.raw_glb_path,
            output_dir=gen_spec.output_dir,
            asset_name=gen_spec.asset_name,
            spec=post_spec,
            provenance=provenance,
        )
        provenance["total_pipeline_seconds"] = round(time.monotonic() - started, 2)
        from model_designer.postprocess.metadata import save_asset_metadata

        save_asset_metadata(result.metadata, result.meta_path)
        return result

    def start_async_generation(
        self,
        gen_spec: GenerationSpec,
        post_spec: PostProcessSpec,
    ) -> dict[str, Any]:
        """Queue a detached background generation job and return its tracking record."""
        return self._job_store.create_and_launch(gen_spec, post_spec)

    def get_job_status(self, job_id: str) -> dict[str, Any]:
        return self._job_store.get(job_id)

    def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        return self._job_store.list_recent(limit=limit)

    def run_queued_job(self, job_id: str) -> dict[str, Any]:
        """Worker entrypoint executed inside a detached background subprocess."""
        record = self._job_store.update(job_id, status="running")
        try:
            gen_spec, post_spec = self._job_store.deserialize_specs(record)
            result = self.generate_asset(gen_spec, post_spec)
            return self._job_store.update(
                job_id,
                status="succeeded",
                result=result.to_dict(),
                error=None,
            )
        except ModelDesignerError as exc:
            return self._job_store.update(
                job_id,
                status="failed",
                error=exc.to_dict(),
            )
        except Exception as exc:
            return self._job_store.update(
                job_id,
                status="failed",
                error={"error_type": type(exc).__name__, "message": str(exc)},
            )

    def postprocess_asset(
        self,
        *,
        source_glb_path: Path,
        output_dir: Path,
        asset_name: str,
        spec: PostProcessSpec,
    ) -> PipelineResult:
        """Re-scale, rotate (`--yaw`), decimate, or fix PBR materials on an existing GLB."""
        return self._post_processor.process(
            source_glb_path=source_glb_path,
            output_dir=output_dir,
            asset_name=asset_name,
            spec=spec,
            provenance={
                "mode": "postprocess_only",
                "source_glb": str(source_glb_path.resolve()),
            },
        )

    def inspect_asset(
        self,
        *,
        glb_path: Path,
        output_dir: Path | None = None,
        render_preview: bool = True,
        preview_tile_size: int = 384,
    ) -> PipelineResult:
        """Generate `.meta.json` and `.preview.png` for any GLB without modifying it."""
        return self._post_processor.inspect(
            glb_path=glb_path,
            output_dir=output_dir,
            render_preview=render_preview,
            preview_tile_size=preview_tile_size,
        )

    def render_rig_blueprint(
        self,
        *,
        glb_path: Path,
        output_dir: Path | None = None,
        asset_name: str | None = None,
    ) -> BlueprintResult:
        """Render calibrated 3-view orthographic `.blueprint.png` and `.blueprint.json` telemetry."""
        return self._animation_engine.render_blueprint(
            glb_path=glb_path,
            output_dir=output_dir,
            asset_name=asset_name,
        )

    def animate_asset(self, spec: AnimationSpec) -> AnimationResult:
        """Rig and animate a static `.glb` via `humanoid` (MIA) or `custom_dsl`."""
        return self._animation_engine.animate(spec)

    def list_humanoid_clips(self) -> dict[str, Any]:
        """Return catalog of all 46 bundled CC0 humanoid clips, presets, and bone sockets."""
        return self._animation_engine.list_humanoid_clips()

    def manage_server(self, action: str) -> dict[str, Any]:
        """Control the local ComfyUI GPU backend (`status`, `start`, `free_vram`, `stop`)."""
        client = ComfyHttpClient(self._settings.server)
        lifecycle = ComfyServerLifecycle(self._settings, client)

        normalized = action.strip().lower()
        if normalized == "status":
            return lifecycle.status()
        if normalized == "start":
            return lifecycle.ensure_running()
        if normalized in ("free", "free_vram"):
            return lifecycle.free_vram()
        if normalized == "stop":
            return lifecycle.stop()
        raise ConfigurationError(
            f"Unsupported server action {action!r}. Expected status, start, free_vram, or stop."
        )
