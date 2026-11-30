"""Typed exception hierarchy for the Vishwakarma pipeline."""

from __future__ import annotations

from typing import Any


class VishwakarmaError(Exception):
    """Base error for all predictable Vishwakarma failures."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error_type": self.__class__.__name__,
            "message": self.message,
        }
        if self.details:
            payload["details"] = self.details
        return payload


class ConfigurationError(VishwakarmaError):
    """Raised when paths, weights, or user inputs are invalid or missing."""


class BackendServerError(VishwakarmaError):
    """Raised when the local ComfyUI backend cannot start or respond."""


class WorkflowExecutionError(VishwakarmaError):
    """Raised when a backend generation workflow fails or is interrupted."""


class AssetProcessingError(VishwakarmaError):
    """Raised when mesh geometry, materials, or GLB files fail processing."""


class JobNotFoundError(VishwakarmaError):
    """Raised when an asynchronous generation job ID cannot be found."""
