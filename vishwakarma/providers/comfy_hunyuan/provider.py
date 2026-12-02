"""Backward-compatible alias delegating to the universal `ComfyWorkflowOrchestrator`."""

from __future__ import annotations

from vishwakarma.providers.comfy_orchestrator import ComfyWorkflowOrchestrator


class ComfyHunyuanProvider(ComfyWorkflowOrchestrator):
    """Backward-compatible provider alias for `comfy_hunyuan`."""

    @property
    def name(self) -> str:
        return "comfy_hunyuan"
