"""Application-layer use cases decoupling CLI and MCP adapters from infrastructure."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any

from vishwakarma.animation.engine import AnimationEngine
from vishwakarma.config import AppSettings
from vishwakarma.exceptions import ConfigurationError, VishwakarmaError
from vishwakarma.models import (
    AnimationResult,
    AnimationSpec,
    BlueprintResult,
    GenerationSpec,
    PipelineResult,
    PostProcessSpec,
)
from vishwakarma.postprocess.pipeline import AssetPostProcessor
from vishwakarma.preview.renderer import PreviewRenderer
from vishwakarma.providers.base import ProviderRegistry, create_default_registry
from vishwakarma.providers.comfy_hunyuan.client import ComfyHttpClient
from vishwakarma.providers.comfy_hunyuan.lifecycle import ComfyServerLifecycle
from vishwakarma.services.job_store import JobStore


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
        self._post_processor = post_processor or AssetPostProcessor(
            shared_preview, settings.paths
        )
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
        from vishwakarma.postprocess.metadata import save_asset_metadata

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
        except VishwakarmaError as exc:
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

    def list_models(self) -> dict[str, Any]:
        """Return all ComfyUI workflow recipes, installed models, and live node readiness."""
        from vishwakarma.model_catalog import describe_models_status

        installed_nodes: set[str] | None = None
        client = ComfyHttpClient(self._settings.server)
        if client.get_system_stats(timeout=1.5) is not None:
            try:
                installed_nodes = client.get_installed_node_classes(timeout=10.0)
            except Exception:
                installed_nodes = None
        return describe_models_status(self._settings.paths, installed_nodes=installed_nodes)

    def download_model(
        self,
        model_id: str,
        *,
        set_default: bool = True,
        force: bool = False,
        include_paint: bool = False,
    ) -> dict[str, Any]:
        """Provision a 3D model / workflow recipe (nodes + weights) into the configured ComfyUI."""
        from vishwakarma.model_catalog import provision_recipe_or_model

        return provision_recipe_or_model(
            self._settings.paths,
            model_id,
            set_default=set_default,
            force=force,
            include_paint=include_paint,
        )

    def set_default_model(
        self,
        *,
        model: str | None = None,
        paint_model: str | None = None,
    ) -> dict[str, Any]:
        """Persist the user's preferred default 3D model/workflow and/or paint model."""
        from vishwakarma.model_catalog import (
            describe_models_status,
            resolve_paint_model,
            resolve_workflow_recipe,
            save_model_preferences,
        )

        if model:
            r, _ = resolve_workflow_recipe(self._settings.paths, requested_model=model)
            model = r.id
        if paint_model:
            resolve_paint_model(self._settings.paths, paint_model)
        save_model_preferences(
            self._settings.paths,
            default_model=model,
            default_paint_model=paint_model,
        )
        return describe_models_status(self._settings.paths)

    def configure_comfy(
        self,
        *,
        comfy_dir: str | None = None,
        comfy_url: str | None = None,
        comfy_python: str | None = None,
    ) -> dict[str, Any]:
        """Point Vishwakarma at an existing local or remote ComfyUI installation."""
        from vishwakarma.config import AppSettings, save_comfy_overrides

        saved = save_comfy_overrides(
            self._settings.paths.backend_root,
            comfy_dir=comfy_dir,
            comfy_url=comfy_url,
            comfy_python=comfy_python,
        )
        self._settings = AppSettings.load(project_root=self._settings.paths.project_root)
        return {
            "saved_overrides": saved,
            "resolved_comfyui_dir": str(self._settings.paths.comfyui_dir),
            "resolved_comfy_python": str(self._settings.paths.comfy_python_exe),
            "resolved_comfy_url": self._settings.server.base_url,
            "comfy_main_exists": (self._settings.paths.comfyui_dir / "main.py").is_file(),
        }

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
