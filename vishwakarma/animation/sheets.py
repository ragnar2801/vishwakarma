"""PIL-based visual QA contact sheets for animation clips and calibrated rigging blueprints."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw


def _choose_grid_step(span: float) -> float:
    for step in (0.05, 0.1, 0.2, 0.25, 0.5, 1.0):
        if span / step <= 14:
            return step
    return round(span / 10.0, 2)


def _draw_calibrated_panel(
    *,
    rgba_path: Path,
    title: str,
    u_label: str,
    v_label: str,
    u_center: float,
    v_center: float,
    ortho_scale: float,
    v_invert_sign: bool = False,
) -> Image.Image:
    fg = Image.open(rgba_path).convert("RGBA")
    width, height = fg.size
    panel = Image.new("RGBA", (width, height), (244, 246, 250, 255))
    grid_under = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grid_under)

    step = _choose_grid_step(ortho_scale)
    u_min = u_center - ortho_scale * 0.5
    u_max = u_center + ortho_scale * 0.5
    v_min = v_center - ortho_scale * 0.5
    v_max = v_center + ortho_scale * 0.5

    k_start = math.ceil(u_min / step)
    k_end = math.floor(u_max / step)
    for k in range(k_start, k_end + 1):
        u_val = round(k * step, 4)
        px = int(round((u_val - u_min) / ortho_scale * width))
        is_zero = abs(u_val) < 1e-6
        col = (60, 110, 210, 165) if is_zero else (150, 162, 182, 95)
        gdraw.line([(px, 34), (px, height - 24)], fill=col, width=2 if is_zero else 1)

    j_start = math.ceil(v_min / step)
    j_end = math.floor(v_max / step)
    for j in range(j_start, j_end + 1):
        v_val = round(j * step, 4)
        py = int(round((v_max - v_val) / ortho_scale * height))
        disp_val = -v_val if v_invert_sign else v_val
        is_zero = abs(disp_val) < 1e-6
        col = (215, 65, 65, 175) if is_zero else (150, 162, 182, 95)
        gdraw.line([(42, py), (width - 8, py)], fill=col, width=2 if is_zero else 1)

    panel = Image.alpha_composite(panel, grid_under)
    panel = Image.alpha_composite(panel, fg)

    grid_over = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(grid_over)
    for k in range(k_start, k_end + 1):
        u_val = round(k * step, 4)
        px = int(round((u_val - u_min) / ortho_scale * width))
        is_zero = abs(u_val) < 1e-6
        col = (40, 95, 210, 130) if is_zero else (90, 105, 130, 68)
        tdraw.line([(px, 34), (px, height - 24)], fill=col, width=1)
        if 44 <= px <= width - 26:
            tdraw.text((px - 14, height - 20), f"{u_val:+.2f}", fill=(30, 40, 60, 255))

    for j in range(j_start, j_end + 1):
        v_val = round(j * step, 4)
        py = int(round((v_max - v_val) / ortho_scale * height))
        disp_val = -v_val if v_invert_sign else v_val
        is_zero = abs(disp_val) < 1e-6
        col = (215, 50, 50, 145) if is_zero else (90, 105, 130, 68)
        tdraw.line([(42, py), (width - 8, py)], fill=col, width=1)
        if 36 <= py <= height - 28:
            tdraw.text((4, py - 6), f"{disp_val:+.2f}", fill=(30, 40, 60, 255))

    panel = Image.alpha_composite(panel, grid_over)
    out = panel.convert("RGB")
    odraw = ImageDraw.Draw(out)
    odraw.rectangle([0, 0, width - 1, 30], fill=(28, 34, 46))
    odraw.text((10, 8), f"{title}   [horiz: {u_label} (m), vert: {v_label} (m)]", fill=(240, 245, 255))
    odraw.rectangle([0, 0, width - 1, height - 1], outline=(180, 190, 205), width=1)
    return out


def compose_blueprint_sheet(telemetry: dict[str, Any], output_png_path: Path) -> Path:
    """Stitch FRONT (+Z), SIDE (-Z->+Z), and TOP (+Y) orthographic renders with meter grids."""
    t_front = telemetry["tiles"]["front"]
    t_side = telemetry["tiles"]["side"]
    t_top = telemetry["tiles"]["top"]

    p_front = _draw_calibrated_panel(
        rgba_path=Path(t_front["path"]),
        title="FRONT (+Z)",
        u_label="X (-Right .. +Left)",
        v_label="Y (+Up)",
        u_center=float(t_front["u_center"]),
        v_center=float(t_front["v_center"]),
        ortho_scale=float(t_front["ortho_scale"]),
        v_invert_sign=False,
    )
    p_side = _draw_calibrated_panel(
        rgba_path=Path(t_side["path"]),
        title="SIDE (-Z Back -> +Z Front)",
        u_label="Z (-Back .. +Front)",
        v_label="Y (+Up)",
        u_center=float(t_side["u_center"]),
        v_center=float(t_side["v_center"]),
        ortho_scale=float(t_side["ortho_scale"]),
        v_invert_sign=False,
    )
    p_top = _draw_calibrated_panel(
        rgba_path=Path(t_top["path"]),
        title="TOP (+Y Bird's-Eye)",
        u_label="X (-Right .. +Left)",
        v_label="Z (top=-Z Back, bot=+Z Front)",
        u_center=float(t_top["u_center"]),
        v_center=float(t_top["v_center"]),
        ortho_scale=float(t_top["ortho_scale"]),
        v_invert_sign=True,
    )

    width, height = p_front.size
    header_h = 56
    sheet = Image.new("RGB", (width * 3, header_h + height), (20, 24, 32))
    sdraw = ImageDraw.Draw(sheet)
    dims = telemetry["dimensions_m"]
    sdraw.text(
        (16, 12),
        f"RIGGING BLUEPRINT: {telemetry['asset']}  |  Dims: {dims[0]}x{dims[1]}x{dims[2]}m  "
        f"|  Welded Components: {telemetry['welded_components']}  |  glTF (+X Right, +Y Up, +Z Front)",
        fill=(242, 246, 252),
    )
    sdraw.text(
        (16, 32),
        "Rotation Convention (glTF degrees):  rx (+X) = Pitch (+swings leg back / nods down, -swings leg fwd)  "
        "|  ry (+Y) = Yaw (+turns toward +X)  |  rz (+Z) = Roll",
        fill=(172, 192, 224),
    )
    sheet.paste(p_front, (0, header_h))
    sheet.paste(p_side, (width, header_h))
    sheet.paste(p_top, (width * 2, header_h))

    output_png_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(str(output_png_path))
    return output_png_path


def compose_animation_contact_sheet(
    *,
    rendered_rows: list[dict[str, Any]],
    header_title: str,
    output_png_path: Path,
) -> Path | None:
    """Stitch per-clip EEVEE verification frames into `<asset>.anim.png`."""
    if not rendered_rows:
        return None

    first_samples = rendered_rows[0].get("samples") or []
    if not first_samples:
        return None

    sample0 = Image.open(first_samples[0]["path"]).convert("RGB")
    cell_w, cell_h = sample0.size
    cols = max(len(r.get("samples", [])) for r in rendered_rows)
    header_h = 56
    label_w = 210

    sheet = Image.new("RGB", (label_w + cell_w * cols, header_h + cell_h * len(rendered_rows)), (22, 26, 34))
    draw = ImageDraw.Draw(sheet)
    draw.text((16, 20), header_title, fill=(240, 244, 252))

    for r_idx, row in enumerate(rendered_rows):
        y0 = header_h + r_idx * cell_h
        draw.rectangle([0, y0, label_w - 2, y0 + cell_h - 2], fill=(32, 38, 50))
        draw.text((14, y0 + cell_h // 2 - 28), str(row["clip"]), fill=(255, 255, 255))
        draw.text(
            (14, y0 + cell_h // 2 - 4),
            f"{row['total_frames']}f @ {row.get('fps', 30)}fps",
            fill=(175, 188, 212),
        )
        stride = row.get("estimated_stride_m")
        if stride is not None and float(stride) > 0.01:
            draw.text(
                (14, y0 + cell_h // 2 + 18),
                f"stride ~ {float(stride):.2f}m",
                fill=(130, 205, 165),
            )

        for c_idx, samp in enumerate(row.get("samples", [])):
            im = Image.open(samp["path"]).convert("RGB")
            d_im = ImageDraw.Draw(im)
            d_im.rectangle([8, 8, 96, 30], fill=(22, 26, 34))
            d_im.text((14, 12), f"f={int(samp['frame']):02d}", fill=(235, 240, 250))
            sheet.paste(im, (label_w + c_idx * cell_w, y0))

    output_png_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(str(output_png_path))
    return output_png_path
