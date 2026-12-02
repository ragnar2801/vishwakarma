"""Extensibility contract and registry for 3D mesh generation providers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from vishwakarma.config import AppSettings
from vishwakarma.exceptions import ConfigurationError
from vishwakarma.models import GenerationSpec, RawGenerationArtifact


class MeshGeneratorProvider(Protocol):
    """Strategy interface implemented by any 3D mesh generation backend."""

    @property
    def name(self) -> str:
        """Unique identifier for this provider."""

    def generate(
        self,
        spec: GenerationSpec,
        *,
        target_faces_hint: int | None = None,
    ) -> RawGenerationArtifact:
        """Generate a raw or textured 3D GLB mesh from `spec`."""


ProviderFactory = Callable[[AppSettings], MeshGeneratorProvider]


class ProviderRegistry:
    """Registry allowing new local or cloud backends to be plugged in cleanly."""

    def __init__(self) -> None:
        self._factories: dict[str, ProviderFactory] = {}

    def register(self, name: str, factory: ProviderFactory) -> None:
        self._factories[name] = factory

    def available_names(self) -> list[str]:
        return sorted(self._factories.keys())

    def create(self, name: str, settings: AppSettings) -> MeshGeneratorProvider:
        factory = self._factories.get(name)
        if factory is None:
            raise ConfigurationError(
                f"Unknown 3D generator provider {name!r}.",
                details={"available_providers": self.available_names()},
            )
        return factory(settings)


def create_default_registry() -> ProviderRegistry:
    """Build the default provider registry with the universal ComfyUI workflow orchestrator."""
    from vishwakarma.providers.comfy_orchestrator import ComfyWorkflowOrchestrator

    registry = ProviderRegistry()
    registry.register("comfy", ComfyWorkflowOrchestrator.from_settings)
    registry.register("comfy_hunyuan", ComfyWorkflowOrchestrator.from_settings)
    return registry
