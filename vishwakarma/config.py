"""Immutable runtime configuration, external ComfyUI discovery, and server settings."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
from urllib.parse import urlparse

from vishwakarma.exceptions import ConfigurationError


def _discover_blender_executable() -> Path | None:
    """Locate a local Blender 4.2+ / 5.x executable without requiring user configuration."""
    env_override = (
        os.environ.get("VISHWAKARMA_BLENDER_EXE", "").strip()
        or os.environ.get("MODEL_DESIGNER_BLENDER_EXE", "").strip()
    )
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


def _comfy_config_path(backend_root: Path) -> Path:
    return backend_root / "comfy-config.json"


def load_comfy_overrides(backend_root: Path) -> dict[str, str]:
    cfg_file = _comfy_config_path(backend_root)
    if not cfg_file.is_file():
        return {}
    try:
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in raw.items() if isinstance(v, str) and v.strip()}
    except Exception:
        return {}


def save_comfy_overrides(
    backend_root: Path,
    *,
    comfy_dir: str | None = None,
    comfy_url: str | None = None,
    comfy_python: str | None = None,
) -> dict[str, str]:
    cfg = load_comfy_overrides(backend_root)
    if comfy_dir is not None:
        cfg["comfy_dir"] = str(Path(comfy_dir).expanduser().resolve()) if comfy_dir else ""
    if comfy_url is not None:
        cfg["comfy_url"] = comfy_url.strip().rstrip("/")
    if comfy_python is not None:
        cfg["comfy_python"] = str(Path(comfy_python).expanduser().resolve()) if comfy_python else ""
    cfg = {k: v for k, v in cfg.items() if v}
    cfg_file = _comfy_config_path(backend_root)
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return cfg


def discover_existing_comfyui_dir(default_managed_dir: Path) -> Path:
    """Resolve ComfyUI root from managed `backend/ComfyUI` or common user installations."""
    if (default_managed_dir / "main.py").is_file():
        return default_managed_dir.resolve()

    home = Path.home()
    candidates = [
        home / "ComfyUI",
        home / "Desktop" / "ComfyUI",
        home / "Documents" / "ComfyUI",
        Path(r"C:\ComfyUI"),
        Path(r"C:\ComfyUI_windows_portable\ComfyUI"),
        home / "ComfyUI_windows_portable" / "ComfyUI",
        Path(os.environ.get("APPDATA", str(home))) / "StabilityMatrix" / "Packages" / "ComfyUI",
        Path(os.environ.get("LOCALAPPDATA", str(home))) / "Programs" / "ComfyUI" / "resources" / "ComfyUI",
    ]
    for cand in candidates:
        try:
            if (cand / "main.py").is_file():
                return cand.resolve()
        except Exception:
            continue
    return default_managed_dir.resolve()


def _discover_comfy_python(comfyui_dir: Path, fallback_venv_py: Path, explicit_py: str = "") -> Path:
    """Locate the Python interpreter belonging to `comfyui_dir` (Portable, venv, or managed)."""
    if explicit_py:
        cand = Path(explicit_py).expanduser().resolve()
        if cand.is_file():
            return cand

    is_win = os.name == "nt"
    venv_rel = Path("Scripts/python.exe") if is_win else Path("bin/python")
    candidates = [
        comfyui_dir.parent / "python_embeded" / ("python.exe" if is_win else "bin/python"),
        comfyui_dir.parent / "python_embedded" / ("python.exe" if is_win else "bin/python"),
        comfyui_dir / ".venv" / venv_rel,
        comfyui_dir / "venv" / venv_rel,
        comfyui_dir.parent / ".venv" / venv_rel,
        comfyui_dir.parent / "venv" / venv_rel,
        fallback_venv_py,
    ]
    for cand in candidates:
        try:
            if cand.is_file():
                return cand.resolve()
        except Exception:
            continue
    return fallback_venv_py


@dataclass(frozen=True)
class BackendPaths:
    """Resolved filesystem locations for Vishwakarma and its connected ComfyUI install."""

    project_root: Path
    backend_root: Path
    python_exe: Path
    comfy_python_exe: Path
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
            or Path(os.environ.get("VISHWAKARMA_BACKEND_DIR", resolved_project / "backend"))
        ).resolve()
        resolved_output = (
            default_output_dir
            or Path(os.environ.get("VISHWAKARMA_OUTPUT_DIR", resolved_project / "output"))
        ).resolve()
        resolved_jobs = (
            jobs_dir
            or Path(os.environ.get("VISHWAKARMA_JOBS_DIR", resolved_project / "jobs"))
        ).resolve()

        overrides = load_comfy_overrides(resolved_backend)
        raw_comfy_dir = (
            os.environ.get("VISHWAKARMA_COMFY_DIR", "").strip()
            or overrides.get("comfy_dir", "").strip()
        )
        if raw_comfy_dir:
            comfyui_dir = Path(raw_comfy_dir).expanduser().resolve()
        else:
            comfyui_dir = discover_existing_comfyui_dir(resolved_backend / "ComfyUI")

        venv_rel = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
        vk_python = resolved_backend / ".venv" / venv_rel

        explicit_comfy_py = (
            os.environ.get("VISHWAKARMA_COMFY_PYTHON", "").strip()
            or overrides.get("comfy_python", "").strip()
        )
        comfy_python = _discover_comfy_python(comfyui_dir, vk_python, explicit_comfy_py)

        logs_dir = resolved_backend / "logs"
        mia_dir = Path(
            os.environ.get("VISHWAKARMA_MIA_MODELS_DIR", resolved_backend / "models" / "mia")
        ).resolve()
        anims_dir = Path(
            os.environ.get(
                "VISHWAKARMA_ANIMATIONS_DIR",
                resolved_backend / "assets" / "animations" / "quaternius",
            )
        ).resolve()
        return cls(
            project_root=resolved_project,
            backend_root=resolved_backend,
            python_exe=vk_python,
            comfy_python_exe=comfy_python,
            comfyui_dir=comfyui_dir,
            comfyui_input_dir=comfyui_dir / "input",
            comfyui_output_dir=comfyui_dir / "output",
            custom_nodes_dir=comfyui_dir / "custom_nodes",
            workflows_dir=resolved_project / "workflows",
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
            "Headless Blender (4.0+ or 5.x) was not found on this machine. "
            "Install Blender, set the VISHWAKARMA_BLENDER_EXE environment variable, "
            "or pass --format glb (export_format='glb') for GLB-only output.",
            details={"searched_env": "VISHWAKARMA_BLENDER_EXE"},
        )

    def validate_backend_installation(self) -> None:
        """Verify that a local ComfyUI installation exists when launching a managed ComfyUI process."""
        missing: list[str] = []
        required = {
            "ComfyUI Python": self.comfy_python_exe,
            "ComfyUI main.py": self.comfyui_dir / "main.py",
        }
        for label, path in required.items():
            if not path.exists():
                missing.append(f"{label}: {path}")
        if missing:
            raise ConfigurationError(
                "No local ComfyUI installation was found to launch. Either start your own ComfyUI "
                "(e.g. ComfyUI Desktop / ComfyUI-Zluda on port 8188), point Vishwakarma to an existing "
                "install via 'vishwakarma server configure --comfy-dir <path>', or run 'python setup_pc.py'.",
                details={"missing": missing},
            )


@dataclass(frozen=True)
class ComfyServerConfig:
    """Connection and hardware-adaptive launch settings for local or external ComfyUI."""

    host: str = "127.0.0.1"
    port: int = 8188
    explicit_base_url: str | None = None
    device_mode: str = "auto"  # auto | gpu | directml | cpu
    vram_mode: str = "auto"    # auto | normal | lowvram | highvram | novram
    reserve_vram_gb: float = 0.0
    extra_args: tuple[str, ...] = ()
    startup_timeout_seconds: float = 120.0
    request_timeout_seconds: float = 30.0
    generation_timeout_seconds: float = 900.0
    poll_interval_seconds: float = 2.0

    @property
    def base_url(self) -> str:
        if self.explicit_base_url:
            return self.explicit_base_url.rstrip("/")
        return f"http://{self.host}:{self.port}"

    @classmethod
    def from_env(cls, backend_root: Path | None = None) -> ComfyServerConfig:
        overrides = load_comfy_overrides(backend_root) if backend_root else {}
        raw_url = (
            os.environ.get("VISHWAKARMA_COMFY_URL", "").strip()
            or overrides.get("comfy_url", "").strip()
        )
        host = os.environ.get("VISHWAKARMA_COMFY_HOST", "127.0.0.1")
        port = int(os.environ.get("VISHWAKARMA_COMFY_PORT", "8188"))
        if raw_url:
            parsed = urlparse(raw_url)
            if parsed.hostname:
                host = parsed.hostname
            if parsed.port:
                port = parsed.port

        raw_extra = os.environ.get("VISHWAKARMA_COMFY_ARGS", "").strip()
        extra = tuple(tok for tok in raw_extra.split() if tok) if raw_extra else ()
        return cls(
            host=host,
            port=port,
            explicit_base_url=raw_url or None,
            device_mode=os.environ.get("VISHWAKARMA_DEVICE_MODE", "auto").strip().lower() or "auto",
            vram_mode=os.environ.get("VISHWAKARMA_VRAM_MODE", "auto").strip().lower() or "auto",
            reserve_vram_gb=float(os.environ.get("VISHWAKARMA_RESERVE_VRAM_GB", "0.0")),
            extra_args=extra,
            startup_timeout_seconds=float(
                os.environ.get("VISHWAKARMA_STARTUP_TIMEOUT", "120.0")
            ),
            request_timeout_seconds=float(
                os.environ.get("VISHWAKARMA_REQUEST_TIMEOUT", "30.0")
            ),
            generation_timeout_seconds=float(
                os.environ.get("VISHWAKARMA_GENERATION_TIMEOUT", "900.0")
            ),
            poll_interval_seconds=float(
                os.environ.get("VISHWAKARMA_POLL_INTERVAL", "2.0")
            ),
        )


@dataclass(frozen=True)
class AppSettings:
    """Top-level immutable configuration container."""

    paths: BackendPaths
    server: ComfyServerConfig

    @classmethod
    def load(cls, project_root: Path | None = None) -> AppSettings:
        paths = BackendPaths.from_root(project_root=project_root)
        return cls(
            paths=paths,
            server=ComfyServerConfig.from_env(backend_root=paths.backend_root),
        )
