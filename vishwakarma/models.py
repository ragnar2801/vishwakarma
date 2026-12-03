"""Pure domain models, presets, and serialization contracts."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
import re
from typing import Any

from vishwakarma.exceptions import ConfigurationError


class QualityPreset(str, Enum):
    """Quality vs. inference speed presets."""

    DRAFT = "draft"
    GAME_FAST = "game_fast"
    GAME_STANDARD = "game_standard"
    HIGH_DETAIL = "high_detail"


class PivotMode(str, Enum):
    """Origin placement conventions for exported game meshes."""

    BOTTOM_CENTER = "bottom-center"
    CENTER = "center"
    KEEP = "keep"


class ScaleAxis(str, Enum):
    """Axis used to normalize real-world dimensions in meters."""

    HEIGHT = "height"
    WIDTH = "width"
    DEPTH = "depth"
    MAX_DIM = "max"


class ExportFormat(str, Enum):
    """Output 3D container format(s) emitted by Vishwakarma."""

    BOTH = "both"
    FBX = "fbx"
    GLB = "glb"


class AnimationMode(str, Enum):
    """Supported local rigging & animation tracks."""

    HUMANOID_RIG = "humanoid_rig"
    HUMANOID = "humanoid"
    CUSTOM_DSL = "custom_dsl"


@dataclass(frozen=True)
class QualityProfile:
    """Backend sampler and mesh extraction parameters for a preset."""

    geometry_steps: int
    octree_resolution: int
    num_chunks: int
    initial_max_faces: int
    paint_steps: int
    view_size: int
    texture_size: int


QUALITY_PROFILES: dict[QualityPreset, QualityProfile] = {
    QualityPreset.DRAFT: QualityProfile(
        geometry_steps=16,
        octree_resolution=192,
        num_chunks=2000,
        initial_max_faces=4000,
        paint_steps=15,
        view_size=512,
        texture_size=1024,
    ),
    QualityPreset.GAME_FAST: QualityProfile(
        geometry_steps=20,
        octree_resolution=256,
        num_chunks=2000,
        initial_max_faces=6000,
        paint_steps=20,
        view_size=512,
        texture_size=1024,
    ),
    QualityPreset.GAME_STANDARD: QualityProfile(
        geometry_steps=25,
        octree_resolution=256,
        num_chunks=2000,
        initial_max_faces=10000,
        paint_steps=28,
        view_size=512,
        texture_size=2048,
    ),
    QualityPreset.HIGH_DETAIL: QualityProfile(
        geometry_steps=30,
        octree_resolution=384,
        num_chunks=2000,
        initial_max_faces=25000,
        paint_steps=30,
        view_size=512,
        texture_size=2048,
    ),
}


def sanitize_asset_name(raw_name: str) -> str:
    """Normalize an asset name into a safe, portable filename stem."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name.strip()).strip("._-")
    if not cleaned:
        raise ConfigurationError(f"Invalid asset name: {raw_name!r}")
    return cleaned


@dataclass(frozen=True)
class GenerationSpec:
    """Specification for generating a 3D mesh from a 2D reference image."""

    image_path: Path
    asset_name: str
    output_dir: Path
    preset: QualityPreset = QualityPreset.GAME_FAST
    textured: bool = True
    remove_background: bool = True
    seed: int = 123
    geometry_steps: int | None = None
    paint_steps: int | None = None
    octree_resolution: int | None = None
    pre_paint_max_faces: int | None = None
    sequential_paint_offload: bool = False
    free_vram_after: bool = True
    provider_name: str = "comfy"
    model: str | None = None
    paint_model: str | None = None
    workflow: str | None = None

    def validate(self) -> None:
        if not self.image_path.exists() or not self.image_path.is_file():
            raise ConfigurationError(
                f"Input reference image does not exist: {self.image_path}"
            )
        if self.seed < 0:
            raise ConfigurationError("Seed must be a non-negative integer.")
        if self.geometry_steps is not None and self.geometry_steps < 1:
            raise ConfigurationError("geometry_steps must be >= 1.")
        if self.paint_steps is not None and self.paint_steps < 1:
            raise ConfigurationError("paint_steps must be >= 1.")
        if self.octree_resolution is not None and self.octree_resolution < 64:
            raise ConfigurationError("octree_resolution must be >= 64.")

    def resolved_profile(self, target_faces_hint: int | None = None) -> QualityProfile:
        """Merge explicit overrides with the selected preset profile."""
        base = QUALITY_PROFILES[self.preset]
        # Decimating during the geometry stage BEFORE UV unwrapping speeds up xatlas
        # dramatically while baking textures directly onto low-poly game UVs.
        if self.pre_paint_max_faces is not None:
            initial_faces = max(500, self.pre_paint_max_faces)
        elif target_faces_hint is not None:
            initial_faces = max(500, target_faces_hint)
        else:
            initial_faces = base.initial_max_faces

        return QualityProfile(
            geometry_steps=self.geometry_steps or base.geometry_steps,
            octree_resolution=self.octree_resolution or base.octree_resolution,
            num_chunks=base.num_chunks,
            initial_max_faces=initial_faces,
            paint_steps=self.paint_steps or base.paint_steps,
            view_size=base.view_size,
            texture_size=base.texture_size,
        )


