"""Point-cloud Perceiver AutoEncoder backbone for Make-It-Animatable (Apache-2.0)."""

from __future__ import annotations

from functools import wraps

from einops import rearrange, repeat
import numpy as np
import torch
from torch import einsum, nn
import torch.nn.functional as F

from .ops import DropPath, pytorch_fps


def exists(val) -> bool:
    return val is not None


def default(val, d):
    return val if exists(val) else d


def cache_fn(f):
    cache = None

    @wraps(f)
    def cached_fn(*args, _cache=True, **kwargs):
        if not _cache:
            return f(*args, **kwargs)
        nonlocal cache
        if cache is not None:
            return cache
        cache = f(*args, **kwargs)
        return cache

    return cached_fn


class PreNorm(nn.Module):
    def __init__(self, dim, fn, context_dim=None, operations=None):
        super().__init__()
        if operations is None:
            operations = nn
        self.fn = fn
        self.norm = operations.LayerNorm(dim)
        self.norm_context = operations.LayerNorm(context_dim) if exists(context_dim) else None

    def forward(self, x, **kwargs):
        x = self.norm(x)
        if exists(self.norm_context):
            context = kwargs["context"]
            kwargs.update(context=self.norm_context(context))
        return self.fn(x, **kwargs)


class GEGLU(nn.Module):
    def forward(self, x):
        x, gates = x.chunk(2, dim=-1)
        return x * F.gelu(gates)


class FeedForward(nn.Module):
    def __init__(self, dim, mult=4, drop_path_rate=0.0, operations=None):
        super().__init__()
        if operations is None:
            operations = nn
        self.net = nn.Sequential(
            operations.Linear(dim, dim * mult * 2),
            GEGLU(),
            operations.Linear(dim * mult, dim),
        )
        self.drop_path = DropPath(drop_path_rate) if drop_path_rate > 0.0 else nn.Identity()

    def forward(self, x):
        return self.drop_path(self.net(x))


class Attention(nn.Module):
    def __init__(self, query_dim, context_dim=None, heads=8, dim_head=64, drop_path_rate=0.0, operations=None):
        super().__init__()
        if operations is None:
            operations = nn
        inner_dim = dim_head * heads
        context_dim = default(context_dim, query_dim)
        self.scale = dim_head**-0.5
        self.heads = heads

        self.to_q = operations.Linear(query_dim, inner_dim, bias=False)
        self.to_kv = operations.Linear(context_dim, inner_dim * 2, bias=False)
        self.to_out = operations.Linear(inner_dim, query_dim)
        self.drop_path = DropPath(drop_path_rate) if drop_path_rate > 0.0 else nn.Identity()

    def forward(self, x, context=None, mask=None, return_score=False):
        h = self.heads
        q = self.to_q(x)
        context = default(context, x)
        k, v = self.to_kv(context).chunk(2, dim=-1)

        q, k, v = map(lambda t: rearrange(t, "b n (h d) -> (b h) n d", h=h), (q, k, v))
        sim = einsum("b i d, b j d -> b i j", q, k) * self.scale
        sim = sim.nan_to_num()

        if exists(mask):
            if len(mask.shape) == 2:
                mask = repeat(mask, "b j -> (b h) () j", h=h)
            else:
                mask = repeat(mask, "b ... -> (b h) ...", h=h)
            max_neg_value = -torch.finfo(sim.dtype).max
            sim.masked_fill_(~mask, max_neg_value)

        attn = sim.softmax(dim=-1)
        out = einsum("b i j, b j d -> b i d", attn, v)
        out = rearrange(out, "(b h) n d -> b n (h d)", h=h)
        out = self.drop_path(self.to_out(out))
        if return_score:
            return out, rearrange(attn, "(b h) i j -> b h i j", h=h)
        return out


