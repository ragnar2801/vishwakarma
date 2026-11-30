"""Immutable runtime configuration and backend path resolution."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil

from model_designer.exceptions import ConfigurationError


def _discover_blender_executable() -> Path | None:
    """Locate a local Blender 4.2+ / 5.x executable without requiring user configuration."""
    env_override = os.environ.get("MODEL_DESIGNER_BLENDER_EXE", "").strip()
    if env_override:
        candidate = Path(env_override).expanduser().resolve()
        if candidate.is_file():
            return candidate

    which_hit = shutil.which("blender")
    if which_hit:
        return Path(which_hit).resolve()

    program_files = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    ]
    found: list[Path] = []
    for base in program_files:
        bf_dir = base / "Blender Foundation"
        if bf_dir.is_dir():
            for sub in bf_dir.glob("Blender*"):
                exe = sub / "blender.exe"
                if exe.is_file():
                    found.append(exe.resolve())
    if found:
        found.sort(key=lambda p: p.parent.name, reverse=True)
        return found[0]
    return None


@dataclass(frozen=True)
class BackendPaths:
    """Resolved filesystem locations for the local backend and workspace."""

    project_root: Path
    backend_root: Path
    python_exe: Path
    comfyui_dir: Path
    comfyui_input_dir: Path
    comfyui_output_dir: Path
    custom_nodes_dir: Path
    workflows_dir: Path
    cache_dir: Path
    logs_dir: Path
    pid_file: Path
    jobs_dir: Path
    default_output_dir: Path
    mia_models_dir: Path
    animations_dir: Path
    blender_exe: Path | None = None

    @classmethod
    def from_root(
        cls,
        project_root: Path | None = None,
        *,
        backend_root: Path | None = None,
        default_output_dir: Path | None = None,
        jobs_dir: Path | None = None,
    ) -> BackendPaths:
        resolved_project = (project_root or Path(__file__).resolve().parents[1]).resolve()
        resolved_backend = (
            backend_root
            or Path(os.environ.get("MODEL_DESIGNER_BACKEND_DIR", resolved_project / "backend"))
        ).resolve()
        resolved_output = (
            default_output_dir
            or Path(os.environ.get("MODEL_DESIGNER_OUTPUT_DIR", resolved_project / "output"))
        ).resolve()
        resolved_jobs = (
            jobs_dir
            or Path(os.environ.get("MODEL_DESIGNER_JOBS_DIR", resolved_project / "jobs"))
        ).resolve()

        comfyui_dir = resolved_backend / "ComfyUI"
        logs_dir = resolved_backend / "logs"
        mia_dir = Path(
            os.environ.get("MODEL_DESIGNER_MIA_MODELS_DIR", resolved_backend / "models" / "mia")
        ).resolve()
        anims_dir = Path(
            os.environ.get(
                "MODEL_DESIGNER_ANIMATIONS_DIR",
                resolved_backend / "assets" / "animations" / "quaternius",
            )
        ).resolve()
        return cls(
            project_root=resolved_project,
            backend_root=resolved_backend,
            python_exe=resolved_backend / ".venv" / "Scripts" / "python.exe",
            comfyui_dir=comfyui_dir,
            comfyui_input_dir=comfyui_dir / "input",
            comfyui_output_dir=comfyui_dir / "output",
            custom_nodes_dir=comfyui_dir / "custom_nodes",
            workflows_dir=resolved_backend / "workflows",
            cache_dir=resolved_backend / ".cache",
            logs_dir=logs_dir,
            pid_file=logs_dir / "server.pid",
            jobs_dir=resolved_jobs,
            default_output_dir=resolved_output,
            mia_models_dir=mia_dir,
            animations_dir=anims_dir,
            blender_exe=_discover_blender_executable(),
        )

    def require_blender_exe(self) -> Path:
        """Return a verified headless Blender executable path or raise `ConfigurationError`."""
        if self.blender_exe is not None and self.blender_exe.is_file():
            return self.blender_exe
        raise ConfigurationError(
            "Headless Blender (4.2+ or 5.x) was not found on this machine. "
            "Install Blender or set the MODEL_DESIGNER_BLENDER_EXE environment variable.",
            details={"searched_env": "MODEL_DESIGNER_BLENDER_EXE"},
        )

    def validate_backend_installation(self) -> None:
        """Verify that critical backend runtime components exist on disk."""
        missing: list[str] = []
        required = {
            "Backend directory": self.backend_root,
            "Backend Python (.venv)": self.python_exe,
            "ComfyUI main.py": self.comfyui_dir / "main.py",
            "Hunyuan3D DiT checkpoint": (
                self.comfyui_dir
                / "models"
                / "diffusion_models"
                / "hunyuan3d-dit-v2-0-fp16.safetensors"
            ),
            "Hunyuan3D Paint model": (
                self.comfyui_dir
                / "models"
                / "diffusers"
                / "hunyuan3d-paint-v2-0"
                / "model_index.json"
            ),
        }
        for label, path in required.items():
            if not path.exists():
                missing.append(f"{label}: {path}")
        if missing:
            raise ConfigurationError(
                "Local 3D generation backend is incomplete.",
                details={"missing": missing},
            )


@dataclass(frozen=True)
class ComfyServerConfig:
    """Connection and memory tuning settings for the local ComfyUI process."""

    host: str = "127.0.0.1"
    port: int = 8188
    reserve_vram_gb: float = 1.5
    startup_timeout_seconds: float = 90.0
    request_timeout_seconds: float = 30.0
    generation_timeout_seconds: float = 600.0
    poll_interval_seconds: float = 2.0

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @classmethod
    def from_env(cls) -> ComfyServerConfig:
        return cls(
            host=os.environ.get("MODEL_DESIGNER_COMFY_HOST", "127.0.0.1"),
            port=int(os.environ.get("MODEL_DESIGNER_COMFY_PORT", "8188")),
            reserve_vram_gb=float(os.environ.get("MODEL_DESIGNER_RESERVE_VRAM_GB", "1.5")),
            startup_timeout_seconds=float(
                os.environ.get("MODEL_DESIGNER_STARTUP_TIMEOUT", "90.0")
            ),
            request_timeout_seconds=float(
                os.environ.get("MODEL_DESIGNER_REQUEST_TIMEOUT", "30.0")
            ),
            generation_timeout_seconds=float(
                os.environ.get("MODEL_DESIGNER_GENERATION_TIMEOUT", "600.0")
            ),
            poll_interval_seconds=float(
                os.environ.get("MODEL_DESIGNER_POLL_INTERVAL", "2.0")
            ),
        )


@dataclass(frozen=True)
class AppSettings:
    """Top-level immutable configuration container."""

    paths: BackendPaths
    server: ComfyServerConfig

    @classmethod
    def load(cls, project_root: Path | None = None) -> AppSettings:
        return cls(
            paths=BackendPaths.from_root(project_root=project_root),
            server=ComfyServerConfig.from_env(),
        )
