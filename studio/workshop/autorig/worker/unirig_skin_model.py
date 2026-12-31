"""Self-contained pure-PyTorch implementation of VAST-AI/UniRig Skinning (Articulation-XL).

Runs exact inference on the official 1,156-tensor ``VAST-AI/UniRig`` skinning weights
(``skin.safetensors`` or ``model.ckpt``) without requiring compiled C++/CUDA extensions
(``spconv``, ``flash_attn``, ``torch_scatter``, ``torch_cluster``, ``pyrender``, ``open3d``).

Key pure-PyTorch equivalents (bit-for-bit parameter compatible with ``strict=True``):
- ``PureFlashCrossMHA``: ``Wq`` / ``Wkv`` / ``out_proj`` via ``F.scaled_dot_product_attention``
- ``PureSubMConv3d``: submanifold sparse 3D convolution via cached sorted-key neighbor tables
- ``PurePointTransformerV3Object``: 5-stage PTv3 with Z-order + Hilbert serialization & QK-norm
- ``PureMichelangeloEncoder``: 16-layer Perceiver shape encoder with GPU farthest-point sampling
- ``compute_mesh_voxel_skin``: SciPy Dijkstra geodesic/voxel prior (zero OpenGL dependency)
"""
from __future__ import annotations

import math
from collections import OrderedDict
from functools import partial
from pathlib import Path
from typing import Any, Callable

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from einops import rearrange


# ---------------------------------------------------------------------------
# 1. Pure-PyTorch Z-order & Hilbert 3D point cloud serialization (Pointcept)
# ---------------------------------------------------------------------------

class _ZOrderLUT:
    def __init__(self) -> None:
        r256 = torch.arange(256, dtype=torch.int64)
        zero = torch.zeros(256, dtype=torch.int64)
        self._cache: dict[torch.device, tuple[torch.Tensor, torch.Tensor, torch.Tensor]] = {
            torch.device('cpu'): (
                self._xyz2key_raw(r256, zero, zero, 8),
                self._xyz2key_raw(zero, r256, zero, 8),
                self._xyz2key_raw(zero, zero, r256, 8),
            )
        }

    @staticmethod
    def _xyz2key_raw(x: torch.Tensor, y: torch.Tensor, z: torch.Tensor, depth: int) -> torch.Tensor:
        key = torch.zeros_like(x)
        for i in range(depth):
            mask = 1 << i
            key = key | ((x & mask) << (2 * i + 2)) | ((y & mask) << (2 * i + 1)) | ((z & mask) << (2 * i))
        return key

    def get(self, device: torch.device) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        if device not in self._cache:
            cpu_lut = self._cache[torch.device('cpu')]
            self._cache[device] = tuple(t.to(device) for t in cpu_lut)  # type: ignore[assignment]
        return self._cache[device]


_Z_LUT = _ZOrderLUT()


@torch.inference_mode()
def _z_order_encode(grid_coord: torch.Tensor, depth: int) -> torch.Tensor:
    ex, ey, ez = _Z_LUT.get(grid_coord.device)
    x = grid_coord[:, 0].long()
    y = grid_coord[:, 1].long()
    z = grid_coord[:, 2].long()
    mask = 255 if depth > 8 else (1 << depth) - 1
    key = ex[x & mask] | ey[y & mask] | ez[z & mask]
    if depth > 8:
        mask2 = (1 << (depth - 8)) - 1
        key16 = ex[(x >> 8) & mask2] | ey[(y >> 8) & mask2] | ez[(z >> 8) & mask2]
        key = (key16 << 24) | key
    return key


def _right_shift(binary: torch.Tensor, k: int = 1) -> torch.Tensor:
    if binary.shape[-1] <= k:
        return torch.zeros_like(binary)
    return F.pad(binary[..., :-k], (k, 0), mode='constant', value=0)


def _gray2binary(gray: torch.Tensor) -> torch.Tensor:
    shift = 2 ** (int(math.ceil(math.log2(max(gray.shape[-1], 1)))) - 1)
    while shift > 0:
        gray = torch.logical_xor(gray, _right_shift(gray, shift))
        shift //= 2
    return gray


@torch.inference_mode()
def _hilbert_encode(locs: torch.Tensor, num_bits: int) -> torch.Tensor:
    num_dims = 3
    bitpack_mask = (1 << torch.arange(0, 8, device=locs.device))
    bitpack_mask_rev = bitpack_mask.flip(-1)

    locs_uint8 = locs.long().view(torch.uint8).reshape(-1, num_dims, 8).flip(-1)
    gray = (
        locs_uint8.unsqueeze(-1)
        .bitwise_and(bitpack_mask_rev)
        .ne(0)
        .byte()
        .flatten(-2, -1)[..., -num_bits:]
    )

    for bit in range(num_bits):
        for dim in range(num_dims):
            mask = gray[:, dim, bit]
            gray[:, 0, bit + 1 :] = torch.logical_xor(gray[:, 0, bit + 1 :], mask[:, None])
            to_flip = torch.logical_and(
                torch.logical_not(mask[:, None]).expand(-1, gray.shape[2] - bit - 1),
                torch.logical_xor(gray[:, 0, bit + 1 :], gray[:, dim, bit + 1 :]),
            )
            gray[:, dim, bit + 1 :] = torch.logical_xor(gray[:, dim, bit + 1 :], to_flip)
            gray[:, 0, bit + 1 :] = torch.logical_xor(gray[:, 0, bit + 1 :], to_flip)

    gray = gray.swapaxes(1, 2).reshape(-1, num_bits * num_dims)
    hh_bin = _gray2binary(gray)
    extra_dims = 64 - num_bits * num_dims
    padded = F.pad(hh_bin, (extra_dims, 0), mode='constant', value=0)
    hh_uint8 = (padded.flip(-1).reshape(-1, 8, 8) * bitpack_mask).sum(2).to(torch.uint8)
    return hh_uint8.view(torch.int64).squeeze(-1)


