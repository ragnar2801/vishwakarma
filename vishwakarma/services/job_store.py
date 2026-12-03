"""Persistent file-backed job store for non-blocking background 3D generation."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from typing import Any
import uuid

from vishwakarma.config import AppSettings
from vishwakarma.exceptions import JobNotFoundError
from vishwakarma.models import (
    ExportFormat,
    GenerationSpec,
    PivotMode,
    PostProcessSpec,
    QualityPreset,
    ScaleAxis,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    """Manages persistent JSON state and detached subprocess workers for async jobs."""

    def __init__(self, settings: AppSettings) -> None:
        self._settings = settings
        self._jobs_dir = settings.paths.jobs_dir

    def create_and_launch(
        self,
        gen_spec: GenerationSpec,
        post_spec: PostProcessSpec,
    ) -> dict[str, Any]:
        """Persist a new job specification and spawn a detached worker process."""
        gen_spec.validate()
        post_spec.validate()
        self._jobs_dir.mkdir(parents=True, exist_ok=True)

        job_id = f"job_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        record: dict[str, Any] = {
            "job_id": job_id,
            "status": "queued",
            "created_at": _utc_now_iso(),
            "updated_at": _utc_now_iso(),
            "generation_spec": self._serialize_gen_spec(gen_spec),
            "postprocess_spec": self._serialize_post_spec(post_spec),
            "result": None,
            "error": None,
        }
        job_file = self._job_path(job_id)
        self._atomic_write(job_file, record)

        cmd = [
            str(self._settings.paths.python_exe),
            "-m",
            "vishwakarma",
            "run-job",
            "--job-id",
            job_id,
        ]
        creationflags = 0
        if os.name == "nt":
            creationflags = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            )
        log_path = self._jobs_dir / f"{job_id}.log"
        with open(log_path, "ab") as log_handle:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self._settings.paths.project_root),
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=log_handle,
                creationflags=creationflags,
            )

        record["worker_pid"] = proc.pid
        record["log_path"] = str(log_path.resolve())
        self._atomic_write(job_file, record)
        return record

    def get(self, job_id: str) -> dict[str, Any]:
        path = self._job_path(job_id)
        if not path.exists():
            raise JobNotFoundError(f"Generation job {job_id!r} was not found.")
        return json.loads(path.read_text(encoding="utf-8"))

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        if not self._jobs_dir.exists():
            return []
        files = sorted(
            self._jobs_dir.glob("job_*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:limit]
        return [json.loads(f.read_text(encoding="utf-8")) for f in files]

    def update(self, job_id: str, **fields: Any) -> dict[str, Any]:
        record = self.get(job_id)
        record.update(fields)
        record["updated_at"] = _utc_now_iso()
        self._atomic_write(self._job_path(job_id), record)
        return record

    def deserialize_specs(
        self, record: dict[str, Any]
    ) -> tuple[GenerationSpec, PostProcessSpec]:
        raw_gen = record["generation_spec"]
        raw_post = record["postprocess_spec"]
        gen_spec = GenerationSpec(
            image_path=Path(raw_gen["image_path"]),
            asset_name=raw_gen["asset_name"],
            output_dir=Path(raw_gen["output_dir"]),
            preset=QualityPreset(raw_gen["preset"]),
            textured=bool(raw_gen["textured"]),
            remove_background=bool(raw_gen["remove_background"]),
            seed=int(raw_gen["seed"]),
            geometry_steps=raw_gen["geometry_steps"],
            paint_steps=raw_gen["paint_steps"],
            octree_resolution=raw_gen["octree_resolution"],
            pre_paint_max_faces=raw_gen["pre_paint_max_faces"],
            sequential_paint_offload=bool(raw_gen["sequential_paint_offload"]),
            free_vram_after=bool(raw_gen["free_vram_after"]),
            provider_name=raw_gen.get("provider_name", "comfy"),
            model=raw_gen.get("model"),
            paint_model=raw_gen.get("paint_model"),
            workflow=raw_gen.get("workflow"),
        )
        post_spec = PostProcessSpec(
            target_faces=raw_post["target_faces"],
            target_size_meters=raw_post["target_size_meters"],
            scale_axis=ScaleAxis(raw_post["scale_axis"]),
            pivot=PivotMode(raw_post["pivot"]),
            yaw_degrees=float(raw_post["yaw_degrees"]),
            pitch_degrees=float(raw_post["pitch_degrees"]),
            roll_degrees=float(raw_post["roll_degrees"]),
            metallic_factor=float(raw_post["metallic_factor"]),
            roughness_factor=float(raw_post["roughness_factor"]),
            double_sided=bool(raw_post["double_sided"]),
            render_preview=bool(raw_post["render_preview"]),
            preview_tile_size=int(raw_post["preview_tile_size"]),
            export_format=ExportFormat(raw_post.get("export_format", "both")),
        )
        return gen_spec, post_spec

    def _job_path(self, job_id: str) -> Path:
        safe = "".join(c for c in job_id if c.isalnum() or c in ("_", "-"))
        return self._jobs_dir / f"{safe}.json"

    @staticmethod
    def _atomic_write(path: Path, data: dict[str, Any]) -> None:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)

    @staticmethod
    def _serialize_gen_spec(spec: GenerationSpec) -> dict[str, Any]:
        d = asdict(spec)
        d["image_path"] = str(spec.image_path.resolve())
        d["output_dir"] = str(spec.output_dir.resolve())
        d["preset"] = spec.preset.value
        return d

    @staticmethod
    def _serialize_post_spec(spec: PostProcessSpec) -> dict[str, Any]:
        d = asdict(spec)
        d["scale_axis"] = spec.scale_axis.value
        d["pivot"] = spec.pivot.value
        d["export_format"] = spec.export_format.value
        return d
