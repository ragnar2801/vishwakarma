"""Hardware-agnostic `custom_rasterizer` drop-in for Hunyuan3D Paint & PreviewRenderer.

Uses `custom_rasterizer_kernel` automatically if a compatible native extension is installed,
and seamlessly falls back to a vectorized pure-PyTorch z-buffer rasterizer on AMD (ROCm,
DirectML, ZLUDA), NVIDIA (any compute capability without nvcc), Apple MPS, or CPU.
"""

from __future__ import annotations

import torch

try:
    import custom_rasterizer_kernel as _native_kernel
except Exception:
    _native_kernel = None


def _rasterize_torch_core(
    v_clip: torch.Tensor,
    tri: torch.Tensor,
    clamp_depth: torch.Tensor,
    width: int,
    height: int,
    occlusion_truncation: float,
    use_depth_prior: int,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Vectorized z-buffer triangle rasterizer matching `rasterizer_gpu.cu` math."""
    out_device = v_clip.device
    # DirectML ('privateuseone') and older MPS builds lack int64 scatter_reduce_ amin;
    # CUDA and ROCm ('cuda') run directly on GPU, others run in ~30-50ms on CPU.
    work_device = out_device if out_device.type == "cuda" else torch.device("cpu")

    v = v_clip.detach().to(device=work_device, dtype=torch.float32)
    f = tri.detach().to(device=work_device, dtype=torch.long)
    num_faces = int(f.shape[0])

    if num_faces == 0 or width <= 0 or height <= 0:
        return (
            torch.zeros((height, width), dtype=torch.int32, device=out_device),
            torch.zeros((height, width, 3), dtype=torch.float32, device=out_device),
        )

    v0 = v[f[:, 0]]  # (F, 4)
    v1 = v[f[:, 1]]
    v2 = v[f[:, 2]]

    w0 = v0[:, 3]
    w1 = v1[:, 3]
    w2 = v2[:, 3]
    valid_w = (w0.abs() > 1e-7) & (w1.abs() > 1e-7) & (w2.abs() > 1e-7)

    inv_w0 = torch.where(valid_w, 1.0 / w0, torch.zeros_like(w0))
    inv_w1 = torch.where(valid_w, 1.0 / w1, torch.zeros_like(w1))
    inv_w2 = torch.where(valid_w, 1.0 / w2, torch.zeros_like(w2))

    sx0 = (v0[:, 0] * inv_w0 * 0.5 + 0.5) * (width - 1) + 0.5
    sy0 = (0.5 + 0.5 * v0[:, 1] * inv_w0) * (height - 1) + 0.5
    sz0 = v0[:, 2] * inv_w0 * 0.49999 + 0.5

    sx1 = (v1[:, 0] * inv_w1 * 0.5 + 0.5) * (width - 1) + 0.5
    sy1 = (0.5 + 0.5 * v1[:, 1] * inv_w1) * (height - 1) + 0.5
    sz1 = v1[:, 2] * inv_w1 * 0.49999 + 0.5

    sx2 = (v2[:, 0] * inv_w2 * 0.5 + 0.5) * (width - 1) + 0.5
    sy2 = (0.5 + 0.5 * v2[:, 1] * inv_w2) * (height - 1) + 0.5
    sz2 = v2[:, 2] * inv_w2 * 0.49999 + 0.5

    # Match C++ `(int)x_min`..`px < x_max + 1` bounds clipped to [0, width-1] x [0, height-1]
    xmin = torch.minimum(sx0, torch.minimum(sx1, sx2)).trunc().to(torch.long).clamp(0, width - 1)
    xmax = torch.maximum(sx0, torch.maximum(sx1, sx2)).trunc().to(torch.long).clamp(-1, width - 1)
    ymin = torch.minimum(sy0, torch.minimum(sy1, sy2)).trunc().to(torch.long).clamp(0, height - 1)
    ymax = torch.maximum(sy0, torch.maximum(sy1, sy2)).trunc().to(torch.long).clamp(-1, height - 1)

    # Reject triangles completely outside screen
    raw_xmax = torch.maximum(sx0, torch.maximum(sx1, sx2))
    raw_ymax = torch.maximum(sy0, torch.maximum(sy1, sy2))
    raw_xmin = torch.minimum(sx0, torch.minimum(sx1, sx2))
    raw_ymin = torch.minimum(sy0, torch.minimum(sy1, sy2))
    on_screen = (
        valid_w
        & (raw_xmax >= 0.0)
        & (raw_xmin < float(width))
        & (raw_ymax >= 0.0)
        & (raw_ymin < float(height))
        & (xmax >= xmin)
        & (ymax >= ymin)
    )

    denom = (sy1 - sy2) * (sx0 - sx2) + (sx2 - sx1) * (sy0 - sy2)
    non_degen = denom.abs() > 1e-8
    active = on_screen & non_degen

    max_token = (1 << 62) - 1
    zbuffer = torch.full((height * width,), max_token, dtype=torch.int64, device=work_device)

    depth_prior_flat = None
    if use_depth_prior and clamp_depth.numel() >= height * width:
        depth_prior_flat = (
            clamp_depth.detach()
            .to(device=work_device, dtype=torch.float32)
            .reshape(-1)[: height * width]
            * 0.49999
            + 0.5
            + occlusion_truncation
        )

    active_ids = torch.nonzero(active, as_tuple=False).squeeze(-1)
    if active_ids.numel() > 0:
        bw = xmax[active_ids] - xmin[active_ids] + 1
        bh = ymax[active_ids] - ymin[active_ids] + 1
        areas = bw * bh

        # Process triangles in bounded candidate chunks so peak RAM/VRAM stays tiny (<64 MB)
        small_mask = areas <= 4096
        small_ids = active_ids[small_mask]
        small_areas = areas[small_mask]

        if small_ids.numel() > 0:
            # Split into batches of <= 2,000,000 triangle-pixel pairs
            cum = torch.cumsum(small_areas, dim=0)
            batch_limit = 2_000_000
            total_pairs = int(cum[-1].item())
            start_idx = 0
            num_small = int(small_ids.numel())
            while start_idx < num_small:
                if total_pairs <= batch_limit:
                    end_idx = num_small
                else:
                    base = int(cum[start_idx - 1].item()) if start_idx > 0 else 0
                    cutoff = base + batch_limit
                    end_idx = int(torch.searchsorted(cum, cutoff, right=True).item())
                    end_idx = max(start_idx + 1, min(end_idx, num_small))

                sub_ids = small_ids[start_idx:end_idx]
                sub_areas = small_areas[start_idx:end_idx]
                sub_bw = bw[small_mask][start_idx:end_idx]
                sub_xmin = xmin[sub_ids]
                sub_ymin = ymin[sub_ids]

                total_sub = int(sub_areas.sum().item())
                tri_rep = torch.repeat_interleave(
                    torch.arange(sub_ids.numel(), device=work_device, dtype=torch.long),
                    sub_areas,
                )
                offsets = torch.cumsum(sub_areas, dim=0) - sub_areas
                local_k = torch.arange(total_sub, device=work_device, dtype=torch.long) - offsets[tri_rep]

                w_each = sub_bw[tri_rep]
                px = sub_xmin[tri_rep] + (local_k % w_each)
                py = sub_ymin[tri_rep] + torch.div(local_k, w_each, rounding_mode="floor")
                orig_f = sub_ids[tri_rep]

                px_c = px.to(torch.float32) + 0.5
                py_c = py.to(torch.float32) + 0.5

                inv_d = 1.0 / denom[orig_f]
                x2_f = sx2[orig_f]
                y2_f = sy2[orig_f]
                b0 = ((sy1[orig_f] - y2_f) * (px_c - x2_f) + (x2_f - sx1[orig_f]) * (py_c - y2_f)) * inv_d
                b1 = ((y2_f - sy0[orig_f]) * (px_c - x2_f) + (sx0[orig_f] - x2_f) * (py_c - y2_f)) * inv_d
                b2 = 1.0 - b0 - b1

                inside = (b0 >= 0.0) & (b1 >= 0.0) & (b2 >= 0.0)
                if inside.any():
                    pix_idx = py[inside] * width + px[inside]
                    f_in = orig_f[inside]
                    depth = (
                        b0[inside] * sz0[f_in]
                        + b1[inside] * sz1[f_in]
                        + b2[inside] * sz2[f_in]
                    )
                    if depth_prior_flat is not None:
                        keep = depth >= depth_prior_flat[pix_idx]
                        pix_idx = pix_idx[keep]
                        f_in = f_in[keep]
                        depth = depth[keep]

                    if pix_idx.numel() > 0:
                        z_quant = (depth.clamp(-8.0, 8.0) * float(2 << 17) + float(1 << 22)).to(
                            torch.int64
                        )
                        tokens = (z_quant << 24) | (f_in.to(torch.int64) + 1)
                        zbuffer.scatter_reduce_(
                            0, pix_idx, tokens, reduce="amin", include_self=True
                        )

                start_idx = end_idx

        # Handle large close-up triangles (bbox > 4096 pixels) individually on their sub-grid
        large_ids = active_ids[~small_mask]
        for f_idx_tensor in large_ids:
            fi = int(f_idx_tensor.item())
            x0_i, x1_i = int(xmin[fi].item()), int(xmax[fi].item())
            y0_i, y1_i = int(ymin[fi].item()), int(ymax[fi].item())
            gy, gx = torch.meshgrid(
                torch.arange(y0_i, y1_i + 1, device=work_device, dtype=torch.long),
                torch.arange(x0_i, x1_i + 1, device=work_device, dtype=torch.long),
                indexing="ij",
            )
            px = gx.reshape(-1)
            py = gy.reshape(-1)
            px_c = px.to(torch.float32) + 0.5
            py_c = py.to(torch.float32) + 0.5
            inv_d = 1.0 / denom[fi]
            b0 = ((sy1[fi] - sy2[fi]) * (px_c - sx2[fi]) + (sx2[fi] - sx1[fi]) * (py_c - sy2[fi])) * inv_d
            b1 = ((sy2[fi] - sy0[fi]) * (px_c - sx2[fi]) + (sx0[fi] - sx2[fi]) * (py_c - sy2[fi])) * inv_d
            b2 = 1.0 - b0 - b1
            inside = (b0 >= 0.0) & (b1 >= 0.0) & (b2 >= 0.0)
            if inside.any():
                pix_idx = py[inside] * width + px[inside]
                depth = b0[inside] * sz0[fi] + b1[inside] * sz1[fi] + b2[inside] * sz2[fi]
                if depth_prior_flat is not None:
                    keep = depth >= depth_prior_flat[pix_idx]
                    pix_idx = pix_idx[keep]
                    depth = depth[keep]
                if pix_idx.numel() > 0:
                    z_quant = (depth.clamp(-8.0, 8.0) * float(2 << 17) + float(1 << 22)).to(
                        torch.int64
                    )
                    tokens = (z_quant << 24) | int(fi + 1)
                    zbuffer[pix_idx] = torch.minimum(zbuffer[pix_idx], tokens)

    # Decode winning 1-based face index and perspective-correct barycentrics
    hit_mask = zbuffer != max_token
    findices_flat = torch.where(
        hit_mask, (zbuffer & 0xFFFFFF).to(torch.int32), torch.zeros_like(zbuffer, dtype=torch.int32)
    )
    bary_flat = torch.zeros((height * width, 3), dtype=torch.float32, device=work_device)

    hit_pixels = torch.nonzero(hit_mask, as_tuple=False).squeeze(-1)
    if hit_pixels.numel() > 0:
        win_f = (findices_flat[hit_pixels] - 1).to(torch.long)
        px_c = (hit_pixels % width).to(torch.float32) + 0.5
        py_c = torch.div(hit_pixels, width, rounding_mode="floor").to(torch.float32) + 0.5

        inv_d = 1.0 / denom[win_f]
        x2_f = sx2[win_f]
        y2_f = sy2[win_f]
        b0 = ((sy1[win_f] - y2_f) * (px_c - x2_f) + (x2_f - sx1[win_f]) * (py_c - y2_f)) * inv_d
        b1 = ((y2_f - sy0[win_f]) * (px_c - x2_f) + (sx0[win_f] - x2_f) * (py_c - y2_f)) * inv_d
        b2 = 1.0 - b0 - b1

        pb0 = b0 * inv_w0[win_f]
        pb1 = b1 * inv_w1[win_f]
        pb2 = b2 * inv_w2[win_f]
        psum = (pb0 + pb1 + pb2).clamp_min(1e-12)
        bary_flat[hit_pixels, 0] = pb0 / psum
        bary_flat[hit_pixels, 1] = pb1 / psum
        bary_flat[hit_pixels, 2] = pb2 / psum

    findices = findices_flat.view(height, width).to(device=out_device)
    barycentric = bary_flat.view(height, width, 3).to(device=out_device)
    return findices, barycentric


def rasterize(
    pos: torch.Tensor,
    tri: torch.Tensor,
    resolution: tuple[int, int] | list[int],
    clamp_depth: torch.Tensor | None = None,
    use_depth_prior: int = 0,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Rasterize clip-space mesh vertices `pos` (1, V, 4) and faces `tri` (F, 3)."""
    if clamp_depth is None:
        clamp_depth = torch.zeros(0, device=pos.device)

    height, width = int(resolution[0]), int(resolution[1])

    if _native_kernel is not None and pos.is_cuda:
        try:
            return _native_kernel.rasterize_image(
                pos[0], tri, clamp_depth, width, height, 1e-6, use_depth_prior
            )
        except RuntimeError:
            # Native kernel compiled for a different GPU arch (e.g. sm_75 vs newer/ROCm):
            # fall through cleanly to pure-PyTorch implementation.
            pass

    return _rasterize_torch_core(
        pos[0], tri, clamp_depth, width, height, 1e-6, int(use_depth_prior)
    )


def interpolate(
    col: torch.Tensor,
    findices: torch.Tensor,
    barycentric: torch.Tensor,
    tri: torch.Tensor,
) -> torch.Tensor:
    """Interpolate per-vertex attributes across rasterized triangles."""
    f = findices - 1 + (findices == 0).to(findices.dtype)
    vcol = col[0, tri.long()[f.long()]]
    result = barycentric.unsqueeze(-1) * vcol
    result = torch.sum(result, dim=-2)
    return result.unsqueeze(0)


__all__ = ["rasterize", "interpolate"]
