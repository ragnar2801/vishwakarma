"""Template-driven ComfyUI workflow orchestrator supporting any 3D model or custom API graph."""

from __future__ import annotations

import copy
from dataclasses import replace
import json
from pathlib import Path
import re
import time
from typing import Any
import uuid

from vishwakarma.config import AppSettings
from vishwakarma.exceptions import ConfigurationError, WorkflowExecutionError
from vishwakarma.model_catalog import (
    WorkflowRecipe,
    resolve_paint_model,
    resolve_workflow_recipe,
)
from vishwakarma.models import GenerationSpec, QualityProfile, RawGenerationArtifact
from vishwakarma.providers.comfy_hunyuan.client import ComfyHttpClient
from vishwakarma.providers.comfy_hunyuan.lifecycle import ComfyServerLifecycle
from vishwakarma.providers.image_prep import prepare_reference_image

_VAR_EXACT_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)$")
_VAR_INLINE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

_OUTPUT_NODE_CLASSES = {
    "SaveGLB",
    "Save3DAdvanced",
    "Preview3D",
    "Preview3DAdvanced",
    "Hy3DExportMesh",
    "StableFast3DSave",
    "Trellis2ExportGLB",
    "Trellis2ExportMesh",
}


def render_workflow_template(template: Any, variables: dict[str, Any]) -> Any:
    """Recursively substitute `$var` (typed) and `${var}` (inline string) placeholders."""
    if isinstance(template, dict):
        return {
            str(k): render_workflow_template(v, variables)
            for k, v in template.items()
            if not str(k).startswith("_vk_")
        }
    if isinstance(template, list):
        return [render_workflow_template(item, variables) for item in template]
    if isinstance(template, str):
        exact = _VAR_EXACT_RE.match(template)
        if exact:
            key = exact.group(1)
            if key in variables:
                return variables[key]
        if "${" in template:
            return _VAR_INLINE_RE.sub(
                lambda m: str(variables.get(m.group(1), m.group(0))),
                template,
            )
    return template


def auto_bind_dropin_workflow(
    workflow: dict[str, Any],
    *,
    comfy_image_name: str,
    seed: int,
    steps: int | None,
    filename_prefix: str,
) -> dict[str, Any]:
    """Auto-wire `LoadImage`, `seed`, and `filename_prefix` on a raw user-exported ComfyUI API JSON."""
    bound = copy.deepcopy(workflow)
    for node in bound.values():
        if not isinstance(node, dict):
            continue
        ctype = str(node.get("class_type") or "")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue

        if ctype in ("LoadImage", "LoadImageMask") and "image" in inputs:
            if isinstance(inputs["image"], str):
                inputs["image"] = comfy_image_name

        if "seed" in inputs and isinstance(inputs["seed"], int):
            inputs["seed"] = seed
        if "noise_seed" in inputs and isinstance(inputs["noise_seed"], int):
            inputs["noise_seed"] = seed

        if steps is not None and "steps" in inputs and isinstance(inputs["steps"], int):
            inputs["steps"] = steps

        if ctype in _OUTPUT_NODE_CLASSES and "filename_prefix" in inputs:
            if isinstance(inputs["filename_prefix"], str):
                inputs["filename_prefix"] = filename_prefix

    return bound


