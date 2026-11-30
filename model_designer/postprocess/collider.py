"""Heuristic physics collider recommendation for game engines."""

from __future__ import annotations

from model_designer.models import ColliderRecommendation


def recommend_collider(
    bounds_min: list[float],
    bounds_max: list[float],
) -> ColliderRecommendation:
    """Infer a practical physics primitive and exact local offset from AABB bounds."""
    dx = max(1e-4, bounds_max[0] - bounds_min[0])
    dy = max(1e-4, bounds_max[1] - bounds_min[1])
    dz = max(1e-4, bounds_max[2] - bounds_min[2])

    center = [
        round(0.5 * (bounds_min[0] + bounds_max[0]), 4),
        round(0.5 * (bounds_min[1] + bounds_max[1]), 4),
        round(0.5 * (bounds_min[2] + bounds_max[2]), 4),
    ]
    size = [round(dx, 4), round(dy, 4), round(dz, 4)]

    xz_ratio = min(dx, dz) / max(dx, dz)
    xy_ratio = min(dx, dy) / max(dx, dy)
    yz_ratio = min(dy, dz) / max(dy, dz)

    # Nearly equiaxed along all 3 axes -> sphere works well (balls, boulders, orbs)
    if xz_ratio > 0.85 and xy_ratio > 0.85 and yz_ratio > 0.85:
        radius = round(max(dx, dy, dz) * 0.5, 4)
        return ColliderRecommendation(
            shape="sphere",
            center_m=center,
            size_m=size,
            radius_m=radius,
            rationale="Nearly equal X/Y/Z proportions suit a sphere collider.",
        )

    # Tall symmetric upright silhouette -> capsule (characters, pillars, trees, bottles)
    if xz_ratio > 0.78 and dy > 1.35 * max(dx, dz):
        radius = round(0.25 * (dx + dz), 4)
        return ColliderRecommendation(
            shape="capsule",
            center_m=center,
            size_m=size,
            radius_m=radius,
            height_m=round(dy, 4),
            rationale="Tall radially symmetric silhouette suits an upright Y-axis capsule.",
        )

    # Default workhorse for props, crates, furniture, vehicles, weapons
    return ColliderRecommendation(
        shape="box",
        center_m=center,
        size_m=size,
        rationale="Axis-aligned box matches prop bounds cleanly with minimal physics cost.",
    )