@torch.inference_mode()
def _serialize_points(
    grid_coord: torch.Tensor,
    orders: tuple[str, ...],
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    max_val = int(grid_coord.max().item()) if grid_coord.numel() else 1
    depth = max(1, min(16, max_val.bit_length()))
    codes = []
    for ord_name in orders:
        if ord_name == 'z':
            c = _z_order_encode(grid_coord, depth)
        elif ord_name == 'z-trans':
            c = _z_order_encode(grid_coord[:, [1, 0, 2]], depth)
        elif ord_name == 'hilbert':
            c = _hilbert_encode(grid_coord, depth)
        elif ord_name == 'hilbert-trans':
            c = _hilbert_encode(grid_coord[:, [1, 0, 2]], depth)
        else:
            raise ValueError(f'Unknown serialization order: {ord_name}')
        codes.append(c)
    code = torch.stack(codes, dim=0)
    order = torch.argsort(code, dim=1)
    inverse = torch.zeros_like(order).scatter_(
        dim=1,
        index=order,
        src=torch.arange(0, code.shape[1], device=order.device).unsqueeze(0).expand(code.shape[0], -1),
    )
    return code, order, inverse


# ---------------------------------------------------------------------------
# 2. Pure-PyTorch Submanifold Sparse 3D Convolution (exact spconv.SubMConv3d)
# ---------------------------------------------------------------------------

class _SubMNeighborTable:
    """Cached neighbor (src, dst) pairs for SubMConv3d at a fixed voxel layout."""

    def __init__(self, grid_coord: torch.Tensor, kernel_size: int) -> None:
        self.kernel_size = kernel_size
        pad = kernel_size // 2
        n_pts = grid_coord.shape[0]
        device = grid_coord.device

        # Shift coords so all queried neighbors remain strictly non-negative
        gx = grid_coord[:, 0].long() + pad + 1
        gy = grid_coord[:, 1].long() + pad + 1
        gz = grid_coord[:, 2].long() + pad + 1

        sy = int(gy.max().item()) + pad + 4
        sz = int(gz.max().item()) + pad + 4
        stride_y = sz
        stride_x = sy * sz

        keys = gx * stride_x + gy * stride_y + gz
        sort_vals, sort_perm = torch.sort(keys)
        # Keep first index for each unique occupied voxel
        is_new = torch.ones(n_pts, dtype=torch.bool, device=device)
        if n_pts > 1:
            is_new[1:] = sort_vals[1:] != sort_vals[:-1]
        uniq_keys = sort_vals[is_new]
        uniq_orig_idx = sort_perm[is_new]
        n_uniq = uniq_keys.shape[0]

        self.pairs: list[tuple[int, int, int, torch.Tensor, torch.Tensor]] = []
        self.center_idx = (pad, pad, pad)

        for kd in range(kernel_size):
            dx = kd - pad
            for kh in range(kernel_size):
                dy = kh - pad
                for kw in range(kernel_size):
                    dz = kw - pad
                    if dx == 0 and dy == 0 and dz == 0:
                        continue
                    q_keys = keys + (dx * stride_x + dy * stride_y + dz)
                    pos = torch.searchsorted(uniq_keys, q_keys)
                    pos_clamped = pos.clamp(max=max(n_uniq - 1, 0))
                    valid = (pos < n_uniq) & (uniq_keys[pos_clamped] == q_keys)
                    if bool(valid.any().item()):
                        dst_idx = torch.nonzero(valid, as_tuple=False).squeeze(-1)
                        src_idx = uniq_orig_idx[pos_clamped[dst_idx]]
                        self.pairs.append((kd, kh, kw, src_idx, dst_idx))


class PureSubMConv3d(nn.Module):
    """Exact pure-PyTorch equivalent of ``spconv.pytorch.SubMConv3d`` (KRSC weight layout)."""

    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int = 3,
        bias: bool = True,
    ) -> None:
        super().__init__()
        self.in_channels = in_channels
        self.out_channels = out_channels
        self.kernel_size = kernel_size
        self.weight = nn.Parameter(
            torch.empty(out_channels, kernel_size, kernel_size, kernel_size, in_channels)
        )
        if bias:
            self.bias = nn.Parameter(torch.empty(out_channels))
        else:
            self.register_parameter('bias', None)

    def forward(self, x: torch.Tensor, table: _SubMNeighborTable) -> torch.Tensor:
        w = self.weight
        pad = self.kernel_size // 2
        # Center tap (0, 0, 0) applies to every point directly
        out = F.linear(x, w[:, pad, pad, pad, :], self.bias)
        for kd, kh, kw, src_idx, dst_idx in table.pairs:
            contrib = F.linear(x[src_idx], w[:, kd, kh, kw, :], None)
            out.index_add_(0, dst_idx, contrib)
        return out


# ---------------------------------------------------------------------------
# 3. Pure-PyTorch PointTransformerV3Object (5 stages, exact parameter names)
# ---------------------------------------------------------------------------

