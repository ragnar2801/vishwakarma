"""Headless lifecycle manager for the local ComfyUI backend across AMD, NVIDIA, MPS, and CPU."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any

from vishwakarma.config import AppSettings
from vishwakarma.exceptions import BackendServerError
from vishwakarma.providers.comfy_hunyuan.client import ComfyHttpClient


class ComfyServerLifecycle:
    """Starts, monitors, frees memory on, and stops the local ComfyUI server."""

    def __init__(self, settings: AppSettings, client: ComfyHttpClient) -> None:
        self._settings = settings
        self._client = client

    def status(self) -> dict[str, Any]:
        """Query live server status and accelerator memory telemetry."""
        stats = self._client.get_system_stats(timeout=3.0)
        pid = self._read_recorded_pid()
        if stats is None:
            hw = self._probe_backend_hardware()
            return {
                "running": False,
                "base_url": self._client.base_url,
                "recorded_pid": pid,
                "detected_accelerator": hw,
            }

        devices = stats.get("devices") or []
        gpu = devices[0] if devices else {}
        vram_total = gpu.get("vram_total")
        vram_free = gpu.get("vram_free")
        return {
            "running": True,
            "base_url": self._client.base_url,
            "recorded_pid": pid,
            "comfyui_version": stats.get("system", {}).get("comfyui_version"),
            "device_type": gpu.get("type"),
            "gpu_name": gpu.get("name"),
            "vram_total_mb": round(vram_total / 1048576, 1) if vram_total else None,
            "vram_free_mb": round(vram_free / 1048576, 1) if vram_free else None,
        }

    def ensure_running(self) -> dict[str, Any]:
        """Start ComfyUI headlessly with hardware-appropriate flags if not already running."""
        current = self.status()
        if current["running"]:
            return current

        paths = self._settings.paths
        server = self._settings.server
        paths.validate_backend_installation()
        paths.logs_dir.mkdir(parents=True, exist_ok=True)
        paths.cache_dir.mkdir(parents=True, exist_ok=True)
        self._sync_bundled_custom_nodes()

        hw = self._probe_backend_hardware()

        env = os.environ.copy()
        env["HF_HOME"] = str(paths.cache_dir / "huggingface")
        env["TORCH_HOME"] = str(paths.cache_dir / "torch")
        env["U2NET_HOME"] = str(paths.cache_dir / "rembg")
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUTF8"] = "1"

        # Append pure-PyTorch `custom_rasterizer` fallback to PYTHONPATH so AMD / non-nvcc
        # setups work out of the box while native wheels in site-packages still take precedence.
        fallback_dir = str(
            (Path(__file__).resolve().parents[2] / "rasterizer_fallback").resolve()
        )
        existing_py_path = env.get("PYTHONPATH", "").strip()
        env["PYTHONPATH"] = (
            f"{existing_py_path}{os.pathsep}{fallback_dir}" if existing_py_path else fallback_dir
        )

        cmd = [
            str(paths.comfy_python_exe),
            "-s",
            "main.py",
            "--listen",
            server.host,
            "--port",
            str(server.port),
            "--use-pytorch-cross-attention",
            "--disable-comfy-compiler",
        ]
        cmd.extend(self._resolve_hardware_flags(hw))
        if server.extra_args:
            cmd.extend(server.extra_args)

        stdout_path = paths.logs_dir / "comfyui-stdout.log"
        stderr_path = paths.logs_dir / "comfyui-stderr.log"
        creationflags = 0
        if os.name == "nt":
            creationflags = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            )

        with (
            open(stdout_path, "ab") as stdout_handle,
            open(stderr_path, "ab") as stderr_handle,
        ):
            proc = subprocess.Popen(
                cmd,
                cwd=str(paths.comfyui_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=stdout_handle,
                stderr=stderr_handle,
                creationflags=creationflags,
            )

        paths.pid_file.write_text(str(proc.pid), encoding="utf-8")

        started = time.monotonic()
        while time.monotonic() - started < server.startup_timeout_seconds:
            exit_code = proc.poll()
            if exit_code is not None:
                tail = self._tail_log(stderr_path)
                raise BackendServerError(
                    f"ComfyUI exited unexpectedly during startup (code {exit_code}).",
                    details={"stderr_tail": tail, "launch_cmd": cmd},
                )
            live = self.status()
            if live["running"]:
                return live
            time.sleep(1.0)

        raise BackendServerError(
            f"Timed out waiting {server.startup_timeout_seconds}s for ComfyUI to start.",
            details={"stderr_tail": self._tail_log(stderr_path), "launch_cmd": cmd},
        )

    def _sync_bundled_custom_nodes(self) -> None:
        """Ensure Vishwakarma's tracked ComfyUI custom nodes (comfy_nodes/*) are installed."""
        bundled = Path(__file__).resolve().parent / "comfy_nodes"
        if not bundled.is_dir():
            return
        for src in bundled.iterdir():
            if not src.is_dir() or src.name.startswith("__"):
                continue
            dst = self._settings.paths.custom_nodes_dir / src.name
            dst.mkdir(parents=True, exist_ok=True)
            for py_file in src.glob("*.py"):
                shutil.copy2(py_file, dst / py_file.name)

    def _probe_backend_hardware(self) -> dict[str, Any]:
        """Detect accelerator backend (CUDA / ROCm / DirectML / MPS / CPU) and VRAM size."""
        py_exe = self._settings.paths.comfy_python_exe
        if not py_exe.is_file():
            py_exe = self._settings.paths.python_exe
        if not py_exe.is_file():
            return {"backend": "unknown", "vram_gb": None, "device_name": None}

        probe_code = (
            "import importlib.util, json\n"
            "info = {'backend': 'cpu', 'vram_gb': None, 'device_name': 'CPU'}\n"
            "try:\n"
            "    import torch\n"
            "    if torch.cuda.is_available():\n"
            "        p = torch.cuda.get_device_properties(0)\n"
            "        hip = getattr(torch.version, 'hip', None)\n"
            "        info = {\n"
            "            'backend': 'rocm' if hip else 'cuda',\n"
            "            'vram_gb': round(p.total_memory / (1024**3), 2),\n"
            "            'device_name': p.name,\n"
            "        }\n"
            "    elif importlib.util.find_spec('torch_directml') is not None:\n"
            "        import torch_directml\n"
            "        info = {'backend': 'directml', 'vram_gb': None, 'device_name': torch_directml.device_name(0)}\n"
            "    elif hasattr(torch.backends, 'mps') and torch.backends.mps.is_available():\n"
            "        info = {'backend': 'mps', 'vram_gb': None, 'device_name': 'Apple Silicon MPS'}\n"
            "except Exception as e:\n"
            "    info['probe_error'] = str(e)\n"
            "print(json.dumps(info))\n"
        )
        try:
            proc = subprocess.run(
                [str(py_exe), "-s", "-c", probe_code],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception:
            pass
        return {"backend": "unknown", "vram_gb": None, "device_name": None}

    def _resolve_hardware_flags(self, hw: dict[str, Any]) -> list[str]:
        """Select ComfyUI device and VRAM flags dynamically instead of hardcoding a GPU."""
        server = self._settings.server
        flags: list[str] = []

        # 1. Device backend selection
        dev_mode = server.device_mode
        detected = hw.get("backend", "unknown")
        if dev_mode == "cpu" or (dev_mode == "auto" and detected == "cpu"):
            flags.append("--cpu")
            return flags
        if dev_mode == "directml" or (dev_mode == "auto" and detected == "directml"):
            flags.append("--directml")
        if detected == "rocm":
            # ComfyUI picks fp16 for the TRELLIS.2 VAEs on ROCm; dense meshes decode NaN vertices
            # (fp16 and bf16 both), leaving an empty mesh -> ApplyTextureToMesh crash.
            flags.append("--fp32-vae")

        # 2. VRAM tier selection
        vram_mode = server.vram_mode
        vram_gb = hw.get("vram_gb")
        if vram_mode == "lowvram":
            flags.extend(["--lowvram", "--disable-pinned-memory"])
        elif vram_mode == "highvram":
            flags.append("--highvram")
        elif vram_mode == "novram":
            flags.append("--novram")
        elif vram_mode == "normal":
            flags.append("--normalvram")
        else:
            # 'auto': only enable lowvram safeguards on <=10 GB cards; let >=12 GB GPUs
            # (e.g. RX 9070 XT 16 GB, RTX 4080/4090) run at full native speed.
            if isinstance(vram_gb, (int, float)) and vram_gb <= 10.5:
                flags.extend(["--lowvram", "--disable-pinned-memory"])
                if server.reserve_vram_gb <= 0:
                    flags.extend(["--reserve-vram", "1.0"])

        if server.reserve_vram_gb > 0:
            flags.extend(["--reserve-vram", str(server.reserve_vram_gb)])

        return flags

    def free_vram(self) -> dict[str, Any]:
        """Unload cached models from VRAM/RAM if the server is running and idle."""
        current = self.status()
        if not current["running"]:
            return current
        if not self._client.is_idle():
            raise BackendServerError(
                "Cannot free VRAM while ComfyUI has active or pending prompts."
            )
        self._client.free_memory(unload_models=True, free_memory=True)
        time.sleep(0.5)
        return self.status()

    def stop(self) -> dict[str, Any]:
        """Stop the local ComfyUI process started by Vishwakarma."""
        pid = self._read_recorded_pid()
        if pid is None:
            return {"stopped": False, "reason": "No recorded PID file found."}

        stopped = False
        if os.name == "nt":
            check = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                check=False,
            )
            if "python" in check.stdout.lower():
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                stopped = True
        else:
            try:
                os.kill(pid, 15)
                stopped = True
            except ProcessLookupError:
                stopped = False

        self._settings.paths.pid_file.unlink(missing_ok=True)
        time.sleep(0.5)
        return {"stopped": stopped, "pid": pid, "running": self.status()["running"]}

    def _read_recorded_pid(self) -> int | None:
        pid_file = self._settings.paths.pid_file
        if not pid_file.exists():
            return None
        try:
            return int(pid_file.read_text(encoding="utf-8").strip())
        except ValueError:
            return None

    @staticmethod
    def _tail_log(path: os.PathLike[str], max_chars: int = 2000) -> str:
        try:
            with open(path, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - max_chars), os.SEEK_SET)
                return handle.read().decode("utf-8", errors="replace")
        except OSError:
            return ""
