"""Orchestrates humanoid neural auto-rigging, calibrated rig blueprints, and custom DSL animation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any

import torch

from model_designer.config import AppSettings
from model_designer.exceptions import (
    AssetProcessingError,
    ConfigurationError,
    WorkflowExecutionError,
)
from model_designer.models import (
    AnimationMode,
    AnimationResult,
    AnimationSpec,
    BlueprintResult,
    sanitize_asset_name,
)
from model_designer.postprocess.collider import recommend_collider
from model_designer.postprocess.geometry import (
    compute_scene_bounds,
    count_scene_topology,
    load_glb_scene,
)
from model_designer.postprocess.materials import inspect_glb_materials_and_animations
from model_designer.postprocess.metadata import build_asset_metadata, save_asset_metadata
from model_designer.preview.renderer import PreviewRenderer
from model_designer.providers.comfy_hunyuan.client import ComfyHttpClient
from model_designer.providers.comfy_hunyuan.lifecycle import ComfyServerLifecycle

from .humanoid_library import (
    HUMANOID_SOCKETS,
    MIXAMO_TO_QUAT_CORE_22,
    MIXAMO_TO_QUAT_FINGERS_30,
    ensure_quaternius_library,
    get_humanoid_library_catalog,
    resolve_humanoid_clips,
)
from .mia.runner import MiaAutoRigger
from .sheets import compose_animation_contact_sheet, compose_blueprint_sheet

_SCRIPTS_DIR = Path(__file__).resolve().parent / "blender_scripts"


class AnimationEngine:
    """High-level coordinator for Path A (`humanoid` MIA) and Path B (`custom_dsl`)."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        preview_renderer: PreviewRenderer | None = None,
    ) -> None:
        self._settings = settings
        self._preview_renderer = preview_renderer or PreviewRenderer(settings.paths)
        self._mia_rigger: MiaAutoRigger | None = None

    @property
    def _mia(self) -> MiaAutoRigger:
        if self._mia_rigger is None:
            self._mia_rigger = MiaAutoRigger(self._settings.paths.mia_models_dir)
        return self._mia_rigger

    def list_humanoid_clips(self) -> dict[str, Any]:
        return get_humanoid_library_catalog()

    def render_blueprint(
        self,
        *,
        glb_path: Path,
        output_dir: Path | None = None,
        asset_name: str | None = None,
    ) -> BlueprintResult:
        """Render calibrated 3-view orthographic `.blueprint.png` + `.blueprint.json` telemetry."""
        resolved_glb = glb_path.resolve()
        if not resolved_glb.is_file():
            raise ConfigurationError(f"Input GLB file does not exist: {resolved_glb}")

        safe_name = sanitize_asset_name(asset_name or resolved_glb.stem)
        target_dir = (output_dir or resolved_glb.parent).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)

        blueprint_png = (target_dir / f"{safe_name}.blueprint.png").resolve()
        telemetry_json = (target_dir / f"{safe_name}.blueprint.json").resolve()
        blender_exe = self._settings.paths.require_blender_exe()
        script_path = _SCRIPTS_DIR / "render_blueprint.py"

        with tempfile.TemporaryDirectory(prefix="md_blueprint_") as tmp_str:
            tmp_dir = Path(tmp_str)
            tmp_telemetry = tmp_dir / "telemetry.json"
            self._run_blender_script(
                blender_exe=blender_exe,
                script_path=script_path,
                script_args=[str(resolved_glb), str(tmp_dir), str(tmp_telemetry)],
                timeout_seconds=180,
            )
            telemetry = json.loads(tmp_telemetry.read_text(encoding="utf-8"))
            compose_blueprint_sheet(telemetry, blueprint_png)

        # Strip ephemeral tile paths from persisted telemetry JSON
        clean_telemetry = {k: v for k, v in telemetry.items() if k != "tiles"}
        clean_telemetry["blueprint_file"] = blueprint_png.name
        clean_telemetry["blueprint_path"] = str(blueprint_png)
        telemetry_json.write_text(json.dumps(clean_telemetry, indent=2), encoding="utf-8")

        return BlueprintResult(
            glb_path=resolved_glb,
            blueprint_png_path=blueprint_png,
            telemetry_json_path=telemetry_json,
            telemetry=clean_telemetry,
        )

    def animate(self, spec: AnimationSpec) -> AnimationResult:
        """Rig and animate a static `.glb` via `humanoid` (MIA) or `custom_dsl`."""
        spec.validate()
        if spec.mode == AnimationMode.HUMANOID:
            return self._animate_humanoid(spec)
        if spec.mode == AnimationMode.CUSTOM_DSL:
            return self._animate_custom_dsl(spec)
        raise ConfigurationError(f"Unsupported animation mode: {spec.mode}")

    def _ensure_vram_headroom_for_mia(self, min_free_mb: float = 1400.0) -> None:
        if not torch.cuda.is_available():
            return
        free_bytes, _ = torch.cuda.mem_get_info()
        if (free_bytes / (1024.0 * 1024.0)) >= min_free_mb:
            return
        try:
            client = ComfyHttpClient(self._settings.server)
            if client.is_alive():
                ComfyServerLifecycle(self._settings, client).free_vram()
        except Exception:
            pass
        torch.cuda.empty_cache()

    def _animate_humanoid(self, spec: AnimationSpec) -> AnimationResult:
        started = time.monotonic()
        blender_exe = self._settings.paths.require_blender_exe()
        quat_gltf = ensure_quaternius_library(self._settings.paths.animations_dir)
        resolved_clips = resolve_humanoid_clips(spec.clips, spec.clip_preset)

        safe_name = sanitize_asset_name(spec.asset_name)
        out_dir = spec.output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        src_glb = spec.glb_path.resolve()
        out_glb = (out_dir / f"{safe_name}.glb").resolve()
        out_meta = (out_dir / f"{safe_name}.meta.json").resolve()
        out_anim_png = (out_dir / f"{safe_name}.anim.png").resolve()
        out_preview_png = (out_dir / f"{safe_name}.preview.png").resolve()

        self._ensure_vram_headroom_for_mia()

        bone_map = dict(MIXAMO_TO_QUAT_CORE_22)
        if spec.include_fingers:
            bone_map.update(MIXAMO_TO_QUAT_FINGERS_30)

        with tempfile.TemporaryDirectory(prefix="md_humanoid_") as tmp_str:
            tmp_dir = Path(tmp_str)
            # Copy source GLB if in-place overwrite (`src_glb == out_glb`)
            input_for_blender = src_glb
            if src_glb == out_glb:
                input_for_blender = tmp_dir / "source_input.glb"
                shutil.copy2(src_glb, input_for_blender)

            mia_npz = tmp_dir / "mia_pred.npz"
            mia_stats = self._mia.predict_to_npz(
                glb_path=input_for_blender,
                out_npz_path=mia_npz,
                merge_fingers=not spec.include_fingers,
            )

            report_json = tmp_dir / "retarget_report.json"
            frames_dir = tmp_dir / "frames"
            job_cfg = {
                "orig_glb": str(input_for_blender),
                "mia_npz": str(mia_npz),
                "mixamo_fbx": str(self._mia.mixamo_template_fbx),
                "quat_gltf": str(quat_gltf),
                "out_glb": str(out_glb),
                "report_path": str(report_json),
                "frames_dir": str(frames_dir),
                "rig_name": f"{safe_name}_Rig",
                "target_size_meters": spec.target_size_meters,
                "include_fingers": spec.include_fingers,
                "lock_root_xz": spec.lock_root_xz,
                "render_preview": spec.render_preview,
                "mixamo_to_quat": bone_map,
                "clips": resolved_clips,
            }
            cfg_path = tmp_dir / "job_config.json"
            cfg_path.write_text(json.dumps(job_cfg, indent=2), encoding="utf-8")

            self._run_blender_script(
                blender_exe=blender_exe,
                script_path=_SCRIPTS_DIR / "retarget_humanoid.py",
                script_args=[str(cfg_path)],
                timeout_seconds=300,
            )
            blender_report = json.loads(report_json.read_text(encoding="utf-8"))

            anim_sheet_path: Path | None = None
            if spec.render_preview and blender_report.get("rendered_rows"):
                anim_sheet_path = compose_animation_contact_sheet(
                    rendered_rows=blender_report["rendered_rows"],
                    header_title=(
                        f"HUMANOID ANIMATION QA: {out_glb.name}  |  MIA ({mia_stats['inference_seconds']}s, "
                        f"{mia_stats['peak_allocated_vram_mb']}MB VRAM)  |  "
                        f"Verts: {blender_report.get('reimported_glb_vertices')}  |  "
                        f"{len(blender_report['clips'])} Clips"
                    ),
                    output_png_path=out_anim_png,
                )

        total_seconds = round(time.monotonic() - started, 2)
        rig_manifest = {
            "mode": "humanoid",
            "rig_type": "mixamo_52" if spec.include_fingers else "mixamo_22",
            "bone_count": blender_report["bone_count"],
            "bones": blender_report["bones"],
            "sockets": HUMANOID_SOCKETS,
            "include_fingers": spec.include_fingers,
            "lock_root_xz": spec.lock_root_xz,
        }
        diagnostics = {
            "mia": mia_stats,
            "retarget_and_export_seconds": blender_report["retarget_and_export_seconds"],
            "total_animation_seconds": total_seconds,
            "reimported_glb_vertices": blender_report.get("reimported_glb_vertices"),
            "reimported_glb_triangles": blender_report.get("reimported_glb_triangles"),
        }
        return self._finalize_animated_asset(
            safe_name=safe_name,
            source_glb=src_glb,
            out_glb=out_glb,
            out_meta=out_meta,
            out_preview_png=out_preview_png if spec.render_preview else None,
            anim_sheet_path=anim_sheet_path,
            clips_info=blender_report["clips"],
            rig_manifest=rig_manifest,
            diagnostics=diagnostics,
        )

    def _animate_custom_dsl(self, spec: AnimationSpec) -> AnimationResult:
        started = time.monotonic()
        blender_exe = self._settings.paths.require_blender_exe()

        if spec.dsl_spec is not None:
            dsl_dict = dict(spec.dsl_spec)
        else:
            assert spec.dsl_spec_path is not None
            try:
                dsl_dict = json.loads(spec.dsl_spec_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ConfigurationError(
                    f"Invalid JSON in DSL spec {spec.dsl_spec_path}: {exc}"
                ) from exc

        self._validate_dsl_dict(dsl_dict)

        safe_name = sanitize_asset_name(spec.asset_name)
        out_dir = spec.output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        src_glb = spec.glb_path.resolve()
        out_glb = (out_dir / f"{safe_name}.glb").resolve()
        out_meta = (out_dir / f"{safe_name}.meta.json").resolve()
        out_anim_png = (out_dir / f"{safe_name}.anim.png").resolve()
        out_preview_png = (out_dir / f"{safe_name}.preview.png").resolve()

        with tempfile.TemporaryDirectory(prefix="md_dsl_") as tmp_str:
            tmp_dir = Path(tmp_str)
            input_for_blender = src_glb
            if src_glb == out_glb:
                input_for_blender = tmp_dir / "source_input.glb"
                shutil.copy2(src_glb, input_for_blender)

            report_json = tmp_dir / "dsl_report.json"
            frames_dir = tmp_dir / "frames"
            job_cfg = {
                "orig_glb": str(input_for_blender),
                "out_glb": str(out_glb),
                "report_path": str(report_json),
                "frames_dir": str(frames_dir),
                "render_preview": spec.render_preview,
                "dsl_spec": dsl_dict,
            }
            cfg_path = tmp_dir / "job_config.json"
            cfg_path.write_text(json.dumps(job_cfg, indent=2), encoding="utf-8")

            self._run_blender_script(
                blender_exe=blender_exe,
                script_path=_SCRIPTS_DIR / "compile_dsl.py",
                script_args=[str(cfg_path)],
                timeout_seconds=240,
            )
            blender_report = json.loads(report_json.read_text(encoding="utf-8"))

            anim_sheet_path: Path | None = None
            if spec.render_preview and blender_report.get("rendered_rows"):
                anim_sheet_path = compose_animation_contact_sheet(
                    rendered_rows=blender_report["rendered_rows"],
                    header_title=(
                        f"CUSTOM DSL ANIMATION QA: {out_glb.name}  |  "
                        f"Bones: {blender_report['bone_count']} ({blender_report['skinning_mode']})  |  "
                        f"Verts: {blender_report.get('reimported_glb_vertices')}  |  "
                        f"{len(blender_report['clips'])} Clips"
                    ),
                    output_png_path=out_anim_png,
                )

        total_seconds = round(time.monotonic() - started, 2)
        rig_manifest = {
            "mode": "custom_dsl",
            "rig_type": str(dsl_dict.get("rig_name", "CustomRig")),
            "skinning": blender_report["skinning_mode"],
            "bone_count": blender_report["bone_count"],
            "bones": blender_report["bones"],
            "sockets": blender_report.get("sockets", {}),
        }
        diagnostics = {
            "welded_vertices": blender_report["welded_vertices"],
            "fallback_weighted_vertices": blender_report["fallback_weighted_vertices"],
            "build_and_export_seconds": blender_report["build_and_export_seconds"],
            "total_animation_seconds": total_seconds,
            "reimported_glb_vertices": blender_report.get("reimported_glb_vertices"),
            "reimported_glb_triangles": blender_report.get("reimported_glb_triangles"),
        }
        return self._finalize_animated_asset(
            safe_name=safe_name,
            source_glb=src_glb,
            out_glb=out_glb,
            out_meta=out_meta,
            out_preview_png=out_preview_png if spec.render_preview else None,
            anim_sheet_path=anim_sheet_path,
            clips_info=blender_report["clips"],
            rig_manifest=rig_manifest,
            diagnostics=diagnostics,
        )

    def _finalize_animated_asset(
        self,
        *,
        safe_name: str,
        source_glb: Path,
        out_glb: Path,
        out_meta: Path,
        out_preview_png: Path | None,
        anim_sheet_path: Path | None,
        clips_info: list[dict[str, Any]],
        rig_manifest: dict[str, Any],
        diagnostics: dict[str, Any],
    ) -> AnimationResult:
        if not out_glb.is_file():
            raise AssetProcessingError(f"Expected animated GLB was not created: {out_glb}")

        scene = load_glb_scene(out_glb)
        verts, tris, watertight = count_scene_topology(scene)
        b_min, b_max, _ = compute_scene_bounds(scene)
        materials_info, animations = inspect_glb_materials_and_animations(out_glb)
        collider = recommend_collider(b_min, b_max)

        rendered_preview: Path | None = None
        if out_preview_png is not None:
            rendered_preview = self._preview_renderer.render_contact_sheet(
                glb_path=out_glb,
                output_png_path=out_preview_png,
                tile_size=384,
                asset_label=safe_name,
            )

        metadata = build_asset_metadata(
            asset_name=safe_name,
            glb_path=out_glb,
            meta_path=out_meta,
            preview_path=rendered_preview,
            pivot="bottom-center",
            bounds_min=b_min,
            bounds_max=b_max,
            vertices=verts,
            triangles=tris,
            watertight=watertight,
            materials=materials_info,
            animations=animations,
            collider=collider,
            provenance={
                "mode": f"animate_{rig_manifest['mode']}",
                "source_glb": str(source_glb),
                "diagnostics": diagnostics,
            },
            anim_preview_path=anim_sheet_path,
            animation_clips=clips_info,
            rig=rig_manifest,
        )
        save_asset_metadata(metadata, out_meta)

        return AnimationResult(
            glb_path=out_glb,
            meta_path=out_meta,
            anim_preview_path=anim_sheet_path,
            preview_path=rendered_preview,
            metadata=metadata,
            diagnostics=diagnostics,
        )

    @staticmethod
    def _validate_dsl_dict(spec: dict[str, Any]) -> None:
        bones = spec.get("bones")
        if not isinstance(bones, list) or not bones:
            raise ConfigurationError("DSL spec must contain a non-empty 'bones' list.")
        seen_bones: set[str] = set()
        for idx, b in enumerate(bones):
            if not isinstance(b, dict) or not b.get("name"):
                raise ConfigurationError(f"Bone entry #{idx} is missing a 'name'.")
            bname = str(b["name"])
            if bname in seen_bones:
                raise ConfigurationError(f"Duplicate bone name in DSL spec: {bname!r}")
            seen_bones.add(bname)
            for end_key in ("head", "tail"):
                pt = b.get(end_key)
                if not isinstance(pt, (list, tuple)) or len(pt) != 3:
                    raise ConfigurationError(
                        f"Bone {bname!r} '{end_key}' must be [x, y, z] in glTF meters."
                    )

        anims = spec.get("animations")
        if not isinstance(anims, list) or not anims:
            raise ConfigurationError("DSL spec must contain a non-empty 'animations' list.")
        for idx, a in enumerate(anims):
            if not isinstance(a, dict) or not a.get("name"):
                raise ConfigurationError(f"Animation entry #{idx} is missing a 'name'.")

    @staticmethod
    def _run_blender_script(
        *,
        blender_exe: Path,
        script_path: Path,
        script_args: list[str],
        timeout_seconds: int = 240,
    ) -> None:
        cmd = [
            str(blender_exe),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(script_path),
            "--",
            *script_args,
        ]
        env = os.environ.copy()
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUTF8"] = "1"

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise WorkflowExecutionError(
                f"Headless Blender timed out after {timeout_seconds}s running {script_path.name}."
            ) from exc

        if proc.returncode != 0:
            stderr_tail = (proc.stderr or "")[-2000:]
            stdout_tail = (proc.stdout or "")[-2000:]
            raise WorkflowExecutionError(
                f"Headless Blender failed (exit {proc.returncode}) in {script_path.name}.",
                details={
                    "stderr_tail": stderr_tail,
                    "stdout_tail": stdout_tail,
                },
            )
