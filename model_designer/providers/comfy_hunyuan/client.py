"""HTTP client for communicating with a local ComfyUI server."""

from __future__ import annotations

import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from model_designer.config import ComfyServerConfig
from model_designer.exceptions import BackendServerError, WorkflowExecutionError


class ComfyHttpClient:
    """Thin, single-responsibility HTTP wrapper around ComfyUI's REST endpoints."""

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

    def get_queue(self) -> dict[str, Any]:
        return self._request_json("/queue", timeout=10.0)

    def is_idle(self) -> bool:
        queue = self.get_queue()
        return not queue.get("queue_running") and not queue.get("queue_pending")

    def free_memory(
        self, *, unload_models: bool = True, free_memory: bool = True
    ) -> None:
        """Instruct ComfyUI to unload cached models and release CUDA VRAM."""
        self._request_json(
            "/free",
            payload={"unload_models": unload_models, "free_memory": free_memory},
            timeout=20.0,
        )

    def submit_prompt(
        self, workflow: dict[str, Any], *, client_id: str = "model-designer"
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
                # ComfyUI's single-threaded event loop can briefly stall HTTP responses
                # while loading multi-GB checkpoints or running CPU xatlas UV unwrapping.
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
