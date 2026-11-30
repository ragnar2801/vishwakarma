"""Local 3D rigging, retargeting, calibrated blueprint, and custom DSL animation engine."""

from __future__ import annotations

from .engine import AnimationEngine
from .humanoid_library import (
    CLIP_PRESETS,
    HUMANOID_CLIPS,
    HUMANOID_SOCKETS,
    get_humanoid_library_catalog,
    resolve_humanoid_clips,
)

__all__ = [
    "AnimationEngine",
    "CLIP_PRESETS",
    "HUMANOID_CLIPS",
    "HUMANOID_SOCKETS",
    "get_humanoid_library_catalog",
    "resolve_humanoid_clips",
]