@dataclass(frozen=True)
class PostProcessSpec:
    """Deterministic post-processing specification for game-ready FBX & GLB assets."""

    target_faces: int | None = 5000
    target_size_meters: float | None = 1.0
    scale_axis: ScaleAxis = ScaleAxis.HEIGHT
    pivot: PivotMode = PivotMode.BOTTOM_CENTER
    yaw_degrees: float = 0.0
    pitch_degrees: float = 0.0
    roll_degrees: float = 0.0
    metallic_factor: float = 0.0
    roughness_factor: float = 0.8
    double_sided: bool = False
    render_preview: bool = True
    preview_tile_size: int = 384
    export_format: ExportFormat = ExportFormat.BOTH

    def validate(self) -> None:
        if self.target_faces is not None and self.target_faces < 100:
            raise ConfigurationError("target_faces must be >= 100 when specified.")
        if self.target_size_meters is not None and self.target_size_meters <= 0:
            raise ConfigurationError("target_size_meters must be > 0 when specified.")
        if not (0.0 <= self.metallic_factor <= 1.0):
            raise ConfigurationError("metallic_factor must be between 0.0 and 1.0.")
        if not (0.0 <= self.roughness_factor <= 1.0):
            raise ConfigurationError("roughness_factor must be between 0.0 and 1.0.")
        if self.preview_tile_size < 128 or self.preview_tile_size > 1024:
            raise ConfigurationError("preview_tile_size must be between 128 and 1024.")


@dataclass(frozen=True)
class RawGenerationArtifact:
    """Output produced by a `MeshGeneratorProvider` prior to game post-processing."""

    raw_glb_path: Path
    textured: bool
    provider_name: str
    elapsed_seconds: float
    texture_atlas_path: Path | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ColliderRecommendation:
    """Physics collider hint tailored for Unity (BoxCollider / CapsuleCollider / SphereCollider)."""

    shape: str
    center_m: list[float]
    size_m: list[float]
    radius_m: float | None = None
    height_m: float | None = None
    rationale: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AssetMetadata:
    """Agent-readable sidecar manifest (.meta.json) describing a 3D game asset."""

    schema_version: str
    name: str
    glb_file: str | None
    glb_path: str | None
    meta_file: str
    meta_path: str
    preview_file: str | None
    preview_path: str | None
    file_size_bytes: int
    coordinate_system: dict[str, str]
    pivot: str
    origin_m: list[float]
    dimensions_m: dict[str, float]
    bounds_min_m: list[float]
    bounds_max_m: list[float]
    geometry: dict[str, Any]
    materials: list[dict[str, Any]]
    collider: dict[str, Any]
    animations: list[str]
    engine_integration: dict[str, Any]
    provenance: dict[str, Any]
    fbx_file: str | None = None
    fbx_path: str | None = None
    fbx_size_bytes: int | None = None
    export_format: str = "both"
    anim_preview_file: str | None = None
    anim_preview_path: str | None = None
    animation_clips: list[dict[str, Any]] = field(default_factory=list)
    rig: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PipelineResult:
    """Final result returned by asset generation or post-processing operations."""

    glb_path: Path | None
    meta_path: Path
    preview_path: Path | None
    metadata: AssetMetadata
    fbx_path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "export_format": self.metadata.export_format,
            "fbx_path": str(self.fbx_path) if self.fbx_path else None,
            "glb_path": str(self.glb_path) if self.glb_path else None,
            "meta_path": str(self.meta_path),
            "preview_path": str(self.preview_path) if self.preview_path else None,
            "metadata": self.metadata.to_dict(),
        }


@dataclass(frozen=True)
class AnimationSpec:
    """Specification for local rigging and optional multi-clip animation of a 3D asset."""

    glb_path: Path
    output_dir: Path
    asset_name: str
    mode: AnimationMode = AnimationMode.HUMANOID
    clips: list[str] | dict[str, str] | None = None
    clip_preset: str | None = None
    dsl_spec: dict[str, Any] | None = None
    dsl_spec_path: Path | None = None
    target_size_meters: float | None = None
    include_fingers: bool = False
    lock_root_xz: bool = False
    render_preview: bool = True
    export_format: ExportFormat = ExportFormat.BOTH

    def validate(self) -> None:
        if not self.glb_path.exists() or not self.glb_path.is_file():
            raise ConfigurationError(f"Source GLB file does not exist: {self.glb_path}")
        if self.target_size_meters is not None and self.target_size_meters <= 0:
            raise ConfigurationError("target_size_meters must be > 0 when specified.")
        if self.mode == AnimationMode.CUSTOM_DSL:
            if self.dsl_spec is None and self.dsl_spec_path is None:
                raise ConfigurationError(
                    "custom_dsl mode requires either inline 'dsl_spec' or 'dsl_spec_path'."
                )
            if self.dsl_spec_path is not None and not self.dsl_spec_path.is_file():
                raise ConfigurationError(
                    f"DSL specification file does not exist: {self.dsl_spec_path}"
                )


@dataclass(frozen=True)
class BlueprintResult:
    """Calibrated 3-view orthographic blueprint and mesh telemetry for DSL rigging."""

    glb_path: Path
    blueprint_png_path: Path
    telemetry_json_path: Path
    telemetry: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "glb_path": str(self.glb_path),
            "blueprint_png_path": str(self.blueprint_png_path),
            "telemetry_json_path": str(self.telemetry_json_path),
            "telemetry": self.telemetry,
        }


@dataclass(frozen=True)
class AnimationResult:
    """Final result returned by humanoid auto-rigging or custom DSL compilation."""

    glb_path: Path | None
    meta_path: Path
    anim_preview_path: Path | None
    preview_path: Path | None
    metadata: AssetMetadata
    diagnostics: dict[str, Any] = field(default_factory=dict)
    fbx_path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "export_format": self.metadata.export_format,
            "fbx_path": str(self.fbx_path) if self.fbx_path else None,
            "glb_path": str(self.glb_path) if self.glb_path else None,
            "meta_path": str(self.meta_path),
            "anim_preview_path": str(self.anim_preview_path) if self.anim_preview_path else None,
            "preview_path": str(self.preview_path) if self.preview_path else None,
            "diagnostics": self.diagnostics,
            "metadata": self.metadata.to_dict(),
        }