def extract_comfy_3d_artifact_ref(
    history_entry: dict[str, Any],
) -> dict[str, str]:
    """Extract `{filename, subfolder, type}` of the generated `.glb` across any ComfyUI 3D node."""
    outputs = history_entry.get("outputs") or {}

    # Pass 1: Standard structured dicts (`SaveGLB` -> "3d", or custom nodes -> "gltf"/"glb"/"mesh"/"files")
    for _node_id, node_out in outputs.items():
        if not isinstance(node_out, dict):
            continue
        for key in ("3d", "gltf", "glb", "mesh", "meshes", "files", "model_file"):
            items = node_out.get(key)
            if isinstance(items, list):
                for entry in items:
                    if isinstance(entry, dict) and entry.get("filename"):
                        fname = str(entry["filename"])
                        if fname.lower().endswith((".glb", ".gltf", ".obj")):
                            return {
                                "filename": fname,
                                "subfolder": str(entry.get("subfolder") or ""),
                                "type": str(entry.get("type") or "output"),
                            }
                    elif isinstance(entry, str) and entry.lower().endswith((".glb", ".gltf", ".obj")):
                        norm = entry.replace("\\", "/").strip("/")
                        p = Path(norm)
                        return {
                            "filename": p.name,
                            "subfolder": "" if str(p.parent) == "." else str(p.parent).replace("\\", "/"),
                            "type": "output",
                        }

        # Pass 2: `Preview3D` / `Hy3DExportMesh` -> `{"result": ["3D/foo.glb"]}`
        result = node_out.get("result")
        if isinstance(result, list):
            for entry in result:
                if isinstance(entry, str) and entry.lower().endswith((".glb", ".gltf", ".obj")):
                    norm = entry.replace("\\", "/").strip("/")
                    p = Path(norm)
                    return {
                        "filename": p.name,
                        "subfolder": "" if str(p.parent) == "." else str(p.parent).replace("\\", "/"),
                        "type": "output",
                    }
                if isinstance(entry, dict) and entry.get("filename"):
                    return {
                        "filename": str(entry["filename"]),
                        "subfolder": str(entry.get("subfolder") or ""),
                        "type": str(entry.get("type") or "output"),
                    }

    raise WorkflowExecutionError(
        "ComfyUI workflow completed, but no exported .glb/.gltf file was found in node outputs.",
        details={"outputs": outputs},
    )


