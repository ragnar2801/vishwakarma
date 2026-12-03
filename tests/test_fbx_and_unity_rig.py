"""Integration and contract tests for default FBX export and Unity Humanoid T-pose rigging."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from typing import Any

import numpy as np
from PIL import Image
import pytest
import trimesh

from vishwakarma.animation.engine import AnimationEngine
from vishwakarma.animation.humanoid_library import MIXAMO_TO_QUAT_CORE_22
from vishwakarma.config import AppSettings, BackendPaths, ComfyServerConfig
from vishwakarma.interfaces.cli import main as cli_main
from vishwakarma.interfaces.http_mcp_server import RemoteAssetRegistry
from vishwakarma.interfaces.mcp_server import TOOLS_MANIFEST, VishwakarmaMcpServer
from vishwakarma.models import (
    AnimationMode,
    AnimationSpec,
    ExportFormat,
    GenerationSpec,
    PostProcessSpec,
)
from vishwakarma.services.asset_service import AssetService
from vishwakarma.services.job_store import JobStore

BLENDER_EXE = shutil.which("blender")
requires_blender = pytest.mark.skipif(
    BLENDER_EXE is None, reason="Headless Blender is required for FBX integration tests."
)


def _create_textured_glb(path: Path, extents: tuple[float, float, float] = (0.4, 1.8, 0.3)) -> Path:
    """Create a UV-mapped, PNG-textured box GLB for deterministic pipeline testing."""
    mesh = trimesh.creation.box(extents=extents)
    # Center X/Z at 0 and place bottom at Y=0
    bmin = mesh.bounds[0]
    bmax = mesh.bounds[1]
    mesh.apply_translation(
        [
            -0.5 * (bmin[0] + bmax[0]),
            -bmin[1],
            -0.5 * (bmin[2] + bmax[2]),
        ]
    )
    uv = np.zeros((len(mesh.vertices), 2), dtype=np.float32)
    uv[:, 0] = (mesh.vertices[:, 0] - mesh.bounds[0][0]) / max(extents[0], 1e-4)
    uv[:, 1] = (mesh.vertices[:, 1] - mesh.bounds[0][1]) / max(extents[1], 1e-4)

    img = Image.new("RGBA", (64, 64), (48, 140, 220, 255))
    material = trimesh.visual.material.PBRMaterial(
        name="HeroMat",
        baseColorTexture=img,
        metallicFactor=0.1,
        roughnessFactor=0.75,
    )
    mesh.visual = trimesh.visual.TextureVisuals(uv=uv, material=material)
    scene = trimesh.Scene()
    scene.add_geometry(mesh, geom_name="BodyMesh")
    path.parent.mkdir(parents=True, exist_ok=True)
    scene.export(str(path), file_type="glb")
    return path


def _blender_clean_env() -> dict[str, str]:
    import os

    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env["PYTHONNOUSERSITE"] = "1"
    return env


def _inspect_fbx_in_blender(fbx_path: Path, tmp_dir: Path) -> dict[str, Any]:
    """Import an exported `.fbx` into clean headless Blender and return scene diagnostics."""
    assert BLENDER_EXE is not None
    tmp_dir.mkdir(parents=True, exist_ok=True)
    out_json = tmp_dir / "fbx_inspect.json"
    probe_py = tmp_dir / "probe_fbx.py"
    probe_py.write_text(
        """
import json, sys
from pathlib import Path
import bpy

fbx_file, out_file = sys.argv[sys.argv.index("--") + 1 :]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=fbx_file)

meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
bones = [b.name for b in arms[0].data.bones] if arms else []
leaf_bones = [b for b in bones if b.endswith("_end")]
actions = [a.name for a in bpy.data.actions]

has_tex = False
for mat in bpy.data.materials:
    if mat.use_nodes and mat.node_tree:
        for n in mat.node_tree.nodes:
            if n.type == "TEX_IMAGE" and n.image is not None and n.image.size[0] > 0:
                has_tex = True

scales = [list(round(v, 4) for v in m.scale) for m in meshes]
info = {
    "mesh_count": len(meshes),
    "armature_count": len(arms),
    "bones": bones,
    "leaf_bones": leaf_bones,
    "actions": actions,
    "has_embedded_texture": has_tex,
    "mesh_scales": scales,
}
Path(out_file).write_text(json.dumps(info), encoding="utf-8")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            BLENDER_EXE,
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(probe_py),
            "--",
            str(fbx_path),
            str(out_json),
        ],
        env=_blender_clean_env(),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Blender probe failed:\n{proc.stderr}\n{proc.stdout}"
    return json.loads(out_json.read_text(encoding="utf-8"))


