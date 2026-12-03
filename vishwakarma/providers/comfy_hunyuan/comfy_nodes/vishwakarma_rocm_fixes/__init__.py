"""ROCm workarounds loaded into ComfyUI by Vishwakarma (no nodes, import-time patches only).

torch 2.9.1+rocm7.2.1 on Windows always routes GEMM through hipBLASLt (the
preferred_blas_library switch is ignored), and fp32 GEMMs with very tall inputs
return wrong rows past a shape-dependent limit (row 524288 for (M,1728)x(1728,64),
row 1048576 for (M,64)x(64,256)). TRELLIS.2's fp32 VAE multiplies one row per voxel,
so large objects decode a correct first slab and noise after it. Splitting those
calls into row chunks below the limit gives identical results.
"""
import logging

import torch
import torch.nn.functional as F

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}

_ROW_CHUNK = 1 << 18  # 262144, half the lowest failing row count measured


def _needs_split(x: torch.Tensor) -> bool:
    return (
        x.is_cuda
        and x.dtype == torch.float32
        and x.dim() >= 2
        and x.numel() // x.shape[-1] > _ROW_CHUNK
    )


def _install() -> None:
    if getattr(F.linear, "_vk_rocm_patched", False):
        return
    orig_linear = F.linear
    orig_matmul = torch.matmul

    def linear(input, weight, bias=None):
        if not _needs_split(input):
            return orig_linear(input, weight, bias)
        flat = input.reshape(-1, input.shape[-1])
        out = torch.cat(
            [orig_linear(flat[i:i + _ROW_CHUNK], weight, bias) for i in range(0, flat.shape[0], _ROW_CHUNK)]
        )
        return out.reshape(*input.shape[:-1], out.shape[-1])

    def matmul(input, other, *, out=None):
        if out is not None or input.dim() != 2 or other.dim() != 2 or not _needs_split(input):
            return orig_matmul(input, other, out=out) if out is not None else orig_matmul(input, other)
        return torch.cat([orig_matmul(input[i:i + _ROW_CHUNK], other) for i in range(0, input.shape[0], _ROW_CHUNK)])

    linear._vk_rocm_patched = True  # type: ignore[attr-defined]
    matmul._vk_rocm_patched = True  # type: ignore[attr-defined]
    F.linear = linear
    torch.nn.functional.linear = linear
    torch.matmul = matmul
    logging.info("[vishwakarma] ROCm: fp32 linear/matmul split into %d-row chunks (hipBLASLt tall-GEMM bug)", _ROW_CHUNK)


if torch.version.hip:
    _install()