class PointEmbed(nn.Module):
    def __init__(self, hidden_dim=48, dim=128, operations=None):
        super().__init__()
        if operations is None:
            operations = nn
        assert hidden_dim % 6 == 0
        self.embedding_dim = hidden_dim
        e = torch.pow(2, torch.arange(self.embedding_dim // 6)).float() * np.pi
        e = torch.stack(
            [
                torch.cat([e, torch.zeros(self.embedding_dim // 6), torch.zeros(self.embedding_dim // 6)]),
                torch.cat([torch.zeros(self.embedding_dim // 6), e, torch.zeros(self.embedding_dim // 6)]),
                torch.cat([torch.zeros(self.embedding_dim // 6), torch.zeros(self.embedding_dim // 6), e]),
            ]
        )
        self.register_buffer("basis", e)
        self.mlp = operations.Linear(self.embedding_dim + 3, dim)

    @staticmethod
    def embed(inp, basis):
        projections = torch.einsum("bnd,de->bne", inp, basis)
        return torch.cat([projections.sin(), projections.cos()], dim=2)

    def forward(self, inp):
        return self.mlp(torch.cat([self.embed(inp, self.basis.to(device=inp.device)), inp], dim=2))


class DiagonalGaussianDistribution:
    def __init__(self, mean, logvar, deterministic=False):
        self.mean = mean
        self.logvar = torch.clamp(logvar, -30.0, 20.0)
        self.deterministic = deterministic
        self.std = torch.exp(0.5 * self.logvar)
        self.var = torch.exp(self.logvar)
        if self.deterministic:
            self.var = self.std = torch.zeros_like(self.mean).to(device=self.mean.device)

    def sample(self):
        return self.mean + self.std * torch.randn(self.mean.shape).to(device=self.mean.device)

    def kl(self, other=None):
        if self.deterministic:
            return torch.Tensor([0.0])
        if other is None:
            return 0.5 * torch.mean(torch.pow(self.mean, 2) + self.var - 1.0 - self.logvar, dim=[1, 2])
        return 0.5 * torch.mean(
            torch.pow(self.mean - other.mean, 2) / other.var + self.var / other.var - 1.0 - self.logvar + other.logvar,
            dim=[1, 2, 3],
        )


class AutoEncoder(nn.Module):
    def __init__(
        self,
        *,
        depth=24,
        dim=512,
        queries_dim=512,
        output_dim=1,
        num_inputs=2048,
        num_latents=512,
        heads=8,
        dim_head=64,
        weight_tie_layers=False,
        decoder_ff=False,
        operations=None,
    ):
        super().__init__()
        if operations is None:
            operations = nn
        self.depth = depth
        self.num_inputs = num_inputs
        self.num_latents = num_latents

        self.cross_attend_blocks = nn.ModuleList(
            [
                PreNorm(dim, Attention(dim, dim, heads=1, dim_head=dim, operations=operations), context_dim=dim, operations=operations),
                PreNorm(dim, FeedForward(dim, operations=operations), operations=operations),
            ]
        )
        self.point_embed = PointEmbed(dim=dim, operations=operations)

        get_latent_attn = cache_fn(
            lambda: PreNorm(dim, Attention(dim, heads=heads, dim_head=dim_head, drop_path_rate=0.1, operations=operations), operations=operations)
        )
        get_latent_ff = cache_fn(
            lambda: PreNorm(dim, FeedForward(dim, drop_path_rate=0.1, operations=operations), operations=operations)
        )

        self.layers = nn.ModuleList([])
        cache_args = {"_cache": weight_tie_layers}
        for _ in range(depth):
            self.layers.append(nn.ModuleList([get_latent_attn(**cache_args), get_latent_ff(**cache_args)]))

        self.decoder_cross_attn = PreNorm(
            queries_dim,
            Attention(queries_dim, dim, heads=1, dim_head=dim, operations=operations),
            context_dim=dim,
            operations=operations,
        )
        self.decoder_ff = PreNorm(queries_dim, FeedForward(queries_dim, operations=operations), operations=operations) if decoder_ff else None
        self.to_outputs = operations.Linear(queries_dim, output_dim) if exists(output_dim) else nn.Identity()

    def encode(self, pc):
        B, N, D = pc.shape
        assert N == self.num_inputs
        flattened = pc.view(B * N, D)
        batch = torch.repeat_interleave(torch.arange(B, device=pc.device), N)
        idx = pytorch_fps(flattened, batch, ratio=1.0 * self.num_latents / self.num_inputs)
        sampled_pc = flattened[idx].view(B, -1, 3)

        sampled_pc_embeddings = self.point_embed(sampled_pc)
        pc_embeddings = self.point_embed(pc)
        cross_attn, cross_ff = self.cross_attend_blocks
        x = cross_attn(sampled_pc_embeddings, context=pc_embeddings, mask=None) + sampled_pc_embeddings
        x = cross_ff(x) + x
        return x

    def decode(self, x, queries):
        for self_attn, self_ff in self.layers:
            x = self_attn(x) + x
            x = self_ff(x) + x
        queries_embeddings = self.point_embed(queries)
        latents = self.decoder_cross_attn(queries_embeddings, context=x)
        if exists(self.decoder_ff):
            latents = latents + self.decoder_ff(latents)
        return self.to_outputs(latents)

    def forward(self, pc, queries):
        x = self.encode(pc)
        o = self.decode(x, queries).squeeze(-1)
        return {"logits": o}


class KLAutoEncoder(nn.Module):
    def __init__(
        self,
        *,
        depth=24,
        dim=512,
        queries_dim=512,
        output_dim=1,
        num_inputs=2048,
        num_latents=512,
        latent_dim=64,
        heads=8,
        dim_head=64,
        weight_tie_layers=False,
        decoder_ff=False,
        operations=None,
    ):
        super().__init__()
        if operations is None:
            operations = nn
        self.depth = depth
        self.num_inputs = num_inputs
        self.num_latents = num_latents

        self.cross_attend_blocks = nn.ModuleList(
            [
                PreNorm(dim, Attention(dim, dim, heads=1, dim_head=dim, operations=operations), context_dim=dim, operations=operations),
                PreNorm(dim, FeedForward(dim, operations=operations), operations=operations),
            ]
        )
        self.point_embed = PointEmbed(dim=dim, operations=operations)

        get_latent_attn = cache_fn(
            lambda: PreNorm(dim, Attention(dim, heads=heads, dim_head=dim_head, drop_path_rate=0.1, operations=operations), operations=operations)
        )
        get_latent_ff = cache_fn(
            lambda: PreNorm(dim, FeedForward(dim, drop_path_rate=0.1, operations=operations), operations=operations)
        )

        self.layers = nn.ModuleList([])
        cache_args = {"_cache": weight_tie_layers}
        for _ in range(depth):
            self.layers.append(nn.ModuleList([get_latent_attn(**cache_args), get_latent_ff(**cache_args)]))

        self.decoder_cross_attn = PreNorm(
            queries_dim,
            Attention(queries_dim, dim, heads=1, dim_head=dim, operations=operations),
            context_dim=dim,
            operations=operations,
        )
        self.decoder_ff = PreNorm(queries_dim, FeedForward(queries_dim, operations=operations), operations=operations) if decoder_ff else None
        self.to_outputs = operations.Linear(queries_dim, output_dim) if exists(output_dim) else nn.Identity()
        self.proj = operations.Linear(latent_dim, dim)
        self.mean_fc = operations.Linear(dim, latent_dim)
        self.logvar_fc = operations.Linear(dim, latent_dim)


def create_autoencoder(dim=512, M=512, latent_dim=64, N=2048, deterministic=False, operations=None):
    if deterministic:
        return AutoEncoder(
            depth=24,
            dim=dim,
            queries_dim=dim,
            output_dim=1,
            num_inputs=N,
            num_latents=M,
            heads=8,
            dim_head=64,
            operations=operations,
        )
    return KLAutoEncoder(
        depth=24,
        dim=dim,
        queries_dim=dim,
        output_dim=1,
        num_inputs=N,
        num_latents=M,
        latent_dim=latent_dim,
        heads=8,
        dim_head=64,
        operations=operations,
    )
