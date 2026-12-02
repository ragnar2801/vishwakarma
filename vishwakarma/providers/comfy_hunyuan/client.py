"""HTTP client for communicating with any local or remote ComfyUI server."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import uuid

from vishwakarma.config import ComfyServerConfig
from vishwakarma.exceptions import BackendServerError, WorkflowExecutionError


class ComfyHttpClient:
    """Pure-HTTP adapter around ComfyUI's REST API (`/upload/image`, `/prompt`, `/history`, `/view`, `/object_info`)."""

    def __init__(self, config: ComfyServerConfig) -> None:
        self._config = config

    @property
    def base_url(self) -> str:
        return self._config.base_url

    def _request_json(
        self,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        effective_timeout = (
            self._config.request_timeout_seconds if timeout is None else timeout
        )
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = Request(self._config.base_url + path, data=body, headers=headers)
        try:
            with urlopen(req, timeout=effective_timeout) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            raise BackendServerError(
                f"ComfyUI HTTP {exc.code} on {path}",
                details={"status_code": exc.code, "response": error_body},
            ) from exc
        except (URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise BackendServerError(
                f"Unable to reach ComfyUI at {self._config.base_url}{path}: {exc}"
            ) from exc

    def get_system_stats(self, timeout: float = 3.0) -> dict[str, Any] | None:
        """Return `/system_stats` if reachable, or `None` when offline."""
        try:
            return self._request_json("/system_stats", timeout=timeout)
        except BackendServerError:
            return None

    def get_object_info(
        self, node_class: str | None = None, *, timeout: float = 20.0
    ) -> dict[str, Any]:
        """Inspect installed ComfyUI node classes and combo choices via `/object_info`."""
        path = f"/object_info/{node_class}" if node_class else "/object_info"
        return self._request_json(path, timeout=timeout)

    def get_installed_node_classes(self, *, timeout: float = 20.0) -> set[str]:
        """Return the set of registered node `class_type` names on the running ComfyUI server."""
        info = self.get_object_info(timeout=timeout)
        return set(info.keys())

    def upload_image(
        self,
        image_path: Path,
        *,
        upload_name: str | None = None,
        overwrite: bool = True,
    ) -> str:
        """Upload an image file to ComfyUI via `POST /upload/image` and return its ComfyUI input reference."""
        fname = upload_name or image_path.name
        data = image_path.read_bytes()
        boundary = f"----VishwakarmaBoundary{uuid.uuid4().hex}"
        mime = "image/png" if fname.lower().endswith(".png") else "image/jpeg"

        parts: list[bytes] = [
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{fname}"\r\n'
            f"Content-Type: {mime}\r\n\r\n".encode("utf-8"),
            data,
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="overwrite"\r\n\r\n'
            f"{'true' if overwrite else 'false'}\r\n"
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
        body = b"".join(parts)
        req = Request(
            self._config.base_url + "/upload/image",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with urlopen(req, timeout=60.0) as resp:
                res = json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            err = exc.read().decode("utf-8", errors="replace")
            raise BackendServerError(
                f"ComfyUI /upload/image failed with HTTP {exc.code}",
                details={"response": err},
            ) from exc
        except (URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise BackendServerError(f"Failed uploading image to ComfyUI: {exc}") from exc

        name = str(res.get("name") or fname)
        sub = str(res.get("subfolder") or "").strip("/")
        return f"{sub}/{name}" if sub else name

    def download_output_file(
        self,
        *,
        filename: str,
        subfolder: str = "",
        folder_type: str = "output",
        destination: Path,
    ) -> Path:
        """Download a generated `.glb` or `.png` from ComfyUI via `GET /view`."""
        query = urlencode(
            {
                "filename": filename,
                "subfolder": subfolder,
                "type": folder_type,
            }
        )
        req = Request(f"{self._config.base_url}/view?{query}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            with urlopen(req, timeout=120.0) as resp, open(destination, "wb") as fh:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
        except HTTPError as exc:
            raise WorkflowExecutionError(
                f"ComfyUI /view returned HTTP {exc.code} when fetching {subfolder}/{filename}."
            ) from exc
        except (URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise BackendServerError(
                f"Failed downloading output {subfolder}/{filename} from ComfyUI: {exc}"
            ) from exc
        return destination.resolve()

    def get_queue(self) -> dict[str, Any]:
        return self._request_json("/queue", timeout=10.0)

    def is_idle(self) -> bool:
        queue = self.get_queue()
        return not queue.get("queue_running") and not queue.get("queue_pending")

    def free_memory(
        self, *, unload_models: bool = True, free_memory: bool = True
    ) -> None:
        """Instruct ComfyUI to unload cached models and release accelerator memory."""
        self._request_json(
            "/free",
            payload={"unload_models": unload_models, "free_memory": free_memory},
            timeout=20.0,
        )

    def submit_prompt(
        self, workflow: dict[str, Any], *, client_id: str = "vishwakarma"
    ) -> str:
        """Queue an API workflow graph and return its `prompt_id`."""
        result = self._request_json(
            "/prompt",
            payload={"prompt": workflow, "client_id": client_id},
        )
        node_errors = result.get("node_errors")
        if node_errors:
            raise WorkflowExecutionError(
                "ComfyUI rejected workflow graph due to node validation errors.",
                details={"node_errors": node_errors},
            )
        prompt_id = result.get("prompt_id")
        if not prompt_id:
            raise WorkflowExecutionError(
                "ComfyUI did not return a prompt_id.",
                details={"response": result},
            )
        return str(prompt_id)

    def wait_for_completion(
        self,
        prompt_id: str,
        *,
        stage_name: str,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Poll `/history/<prompt_id>` until completion, tolerating heavy load stalls."""
        max_wait = (
            self._config.generation_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        started = time.monotonic()
        consecutive_transient_errors = 0

        while True:
            elapsed = time.monotonic() - started
            if elapsed > max_wait:
                raise WorkflowExecutionError(
                    f"Timed out waiting for {stage_name} workflow ({prompt_id}) after {elapsed:.1f}s."
                )

            try:
                history = self._request_json(f"/history/{prompt_id}", timeout=12.0)
                consecutive_transient_errors = 0
            except BackendServerError:
                consecutive_transient_errors += 1
                if consecutive_transient_errors >= 30:
                    raise BackendServerError(
                        f"Lost connection to ComfyUI during {stage_name} ({prompt_id})."
                    )
                time.sleep(self._config.poll_interval_seconds)
                continue

            if prompt_id in history:
                entry = history[prompt_id]
                status = entry.get("status", {})
                status_str = status.get("status_str")
                if status_str != "success":
                    raise WorkflowExecutionError(
                        f"ComfyUI {stage_name} workflow failed with status {status_str!r}.",
                        details={"prompt_id": prompt_id, "status": status},
                    )
                return entry

            time.sleep(self._config.poll_interval_seconds)
