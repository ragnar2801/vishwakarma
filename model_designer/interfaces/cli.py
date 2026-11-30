"""Command-line interface adapter for ModelDesigner."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from model_designer.exceptions import ModelDesignerError
from model_designer.models import (
    AnimationMode,
    AnimationSpec,
    GenerationSpec,
    PivotMode,
    PostProcessSpec,
    QualityPreset,
    ScaleAxis,
    sanitize_asset_name,
)
from model_designer.services.asset_service import AssetService


def _add_postprocess_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--size",
        type=float,
        default=1.0,
        help="Target real-world dimension in meters along --scale-axis (default: 1.0). Pass 0 to keep raw scale.",
    )
    parser.add_argument(
        "--scale-axis",
        choices=[a.value for a in ScaleAxis],
        default=ScaleAxis.HEIGHT.value,
        help="Axis normalized to --size meters (default: height).",
    )
    parser.add_argument(
        "--pivot",
        choices=[p.value for p in PivotMode],
        default=PivotMode.BOTTOM_CENTER.value,
        help="Origin placement in exported GLB (default: bottom-center so y=0 sits on floor).",
    )
    parser.add_argument(
        "--target-faces",
        type=int,
        default=5000,
        help="Maximum triangle budget for game engine use (default: 5000). Pass 0 to disable decimation.",
    )
    parser.add_argument(
        "--yaw",
        type=float,
        default=0.0,
        help="Yaw rotation in degrees around +Y (e.g. 90 or -90 to align forward to +Z).",
    )
    parser.add_argument(
        "--pitch",
        type=float,
        default=0.0,
        help="Pitch rotation in degrees around +X.",
    )
    parser.add_argument(
        "--roll",
        type=float,
        default=0.0,
        help="Roll rotation in degrees around +Z.",
    )
    parser.add_argument(
        "--metallic",
        type=float,
        default=0.0,
        help="PBR metallicFactor override [0.0..1.0] (default: 0.0 for proper Three.js diffuse lighting).",
    )
    parser.add_argument(
        "--roughness",
        type=float,
        default=0.8,
        help="PBR roughnessFactor override [0.0..1.0] (default: 0.8).",
    )
    parser.add_argument(
        "--double-sided",
        action="store_true",
        help="Mark GLB materials as doubleSided.",
    )
    parser.add_argument(
        "--no-preview",
        action="store_true",
        help="Skip rendering the 4-view .preview.png contact sheet.",
    )


def _build_post_spec_from_args(args: argparse.Namespace) -> PostProcessSpec:
    target_size = None if args.size <= 0 else float(args.size)
    target_faces = None if args.target_faces <= 0 else int(args.target_faces)
    return PostProcessSpec(
        target_faces=target_faces,
        target_size_meters=target_size,
        scale_axis=ScaleAxis(args.scale_axis),
        pivot=PivotMode(args.pivot),
        yaw_degrees=float(args.yaw),
        pitch_degrees=float(args.pitch),
        roll_degrees=float(args.roll),
        metallic_factor=float(args.metallic),
        roughness_factor=float(args.roughness),
        double_sided=bool(args.double_sided),
        render_preview=not bool(args.no_preview),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="model-designer",
        description="Local Image-to-3D game asset pipeline for Three.js & Unity.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. generate
    gen = sub.add_parser(
        "generate",
        help="Generate a game-ready .glb + .preview.png + .meta.json from an input image.",
    )
    gen.add_argument(
        "--image",
        required=True,
        type=Path,
        help="Path to the 2D reference image (PNG/JPG/WEBP).",
    )
    gen.add_argument(
        "--name",
        help="Asset output stem name (defaults to input image stem).",
    )
    gen.add_argument(
        "--out",
        type=Path,
        help="Destination directory for generated asset bundle (defaults to ./output).",
    )
    gen.add_argument(
        "--preset",
        choices=[p.value for p in QualityPreset],
        default=QualityPreset.GAME_FAST.value,
        help="Quality/speed profile tuned for RTX 2070 Super 8 GB (default: game_fast).",
    )
    gen.add_argument(
        "--no-texture",
        action="store_true",
        help="Generate untextured geometry only (skips Hunyuan3D Paint stage).",
    )
    gen.add_argument(
        "--keep-bg",
        action="store_true",
        help="Disable automatic CPU background removal (use when image already has clean alpha).",
    )
    gen.add_argument("--seed", type=int, default=123, help="Deterministic RNG seed.")
    gen.add_argument(
        "--geometry-steps", type=int, help="Override geometry diffusion step count."
    )
    gen.add_argument(
        "--paint-steps", type=int, help="Override multi-view paint step count."
    )
    gen.add_argument(
        "--octree-resolution",
        type=int,
        help="Override volume octree resolution (e.g. 192, 256, 384).",
    )
    gen.add_argument(
        "--sequential-offload",
        action="store_true",
        help="Enable ultra-low-VRAM sequential CPU offload for Paint.",
    )
    gen.add_argument(
        "--keep-vram",
        action="store_true",
        help="Keep models cached in VRAM after completion (by default VRAM is freed for game engines).",
    )
    gen.add_argument(
        "--async-job",
        action="store_true",
        help="Queue generation in a detached background worker and return a job_id immediately.",
    )
    _add_postprocess_flags(gen)

    # 2. postprocess
    post = sub.add_parser(
        "postprocess",
        help="Fast (<3s) re-orientation, scaling, pivot snapping, decimation, and PBR fix on an existing GLB.",
    )
    post.add_argument("--glb", required=True, type=Path, help="Input .glb file path.")
    post.add_argument("--name", help="Output asset stem (defaults to input GLB stem).")
    post.add_argument(
        "--out",
        type=Path,
        help="Output directory (defaults to ./output).",
    )
    _add_postprocess_flags(post)

    # 3. inspect
    insp = sub.add_parser(
        "inspect",
        help="Inspect any .glb without modifying it and emit .meta.json + 4-view .preview.png.",
    )
    insp.add_argument("--glb", required=True, type=Path, help="Path to .glb file.")
    insp.add_argument(
        "--out",
        type=Path,
        help="Directory for .meta.json and .preview.png (defaults to GLB's parent folder).",
    )
    insp.add_argument(
        "--no-preview",
        action="store_true",
        help="Skip rendering the 4-view .preview.png contact sheet.",
    )

    # 4. animate
    anim = sub.add_parser(
        "animate",
        help="Rig and animate a .glb locally via humanoid (MIA + 46 CC0 clips) or custom_dsl (JSON rig/wave spec).",
    )
    anim.add_argument("--glb", required=True, type=Path, help="Path to source .glb file.")
    anim.add_argument(
        "--mode",
        choices=[m.value for m in AnimationMode],
        default=AnimationMode.HUMANOID.value,
        help="Rigging & animation mode (default: humanoid).",
    )
    anim.add_argument(
        "--clip-preset",
        help="Humanoid clip preset (locomotion_basic, platformer, action_rpg, shooter, brawler, adventure_sim, stealth, rts_unit, all).",
    )
    anim.add_argument(
        "--clips",
        nargs="+",
        help="Explicit humanoid clip names/aliases (e.g. Idle Walk Run Jump Sword_Attack Death).",
    )
    anim.add_argument(
        "--spec",
        type=Path,
        help="Path to declarative JSON rig & animation DSL spec (required when --mode custom_dsl).",
    )
    anim.add_argument(
        "--name",
        help="Output asset stem (defaults to input GLB stem).",
    )
    anim.add_argument(
        "--out",
        type=Path,
        help="Output directory (defaults to input GLB parent folder).",
    )
    anim.add_argument(
        "--size",
        type=float,
        default=0.0,
        help="Optional height override in meters for humanoid mode (default: 0 preserves current GLB height).",
    )
    anim.add_argument(
        "--fingers",
        action="store_true",
        help="Retain all 52 Mixamo body+finger bones instead of default 22-bone merged-hand game rig.",
    )
    anim.add_argument(
        "--lock-root-xz",
        action="store_true",
        help="Zero horizontal XZ root translation on Hips during humanoid retargeting.",
    )
    anim.add_argument(
        "--no-preview",
        action="store_true",
        help="Skip rendering <name>.anim.png and <name>.preview.png contact sheets.",
    )

    # 5. blueprint
    bp = sub.add_parser(
        "blueprint",
        help="Render calibrated 3-view orthographic .blueprint.png + .blueprint.json telemetry for custom_dsl rigging.",
    )
    bp.add_argument("--glb", required=True, type=Path, help="Path to static .glb file.")
    bp.add_argument("--name", help="Optional output stem name.")
    bp.add_argument(
        "--out",
        type=Path,
        help="Output directory (defaults to GLB parent folder).",
    )

    # 6. clips
    sub.add_parser(
        "clips",
        help="List all 46 bundled CC0 humanoid animation clips, genre presets, and bone sockets.",
    )

    # 7. server
    srv = sub.add_parser(
        "server",
        help="Manage the local headless ComfyUI GPU server.",
    )
    srv.add_argument(
        "action",
        choices=["status", "start", "free", "stop"],
        help="Lifecycle action to run.",
    )

    # 5. job
    job = sub.add_parser("job", help="Inspect asynchronous background generation jobs.")
    job_sub = job.add_subparsers(dest="job_action", required=True)
    job_status = job_sub.add_parser("status", help="Check status of a queued job.")
    job_status.add_argument("--job-id", required=True, help="Job identifier.")
    job_list = job_sub.add_parser("list", help="List recent async jobs.")
    job_list.add_argument("--limit", type=int, default=20)

    # 6. internal detached worker command
    worker = sub.add_parser("run-job", help=argparse.SUPPRESS)
    worker.add_argument("--job-id", required=True)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    json_stdout = sys.stdout
    sys.stdout = sys.stderr
    service = AssetService.create_default()

    try:
        if args.command == "generate":
            image_path = args.image.resolve()
            asset_name = sanitize_asset_name(args.name or image_path.stem)
            out_dir = (args.out or service.settings.paths.default_output_dir).resolve()
            post_spec = _build_post_spec_from_args(args)
            gen_spec = GenerationSpec(
                image_path=image_path,
                asset_name=asset_name,
                output_dir=out_dir,
                preset=QualityPreset(args.preset),
                textured=not bool(args.no_texture),
                remove_background=not bool(args.keep_bg),
                seed=int(args.seed),
                geometry_steps=args.geometry_steps,
                paint_steps=args.paint_steps,
                octree_resolution=args.octree_resolution,
                sequential_paint_offload=bool(args.sequential_offload),
                free_vram_after=not bool(args.keep_vram),
            )
            if args.async_job:
                payload = service.start_async_generation(gen_spec, post_spec)
            else:
                payload = service.generate_asset(gen_spec, post_spec).to_dict()

        elif args.command == "postprocess":
            source_glb = args.glb.resolve()
            asset_name = sanitize_asset_name(args.name or source_glb.stem)
            out_dir = (args.out or service.settings.paths.default_output_dir).resolve()
            post_spec = _build_post_spec_from_args(args)
            payload = service.postprocess_asset(
                source_glb_path=source_glb,
                output_dir=out_dir,
                asset_name=asset_name,
                spec=post_spec,
            ).to_dict()

        elif args.command == "inspect":
            payload = service.inspect_asset(
                glb_path=args.glb.resolve(),
                output_dir=args.out.resolve() if args.out else None,
                render_preview=not bool(args.no_preview),
            ).to_dict()

        elif args.command == "animate":
            source_glb = args.glb.resolve()
            asset_name = sanitize_asset_name(args.name or source_glb.stem)
            out_dir = (args.out or source_glb.parent).resolve()
            target_size = None if args.size <= 0 else float(args.size)
            anim_spec = AnimationSpec(
                glb_path=source_glb,
                output_dir=out_dir,
                asset_name=asset_name,
                mode=AnimationMode(args.mode),
                clips=args.clips,
                clip_preset=args.clip_preset,
                dsl_spec_path=args.spec.resolve() if args.spec else None,
                target_size_meters=target_size,
                include_fingers=bool(args.fingers),
                lock_root_xz=bool(args.lock_root_xz),
                render_preview=not bool(args.no_preview),
            )
            payload = service.animate_asset(anim_spec).to_dict()

        elif args.command == "blueprint":
            payload = service.render_rig_blueprint(
                glb_path=args.glb.resolve(),
                output_dir=args.out.resolve() if args.out else None,
                asset_name=args.name,
            ).to_dict()

        elif args.command == "clips":
            payload = service.list_humanoid_clips()

        elif args.command == "server":
            payload = service.manage_server(args.action)

        elif args.command == "job":
            if args.job_action == "status":
                payload = service.get_job_status(args.job_id)
            else:
                payload = {"jobs": service.list_jobs(limit=args.limit)}

        elif args.command == "run-job":
            record = service.run_queued_job(args.job_id)
            print(json.dumps(record, indent=2), file=json_stdout, flush=True)
            return 0 if record.get("status") == "succeeded" else 1

        else:
            parser.error(f"Unknown command: {args.command}")
            return 2

        print(json.dumps(payload, indent=2), file=json_stdout, flush=True)
        return 0

    except ModelDesignerError as exc:
        print(json.dumps(exc.to_dict(), indent=2), file=sys.stderr, flush=True)
        return 1
    except Exception as exc:
        print(
            json.dumps(
                {"error_type": type(exc).__name__, "message": str(exc)},
                indent=2,
            ),
            file=sys.stderr,
            flush=True,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
