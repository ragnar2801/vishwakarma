"""CC0 Quaternius Universal Animation Library registry, genre presets, and bone mappings."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import urllib.request
import zipfile

from model_designer.exceptions import ConfigurationError

_QUATERNIUS_ZIP_URL = (
    "https://github.com/Gold546/UniversalAnimationLibrary/raw/main/"
    "Universal%20Animation%20Library%5BStandard%5D.zip"
)


@dataclass(frozen=True)
class ClipDefinition:
    """Metadata for a single retargetable humanoid animation clip."""

    source_name: str
    default_output_name: str
    category: str
    loop: bool
    root_motion: bool = False
    description: str = ""


HUMANOID_CLIPS: tuple[ClipDefinition, ...] = (
    # Locomotion & Platforming
    ClipDefinition("Idle_Loop", "Idle", "locomotion", True, False, "Relaxed standing breathing loop"),
    ClipDefinition("Walk_Loop", "Walk", "locomotion", True, False, "Standard forward walking cycle"),
    ClipDefinition("Walk_Formal_Loop", "Walk_Formal", "locomotion", True, False, "Upright formal/march walk cycle"),
    ClipDefinition("Jog_Fwd_Loop", "Run", "locomotion", True, False, "Standard game running/jogging cycle"),
    ClipDefinition("Sprint_Loop", "Sprint", "locomotion", True, False, "Fast full-speed sprint cycle"),
    ClipDefinition("Jump_Start", "Jump", "locomotion", False, False, "Takeoff jump impulse"),
    ClipDefinition("Jump_Loop", "Jump_Air", "locomotion", True, False, "Mid-air falling/airborne loop"),
    ClipDefinition("Jump_Land", "Jump_Land", "locomotion", False, False, "Landing recovery impact"),
    ClipDefinition("Crouch_Idle_Loop", "Crouch_Idle", "stealth", True, False, "Stealth crouched idle loop"),
    ClipDefinition("Crouch_Fwd_Loop", "Crouch_Walk", "stealth", True, False, "Stealth crouched forward walk"),
    ClipDefinition("Roll", "Roll", "combat", False, False, "In-place dodge roll"),
    ClipDefinition("Roll_RM", "Roll_RM", "combat", False, True, "Root-motion dodge roll"),
    ClipDefinition("Push_Loop", "Push", "interaction", True, False, "Heavy object pushing loop"),
    ClipDefinition("Swim_Idle_Loop", "Swim_Idle", "swimming", True, False, "Treading water loop"),
    ClipDefinition("Swim_Fwd_Loop", "Swim", "swimming", True, False, "Forward swimming stroke loop"),
    # Melee, Magic & Ranged Combat
    ClipDefinition("Sword_Idle", "Sword_Idle", "combat", True, False, "Ready melee combat stance"),
    ClipDefinition("Sword_Attack", "Sword_Attack", "combat", False, False, "In-place melee slash"),
    ClipDefinition("Sword_Attack_RM", "Sword_Attack_RM", "combat", False, True, "Root-motion lunging melee slash"),
    ClipDefinition("Punch_Enter", "Combat_Stance", "combat", False, False, "Enter unarmed fighting guard"),
    ClipDefinition("Punch_Jab", "Punch_Jab", "combat", False, False, "Quick lead-hand jab"),
    ClipDefinition("Punch_Cross", "Punch_Cross", "combat", False, False, "Power rear-hand cross punch"),
    ClipDefinition("Pistol_Idle_Loop", "Pistol_Idle", "shooter", True, False, "Lowered firearm ready idle"),
    ClipDefinition("Pistol_Aim_Neutral", "Pistol_Aim", "shooter", True, False, "Level forward aim pose"),
    ClipDefinition("Pistol_Aim_Up", "Pistol_Aim_Up", "shooter", True, False, "High upward aim pose"),
    ClipDefinition("Pistol_Aim_Down", "Pistol_Aim_Down", "shooter", True, False, "Low downward aim pose"),
    ClipDefinition("Pistol_Shoot", "Pistol_Shoot", "shooter", False, False, "Firearm recoil shot"),
    ClipDefinition("Pistol_Reload", "Pistol_Reload", "shooter", False, False, "Magazine reload sequence"),
    ClipDefinition("Spell_Simple_Enter", "Spell_Enter", "magic", False, False, "Raise hands to channel magic"),
    ClipDefinition("Spell_Simple_Idle_Loop", "Spell_Idle", "magic", True, False, "Channeling spell loop"),
    ClipDefinition("Spell_Simple_Shoot", "Spell_Cast", "magic", False, False, "Cast projectile spell"),
    ClipDefinition("Spell_Simple_Exit", "Spell_Exit", "magic", False, False, "Lower hands from spell stance"),
    # Damage & Death
    ClipDefinition("Hit_Chest", "Hit_Chest", "damage", False, False, "Torso hit flinch reaction"),
    ClipDefinition("Hit_Head", "Hit_Head", "damage", False, False, "Head hit stagger reaction"),
    ClipDefinition("Death01", "Death", "damage", False, False, "Knockout collapse to floor"),
    # Adventure, NPC, Vehicles & Social
    ClipDefinition("Idle_Talking_Loop", "Idle_Talking", "social", True, False, "Standing NPC conversation gestures"),
    ClipDefinition("Idle_Torch_Loop", "Idle_Torch", "exploration", True, False, "Idle holding raised torch/lantern"),
    ClipDefinition("Interact", "Interact", "interaction", False, False, "Reach out to press/open switch or door"),
    ClipDefinition("PickUp_Table", "PickUp", "interaction", False, False, "Reach and grab item at waist height"),
    ClipDefinition("Fixing_Kneeling", "Fix_Kneeling", "interaction", True, False, "Kneeling crafting/repairing loop"),
    ClipDefinition("Sitting_Enter", "Sit_Enter", "social", False, False, "Sit down onto chair/bench"),
    ClipDefinition("Sitting_Idle_Loop", "Sit_Idle", "social", True, False, "Seated relaxed idle loop"),
    ClipDefinition("Sitting_Talking_Loop", "Sit_Talking", "social", True, False, "Seated conversation loop"),
    ClipDefinition("Sitting_Exit", "Sit_Exit", "social", False, False, "Stand up from seated pose"),
    ClipDefinition("Driving_Loop", "Drive", "vehicle", True, False, "Seated steering wheel driving loop"),
    ClipDefinition("Dance_Loop", "Dance", "social", True, False, "Celebration / victory dance loop"),
    ClipDefinition("A_TPose", "TPose", "reference", False, False, "Reference calibration T-pose"),
)

# Case-insensitive lookup by either source_name OR default_output_name OR common synonyms
_BY_SOURCE: dict[str, ClipDefinition] = {c.source_name: c for c in HUMANOID_CLIPS}
_ALIAS_TO_SOURCE: dict[str, str] = {}
for _c in HUMANOID_CLIPS:
    _ALIAS_TO_SOURCE[_c.source_name.lower()] = _c.source_name
    _ALIAS_TO_SOURCE[_c.default_output_name.lower()] = _c.source_name

_EXTRA_SYNONYMS: dict[str, str] = {
    "jog": "Jog_Fwd_Loop",
    "jump_start": "Jump_Start",
    "fall": "Jump_Loop",
    "fall_loop": "Jump_Loop",
    "hit": "Hit_Chest",
    "damage": "Hit_Chest",
    "die": "Death01",
    "attack": "Sword_Attack",
    "shoot": "Pistol_Shoot",
    "reload": "Pistol_Reload",
    "talk": "Idle_Talking_Loop",
    "sit": "Sitting_Idle_Loop",
    "crouch": "Crouch_Idle_Loop",
    "cast": "Spell_Simple_Shoot",
}
_ALIAS_TO_SOURCE.update(_EXTRA_SYNONYMS)

CLIP_PRESETS: dict[str, list[str]] = {
    "locomotion_basic": ["Idle", "Walk", "Run", "Jump"],
    "platformer": [
        "Idle",
        "Walk",
        "Run",
        "Sprint",
        "Jump",
        "Jump_Air",
        "Jump_Land",
        "Roll",
        "Dance",
    ],
    "action_rpg": [
        "Idle",
        "Walk",
        "Run",
        "Sprint",
        "Jump",
        "Roll",
        "Sword_Idle",
        "Sword_Attack",
        "Spell_Cast",
        "Hit_Chest",
        "Death",
    ],
    "shooter": [
        "Idle",
        "Walk",
        "Run",
        "Crouch_Idle",
        "Crouch_Walk",
        "Pistol_Idle",
        "Pistol_Aim",
        "Pistol_Shoot",
        "Pistol_Reload",
        "Hit_Chest",
        "Death",
    ],
    "brawler": [
        "Idle",
        "Walk",
        "Run",
        "Combat_Stance",
        "Punch_Jab",
        "Punch_Cross",
        "Roll",
        "Hit_Chest",
        "Hit_Head",
        "Death",
    ],
    "adventure_sim": [
        "Idle",
        "Idle_Talking",
        "Walk",
        "Run",
        "Interact",
        "PickUp",
        "Fix_Kneeling",
        "Sit_Idle",
        "Drive",
        "Dance",
    ],
    "stealth": [
        "Idle",
        "Walk",
        "Run",
        "Crouch_Idle",
        "Crouch_Walk",
        "Interact",
        "PickUp",
        "Death",
    ],
    "rts_unit": [
        "Idle",
        "Walk",
        "Run",
        "Sword_Attack",
        "Pistol_Shoot",
        "Hit_Chest",
        "Death",
    ],
    "all": [c.default_output_name for c in HUMANOID_CLIPS if c.source_name != "A_TPose"],
}

MIXAMO_TO_QUAT_CORE_22: dict[str, str] = {
    "mixamorig:Hips": "DEF-hips",
    "mixamorig:Spine": "DEF-spine.001",
    "mixamorig:Spine1": "DEF-spine.002",
    "mixamorig:Spine2": "DEF-spine.003",
    "mixamorig:Neck": "DEF-neck",
    "mixamorig:Head": "DEF-head",
    "mixamorig:LeftShoulder": "DEF-shoulder.L",
    "mixamorig:LeftArm": "DEF-upper_arm.L",
    "mixamorig:LeftForeArm": "DEF-forearm.L",
    "mixamorig:LeftHand": "DEF-hand.L",
    "mixamorig:RightShoulder": "DEF-shoulder.R",
    "mixamorig:RightArm": "DEF-upper_arm.R",
    "mixamorig:RightForeArm": "DEF-forearm.R",
    "mixamorig:RightHand": "DEF-hand.R",
    "mixamorig:LeftUpLeg": "DEF-thigh.L",
    "mixamorig:LeftLeg": "DEF-shin.L",
    "mixamorig:LeftFoot": "DEF-foot.L",
    "mixamorig:LeftToeBase": "DEF-toe.L",
    "mixamorig:RightUpLeg": "DEF-thigh.R",
    "mixamorig:RightLeg": "DEF-shin.R",
    "mixamorig:RightFoot": "DEF-foot.R",
    "mixamorig:RightToeBase": "DEF-toe.R",
}

MIXAMO_TO_QUAT_FINGERS_30: dict[str, str] = {
    "mixamorig:LeftHandThumb1": "DEF-thumb.01.L",
    "mixamorig:LeftHandThumb2": "DEF-thumb.02.L",
    "mixamorig:LeftHandThumb3": "DEF-thumb.03.L",
    "mixamorig:LeftHandIndex1": "DEF-f_index.01.L",
    "mixamorig:LeftHandIndex2": "DEF-f_index.02.L",
    "mixamorig:LeftHandIndex3": "DEF-f_index.03.L",
    "mixamorig:LeftHandMiddle1": "DEF-f_middle.01.L",
    "mixamorig:LeftHandMiddle2": "DEF-f_middle.02.L",
    "mixamorig:LeftHandMiddle3": "DEF-f_middle.03.L",
    "mixamorig:LeftHandRing1": "DEF-f_ring.01.L",
    "mixamorig:LeftHandRing2": "DEF-f_ring.02.L",
    "mixamorig:LeftHandRing3": "DEF-f_ring.03.L",
    "mixamorig:LeftHandPinky1": "DEF-f_pinky.01.L",
    "mixamorig:LeftHandPinky2": "DEF-f_pinky.02.L",
    "mixamorig:LeftHandPinky3": "DEF-f_pinky.03.L",
    "mixamorig:RightHandThumb1": "DEF-thumb.01.R",
    "mixamorig:RightHandThumb2": "DEF-thumb.02.R",
    "mixamorig:RightHandThumb3": "DEF-thumb.03.R",
    "mixamorig:RightHandIndex1": "DEF-f_index.01.R",
    "mixamorig:RightHandIndex2": "DEF-f_index.02.R",
    "mixamorig:RightHandIndex3": "DEF-f_index.03.R",
    "mixamorig:RightHandMiddle1": "DEF-f_middle.01.R",
    "mixamorig:RightHandMiddle2": "DEF-f_middle.02.R",
    "mixamorig:RightHandMiddle3": "DEF-f_middle.03.R",
    "mixamorig:RightHandRing1": "DEF-f_ring.01.R",
    "mixamorig:RightHandRing2": "DEF-f_ring.02.R",
    "mixamorig:RightHandRing3": "DEF-f_ring.03.R",
    "mixamorig:RightHandPinky1": "DEF-f_pinky.01.R",
    "mixamorig:RightHandPinky2": "DEF-f_pinky.02.R",
    "mixamorig:RightHandPinky3": "DEF-f_pinky.03.R",
}

HUMANOID_SOCKETS: dict[str, str] = {
    "hand_r": "mixamorig:RightHand",
    "hand_l": "mixamorig:LeftHand",
    "head": "mixamorig:Head",
    "chest": "mixamorig:Spine2",
    "back": "mixamorig:Spine2",
    "hips": "mixamorig:Hips",
    "foot_r": "mixamorig:RightFoot",
    "foot_l": "mixamorig:LeftFoot",
}


def resolve_humanoid_clips(
    clips: list[str] | dict[str, str] | None = None,
    clip_preset: str | None = None,
) -> list[dict[str, Any]]:
    """Resolve user clip names, aliases, or genre presets into retargeting specs."""
    if clips is None and clip_preset is None:
        clip_preset = "locomotion_basic"

    requested_pairs: list[tuple[str | None, str]] = []
    if clip_preset:
        key = clip_preset.strip().lower()
        if key not in CLIP_PRESETS:
            raise ConfigurationError(
                f"Unknown clip_preset {clip_preset!r}. Available presets: {sorted(CLIP_PRESETS.keys())}"
            )
        for alias in CLIP_PRESETS[key]:
            requested_pairs.append((alias, alias))

    if isinstance(clips, dict):
        for out_name, src_or_alias in clips.items():
            requested_pairs.append((str(out_name).strip(), str(src_or_alias).strip()))
    elif isinstance(clips, list):
        for item in clips:
            token = str(item).strip()
            if "=" in token:
                out_n, src_n = token.split("=", 1)
                requested_pairs.append((out_n.strip(), src_n.strip()))
            elif ":" in token:
                out_n, src_n = token.split(":", 1)
                requested_pairs.append((out_n.strip(), src_n.strip()))
            else:
                requested_pairs.append((token, token))

    resolved: list[dict[str, Any]] = []
    seen_out_names: set[str] = set()
    for custom_out, lookup in requested_pairs:
        src_name = _ALIAS_TO_SOURCE.get(lookup.lower())
        if src_name is None:
            raise ConfigurationError(
                f"Unknown humanoid clip {lookup!r}. Run 'model-designer clips' to view all 46 available clips and presets."
            )
        defn = _BY_SOURCE[src_name]
        out_name = custom_out or defn.default_output_name
        if out_name in seen_out_names:
            continue
        seen_out_names.add(out_name)
        resolved.append(
            {
                "output_name": out_name,
                "source_name": defn.source_name,
                "loop": defn.loop,
                "root_motion": defn.root_motion,
                "category": defn.category,
            }
        )

    if not resolved:
        raise ConfigurationError("At least one humanoid animation clip must be selected.")
    return resolved


def get_humanoid_library_catalog() -> dict[str, Any]:
    """Return structured catalog of all bundled CC0 humanoid clips, presets, and sockets."""
    return {
        "library": "Quaternius Universal Animation Library (Standard Godot/glTF)",
        "license": "CC0 1.0 Public Domain",
        "clip_count": len(HUMANOID_CLIPS),
        "presets": CLIP_PRESETS,
        "sockets": HUMANOID_SOCKETS,
        "clips": [
            {
                "alias": c.default_output_name,
                "source_clip": c.source_name,
                "category": c.category,
                "loop": c.loop,
                "root_motion": c.root_motion,
                "description": c.description,
            }
            for c in HUMANOID_CLIPS
        ],
    }


def ensure_quaternius_library(animations_dir: Path) -> Path:
    """Return path to `AnimationLibrary_Godot_Standard.gltf`, downloading CC0 zip if absent."""
    gltf_path = animations_dir / "AnimationLibrary_Godot_Standard.gltf"
    bin_path = animations_dir / "AnimationLibrary_Godot_Standard.bin"
    if gltf_path.is_file() and bin_path.is_file():
        return gltf_path

    animations_dir.mkdir(parents=True, exist_ok=True)
    zip_tmp = animations_dir / "_quaternius_cc0.zip"
    try:
        req = urllib.request.Request(_QUATERNIUS_ZIP_URL, headers={"User-Agent": "ModelDesigner/1.0"})
        with urllib.request.urlopen(req, timeout=180) as resp, open(zip_tmp, "wb") as fh:
            fh.write(resp.read())
        with zipfile.ZipFile(zip_tmp, "r") as zf:
            for member in zf.namelist():
                base = Path(member).name
                if base in (
                    "AnimationLibrary_Godot_Standard.gltf",
                    "AnimationLibrary_Godot_Standard.bin",
                    "LICENSE",
                    "License.txt",
                ):
                    (animations_dir / base).write_bytes(zf.read(member))
    except Exception as exc:
        raise ConfigurationError(
            f"Missing Quaternius CC0 animation library at {gltf_path} and auto-download failed: {exc}",
            details={"animations_dir": str(animations_dir)},
        ) from exc
    finally:
        zip_tmp.unlink(missing_ok=True)

    if not gltf_path.is_file():
        raise ConfigurationError(f"Quaternius glTF file missing after extraction: {gltf_path}")
    return gltf_path
