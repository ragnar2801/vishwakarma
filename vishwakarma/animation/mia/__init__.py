"""Standalone pure-PyTorch Make-It-Animatable (MIA) inference package."""

from __future__ import annotations

from .dataset_mixamo import (
    BONES_IDX_DICT,
    JOINTS_NUM,
    KINEMATIC_TREE,
    MIXAMO_JOINTS,
    MIXAMO_PREFIX,
    Joint,
)
from .model import PCAE
from .runner import MiaAutoRigger

__all__ = [
    "BONES_IDX_DICT",
    "JOINTS_NUM",
    "KINEMATIC_TREE",
    "MIXAMO_JOINTS",
    "MIXAMO_PREFIX",
    "Joint",
    "MiaAutoRigger",
    "PCAE",
]
