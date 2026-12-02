"""Hardware-agnostic bootstrapper attaching Vishwakarma to an existing ComfyUI or installing one.

Supports:
  - Attaching to ANY existing user ComfyUI installation (`--comfy-dir` / `--comfy-url` / auto-discovered)
  - Or installing a managed ComfyUI if none exists on the machine
  - Provisioning any catalog 3D recipe (`trellis2`, `trellis2-int8`, `hunyuan3d-2.1`,
    `hunyuan3d-2.0`, `hunyuan3d-2.0-turbo`, `hunyuan3d-2.0-mini-turbo`, `sf3d`, `tripo-api`)
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import urllib.request
import zipfile

REPO_ROOT = Path(__file__).resolve().parent
BACKEND_ROOT = REPO_ROOT / "backend"
COMFY_GIT_URL = "https://github.com/Comfy-Org/ComfyUI.git"
COMFY_ZIP_URL = "https://github.com/Comfy-Org/ComfyUI/archive/refs/heads/master.zip"
QUATERNIUS_BASE_URL = (
    "https://raw.githubusercontent.com/J-Ponzo/gltf-universal-animation-library/main"
)


def _log(msg: str) -> None:
    print(f"[setup] {msg}", file=sys.stderr, flush=True)


def detect_host_gpu_vendor() -> tuple[str, list[str]]:
    """Detect installed GPU vendor ('amd', 'nvidia', 'apple', 'intel', or 'cpu')."""
    names: list[str] = []
    sys_name = platform.system().lower()

    if sys_name == "darwin":
        if platform.machine().lower() in ("arm64", "aarch64"):
            return "apple", ["Apple Silicon"]
        return "cpu", []

    if sys_name == "windows":
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            names = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        except Exception:
            pass
    else:
        if shutil.which("nvidia-smi"):
            names.append("NVIDIA GPU")
        if Path("/dev/kfd").exists() or shutil.which("rocminfo"):
            names.append("AMD ROCm GPU")
        if shutil.which("lspci"):
            try:
                proc = subprocess.run(
                    ["lspci"], capture_output=True, text=True, timeout=5, check=False
                )
                for ln in proc.stdout.splitlines():
                    if any(k in ln.lower() for k in ("vga", "3d controller", "display")):
                        names.append(ln.strip())
            except Exception:
                pass

    joined = " | ".join(names).lower()
    if "nvidia" in joined or "geforce" in joined or "rtx" in joined or "quadro" in joined:
        return "nvidia", names
    if "amd" in joined or "radeon" in joined or "rx " in joined:
        return "amd", names
    if "arc" in joined or "intel" in joined:
        return "intel", names
    return "cpu", names


def resolve_compute_backend(requested: str) -> tuple[str, list[str]]:
    vendor, names = detect_host_gpu_vendor()
    if requested != "auto":
        return requested, names

    sys_name = platform.system().lower()
    if vendor == "nvidia":
        return "cuda", names
    if vendor == "amd":
        return ("rocm" if sys_name == "linux" else "directml"), names
    if vendor == "intel" and sys_name == "windows":
        return "directml", names
    if vendor == "apple":
        return "mps", names
    return "cpu", names


def venv_python_path(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def ensure_venv(venv_dir: Path) -> Path:
    py = venv_python_path(venv_dir)
    if py.is_file():
        return py

    _log(f"Creating Vishwakarma virtual environment at {venv_dir} ...")
    venv_dir.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("uv"):
        subprocess.run(["uv", "venv", "--python", "3.12", str(venv_dir)], check=True)
    else:
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)

    subprocess.run([str(py), "-m", "ensurepip", "--upgrade"], check=False)
    return py


def pip_install(py: Path, args: list[str]) -> None:
    if shutil.which("uv"):
        cmd = ["uv", "pip", "install", "--python", str(py), *args]
    else:
        cmd = [str(py), "-m", "pip", "install", "--upgrade", *args]
    subprocess.run(cmd, check=True)


def install_pytorch(py: Path, compute_backend: str) -> None:
    _log(f"Installing PyTorch for compute backend: {compute_backend} ...")
    if compute_backend == "cuda":
        pip_install(
            py,
            [
                "torch",
                "torchvision",
                "torchaudio",
                "--index-url",
                "https://download.pytorch.org/whl/cu128",
            ],
        )
    elif compute_backend == "rocm":
        pip_install(
            py,
            [
                "torch",
                "torchvision",
                "torchaudio",
                "--index-url",
                os.environ.get(
                    "VISHWAKARMA_ROCM_INDEX_URL",
                    "https://download.pytorch.org/whl/rocm6.2.4",
                ),
            ],
        )
    elif compute_backend == "directml":
        pip_install(py, ["torch", "torchvision", "torchaudio", "torch-directml"])
    else:
        pip_install(py, ["torch", "torchvision", "torchaudio"])


def clone_or_download_repo(git_url: str, zip_url: str, dest: Path) -> None:
    if (dest / "main.py").is_file() or (dest / "nodes.py").is_file():
        return

    dest.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("git"):
        _log(f"Cloning {git_url} -> {dest}")
        res = subprocess.run(["git", "clone", "--depth", "1", git_url, str(dest)], check=False)
        if res.returncode == 0:
            return

    _log(f"Downloading archive {zip_url} -> {dest}")
    tmp_zip = dest.parent / f"{dest.name}_tmp.zip"
    req = urllib.request.Request(zip_url, headers={"User-Agent": "Vishwakarma/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp_zip, "wb") as fh:
        shutil.copyfileobj(resp, fh)

    extract_tmp = dest.parent / f"{dest.name}_extract"
    if extract_tmp.exists():
        shutil.rmtree(extract_tmp)
    with zipfile.ZipFile(tmp_zip, "r") as zf:
        zf.extractall(extract_tmp)
    tmp_zip.unlink(missing_ok=True)

    subdirs = [d for d in extract_tmp.iterdir() if d.is_dir()]
    source_dir = subdirs[0] if len(subdirs) == 1 else extract_tmp
    if dest.exists():
        shutil.rmtree(dest)
    shutil.move(str(source_dir), str(dest))
    shutil.rmtree(extract_tmp, ignore_errors=True)


def install_site_paths_pth(py: Path) -> None:
    """Register repo root and pure-PyTorch `custom_rasterizer` fallback in site-packages."""
    out = subprocess.check_output(
        [
            str(py),
            "-c",
            "import site; print([p for p in site.getsitepackages() if 'site-packages' in p][0])",
        ],
        text=True,
    ).strip()
    sp = Path(out)
    pth_file = sp / "vishwakarma_paths.pth"
    fallback_dir = (REPO_ROOT / "vishwakarma" / "rasterizer_fallback").resolve()
    pth_file.write_text(f"{REPO_ROOT.resolve()}\n{fallback_dir}\n", encoding="utf-8")


def install_orchestrator_dependencies(py: Path, managed_comfy_dir: Path | None) -> None:
    if managed_comfy_dir is not None and (managed_comfy_dir / "requirements.txt").is_file():
        _log("Installing managed ComfyUI requirements ...")
        pip_install(py, ["-r", str(managed_comfy_dir / "requirements.txt")])

    _log("Installing Vishwakarma orchestrator, post-processing, rigging, and MCP packages ...")
    pip_install(
        py,
        [
            "aiohttp",
            "trimesh",
            "pymeshlab",
            "pygltflib",
            "rembg[cpu]",
            "onnxruntime",
            "pillow",
            "scipy",
            "numpy",
            "pyyaml",
        ],
    )
    install_site_paths_pth(py)


def ensure_quaternius_animations(anims_dir: Path) -> None:
    anims_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "AnimationLibrary_Godot_Standard.gltf": f"{QUATERNIUS_BASE_URL}/glTF/AnimationLibrary_Godot_Standard.gltf",
        "AnimationLibrary_Godot_Standard.bin": f"{QUATERNIUS_BASE_URL}/glTF/AnimationLibrary_Godot_Standard.bin",
        "LICENSE": f"{QUATERNIUS_BASE_URL}/LICENSE",
    }
    for fname, url in files.items():
        dest = anims_dir / fname
        if dest.is_file() and dest.stat().st_size > 128:
            continue
        _log(f"Downloading Quaternius animation file {fname} ...")
        req = urllib.request.Request(url, headers={"User-Agent": "Vishwakarma/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as fh:
            shutil.copyfileobj(resp, fh)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="setup_pc.py",
        description="Set up Vishwakarma on top of an existing ComfyUI install (or bootstrap one).",
    )
    parser.add_argument(
        "--comfy-dir",
        help="Path to an existing ComfyUI installation on this PC (auto-detected if omitted).",
    )
    parser.add_argument(
        "--comfy-url",
        help="URL of a running ComfyUI server (default: http://127.0.0.1:8188).",
    )
    parser.add_argument(
        "--comfy-python",
        help="Optional Python executable used by your existing ComfyUI installation.",
    )
    parser.add_argument(
        "--backend",
        choices=["auto", "cuda", "rocm", "directml", "mps", "cpu"],
        default="auto",
        help="Compute backend for Vishwakarma's venv (default: auto-detects AMD / NVIDIA / Apple / CPU).",
    )
    parser.add_argument(
        "--model",
        default="trellis2",
        help=(
            "3D model / workflow recipe to provision into ComfyUI "
            "(trellis2, trellis2-int8, hunyuan3d-2.1, hunyuan3d-2.0, hunyuan3d-2.0-turbo, "
            "hunyuan3d-2.0-mini-turbo, sf3d, tripo-api, or 'none')."
        ),
    )
    parser.add_argument(
        "--paint-model",
        default="auto",
        help="Paint model for two-stage Hunyuan3D 2.0 recipes ('auto', 'hunyuan3d-paint-v2-0', 'hunyuan3d-paint-v2-0-turbo', or 'none').",
    )
    parser.add_argument(
        "--skip-animations",
        action="store_true",
        help="Skip downloading Make-It-Animatable weights and Quaternius animation clips.",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Inspect current hardware, ComfyUI attachment, and model readiness without modifying anything.",
    )
    args = parser.parse_args(argv)

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    from vishwakarma.config import AppSettings, save_comfy_overrides
    from vishwakarma.model_catalog import describe_models_status, get_all_recipes
    from vishwakarma.providers.comfy_hunyuan.client import ComfyHttpClient

    compute_backend, gpu_names = resolve_compute_backend(args.backend)

    if not args.check_only and (args.comfy_dir or args.comfy_url or args.comfy_python):
        save_comfy_overrides(
            BACKEND_ROOT,
            comfy_dir=args.comfy_dir,
            comfy_url=args.comfy_url,
            comfy_python=args.comfy_python,
        )

    settings = AppSettings.load(project_root=REPO_ROOT)
    paths = settings.paths
    client = ComfyHttpClient(settings.server)
    live_stats = client.get_system_stats(timeout=2.0)

    if args.check_only:
        live_nodes = None
        if live_stats is not None:
            try:
                live_nodes = client.get_installed_node_classes(timeout=10.0)
            except Exception:
                live_nodes = None
        summary = {
            "detected_gpus": gpu_names,
            "recommended_backend": compute_backend,
            "venv_exists": paths.python_exe.is_file(),
            "comfyui_dir": str(paths.comfyui_dir),
            "comfyui_on_disk": (paths.comfyui_dir / "main.py").is_file(),
            "comfyui_python": str(paths.comfy_python_exe),
            "comfyui_url": settings.server.base_url,
            "comfyui_running_now": live_stats is not None,
            "blender_exe": str(paths.blender_exe) if paths.blender_exe else None,
            "models": describe_models_status(paths, installed_nodes=live_nodes),
        }
        print(json.dumps(summary, indent=2))
        return 0

    _log(f"Detected adapters: {gpu_names or ['None']} -> selected backend: {compute_backend}")

    # 1. Vishwakarma orchestrator/rigging venv
    py = ensure_venv(BACKEND_ROOT / ".venv")
    install_pytorch(py, compute_backend)

    # 2. Attach to existing ComfyUI if present/running, else install managed ComfyUI
    existing_comfy = (paths.comfyui_dir / "main.py").is_file()
    managed_comfy_dir: Path | None = None
    if existing_comfy:
        _log(f"Using existing ComfyUI installation at {paths.comfyui_dir}")
        if paths.comfyui_dir == (BACKEND_ROOT / "ComfyUI").resolve():
            managed_comfy_dir = paths.comfyui_dir
    elif live_stats is not None and args.comfy_url:
        _log(f"Attached to live external ComfyUI server at {settings.server.base_url}")
    else:
        _log(f"No existing ComfyUI found; installing ComfyUI -> {paths.comfyui_dir}")
        clone_or_download_repo(COMFY_GIT_URL, COMFY_ZIP_URL, paths.comfyui_dir)
        managed_comfy_dir = paths.comfyui_dir

    # Also register pure-PyTorch rasterizer fallback in external ComfyUI's site-packages if writable
    settings = AppSettings.load(project_root=REPO_ROOT)
    paths = settings.paths
    if paths.comfy_python_exe.is_file() and paths.comfy_python_exe != py:
        try:
            install_site_paths_pth(paths.comfy_python_exe)
        except Exception:
            pass

    # 3. Orchestrator dependencies
    install_orchestrator_dependencies(py, managed_comfy_dir)

    # 4. Provision chosen 3D recipe/model into ComfyUI
    if args.model.lower() != "none":
        recipes = get_all_recipes(paths)
        chosen_recipe = recipes.get(args.model)
        want_paint = args.paint_model.lower() != "none" and (
            args.paint_model.lower() != "auto"
            or bool(chosen_recipe and chosen_recipe.needs_paint_pipeline)
        )
        dl_cmd = [str(py), "-m", "vishwakarma", "models", "download", args.model]
        if want_paint and args.paint_model.lower() == "auto":
            dl_cmd.append("--include-paint")
        subprocess.run(dl_cmd, cwd=str(REPO_ROOT), check=True)

        if want_paint and args.paint_model.lower() not in ("auto", "none"):
            subprocess.run(
                [str(py), "-m", "vishwakarma", "models", "download", args.paint_model],
                cwd=str(REPO_ROOT),
                check=True,
            )

    # 5. Rigging & Animation assets (MIA + Quaternius)
    if not args.skip_animations:
        _log("Ensuring Make-It-Animatable auto-rigging weights ...")
        subprocess.run(
            [
                str(py),
                "-c",
                (
                    "from vishwakarma.config import AppSettings; "
                    "from vishwakarma.animation.mia.runner import MiaAutoRigger; "
                    "MiaAutoRigger(AppSettings.load().paths.mia_models_dir).ensure_assets()"
                ),
            ],
            cwd=str(REPO_ROOT),
            check=True,
        )
        ensure_quaternius_animations(paths.animations_dir)

    final_settings = AppSettings.load(project_root=REPO_ROOT)
    report = {
        "status": "ready",
        "compute_backend": compute_backend,
        "detected_gpus": gpu_names,
        "comfyui_dir": str(final_settings.paths.comfyui_dir),
        "comfyui_url": final_settings.server.base_url,
        "python_exe": str(py),
        "blender_exe": str(final_settings.paths.blender_exe) if final_settings.paths.blender_exe else None,
        "models": describe_models_status(final_settings.paths),
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