class _PointContainer:
    """Lightweight state holder passed through PTv3 stages."""

    def __init__(self, coord: torch.Tensor, feat: torch.Tensor, grid_size: float) -> None:
        self.coord = coord
        self.feat = feat
        self.grid_size = grid_size
        min_c = coord.amin(dim=0, keepdim=True)
        self.grid_coord = torch.div(coord - min_c, grid_size, rounding_mode='trunc').int()
        self.serialized_code: torch.Tensor | None = None
        self.serialized_order: torch.Tensor | None = None
        self.serialized_inverse: torch.Tensor | None = None
        self.subm_tables: dict[int, _SubMNeighborTable] = {}
        self.pad_cache: dict[int, tuple[torch.Tensor, torch.Tensor]] = {}

    def get_subm_table(self, kernel_size: int) -> _SubMNeighborTable:
        tbl = self.subm_tables.get(kernel_size)
        if tbl is None:
            tbl = _SubMNeighborTable(self.grid_coord, kernel_size)
            self.subm_tables[kernel_size] = tbl
        return tbl

    def get_pad_unpad(self, patch_size: int) -> tuple[torch.Tensor, torch.Tensor]:
        cached = self.pad_cache.get(patch_size)
        if cached is not None:
            return cached
        n = self.feat.shape[0]
        device = self.feat.device
        if n <= patch_size:
            pad_idx = torch.arange(n, device=device)
            unpad_idx = pad_idx
        else:
            n_pad = ((n + patch_size - 1) // patch_size) * patch_size
            pad_idx = torch.arange(n_pad, device=device)
            if n_pad != n:
                rem = n % patch_size
                pad_idx[n_pad - patch_size + rem : n_pad] = pad_idx[
                    n_pad - 2 * patch_size + rem : n_pad - patch_size
                ]
            unpad_idx = torch.arange(n, device=device)
        self.pad_cache[patch_size] = (pad_idx, unpad_idx)
        return pad_idx, unpad_idx


class _PTv3Sequential(nn.Module):
    """Named sequential container matching ``PointSequential`` state_dict keys."""

    def __init__(self, *args: nn.Module, **kwargs: nn.Module) -> None:
        super().__init__()
        self._modules_order: list[str] = []
        for idx, mod in enumerate(args):
            name = str(idx)
            self.add_module(name, mod)
            self._modules_order.append(name)
        for name, mod in kwargs.items():
            self.add_module(name, mod)
            self._modules_order.append(name)

    def add(self, mod: nn.Module, name: str | None = None) -> None:
        if name is None:
            name = str(len(self._modules_order))
        self.add_module(name, mod)
        self._modules_order.append(name)

    def forward(self, point: _PointContainer) -> _PointContainer:
        for name in self._modules_order:
            mod = self._modules[name]
            if isinstance(mod, PureSubMConv3d):
                point.feat = mod(point.feat, point.get_subm_table(mod.kernel_size))
            elif isinstance(mod, (_PTv3Sequential, _PTv3Block, _PTv3SerializedAttention, _PTv3Embedding)):
                point = mod(point)
            else:
                point.feat = mod(point.feat)
        return point


class _QueryKeyNorm(nn.Module):
    def __init__(self, channels: int, num_heads: int) -> None:
        super().__init__()
        self.num_heads = num_heads
        self.norm = nn.LayerNorm(channels // num_heads, elementwise_affine=False)

    def forward(self, qkv: torch.Tensor) -> torch.Tensor:
        qkv = rearrange(qkv, 'N (S H Ch) -> S N H Ch', S=3, H=self.num_heads)
        q, k, v = qkv.unbind(dim=0)
        q_norm = self.norm(q)
        k_norm = self.norm(k)
        return rearrange(torch.stack([q_norm, k_norm, v]), 'S N H Ch -> N (S H Ch)')


class _PTv3SerializedAttention(nn.Module):
    def __init__(
        self,
        channels: int,
        num_heads: int,
        patch_size: int = 1024,
        order_index: int = 0,
        enable_qknorm: bool = True,
    ) -> None:
        super().__init__()
        self.channels = channels
        self.num_heads = num_heads
        self.patch_size_max = patch_size
        self.order_index = order_index
        self.enable_qknorm = enable_qknorm
        if enable_qknorm:
            self.qknorm = _QueryKeyNorm(channels, num_heads)
        self.qkv = nn.Linear(channels, channels * 3, bias=True)
        self.proj = nn.Linear(channels, channels)

    def forward(self, point: _PointContainer) -> _PointContainer:
        n = point.feat.shape[0]
        k_patch = min(n, self.patch_size_max)
        pad_idx, unpad_idx = point.get_pad_unpad(k_patch)

        assert point.serialized_order is not None and point.serialized_inverse is not None
        order = point.serialized_order[self.order_index][pad_idx]
        inverse = unpad_idx[point.serialized_inverse[self.order_index]]

        qkv = self.qkv(point.feat)[order]
        if self.enable_qknorm:
            qkv = self.qknorm(qkv)

        h = self.num_heads
        head_dim = self.channels // h
        # (N_patches, K, 3, H, head_dim) -> q, k, v: (N_patches, H, K, head_dim)
        q, k, v = qkv.reshape(-1, k_patch, 3, h, head_dim).permute(2, 0, 3, 1, 4).unbind(dim=0)
        feat = F.scaled_dot_product_attention(q, k, v)
        feat = feat.transpose(1, 2).reshape(-1, self.channels)
        feat = feat[inverse]
        point.feat = self.proj(feat)
        return point


class _PTv3MLP(nn.Module):
    def __init__(self, in_channels: int, hidden_channels: int, out_channels: int) -> None:
        super().__init__()
        self.fc1 = nn.Linear(in_channels, hidden_channels)
        self.act = nn.GELU()
        self.fc2 = nn.Linear(hidden_channels, out_channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.fc2(self.act(self.fc1(x)))


class _PTv3Block(nn.Module):
    def __init__(
        self,
        channels: int,
        num_heads: int,
        patch_size: int = 1024,
        order_index: int = 0,
        enable_qknorm: bool = True,
    ) -> None:
        super().__init__()
        self.cpe = _PTv3Sequential(
            PureSubMConv3d(channels, channels, kernel_size=3, bias=True),
            nn.Linear(channels, channels),
            nn.LayerNorm(channels),
        )
        self.norm1 = _PTv3Sequential(nn.LayerNorm(channels))
        self.attn = _PTv3SerializedAttention(
            channels=channels,
            num_heads=num_heads,
            patch_size=patch_size,
            order_index=order_index,
            enable_qknorm=enable_qknorm,
        )
        self.norm2 = _PTv3Sequential(nn.LayerNorm(channels))
        self.mlp = _PTv3Sequential(_PTv3MLP(channels, channels * 4, channels))

    def forward(self, point: _PointContainer) -> _PointContainer:
        shortcut = point.feat
        point = self.cpe(point)
        point.feat = shortcut + point.feat

        shortcut = point.feat
        point = self.norm1(point)
        point = self.attn(point)
        point.feat = shortcut + point.feat

        shortcut = point.feat
        point = self.norm2(point)
        point = self.mlp(point)
        point.feat = shortcut + point.feat
        return point


class _PTv3Embedding(nn.Module):
    def __init__(self, in_channels: int, embed_channels: int, res_linear: bool = True) -> None:
        super().__init__()
        self.stem = _PTv3Sequential(
            conv=PureSubMConv3d(in_channels, embed_channels, kernel_size=5, bias=False),
            norm=nn.BatchNorm1d(embed_channels, eps=1e-3, momentum=0.01),
            act=nn.GELU(),
        )
        self.res_linear = nn.Linear(in_channels, embed_channels) if res_linear else None

    def forward(self, point: _PointContainer) -> _PointContainer:
        res = self.res_linear(point.feat) if self.res_linear is not None else None
        point = self.stem(point)
        if res is not None:
            point.feat = point.feat + res
        return point


class PurePointTransformerV3Object(nn.Module):
    def __init__(
        self,
        in_channels: int = 9,
        order: tuple[str, ...] = ('z', 'z-trans', 'hilbert', 'hilbert-trans'),
        enc_depths: tuple[int, ...] = (3, 3, 3, 6, 16),
        enc_channels: tuple[int, ...] = (32, 64, 128, 256, 384),
        enc_num_head: tuple[int, ...] = (2, 4, 8, 16, 24),
        enc_patch_size: tuple[int, ...] = (1024, 1024, 1024, 1024, 1024),
        enable_qknorm: bool = True,
        res_linear: bool = True,
    ) -> None:
        super().__init__()
        self.order = order
        self.embedding = _PTv3Embedding(in_channels, enc_channels[0], res_linear=res_linear)
        self.enc = _PTv3Sequential()
        for s in range(len(enc_depths)):
            stage = _PTv3Sequential()
            if s > 0:
                stage.add(nn.Linear(enc_channels[s - 1], enc_channels[s]))
            for i in range(enc_depths[s]):
                stage.add(
                    _PTv3Block(
                        channels=enc_channels[s],
                        num_heads=enc_num_head[s],
                        patch_size=enc_patch_size[s],
                        order_index=i % len(order),
                        enable_qknorm=enable_qknorm,
                    ),
                    name=f'block{i}',
                )
            self.enc.add(stage, name=f'enc{s}')

    def forward(self, coord: torch.Tensor, feat: torch.Tensor, grid_size: float) -> torch.Tensor:
        point = _PointContainer(coord=coord, feat=feat, grid_size=grid_size)
        code, ord_idx, inv_idx = _serialize_points(point.grid_coord, self.order)
        point.serialized_code = code
        point.serialized_order = ord_idx
        point.serialized_inverse = inv_idx
        point = self.embedding(point)
        point = self.enc(point)
        return point.feat


# ---------------------------------------------------------------------------
# 4. Pure-PyTorch Michelangelo Perceiver Encoder (with GPU FPS)
# ---------------------------------------------------------------------------

@torch.inference_mode()
def _fps_torch(pos: torch.Tensor, n_out: int) -> torch.Tensor:
    """Deterministic GPU Farthest Point Sampling without per-step CPU syncs."""
    n_pts = pos.shape[0]
    device = pos.device
    if n_out >= n_pts:
        return torch.arange(n_pts, device=device, dtype=torch.long)
    pos_f = pos.float()
    selected = torch.empty(n_out, dtype=torch.long, device=device)
    dists = torch.full((n_pts,), float('inf'), dtype=torch.float32, device=device)
    cur = torch.zeros((), dtype=torch.long, device=device)
    for i in range(n_out):
        selected[i] = cur
        diff = pos_f - pos_f[cur]
        d2 = (diff * diff).sum(dim=-1)
        torch.minimum(dists, d2, out=dists)
        cur = torch.argmax(dists)
    return selected


class _FourierEmbedder(nn.Module):
    def __init__(
        self,
        num_freqs: int = 8,
        input_dim: int = 3,
        include_input: bool = True,
        include_pi: bool = False,
    ) -> None:
        super().__init__()
        freqs = 2.0 ** torch.arange(num_freqs, dtype=torch.float32)
        if include_pi:
            freqs = freqs * math.pi
        self.register_buffer('frequencies', freqs, persistent=False)
        self.include_input = include_input
        self.num_freqs = num_freqs
        self.out_dim = input_dim * (num_freqs * 2 + (1 if include_input else 0))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        freqs = self.frequencies.to(device=x.device, dtype=x.dtype)
        embed = (x[..., None].contiguous() * freqs).view(*x.shape[:-1], -1)
        if self.include_input:
            return torch.cat((x, embed.sin(), embed.cos()), dim=-1)
        return torch.cat((embed.sin(), embed.cos()), dim=-1)


class _MichMLP(nn.Module):
    def __init__(self, width: int, hidden_scale: int = 4) -> None:
        super().__init__()
        self.c_fc = nn.Linear(width, width * hidden_scale)
        self.c_proj = nn.Linear(width * hidden_scale, width)
        self.gelu = nn.GELU()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.c_proj(self.gelu(self.c_fc(x)))


class _MichSelfAttn(nn.Module):
    def __init__(self, width: int, heads: int, qkv_bias: bool = False) -> None:
        super().__init__()
        self.heads = heads
        self.head_dim = width // heads
        self.c_qkv = nn.Linear(width, width * 3, bias=qkv_bias)
        self.c_proj = nn.Linear(width, width, bias=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, s, _ = x.shape
        qkv = self.c_qkv(x).view(b, s, self.heads, 3 * self.head_dim)
        q, k, v = torch.split(qkv, self.head_dim, dim=-1)
        out = F.scaled_dot_product_attention(q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2))
        return self.c_proj(out.transpose(1, 2).reshape(b, s, -1))


class _MichCrossAttn(nn.Module):
    def __init__(self, width: int, heads: int, qkv_bias: bool = False) -> None:
        super().__init__()
        self.heads = heads
        self.head_dim = width // heads
        self.c_q = nn.Linear(width, width, bias=qkv_bias)
        self.c_kv = nn.Linear(width, width * 2, bias=qkv_bias)
        self.c_proj = nn.Linear(width, width, bias=True)

    def forward(self, x: torch.Tensor, data: torch.Tensor) -> torch.Tensor:
        b, sq, _ = x.shape
        _, sk, _ = data.shape
        q = self.c_q(x).view(b, sq, self.heads, self.head_dim).transpose(1, 2)
        kv = self.c_kv(data).view(b, sk, self.heads, 2 * self.head_dim)
        k, v = torch.split(kv, self.head_dim, dim=-1)
        out = F.scaled_dot_product_attention(q, k.transpose(1, 2), v.transpose(1, 2))
        return self.c_proj(out.transpose(1, 2).reshape(b, sq, -1))


class _MichResAttnBlock(nn.Module):
    def __init__(self, width: int, heads: int, qkv_bias: bool = False) -> None:
        super().__init__()
        self.attn = _MichSelfAttn(width, heads, qkv_bias=qkv_bias)
        self.ln_1 = nn.LayerNorm(width)
        self.mlp = _MichMLP(width)
        self.ln_2 = nn.LayerNorm(width)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln_1(x))
        x = x + self.mlp(self.ln_2(x))
        return x


class _MichResCrossAttnBlock(nn.Module):
    def __init__(self, width: int, heads: int, qkv_bias: bool = False) -> None:
        super().__init__()
        self.attn = _MichCrossAttn(width, heads, qkv_bias=qkv_bias)
        self.ln_1 = nn.LayerNorm(width)
        self.ln_2 = nn.LayerNorm(width)
        self.mlp = _MichMLP(width)
        self.ln_3 = nn.LayerNorm(width)

    def forward(self, x: torch.Tensor, data: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln_1(x), self.ln_2(data))
        x = x + self.mlp(self.ln_3(x))
        return x


class _MichTransformer(nn.Module):
    def __init__(self, width: int, layers: int, heads: int, qkv_bias: bool = False) -> None:
        super().__init__()
        self.resblocks = nn.ModuleList([_MichResAttnBlock(width, heads, qkv_bias=qkv_bias) for _ in range(layers)])

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        for blk in self.resblocks:
            x = blk(x)
        return x


class _MichCrossAttentionEncoder(nn.Module):
    def __init__(
        self,
        fourier_embedder: _FourierEmbedder,
        point_feats: int = 3,
        width: int = 512,
        heads: int = 8,
        layers: int = 16,
        qkv_bias: bool = False,
        token_num: int = 1024,
    ) -> None:
        super().__init__()
        self.fourier_embedder = fourier_embedder
        self.token_num = token_num
        self.input_proj = nn.Linear(fourier_embedder.out_dim + point_feats, width)
        self.cross_attn = _MichResCrossAttnBlock(width, heads, qkv_bias=qkv_bias)
        self.self_attn = _MichTransformer(width, layers, heads, qkv_bias=qkv_bias)
        self.ln_post = nn.LayerNorm(width)

    def forward(self, pc: torch.Tensor, feats: torch.Tensor) -> torch.Tensor:
        n = pc.shape[1]
        rng = np.random.default_rng(seed=0)
        pre_count = self.token_num * 4
        ind = rng.choice(n, pre_count, replace=pre_count > n)
        ind_t = torch.from_numpy(ind).to(device=pc.device, dtype=torch.long)

        pre_pc = pc[:, ind_t, :]
        pre_feats = feats[:, ind_t, :]
        fps_idx = _fps_torch(pre_pc[0], self.token_num)
        sampled_pc = pre_pc[:, fps_idx, :]
        sampled_feats = pre_feats[:, fps_idx, :]

        data = self.input_proj(torch.cat([self.fourier_embedder(pc), feats], dim=-1))
        sampled_data = self.input_proj(torch.cat([self.fourier_embedder(sampled_pc), sampled_feats], dim=-1))

        latents = self.cross_attn(sampled_data, data)
        latents = self.self_attn(latents)
        return self.ln_post(latents)


class PureMichelangeloEncoder(nn.Module):
    def __init__(
        self,
        width: int = 512,
        heads: int = 8,
        num_encoder_layers: int = 16,
        num_freqs: int = 8,
        point_feats: int = 3,
        qkv_bias: bool = False,
        token_num: int = 1024,
    ) -> None:
        super().__init__()
        self.width = width
        self.fourier_embedder = _FourierEmbedder(num_freqs=num_freqs, include_pi=False)
        self.encoder = _MichCrossAttentionEncoder(
            fourier_embedder=self.fourier_embedder,
            point_feats=point_feats,
            width=width,
            heads=heads,
            layers=num_encoder_layers,
            qkv_bias=qkv_bias,
            token_num=token_num,
        )

    def encode_latents(self, pc: torch.Tensor, feats: torch.Tensor) -> torch.Tensor:
        return self.encoder(pc, feats)


# ---------------------------------------------------------------------------
# 5. Pure-PyTorch UniRigSkin Top-Level Architecture
# ---------------------------------------------------------------------------

class PureFlashCrossMHA(nn.Module):
    """Exact drop-in for ``flash_attn.modules.mha.MHA(cross_attn=True)`` using PyTorch SDPA."""

    def __init__(self, embed_dim: int, num_heads: int) -> None:
        super().__init__()
        self.embed_dim = embed_dim
        self.num_heads = num_heads
        self.head_dim = embed_dim // num_heads
        self.Wq = nn.Linear(embed_dim, embed_dim)
        self.Wkv = nn.Linear(embed_dim, 2 * embed_dim)
        self.out_proj = nn.Linear(embed_dim, embed_dim)

    def forward(self, q_in: torch.Tensor, x_kv: torch.Tensor) -> torch.Tensor:
        b, sq, _ = q_in.shape
        _, sk, _ = x_kv.shape
        q = self.Wq(q_in).view(b, sq, self.num_heads, self.head_dim).transpose(1, 2)
        kv = self.Wkv(x_kv).view(b, sk, 2, self.num_heads, self.head_dim)
        k = kv[:, :, 0].transpose(1, 2)
        v = kv[:, :, 1].transpose(1, 2)
        out = F.scaled_dot_product_attention(q, k, v)
        return self.out_proj(out.transpose(1, 2).reshape(b, sq, self.embed_dim))


class ResidualCrossAttn(nn.Module):
    def __init__(self, feat_dim: int, num_heads: int) -> None:
        super().__init__()
        self.norm1 = nn.LayerNorm(feat_dim)
        self.norm2 = nn.LayerNorm(feat_dim)
        self.attention = PureFlashCrossMHA(embed_dim=feat_dim, num_heads=num_heads)
        self.ffn = nn.Sequential(
            nn.Linear(feat_dim, feat_dim * 4),
            nn.GELU(),
            nn.Linear(feat_dim * 4, feat_dim),
        )

    def forward(self, q: torch.Tensor, kv: torch.Tensor) -> torch.Tensor:
        x = self.norm1(q + self.attention(q, x_kv=kv))
        return self.norm2(x + self.ffn(x))


class BoneEncoder(nn.Module):
    def __init__(
        self,
        feat_bone_dim: int = 3,
        feat_dim: int = 768,
        embed_dim: int = 1024,
        num_heads: int = 16,
        num_attn: int = 8,
    ) -> None:
        super().__init__()
        self.position_embed = _FourierEmbedder(num_freqs=6, input_dim=feat_bone_dim, include_input=True, include_pi=True)
        self.bone_encoder = nn.Sequential(
            self.position_embed,
            nn.Linear(self.position_embed.out_dim, embed_dim),
            nn.LayerNorm(embed_dim),
            nn.GELU(),
            nn.Linear(embed_dim, embed_dim * 4),
            nn.LayerNorm(embed_dim * 4),
            nn.GELU(),
            nn.Linear(embed_dim * 4, feat_dim),
            nn.LayerNorm(feat_dim),
            nn.GELU(),
        )
        self.attn = nn.ModuleList([ResidualCrossAttn(feat_dim, num_heads) for _ in range(num_attn)])

    def forward(
        self,
        base_bone: torch.Tensor,
        min_coord: torch.Tensor,
        global_latents: torch.Tensor,
    ) -> torch.Tensor:
        b, j, c = base_bone.shape
        x = self.bone_encoder((base_bone - min_coord[:, None, :]).reshape(-1, c)).reshape(b, j, -1)
        latents = torch.cat([x, global_latents], dim=1)
        for blk in self.attn:
            x = blk(x, latents)
        return x


class SkinweightPred(nn.Module):
    def __init__(self, in_dim: int = 16, mlp_dim: int = 512) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(in_dim, mlp_dim),
            nn.LayerNorm(mlp_dim),
            nn.GELU(),
            nn.Linear(mlp_dim, mlp_dim),
            nn.LayerNorm(mlp_dim),
            nn.GELU(),
            nn.Linear(mlp_dim, mlp_dim),
            nn.LayerNorm(mlp_dim),
            nn.GELU(),
            nn.Linear(mlp_dim, mlp_dim),
            nn.LayerNorm(mlp_dim),
            nn.GELU(),
            nn.Linear(mlp_dim, 1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class PureUniRigSkin(nn.Module):
    """Exact pure-PyTorch inference architecture matching ``VAST-AI/UniRig`` ``unirig_skin.yaml``."""

    def __init__(
        self,
        num_train_vertex: int = 512,
        num_heads: int = 16,
        feat_dim: int = 768,
        grid_size: float = 0.005,
        mlp_dim: int = 512,
        num_bone_attn: int = 8,
        num_mesh_bone_attn: int = 16,
        bone_embed_dim: int = 1024,
        voxel_mask: float = 3.0,
    ) -> None:
        super().__init__()
        self.num_train_vertex = num_train_vertex
        self.num_heads = num_heads
        self.feat_dim = feat_dim
        self.grid_size = grid_size
        self.voxel_mask = voxel_mask

        self.mesh_encoder = PurePointTransformerV3Object(
            in_channels=9,
            enc_depths=(3, 3, 3, 6, 16),
            enc_channels=(32, 64, 128, 256, 384),
            enc_num_head=(2, 4, 8, 16, 24),
            enc_patch_size=(1024, 1024, 1024, 1024, 1024),
            enable_qknorm=True,
            res_linear=True,
        )
        self.global_encoder = PureMichelangeloEncoder(
            width=512,
            heads=8,
            num_encoder_layers=16,
            num_freqs=8,
            point_feats=3,
            qkv_bias=False,
            token_num=1024,
        )
        self.feat_map = nn.Sequential(
            nn.Linear(384, feat_dim),
            nn.LayerNorm(feat_dim),
            nn.GELU(),
        )
        self.out_proj = nn.Sequential(
            nn.Linear(512, feat_dim),
            nn.LayerNorm(feat_dim),
            nn.GELU(),
        )
        self.bone_encoder = BoneEncoder(
            feat_bone_dim=3,
            feat_dim=feat_dim,
            embed_dim=bone_embed_dim,
            num_heads=num_heads,
            num_attn=num_bone_attn,
        )
        self.downscale = nn.Sequential(
            nn.Linear(2 * num_heads, num_heads),
            nn.LayerNorm(num_heads),
            nn.GELU(),
        )
        self.skinweight_pred = SkinweightPred(num_heads, mlp_dim)
        self.mesh_bone_attn = nn.ModuleList([ResidualCrossAttn(feat_dim, num_heads) for _ in range(num_mesh_bone_attn)])
        self.qmesh = nn.Linear(feat_dim, feat_dim * num_heads)
        self.kmesh = nn.Linear(feat_dim, feat_dim * num_heads)
        self.voxel_skin_embed = nn.Linear(1, num_heads)
        self.voxel_skin_norm = nn.LayerNorm(num_heads)
        self.attn_skin_norm = nn.LayerNorm(num_heads)

    @torch.inference_mode()
    def predict(
        self,
        vertices: torch.Tensor,     # (1, N, 3)
        normals: torch.Tensor,      # (1, N, 3)
        joints: torch.Tensor,       # (1, J, 3)
        voxel_skin: torch.Tensor,   # (1, N, J)
        parents: torch.Tensor,      # (1, J) int64, -1 for roots
        *,
        use_bf16: bool = False,
        on_stage: Callable[[str, int, str], None] | None = None,
    ) -> torch.Tensor:
        device = vertices.device
        amp_dtype = torch.bfloat16 if (use_bf16 and device.type == 'cuda') else torch.float32
        use_amp = amp_dtype == torch.bfloat16

        b, n, _ = vertices.shape
        j = joints.shape[1]
        min_coord = vertices.amin(dim=1)  # (B, 3)

        if on_stage:
            on_stage('inferring', 42, 'Encoding global 3D shape (Michelangelo Perceiver)...')
        with torch.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
            global_latents = self.out_proj(self.global_encoder.encode_latents(vertices, normals))
            bone_feat = self.bone_encoder(joints, min_coord, global_latents)

        if on_stage:
            on_stage('inferring', 58, 'Encoding dense surface geometry (PointTransformerV3)...')
        # Upstream explicitly runs PTv3 in fp32 to avoid sparse-conv precision issues
        coord_flat = vertices.reshape(-1, 3).float()
        feat_flat = torch.cat([vertices, normals, torch.zeros_like(vertices)], dim=-1).reshape(-1, 9).float()
        mesh_feat_raw = self.mesh_encoder(coord_flat, feat_flat, self.grid_size)
        mesh_feat = self.feat_map(mesh_feat_raw).view(b, n, self.feat_dim)

        if on_stage:
            on_stage('inferring', 74, 'Running 16-layer Bone-Point Cross-Attention...')
        with torch.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
            latents = torch.cat([bone_feat, global_latents], dim=1)
            for blk in self.mesh_bone_attn:
                mesh_feat = blk(q=mesh_feat, kv=latents)

            bone_k = self.kmesh(bone_feat).view(b, j, self.num_heads, self.feat_dim).transpose(1, 2)

            skin_mask = voxel_skin.clone().float()
            for bi in range(b):
                for ji in range(j):
                    p = int(parents[bi, ji].item())
                    if p >= 0:
                        skin_mask[bi, :, p] += skin_mask[bi, :, ji]

            preds: list[torch.Tensor] = []
            chunk = self.num_train_vertex
            for start in range(0, n, chunk):
                end = min(start + chunk, n)
                cur_n = end - start
                q_sub = self.qmesh(mesh_feat[:, start:end]).view(b, cur_n, self.num_heads, self.feat_dim).transpose(1, 2)
                attn_w = F.softmax(
                    torch.bmm(
                        q_sub.reshape(b * self.num_heads, cur_n, self.feat_dim),
                        bone_k.transpose(-2, -1).reshape(b * self.num_heads, self.feat_dim, j),
                    ) / math.sqrt(self.feat_dim),
                    dim=-1,
                )
                attn_w = attn_w.reshape(b, self.num_heads, cur_n, j).permute(0, 2, 3, 1)
                attn_w = self.attn_skin_norm(attn_w)

                v_emb = self.voxel_skin_norm(self.voxel_skin_embed(voxel_skin[:, start:end].reshape(b, cur_n, j, 1)))
                fused = self.downscale(torch.cat([attn_w, v_emb], dim=-1))

                logits = self.skinweight_pred(fused.reshape(-1, self.num_heads)).reshape(b, cur_n, j)
                preds.append(F.softmax(logits.float(), dim=-1))

        skin_pred = torch.cat(preds, dim=1)
        if self.voxel_mask > 0.0:
            skin_pred = skin_pred * torch.pow(torch.clamp(skin_mask, min=1e-8), self.voxel_mask)
            skin_pred = skin_pred / torch.clamp(skin_pred.sum(dim=-1, keepdim=True), min=1e-8)
        return skin_pred[0]


# ---------------------------------------------------------------------------
# 6. Checkpoint Loader (supports ChrisColeTech .safetensors & VAST-AI .ckpt)
# ---------------------------------------------------------------------------

def load_unirig_skin_model(ckpt_path: Path, device: torch.device) -> PureUniRigSkin:
    """Instantiate ``PureUniRigSkin`` and load official weights with ``strict=True``."""
    model = PureUniRigSkin()
    suffix = ckpt_path.suffix.lower()
    if suffix == '.safetensors':
        from safetensors.torch import load_file  # type: ignore

        raw_sd = load_file(str(ckpt_path), device='cpu')
    else:
        ckpt = torch.load(str(ckpt_path), map_location='cpu', weights_only=False)
        raw_sd = ckpt['state_dict'] if isinstance(ckpt, dict) and 'state_dict' in ckpt else ckpt

    cleaned: OrderedDict[str, torch.Tensor] = OrderedDict()
    for k, v in raw_sd.items():
        if k.startswith('model.'):
            k = k[len('model.'):]
        cleaned[k] = v

    missing, unexpected = model.load_state_dict(cleaned, strict=False)
    if missing or unexpected:
        raise RuntimeError(
            f'UniRig checkpoint mismatch ({ckpt_path.name}): '
            f'{len(missing)} missing (e.g. {missing[:3]}), '
            f'{len(unexpected)} unexpected (e.g. {unexpected[:3]})'
        )
    model.eval()
    model.to(device)
    return model


# ---------------------------------------------------------------------------
# 7. Preprocessing (normalize, voxel_skin geodesic prior, surface sampling, reskin)
# ---------------------------------------------------------------------------

def _compute_normals(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n_verts = len(vertices)
    if len(faces) == 0:
        v_nrm = np.zeros((n_verts, 3), dtype=np.float32)
        v_nrm[:, 2] = 1.0
        return v_nrm, np.empty((0, 3), dtype=np.float32)
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    fn_raw = np.cross(v1 - v0, v2 - v0)
    fn_len = np.linalg.norm(fn_raw, axis=1, keepdims=True)
    face_normals = np.where(fn_len > 1e-10, fn_raw / np.maximum(fn_len, 1e-10), np.array([0.0, 0.0, 1.0]))

    vn = np.zeros((n_verts, 3), dtype=np.float64)
    np.add.at(vn, faces[:, 0], fn_raw)
    np.add.at(vn, faces[:, 1], fn_raw)
    np.add.at(vn, faces[:, 2], fn_raw)
    vn_len = np.linalg.norm(vn, axis=1, keepdims=True)
    vertex_normals = np.where(vn_len > 1e-10, vn / np.maximum(vn_len, 1e-10), np.array([0.0, 0.0, 1.0]))
    return vertex_normals.astype(np.float32), face_normals.astype(np.float32)


def compute_mesh_voxel_skin(
    norm_vertices: np.ndarray,   # (N, 3) in [-1, 1]
    faces: np.ndarray,           # (F, 3)
    norm_joints: np.ndarray,     # (J, 3) in [-1, 1]
    *,
    alpha: float = 0.5,
) -> np.ndarray:
    """Compute topology-aware geodesic voxel_skin prior in pure NumPy + SciPy (zero OpenGL).

    Follows UniRig's ``voxel_skin(mode='square', alpha=0.5)`` formulation while respecting
    open cloth seams/slits via the welded triangle graph and bridging detached multi-layer
    components cleanly via nearest-joint anchors.
    """
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import shortest_path
    from scipy.spatial import cKDTree

    n = len(norm_vertices)
    j = len(norm_joints)
    if n == 0 or j == 0:
        return np.zeros((n, j), dtype=np.float32)

    v_tree = cKDTree(norm_vertices)
    j_tree = cKDTree(norm_joints)

    src_parts: list[np.ndarray] = []
    dst_parts: list[np.ndarray] = []
    w_parts: list[np.ndarray] = []

    if len(faces) > 0:
        s_tri = np.concatenate([faces[:, 0], faces[:, 1], faces[:, 2]])
        t_tri = np.concatenate([faces[:, 1], faces[:, 2], faces[:, 0]])
        d_tri = np.linalg.norm(norm_vertices[s_tri] - norm_vertices[t_tri], axis=-1)
        src_parts.append(s_tri)
        dst_parts.append(t_tri)
        w_parts.append(np.maximum(d_tri, 1e-6))

    # Link essentially coincident vertices (e.g. UV seams) without jumping across open slits
    k_close = min(4, n)
    if k_close > 1:
        c_dist, c_idx = v_tree.query(norm_vertices, k=k_close)
        c_dist = c_dist[:, 1:]
        c_idx = c_idx[:, 1:]
        mask = (c_dist > 0.0) & (c_dist < 0.002)
        if np.any(mask):
            src_parts.append(np.repeat(np.arange(n), k_close - 1)[mask.ravel()])
            dst_parts.append(c_idx[mask])
            w_parts.append(c_dist[mask])

    if not src_parts:
        # Point-cloud fallback
        d_euc = np.linalg.norm(norm_vertices[:, None, :] - norm_joints[None, :, :], axis=-1)
        d_euc = np.maximum(d_euc, 1e-4)
        skin = (1.0 / ((1.0 - alpha) * d_euc + alpha * d_euc * d_euc)) ** 2
        skin /= np.maximum(skin.sum(axis=1, keepdims=True), 1e-8)
        return skin.astype(np.float32)

    all_src = np.concatenate(src_parts)
    all_dst = np.concatenate(dst_parts)
    all_w = np.concatenate(w_parts)
    graph = csr_matrix((all_w, (all_src, all_dst)), shape=(n, n))

    # Connect each joint to its nearest mesh vertex (plus small offset distance)
    j_dist, j_vert = v_tree.query(norm_joints, k=1)
    dist_mat = shortest_path(graph, method='D', directed=False, indices=j_vert)  # (J, N)
    dist_mat = dist_mat + j_dist[:, None]

    # For disconnected cloth layers/ruffles that have no joint directly on their component,
    # fall back cleanly to Euclidean distance to all joints so they still get smooth priors.
    unreachable = np.isinf(dist_mat).all(axis=0)
    if np.any(unreachable):
        u_idx = np.flatnonzero(unreachable)
        k_near = min(j, 4)
        ud, ui = j_tree.query(norm_vertices[u_idx], k=k_near)
        if k_near == 1:
            ud = ud[:, None]
            ui = ui[:, None]
        for r_i, v_i in enumerate(u_idx):
            dist_mat[ui[r_i], v_i] = ud[r_i]

    finite = dist_mat[np.isfinite(dist_mat)]
    max_dis = float(np.max(finite)) if len(finite) else 2.0
    dist_mat = np.nan_to_num(dist_mat, nan=max_dis, posinf=max_dis, neginf=max_dis)
    dist_mat = np.maximum(dist_mat, 1e-4)

    skin = (1.0 / ((1.0 - alpha) * dist_mat + alpha * (dist_mat ** 2))) ** 2
    skin = skin / np.maximum(skin.sum(axis=0, keepdims=True), 1e-12)
    return skin.T.astype(np.float32)


def _sample_surface_mix(
    vertices: np.ndarray,
    vertex_normals: np.ndarray,
    faces: np.ndarray,
    face_normals: np.ndarray,
    voxel_skin: np.ndarray,
    *,
    target_samples: int,
    max_vertex_samples: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    """Sample surface + vertices matching UniRig's ``SamplerMix``; keeps exact order when ``N <= target_samples``."""
    n = len(vertices)
    rng = np.random.default_rng(seed=42)

    if len(faces) == 0 or (4096 <= n <= target_samples):
        return vertices.astype(np.float32), vertex_normals.astype(np.float32), voxel_skin.astype(np.float32), True

    if n < 4096:
        # Keep ALL exact original vertices in [0:n] and append surface samples to reach 4096 for Michelangelo FPS
        n_surf = 4096 - n
        base_v = vertices
        base_n = vertex_normals
        base_vs = voxel_skin
        direct_prefix = True
    else:
        # Large mesh (n > target_samples): mix vertex samples + area-weighted triangle surface samples
        v_cnt = min(max_vertex_samples, n)
        perm = rng.permutation(n)[:v_cnt]
        base_v = vertices[perm]
        base_n = vertex_normals[perm]
        base_vs = voxel_skin[perm]
        n_surf = max(0, target_samples - v_cnt)
        direct_prefix = False

    if n_surf <= 0 or len(faces) == 0:
        return base_v.astype(np.float32), base_n.astype(np.float32), base_vs.astype(np.float32), direct_prefix

    e0 = vertices[faces[:, 1]] - vertices[faces[:, 0]]
    e1 = vertices[faces[:, 2]] - vertices[faces[:, 0]]
    cr = np.cross(e0, e1)
    areas = np.linalg.norm(cr, axis=1)
    area_sum = float(np.sum(areas))
    if area_sum <= 1e-12:
        face_idx = rng.integers(0, len(faces), size=n_surf)
    else:
        cdf = np.cumsum(areas) / area_sum
        face_idx = np.clip(np.searchsorted(cdf, rng.random(n_surf)), 0, len(faces) - 1)

    r = rng.random((n_surf, 2, 1)).astype(np.float32)
    flip = (r.sum(axis=1).reshape(-1) > 1.0)
    r[flip] = 1.0 - r[flip]

    f0 = faces[face_idx, 0]
    f1 = faces[face_idx, 1]
    f2 = faces[face_idx, 2]
    w1 = r[:, 0, :]
    w2 = r[:, 1, :]
    w0 = 1.0 - w1 - w2

    surf_v = w0 * vertices[f0] + w1 * vertices[f1] + w2 * vertices[f2]
    surf_n = face_normals[face_idx]
    surf_vs = w0 * voxel_skin[f0] + w1 * voxel_skin[f1] + w2 * voxel_skin[f2]

    out_v = np.concatenate([base_v, surf_v], axis=0).astype(np.float32)
    out_n = np.concatenate([base_n, surf_n], axis=0).astype(np.float32)
    out_vs = np.concatenate([base_vs, surf_vs], axis=0).astype(np.float32)
    return out_v, out_n, out_vs, direct_prefix


def _reskin_transfer(
    sampled_vertices: np.ndarray,
    vertices: np.ndarray,
    faces: np.ndarray,
    parents: np.ndarray,
    sampled_skin: np.ndarray,
    *,
    k: int = 7,
    alpha: float = 2.0,
) -> np.ndarray:
    """Transfer sampled UniRig weights to full mesh vertices (matches ``src/system/skin.py:reskin``)."""
    from scipy.spatial import cKDTree

    n = len(vertices)
    j = sampled_skin.shape[1]
    k_eff = min(k, len(sampled_vertices))
    tree = cKDTree(sampled_vertices)
    dis, nearest = tree.query(vertices, k=k_eff)
    if k_eff == 1:
        skin = sampled_skin[nearest].copy()
    else:
        # Distance-weighted interpolation preserves smooth gradients across dense cloth meshes
        w = np.exp(-alpha * dis)
        w /= np.maximum(w.sum(axis=1, keepdims=True), 1e-8)
        skin = (sampled_skin[nearest] * w[..., None]).sum(axis=1)

    if len(faces) > 0:
        edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
        edges = np.concatenate([edges, edges[:, [1, 0]]], axis=0)
        edge_len = np.linalg.norm(vertices[edges[:, 1]] - vertices[edges[:, 0]], axis=1, keepdims=True)
        co = np.exp(-edge_len * alpha).astype(np.float32)

        sum_skin = skin.astype(np.float32).copy()
        for i in reversed(range(j)):
            p = int(parents[i])
            if p >= 0:
                sum_skin[:, p] += sum_skin[:, i]

        hot = sum_skin[edges[:, 1]] < sum_skin[edges[:, 0]]
        neigh = np.zeros_like(sum_skin)
        neigh_co = np.zeros((n, j), dtype=np.float32)
        np.add.at(neigh, edges[:, 1], sum_skin[edges[:, 0]] * co * hot)
        np.add.at(neigh_co, edges[:, 1], co * hot)
        sum_skin = (sum_skin + neigh) / (1.0 + neigh_co)

        for i in range(j):
            p = int(parents[i])
            if p >= 0:
                sum_skin[:, p] = np.maximum(sum_skin[:, p] - sum_skin[:, i], 0.0)
        skin = sum_skin

    skin = np.maximum(skin, 0.0)
    skin /= np.maximum(skin.sum(axis=-1, keepdims=True), 1e-8)
    return skin.astype(np.float32)


def run_unirig_skin_inference(
    positions: np.ndarray,
    triangles: np.ndarray,
    active_indices: np.ndarray,
    bone_heads: np.ndarray,
    bone_tails: np.ndarray,
    bone_parents: np.ndarray,
    ckpt_path: Path,
    device: torch.device,
    *,
    normals: np.ndarray | None = None,
    target_samples: int = 12288,
    on_stage: Callable[[str, int, str], None] | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Run full VAST-AI/UniRig neural skinning inference on ``active_indices``."""
    n_act = len(active_indices)
    n_bones = len(bone_heads)
    if n_act == 0 or n_bones == 0:
        return np.zeros((n_act, n_bones), dtype=np.float32), {'samples': 0}

    # Extract active cloth submesh
    global_to_local = np.full(len(positions), -1, dtype=np.int32)
    global_to_local[active_indices] = np.arange(n_act, dtype=np.int32)
    sub_verts = np.asarray(positions[active_indices], dtype=np.float64)
    if len(triangles) > 0:
        t_loc = global_to_local[triangles]
        sub_faces = t_loc[np.all(t_loc >= 0, axis=1)].astype(np.int32)
    else:
        sub_faces = np.empty((0, 3), dtype=np.int32)

    # Exact AugmentAffine normalization into [-1, 1]
    all_min = np.minimum(sub_verts.min(axis=0), bone_heads.min(axis=0))
    all_max = np.maximum(sub_verts.max(axis=0), bone_heads.max(axis=0))
    center = 0.5 * (all_min + all_max)
    scale = max(float(np.max(all_max - all_min)) * 0.5, 1e-4)

    norm_verts = ((sub_verts - center) / scale).astype(np.float32)
    norm_joints = ((bone_heads.astype(np.float64) - center) / scale).astype(np.float32)

    comp_vn, face_nrm = _compute_normals(norm_verts, sub_faces)
    if normals is not None and len(normals) == len(positions):
        vn = np.asarray(normals[active_indices], dtype=np.float32)
        vn_len = np.linalg.norm(vn, axis=1, keepdims=True)
        vert_nrm = np.where(vn_len > 1e-6, vn / np.maximum(vn_len, 1e-6), comp_vn).astype(np.float32)
    else:
        vert_nrm = comp_vn

    if on_stage:
        on_stage('voxel_prior', 22, f'Computing geodesic voxel_skin prior ({n_act} verts, {n_bones} bones)...')
    v_skin = compute_mesh_voxel_skin(norm_verts, sub_faces, norm_joints, alpha=0.5)

    samp_v, samp_n, samp_vs, direct_prefix = _sample_surface_mix(
        norm_verts,
        vert_nrm,
        sub_faces,
        face_nrm,
        v_skin,
        target_samples=target_samples,
        max_vertex_samples=min(8192, target_samples),
    )

    if on_stage:
        on_stage('loading_model', 32, f'Loading UniRig weights ({ckpt_path.name}) to {device}...')
    model = load_unirig_skin_model(ckpt_path, device)

    use_bf16 = device.type == 'cuda' and torch.cuda.is_bf16_supported()
    v_t = torch.from_numpy(samp_v).unsqueeze(0).to(device)
    n_t = torch.from_numpy(samp_n).unsqueeze(0).to(device)
    j_t = torch.from_numpy(norm_joints).unsqueeze(0).to(device)
    vs_t = torch.from_numpy(samp_vs).unsqueeze(0).to(device)
    p_t = torch.from_numpy(bone_parents.astype(np.int64)).unsqueeze(0).to(device)

    if device.type == 'cuda':
        torch.cuda.reset_peak_memory_stats(device)

    pred_t = model.predict(v_t, n_t, j_t, vs_t, p_t, use_bf16=use_bf16, on_stage=on_stage)
    sampled_pred = pred_t.detach().float().cpu().numpy()

    peak_vram_mb = 0.0
    if device.type == 'cuda':
        peak_vram_mb = round(torch.cuda.max_memory_allocated(device) / (1024 * 1024), 1)
        del v_t, n_t, j_t, vs_t, p_t, pred_t, model
        torch.cuda.empty_cache()

    if on_stage:
        on_stage('reskinning', 88, 'Transferring neural skinning weights to target mesh...')
    if direct_prefix:
        final_weights = sampled_pred[:n_act].astype(np.float32)
        final_weights = np.maximum(final_weights, 0.0)
        final_weights /= np.maximum(final_weights.sum(axis=-1, keepdims=True), 1e-8)
    else:
        final_weights = _reskin_transfer(
            samp_v,
            norm_verts,
            sub_faces,
            bone_parents,
            sampled_pred,
            k=7,
            alpha=2.0,
        )

    meta = {
        'samples': int(len(samp_v)),
        'directPrefix': direct_prefix,
        'bf16': use_bf16,
        'peakVramMb': peak_vram_mb,
    }
    return final_weights, meta
