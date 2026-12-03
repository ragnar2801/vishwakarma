"""Headless Blender GLB-to-FBX exporter producing Unity-native `.fbx` assets."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any

from vishwakarma.exceptions import AssetProcessingError, WorkflowExecutionError

_CONVERT_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "animation"
    / "blender_scripts"
    / "convert_glb_to_fbx.py"
)


def convert_glb_to_unity_fbx(
    *,
    blender_exe: Path,
    in_glb_path: Path,
    out_fbx_path: Path,
    asset_name: str,
    bake_anim: bool = False,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    """Convert a normalized `.glb` into a Unity-compliant binary `.fbx` with embedded PNG textures."""
    resolved_glb = in_glb_path.resolve()
    resolved_fbx = out_fbx_path.resolve()
    resolved_fbx.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="vk_fbx_") as tmp_str:
        tmp_dir = Path(tmp_str)
        tex_dir = tmp_dir / "textures"
        report_json = tmp_dir / "fbx_report.json"
        cfg_json = tmp_dir / "fbx_job.json"
        cfg_json.write_text(
            json.dumps(
                {
                    "in_glb": str(resolved_glb),
                    "out_fbx": str(resolved_fbx),
                    "tex_dir": str(tex_dir),
                    "asset_name": asset_name,
                    "bake_anim": bool(bake_anim),
                    "report_path": str(report_json),
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        cmd = [
            str(blender_exe),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(_CONVERT_SCRIPT),
            "--",
            str(cfg_json),
        ]
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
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
                f"Headless Blender timed out after {timeout_seconds}s exporting FBX {resolved_fbx.name}."
            ) from exc

        if proc.returncode != 0:
            raise WorkflowExecutionError(
                f"Headless Blender failed (exit {proc.returncode}) exporting FBX {resolved_fbx.name}.",
                details={
                    "stderr_tail": (proc.stderr or "")[-2000:],
                    "stdout_tail": (proc.stdout or "")[-2000:],
                },
            )

        if not resolved_fbx.is_file():
            raise AssetProcessingError(f"Expected FBX file was not created: {resolved_fbx}")

        if report_json.is_file():
            return json.loads(report_json.read_text(encoding="utf-8"))
        return {"exported_fbx_size_bytes": resolved_fbx.stat().st_size}