def _build_synthetic_mixamo_template_and_npz(
    glb_path: Path, tmp_dir: Path
) -> tuple[Path, dict[str, Any]]:
    """Build a minimal 22-bone Mixamo template FBX and MIA prediction arrays for rigging tests."""
    assert BLENDER_EXE is not None
    tmp_dir.mkdir(parents=True, exist_ok=True)
    template_fbx = tmp_dir / "mixamo_template.fbx"
    bone_names = list(MIXAMO_TO_QUAT_CORE_22.keys())
    parents = {
        "mixamorig:Hips": None,
        "mixamorig:Spine": "mixamorig:Hips",
        "mixamorig:Spine1": "mixamorig:Spine",
        "mixamorig:Spine2": "mixamorig:Spine1",
        "mixamorig:Neck": "mixamorig:Spine2",
        "mixamorig:Head": "mixamorig:Neck",
        "mixamorig:LeftShoulder": "mixamorig:Spine2",
        "mixamorig:LeftArm": "mixamorig:LeftShoulder",
        "mixamorig:LeftForeArm": "mixamorig:LeftArm",
        "mixamorig:LeftHand": "mixamorig:LeftForeArm",
        "mixamorig:RightShoulder": "mixamorig:Spine2",
        "mixamorig:RightArm": "mixamorig:RightShoulder",
        "mixamorig:RightForeArm": "mixamorig:RightArm",
        "mixamorig:RightHand": "mixamorig:RightForeArm",
        "mixamorig:LeftUpLeg": "mixamorig:Hips",
        "mixamorig:LeftLeg": "mixamorig:LeftUpLeg",
        "mixamorig:LeftFoot": "mixamorig:LeftLeg",
        "mixamorig:LeftToeBase": "mixamorig:LeftFoot",
        "mixamorig:RightUpLeg": "mixamorig:Hips",
        "mixamorig:RightLeg": "mixamorig:RightUpLeg",
        "mixamorig:RightFoot": "mixamorig:RightLeg",
        "mixamorig:RightToeBase": "mixamorig:RightFoot",
    }

    gen_script = tmp_dir / "make_mixamo_fbx.py"
    gen_script.write_text(
        f"""
import sys
import bpy

bones = {repr(bone_names)}
parents = {repr(parents)}
out_fbx = sys.argv[sys.argv.index("--") + 1]

bpy.ops.wm.read_factory_settings(use_empty=True)
arm_data = bpy.data.armatures.new("Armature")
arm_obj = bpy.data.objects.new("Armature", arm_data)
bpy.context.scene.collection.objects.link(arm_obj)
bpy.context.view_layer.objects.active = arm_obj
bpy.ops.object.mode_set(mode="EDIT")
ebones = {{}}
for i, bn in enumerate(bones):
    eb = arm_data.edit_bones.new(bn)
    eb.head = (0.0, 0.0, 0.05 * i)
    eb.tail = (0.0, 0.0, 0.05 * i + 0.04)
    ebones[bn] = eb
for bn, pn in parents.items():
    if pn:
        ebones[bn].parent = ebones[pn]
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.export_scene.fbx(filepath=out_fbx, add_leaf_bones=False, bake_anim=False)
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            BLENDER_EXE,
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(gen_script),
            "--",
            str(template_fbx),
        ],
        env=_blender_clean_env(),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"Mixamo template gen failed:\n{proc.stderr}\n{proc.stdout}"

    scene = trimesh.load(str(glb_path), force="scene", process=False)
    mesh = scene.to_geometry()
    verts_gltf = np.asarray(mesh.vertices, dtype=np.float32)
    # Map glTF (x, y, z) -> Blender-like MIA space (x, -z, y) with identity global_matrix
    global_matrix = np.array(
        [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]],
        dtype=np.float32,
    )
    ones = np.ones((len(verts_gltf), 1), dtype=np.float32)
    mia_verts = (np.concatenate([verts_gltf, ones], axis=-1) @ global_matrix.T)[:, :3]

    k = len(bone_names)
    joints = np.zeros((k, 3), dtype=np.float32)
    joints_tail = np.zeros((k, 3), dtype=np.float32)
    for idx in range(k):
        z0 = 0.9 + 0.03 * (idx - k * 0.5)
        joints[idx] = [0.0, 0.0, max(0.05, z0)]
        joints_tail[idx] = [0.0, 0.0, max(0.09, z0 + 0.06)]

    bw = np.zeros((len(mia_verts), k), dtype=np.float32)
    bw[:, 0] = 0.6
    bw[:, 1] = 0.4

    # Identity 6D ortho rotations -> [1,0,0, 0,1,0]
    pose = np.tile(np.array([1.0, 0.0, 0.0, 0.0, 1.0, 0.0], dtype=np.float32), (k, 1))
    name_to_idx = {n: i for i, n in enumerate(bone_names)}
    parent_indices = np.array(
        [-1 if parents[n] is None else name_to_idx[parents[n]] for n in bone_names],
        dtype=np.int64,
    )
    arrays = {
        "mia_verts": mia_verts,
        "global_matrix": global_matrix,
        "joints": joints,
        "joints_tail": joints_tail,
        "bw": bw,
        "pose": pose,
        "bone_names": np.asarray(bone_names, dtype=object),
        "parent_indices": parent_indices,
        "orig_height_m": np.float32(1.8),
    }
    return template_fbx, arrays


@requires_blender
def test_postprocess_emits_fbx_and_glb_by_default(tmp_path: Path) -> None:
    """`postprocess` (and `generate`) should emit both `.fbx` and `.glb` by default."""
    src_glb = _create_textured_glb(tmp_path / "src" / "scifi_rifle.glb", extents=(0.12, 0.25, 0.75))
    out_dir = tmp_path / "out_both"

    rc = cli_main(
        [
            "postprocess",
            "--glb",
            str(src_glb),
            "--out",
            str(out_dir),
            "--name",
            "scifi_rifle",
            "--size",
            "0.8",
            "--scale-axis",
            "max",
            "--pivot",
            "center",
            "--target-faces",
            "0",
            "--no-preview",
        ]
    )
    assert rc == 0

    fbx_path = out_dir / "scifi_rifle.fbx"
    glb_path = out_dir / "scifi_rifle.glb"
    meta_path = out_dir / "scifi_rifle.meta.json"
    assert fbx_path.is_file()
    assert glb_path.is_file()
    assert meta_path.is_file()

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["export_format"] == "both"
    assert meta["fbx_file"] == "scifi_rifle.fbx"
    assert meta["glb_file"] == "scifi_rifle.glb"
    assert meta["engine_integration"]["unity"]["importer"] == "Unity Native FBX ModelImporter"
    assert meta["engine_integration"]["unity"]["animation_type"] == "None"

    fbx_diag = _inspect_fbx_in_blender(fbx_path, tmp_path / "probe_static")
    assert fbx_diag["mesh_count"] == 1
    assert fbx_diag["armature_count"] == 0
    assert fbx_diag["has_embedded_texture"] is True
    assert fbx_diag["mesh_scales"] == [[1.0, 1.0, 1.0]]


@requires_blender
def test_postprocess_fbx_only_and_glb_only_modes(tmp_path: Path) -> None:
    """`--format fbx` emits only `.fbx`; `--format glb` emits only `.glb`."""
    src_glb = _create_textured_glb(tmp_path / "src" / "crate.glb", extents=(0.5, 0.5, 0.5))

    out_fbx_only = tmp_path / "out_fbx"
    assert (
        cli_main(
            [
                "postprocess",
                "--glb",
                str(src_glb),
                "--out",
                str(out_fbx_only),
                "--format",
                "fbx",
                "--target-faces",
                "0",
                "--no-preview",
            ]
        )
        == 0
    )
    assert (out_fbx_only / "crate.fbx").is_file()
    assert not (out_fbx_only / "crate.glb").exists()
    meta_fbx = json.loads((out_fbx_only / "crate.meta.json").read_text(encoding="utf-8"))
    assert meta_fbx["export_format"] == "fbx"
    assert meta_fbx["glb_file"] is None
    assert meta_fbx["fbx_file"] == "crate.fbx"

    out_glb_only = tmp_path / "out_glb"
    assert (
        cli_main(
            [
                "postprocess",
                "--glb",
                str(src_glb),
                "--out",
                str(out_glb_only),
                "--format",
                "glb",
                "--target-faces",
                "0",
                "--no-preview",
            ]
        )
        == 0
    )
    assert (out_glb_only / "crate.glb").is_file()
    assert not (out_glb_only / "crate.fbx").exists()


@requires_blender
def test_humanoid_rig_tpose_fbx_has_zero_baked_clips_and_no_leaf_bones(tmp_path: Path) -> None:
    """`mode='humanoid_rig'` exports a clean Unity Mecanim Humanoid T-pose `.fbx` with zero clips."""
    src_glb = _create_textured_glb(tmp_path / "src" / "soldier.glb", extents=(0.45, 1.75, 0.28))
    template_fbx, npz_arrays = _build_synthetic_mixamo_template_and_npz(
        src_glb, tmp_path / "synth_mia"
    )

    class _FakeMiaRigger:
        mixamo_template_fbx = template_fbx

        def predict_to_npz(
            self, *, glb_path: Path, out_npz_path: Path, merge_fingers: bool = True
        ) -> dict[str, Any]:
            assert glb_path.is_file()
            assert merge_fingers is True
            np.savez(out_npz_path, **npz_arrays)
            return {"inference_seconds": 0.05, "peak_allocated_vram_mb": 0.0}

    settings = AppSettings.load()
    engine = AnimationEngine(settings)
    engine._mia_rigger = _FakeMiaRigger()  # type: ignore[assignment]

    out_dir = tmp_path / "out_rig"
    res = engine.animate(
        AnimationSpec(
            glb_path=src_glb,
            output_dir=out_dir,
            asset_name="soldier",
            mode=AnimationMode.HUMANOID_RIG,
            render_preview=False,
            export_format=ExportFormat.BOTH,
        )
    )

    assert res.fbx_path is not None and res.fbx_path.is_file()
    assert res.glb_path is not None and res.glb_path.is_file()
    assert res.metadata.rig is not None
    assert res.metadata.rig["mode"] == "humanoid_rig"
    assert res.metadata.rig["unity_avatar"] == "Humanoid"
    assert res.metadata.rig["bone_count"] == 22
    assert res.metadata.animation_clips == []
    assert res.metadata.animations == []
    assert res.metadata.engine_integration["unity"]["animation_type"] == "Humanoid"

    fbx_diag = _inspect_fbx_in_blender(res.fbx_path, tmp_path / "probe_rig")
    assert fbx_diag["armature_count"] == 1
    assert len(fbx_diag["bones"]) == 22
    assert "mixamorig:Hips" in fbx_diag["bones"]
    assert "mixamorig:RightHand" in fbx_diag["bones"]
    assert "mixamorig:LeftHand" in fbx_diag["bones"]
    assert fbx_diag["leaf_bones"] == []
    assert fbx_diag["actions"] == []
    assert fbx_diag["has_embedded_texture"] is True


def test_mcp_and_job_store_contracts_include_fbx_and_humanoid_rig(tmp_path: Path) -> None:
    """Verify MCP tool schemas, RemoteAssetRegistry URLs, and JobStore preserve FBX fields."""
    by_name = {t["name"]: t for t in TOOLS_MANIFEST}
    assert by_name["generate_3d_asset"]["inputSchema"]["properties"]["export_format"]["default"] == "both"
    assert "humanoid_rig" in by_name["animate_3d_asset"]["inputSchema"]["properties"]["mode"]["enum"]

    reg = RemoteAssetRegistry(tmp_path / "remote_out")
    asset_id, ws = reg.allocate_workspace("hero")
    (ws / "hero.fbx").write_bytes(b"Kaydara FBX Binary  \x00")
    (ws / "hero.glb").write_bytes(b"glTF")
    (ws / "hero.meta.json").write_text("{}", encoding="utf-8")
    urls = reg.describe_workspace_artifacts(asset_id, "https://gpu.example.com")
    assert urls["fbx"].endswith(f"/artifacts/{asset_id}/hero.fbx")
    assert urls["glb"].endswith(f"/artifacts/{asset_id}/hero.glb")

    img = tmp_path / "concept.png"
    Image.new("RGBA", (16, 16), (255, 255, 255, 255)).save(img)
    paths = BackendPaths.from_root(
        default_output_dir=tmp_path / "out",
        jobs_dir=tmp_path / "jobs",
    )
    store = JobStore(AppSettings(paths=paths, server=ComfyServerConfig()))
    gen_spec = GenerationSpec(image_path=img, asset_name="hero", output_dir=tmp_path / "out")
    post_spec = PostProcessSpec(export_format=ExportFormat.FBX)
    rec = {
        "generation_spec": store._serialize_gen_spec(gen_spec),
        "postprocess_spec": store._serialize_post_spec(post_spec),
    }
    _, roundtrip_post = store.deserialize_specs(rec)
    assert roundtrip_post.export_format == ExportFormat.FBX

    mcp = VishwakarmaMcpServer(AssetService(AppSettings(paths=paths, server=ComfyServerConfig())))
    resp = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert resp is not None and len(resp["result"]["tools"]) == len(TOOLS_MANIFEST)


def test_trellis2_rocm_and_hq_catalog_contracts(tmp_path: Path) -> None:
    """Verify TRELLIS.2-4B HQ manifests, JSON sidecar size checks, and template substitutions."""
    from vishwakarma.model_catalog import (
        _min_expected_file_bytes,
        get_all_recipes,
        is_recipe_weights_installed,
    )
    from vishwakarma.models import QualityPreset
    from vishwakarma.providers.comfy_orchestrator import (
        ComfyWorkflowOrchestrator,
        render_workflow_template,
    )

    assert _min_expected_file_bytes("pipeline.json") == 64
    assert _min_expected_file_bytes("model.safetensors") == 1024 * 1024

    paths = BackendPaths.from_root(backend_root=tmp_path / "backend")
    recipes = get_all_recipes(paths)
    assert "trellis2-hq" in recipes
    assert "trellis2-hq-textured" in recipes
    assert not recipes["trellis2-hq"].is_custom_dropin
    assert not recipes["trellis2-hq-textured"].is_custom_dropin

    hq_tex_files = {f.hf_path for f in recipes["trellis2-hq-textured"].required_files}
    assert "pipeline.json" in hq_tex_files
    assert "ckpts/ss_dec_conv3d_16l8_fp16.safetensors" in hq_tex_files
    assert "ckpts/slat_flow_img2shape_dit_1_3B_512_bf16.safetensors" in hq_tex_files
    assert "ckpts/slat_flow_img2shape_dit_1_3B_1024_bf16.safetensors" in hq_tex_files
    assert "ckpts/tex_dec_next_dc_f16c32_fp16.safetensors" in hq_tex_files
    assert "ckpts/slat_flow_imgshape2tex_dit_1_3B_1024_bf16.safetensors" in hq_tex_files

    # Simulate small (~200B) JSON sidecars + (>1MB) safetensors on disk
    for fspec in recipes["trellis2-hq"].required_files:
        dest = paths.comfyui_dir / "models" / fspec.comfy_subfolder / fspec.filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        if fspec.filename.endswith(".json"):
            dest.write_text('{"name": "Trellis2ImageTo3DPipeline", "args": {}}' * 3, encoding="utf-8")
        else:
            dest.write_bytes(b"\x00" * (1024 * 1024 + 16))
    assert is_recipe_weights_installed(paths, recipes["trellis2-hq"]) is True

    # Verify hq_target_faces & texture_size substitution across game vs full-res modes
    img = tmp_path / "hero.png"
    Image.new("RGBA", (16, 16), (255, 255, 255, 255)).save(img)
    spec_fast = GenerationSpec(
        image_path=img,
        asset_name="hero",
        output_dir=tmp_path / "out",
        preset=QualityPreset.GAME_FAST,
    )
    vars_game = ComfyWorkflowOrchestrator._build_template_variables(
        recipe=recipes["trellis2-hq-textured"],
        checkpoint_name="microsoft/TRELLIS.2-4B",
        paint_folder="hunyuan3d-paint-v2-0",
        comfy_image_name="vk_hero.png",
        spec=spec_fast,
        profile=spec_fast.resolved_profile(target_faces_hint=6500),
        run_tag="hero_1",
        target_faces_hint=6500,
    )
    tpl_hq_tex = json.loads(recipes["trellis2-hq-textured"].geometry_template_path.read_text(encoding="utf-8"))
    rendered_game = render_workflow_template(tpl_hq_tex, vars_game)
    assert rendered_game["209"]["inputs"]["value"] == 6500
    assert rendered_game["260"]["inputs"]["value"] == 2048

    vars_sculpt = ComfyWorkflowOrchestrator._build_template_variables(
        recipe=recipes["trellis2-hq"],
        checkpoint_name="microsoft/TRELLIS.2-4B",
        paint_folder="hunyuan3d-paint-v2-0",
        comfy_image_name="vk_hero.png",
        spec=spec_fast,
        profile=spec_fast.resolved_profile(target_faces_hint=None),
        run_tag="hero_2",
        target_faces_hint=None,
    )
    tpl_hq = json.loads(recipes["trellis2-hq"].geometry_template_path.read_text(encoding="utf-8"))
    rendered_sculpt = render_workflow_template(tpl_hq, vars_sculpt)
    assert rendered_sculpt["209"]["inputs"]["value"] == 1_000_000

    tpl_t2 = json.loads(recipes["trellis2"].geometry_template_path.read_text(encoding="utf-8"))
    rendered_t2_fast = render_workflow_template(tpl_t2, vars_game)
    assert rendered_t2_fast["18"]["inputs"]["resolution"] == 1024
    assert rendered_t2_fast["19"]["inputs"]["texture_size"] == 1024

