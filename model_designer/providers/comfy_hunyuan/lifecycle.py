"""Headless lifecycle manager for the local ComfyUI GPU backend process."""

from __future__ import annotations

import os
import subprocess
import time
from typing import Any

from model_designer.config import AppSettings
from model_designer.exceptions import BackendServerError
from model_designer.providers.comfy_hunyuan.client import ComfyHttpClient


class ComfyServerLifecycle:
    """Starts, monitors, frees VRAM on, and stops the local ComfyUI server."""

    def __init__(self, settings: AppSettings, client: ComfyHttpClient) -> None:
        self._settings = settings
        self._client = client

    def status(self) -> dict[str, Any]:
        """Query live server status and GPU memory telemetry."""
        stats = self._client.get_system_stats(timeout=3.0)
        pid = self._read_recorded_pid()
        if stats is None:
            return {
                "running": False,
                "base_url": self._client.base_url,
                "recorded_pid": pid,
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
            "gpu_name": gpu.get("name"),
            "vram_total_mb": round(vram_total / 1048576, 1) if vram_total else None,
            "vram_free_mb": round(vram_free / 1048576, 1) if vram_free else None,
        }

    def ensure_running(self) -> dict[str, Any]:
        """Start ComfyUI headlessly if it is not already listening."""
        current = self.status()
        if current["running"]:
            return current

        paths = self._settings.paths
        server = self._settings.server
        paths.validate_backend_installation()
        paths.logs_dir.mkdir(parents=True, exist_ok=True)
        paths.cache_dir.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env["HF_HOME"] = str(paths.cache_dir / "huggingface")
        env["TORCH_HOME"] = str(paths.cache_dir / "torch")
        env["U2NET_HOME"] = str(paths.cache_dir / "rembg")
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUTF8"] = "1"

        cmd = [
            str(paths.python_exe),
            "-s",
            "main.py",
            "--listen",
            server.host,
            "--port",
            str(server.port),
            "--lowvram",
            "--reserve-vram",
            str(server.reserve_vram_gb),
            "--use-pytorch-cross-attention",
            "--disable-pinned-memory",
            "--disable-dynamic-vram",
            "--disable-comfy-compiler",
        ]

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
                    details={"stderr_tail": tail},
                )
            live = self.status()
            if live["running"]:
                return live
            time.sleep(1.0)

        raise BackendServerError(
            f"Timed out waiting {server.startup_timeout_seconds}s for ComfyUI to start.",
            details={"stderr_tail": self._tail_log(stderr_path)},
        )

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
        """Stop the local ComfyUI process started by ModelDesigner."""
        pid = self._read_recorded_pid()
        if pid is None:
            return {"stopped": False, "reason": "No recorded PID file found."}

        stopped = False
        if os.name == "nt":
            # Verify the PID still corresponds to our backend Python before killing.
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