class ComfyWorkflowOrchestrator:
    """Universal 3D generation provider executing parameterized or custom ComfyUI JSON workflows."""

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
    def from_settings(cls, settings: AppSettings) -> ComfyWorkflowOrchestrator:
        client = ComfyHttpClient(settings.server)
        lifecycle = ComfyServerLifecycle(settings, client)
        return cls(settings=settings, client=client, lifecycle=lifecycle)

    @property
    def name(self) -> str:
        return "comfy"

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
        paths = self._settings.paths

        # 1. Ensure ComfyUI is reachable (attaches to running external ComfyUI, or starts local ComfyUI)
        self._lifecycle.ensure_running()
        if self._client.is_idle():
            try:
                self._client.free_memory(unload_models=True, free_memory=True)
            except Exception:
                pass

        # 2. Resolve which workflow recipe / checkpoint / custom JSON to execute
        installed_nodes: set[str] | None = None
        try:
            installed_nodes = self._client.get_installed_node_classes(timeout=15.0)
        except Exception:
            installed_nodes = None

        recipe, checkpoint_name = resolve_workflow_recipe(
            paths,
            requested_model=spec.model,
            requested_workflow=spec.workflow,
            installed_nodes=installed_nodes,
        )
        paint_folder, paint_info = resolve_paint_model(paths, spec.paint_model)

        # Validate required nodes on the connected ComfyUI server before running
        if installed_nodes is not None and recipe.required_nodes:
            missing_nodes = sorted(set(recipe.required_nodes) - installed_nodes)
            # Only require paint nodes when spec.textured is True
            if not spec.textured and recipe.paint_template_path:
                geo_tpl = json.loads(recipe.geometry_template_path.read_text(encoding="utf-8"))
                geo_nodes = {
                    str(n["class_type"])
                    for n in geo_tpl.values()
                    if isinstance(n, dict) and "class_type" in n
                }
                missing_nodes = sorted(geo_nodes - installed_nodes)
            if missing_nodes:
                hint = (
                    f"Run 'vishwakarma models download {recipe.id}' to auto-install its nodes/weights, "
                    "or install the required custom node pack in ComfyUI Manager."
                )
                raise ConfigurationError(
                    f"Connected ComfyUI at {self._client.base_url} is missing nodes required for workflow {recipe.id!r}.",
                    details={
                        "workflow": recipe.id,
                        "missing_nodes": missing_nodes,
                        "custom_node_repo": recipe.custom_node_repo,
                        "hint": hint,
                    },
                )

        profile = spec.resolved_profile(target_faces_hint=target_faces_hint)
        if spec.geometry_steps is None and recipe.recommended_steps:
            profile = replace(profile, geometry_steps=recipe.recommended_steps)
        if spec.paint_steps is None and paint_info and paint_info.recommended_steps:
            profile = replace(profile, paint_steps=paint_info.recommended_steps)

        run_tag = f"{spec.asset_name}_{uuid.uuid4().hex[:8]}"
        prep_png = prepare_reference_image(
            spec.image_path,
            remove_background=spec.remove_background,
            cache_dir=paths.cache_dir,
            canvas_size=recipe.input_canvas_size,
            white_background=False,
        )

        staging_dir = paths.cache_dir / "comfy_downloads"
        staging_dir.mkdir(parents=True, exist_ok=True)
        total_start = time.monotonic()

        try:
            uploaded_image_ref = self._client.upload_image(
                prep_png,
                upload_name=f"vk_{run_tag}.png",
            )

            variables = self._build_template_variables(
                recipe=recipe,
                checkpoint_name=checkpoint_name,
                paint_folder=paint_folder,
                comfy_image_name=uploaded_image_ref,
                spec=spec,
                profile=profile,
                run_tag=run_tag,
                target_faces_hint=target_faces_hint,
            )

            # Stage 1: Execute primary (or geometry) workflow JSON
            geo_start = time.monotonic()
            raw_geo_tpl = json.loads(recipe.geometry_template_path.read_text(encoding="utf-8"))
            if recipe.is_custom_dropin and not self._has_placeholders(raw_geo_tpl):
                geo_graph = auto_bind_dropin_workflow(
                    raw_geo_tpl,
                    comfy_image_name=uploaded_image_ref,
                    seed=spec.seed,
                    steps=spec.geometry_steps,
                    filename_prefix=f"3d/{run_tag}",
                )
            else:
                geo_graph = render_workflow_template(raw_geo_tpl, variables)

            geo_prompt_id = self._client.submit_prompt(
                geo_graph, client_id=f"vk-geo-{run_tag}"
            )
            geo_history = self._client.wait_for_completion(
                geo_prompt_id, stage_name=f"{recipe.id}:geometry"
            )
            geo_ref = extract_comfy_3d_artifact_ref(geo_history)
            local_geo_glb = self._materialize_comfy_output(
                geo_ref, staging_dir / f"{run_tag}_stage1.glb"
            )
            geo_seconds = round(time.monotonic() - geo_start, 2)

            # Single-stage workflows (TRELLIS.2, Hunyuan3D 2.1 native, SF3D, Tripo API, custom JSON)
            # or untextured requests finish right here!
            if not spec.textured or recipe.paint_template_path is None:
                return RawGenerationArtifact(
                    raw_glb_path=local_geo_glb,
                    textured=bool(recipe.single_stage_textured and spec.textured),
                    provider_name=self.name,
                    elapsed_seconds=round(time.monotonic() - total_start, 2),
                    diagnostics={
                        "workflow": recipe.id,
                        "model": checkpoint_name,
                        "comfy_url": self._client.base_url,
                        "geometry_seconds": geo_seconds,
                        "steps": profile.geometry_steps,
                    },
                )

            # Two-stage workflow (e.g. Hunyuan3D Wrapper shape -> Paint 2.0 UV texture)
            try:
                self._client.free_memory(unload_models=True, free_memory=True)
                time.sleep(0.4)
            except Exception:
                pass

            # Resolve path to geometry GLB on the ComfyUI host for Stage 2 (`Hy3DLoadMesh`)
            comfy_side_geo = self._resolve_comfy_host_output_path(geo_ref, local_geo_glb)
            variables["geometry_glb"] = str(comfy_side_geo)

            tex_start = time.monotonic()
            raw_tex_tpl = json.loads(recipe.paint_template_path.read_text(encoding="utf-8"))
            tex_graph = render_workflow_template(raw_tex_tpl, variables)
            tex_prompt_id = self._client.submit_prompt(
                tex_graph, client_id=f"vk-tex-{run_tag}"
            )
            tex_history = self._client.wait_for_completion(
                tex_prompt_id, stage_name=f"{recipe.id}:paint"
            )
            tex_ref = extract_comfy_3d_artifact_ref(tex_history)
            local_tex_glb = self._materialize_comfy_output(
                tex_ref, staging_dir / f"{run_tag}_textured.glb"
            )
            tex_seconds = round(time.monotonic() - tex_start, 2)

            return RawGenerationArtifact(
                raw_glb_path=local_tex_glb,
                textured=True,
                provider_name=self.name,
                elapsed_seconds=round(time.monotonic() - total_start, 2),
                diagnostics={
                    "workflow": recipe.id,
                    "model": checkpoint_name,
                    "paint_model": paint_folder,
                    "comfy_url": self._client.base_url,
                    "geometry_seconds": geo_seconds,
                    "texture_seconds": tex_seconds,
                    "steps": profile.geometry_steps,
                    "paint_steps": profile.paint_steps,
                },
            )
        finally:
            prep_png.unlink(missing_ok=True)
            if spec.free_vram_after and self._client.get_system_stats() is not None:
                try:
                    if self._client.is_idle():
                        self._client.free_memory(unload_models=True, free_memory=True)
                except Exception:
                    pass

    def _materialize_comfy_output(self, ref: dict[str, str], dest: Path) -> Path:
        """Copy directly if ComfyUI output folder is local on disk, else download via HTTP `/view`."""
        sub = ref.get("subfolder") or ""
        fname = ref["filename"]
        local_candidate = (self._settings.paths.comfyui_output_dir / sub / fname).resolve()
        if local_candidate.is_file():
            return local_candidate
        return self._client.download_output_file(
            filename=fname,
            subfolder=sub,
            folder_type=ref.get("type") or "output",
            destination=dest,
        )

    def _resolve_comfy_host_output_path(self, ref: dict[str, str], fallback: Path) -> Path:
        sub = ref.get("subfolder") or ""
        fname = ref["filename"]
        candidate = (self._settings.paths.comfyui_output_dir / sub / fname).resolve()
        return candidate if candidate.is_file() else fallback

    @staticmethod
    def _build_template_variables(
        *,
        recipe: WorkflowRecipe,
        checkpoint_name: str,
        paint_folder: str,
        comfy_image_name: str,
        spec: GenerationSpec,
        profile: QualityProfile,
        run_tag: str,
        target_faces_hint: int | None = None,
    ) -> dict[str, Any]:
        default_hq_faces = 1_000_000 if recipe.id == "trellis2-hq" else 500_000
        hq_faces = (
            max(500, int(target_faces_hint))
            if target_faces_hint is not None
            else default_hq_faces
        )
        return {
            "image": comfy_image_name,
            "seed": int(spec.seed),
            "steps": int(profile.geometry_steps),
            "paint_steps": int(profile.paint_steps),
            "guidance": float(recipe.guidance_scale),
            "scheduler": recipe.scheduler,
            "model": checkpoint_name,
            "paint_model": paint_folder,
            "octree_resolution": int(profile.octree_resolution),
            "num_chunks": int(profile.num_chunks),
            "target_faces": int(profile.initial_max_faces),
            "hq_target_faces": hq_faces,
            "view_size": int(profile.view_size),
            "texture_size": int(profile.texture_size),
            "hq_texture_size": max(2048, int(profile.texture_size)),
            "sequential_offload": bool(spec.sequential_paint_offload),
            "remove_background": False,  # Already isolated on CPU by prepare_reference_image!
            "filename_prefix": f"3d/{run_tag}",
            "atlas_prefix": f"3d/{run_tag}_atlas",
        }

    @staticmethod
    def _has_placeholders(obj: Any) -> bool:
        raw = json.dumps(obj)
        return bool(re.search(r'"\$[A-Za-z_][A-Za-z0-9_]*"|\$\{[A-Za-z_][A-Za-z0-9_]*\}', raw))
