"""Standalone isolated inference worker for local AI rigging/skinning models.

Runs inside ``<data_root>/dependencies/ai-rigging/runtime/venv`` as a short-lived
subprocess so PyTorch/CUDA/DirectML VRAM is reclaimed immediately upon completion.
Emits structured JSONL progress events to stdout.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np


def _emit(stage: str, percent: int, message: str = '', **extra: Any) -> None:
    payload = {'stage': stage, 'percent': percent, 'message': message, **extra}
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _probe_runtime() -> dict[str, Any]:
    info: dict[str, Any] = {
        'python': sys.version.split()[0],
        'torch': None,
        'cudaAvailable': False,
        'cudaDevice': '',
        'cudaComputeCap': '',
        'cudaKernelOk': False,
        'directmlAvailable': False,
        'safetensors': False,
        'scipy': False,
        'einops': False,
        'onnxruntime': None,
        'unirigNeuralReady': False,
    }
    try:
        import torch  # type: ignore

        info['torch'] = str(getattr(torch, '__version__', ''))
        if torch.cuda.is_available():
            info['cudaAvailable'] = True
            info['cudaDevice'] = str(torch.cuda.get_device_name(0))
            cap = torch.cuda.get_device_capability(0)
            info['cudaComputeCap'] = f'{cap[0]}.{cap[1]}'
            # Verify an actual GPU kernel executes (catches sm_120/Blackwell wheel mismatch!)
            t = torch.ones((4, 4), device='cuda', dtype=torch.float32)
            _ = float((t @ t).sum().item())
            info['cudaKernelOk'] = True
    except Exception as exc:
        info['cudaProbeError'] = str(exc)
    try:
        import torch_directml  # type: ignore  # noqa: F401

        info['directmlAvailable'] = True
    except Exception:
        pass
    try:
        import safetensors  # type: ignore  # noqa: F401

        info['safetensors'] = True
    except Exception:
        pass
    try:
        import scipy  # type: ignore  # noqa: F401

        info['scipy'] = True
    except Exception:
        pass
    try:
        import einops  # type: ignore  # noqa: F401

        info['einops'] = True
    except Exception:
        pass
    try:
        import onnxruntime as ort  # type: ignore

        info['onnxruntime'] = str(getattr(ort, '__version__', ''))
    except Exception:
        pass
    info['unirigNeuralReady'] = bool(info['torch'] and info['safetensors'] and info['scipy'] and info['einops'])
    return info


def _select_device(requested: str) -> tuple[str, Any]:
    req = (requested or 'auto').strip().lower()
    try:
        import torch  # type: ignore
    except ImportError:
        return 'numpy-fallback', None

    if req in ('auto', 'cuda') and torch.cuda.is_available():
        try:
            t = torch.ones((2, 2), device='cuda', dtype=torch.float32)
            _ = float(t.sum().item())
            return 'cuda', torch.device('cuda')
        except Exception as exc:
            if req == 'cuda':
                raise RuntimeError(f'CUDA device unavailable or incompatible wheel: {exc}') from exc
            _emit('warning', 12, f'CUDA kernel probe failed, falling back to CPU: {exc}')
    if req in ('auto', 'directml'):
        try:
            import torch_directml  # type: ignore

            return 'directml', torch_directml.device()
        except Exception:
            pass
    return 'cpu', torch.device('cpu')


def _find_skin_checkpoint(model_dir: Path) -> Path | None:
    preferred_names = (
        'skin.safetensors',
        'skin_model.safetensors',
        'model.ckpt',
        'model.safetensors',
    )
    for name in preferred_names:
        cand = model_dir / name
        if cand.is_file():
            return cand
    for ext in ('*.safetensors', '*.ckpt', '*.pt'):
        matches = sorted(p for p in model_dir.glob(ext) if 'skeleton' not in p.name.lower())
        if matches:
            return matches[0]
    return None


def _infer_skinning_weights(
    positions: np.ndarray,
    triangles: np.ndarray,
    active_indices: np.ndarray,
    bone_heads: np.ndarray,
    bone_tails: np.ndarray,
    bone_parents: np.ndarray,
    normals: np.ndarray | None,
    model_dir: Path,
    model_id: str,
    device_req: str,
) -> tuple[np.ndarray, str, dict[str, Any]]:
    """Run real local UniRig neural skinning inference (or ONNX model if provided)."""
    _emit('loading_model', 15, f'Preparing {model_id} from {model_dir.name}')
    backend, torch_dev = _select_device(device_req)

    ckpt_candidates = sorted(
        list(model_dir.glob('*.safetensors'))
        + list(model_dir.glob('*.ckpt'))
        + list(model_dir.glob('*.pt'))
        + list(model_dir.glob('*.onnx'))
    )
    if not ckpt_candidates:
        raise FileNotFoundError(f'No model weight files found in {model_dir}')

    # 1. Optional ONNX Runtime direct inference path (cross-vendor CUDA / DirectML / CPU)
    onnx_files = [p for p in ckpt_candidates if p.suffix.lower() == '.onnx']
    if onnx_files:
        import onnxruntime as ort  # type: ignore

        _emit('inferring', 55, f'Running ONNX skinning model ({onnx_files[0].name})')
        providers = ['CUDAExecutionProvider', 'DmlExecutionProvider', 'CPUExecutionProvider']
        if device_req == 'cpu':
            providers = ['CPUExecutionProvider']
        sess = ort.InferenceSession(str(onnx_files[0]), providers=providers)
        sub_pts = positions[active_indices].astype(np.float32)
        feeds = {
            'points': sub_pts[None, :, :],
            'bone_heads': bone_heads[None, :, :].astype(np.float32),
            'bone_tails': bone_tails[None, :, :].astype(np.float32),
        }
        valid_feeds = {inp.name: feeds[inp.name] for inp in sess.get_inputs() if inp.name in feeds}
        if len(valid_feeds) != len(sess.get_inputs()):
            raise RuntimeError(f'ONNX input mismatch: expected {[i.name for i in sess.get_inputs()]}')
        out = sess.run(None, valid_feeds)[0]
        w = np.asarray(out[0], dtype=np.float32)
        w = np.maximum(w, 0.0)
        w /= np.maximum(w.sum(axis=1, keepdims=True), 1e-8)
        return w, f'onnx:{sess.get_providers()[0]}', {}

    # 2. Real VAST-AI/UniRig Neural Skinning Inference (1,156-tensor PTv3 + Michelangelo + Cross-Attn)
    if model_id.startswith('unirig'):
        if torch_dev is None:
            raise RuntimeError('PyTorch is not installed in the isolated AI rigging runtime.')
        skin_ckpt = _find_skin_checkpoint(model_dir)
        if skin_ckpt is None:
            raise FileNotFoundError(f'No UniRig skinning checkpoint (.safetensors / .ckpt) found in {model_dir}')

        # Make sibling unirig_skin_model.py importable regardless of working directory
        worker_dir = str(Path(__file__).resolve().parent)
        if worker_dir not in sys.path:
            sys.path.insert(0, worker_dir)
        from unirig_skin_model import run_unirig_skin_inference  # type: ignore

        weights, meta = run_unirig_skin_inference(
            positions=positions,
            triangles=triangles,
            active_indices=active_indices,
            bone_heads=bone_heads,
            bone_tails=bone_tails,
            bone_parents=bone_parents,
            ckpt_path=skin_ckpt,
            device=torch_dev,
            normals=normals,
            on_stage=lambda st, pct, msg: _emit(st, pct, msg),
        )
        return weights, f'unirig-neural:{backend}', meta

    # 3. Any other non-UniRig model slot (e.g. future MagicArticulate adapter)
    raise NotImplementedError(
        f'Model "{model_id}" neural architecture adapter is not implemented yet. '
        f'Please use "unirig-skin-v1" (real VAST-AI/UniRig neural inference) or an ONNX model.'
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Endfield Studio AI Rigging Worker')
    parser.add_argument('--probe', action='store_true', help='Print runtime capabilities JSON and exit')
    parser.add_argument('--request', type=str, default='', help='Path to request.json')
    args = parser.parse_args(argv)

    if args.probe:
        print(json.dumps(_probe_runtime(), ensure_ascii=False))
        return 0

    if not args.request:
        _emit('error', 0, 'missing --request', error='missing --request')
        return 2

    started = time.perf_counter()
    req = json.loads(Path(args.request).read_text(encoding='utf-8'))
    input_npz = Path(req['inputNpz'])
    output_npz = Path(req['outputNpz'])
    model_dir = Path(req['modelDir'])
    model_id = str(req.get('modelId') or 'unirig-skin-v1')
    device_req = str(req.get('device') or 'auto')

    _emit('sampling', 10, 'Loading mesh and bone queries')
    with np.load(input_npz, allow_pickle=True) as data:
        positions = np.asarray(data['positions'], dtype=np.float32)
        triangles = np.asarray(data['triangles'], dtype=np.int32)
        active_indices = np.asarray(data['active_indices'], dtype=np.int32)
        bone_heads = np.asarray(data['bone_heads'], dtype=np.float32)
        bone_tails = np.asarray(data['bone_tails'], dtype=np.float32)
        bone_parents = (
            np.asarray(data['bone_parents'], dtype=np.int64)
            if 'bone_parents' in data
            else np.full(len(bone_heads), -1, dtype=np.int64)
        )
        normals = np.asarray(data['normals'], dtype=np.float32) if 'normals' in data else None

    try:
        weights, backend_used, meta = _infer_skinning_weights(
            positions,
            triangles,
            active_indices,
            bone_heads,
            bone_tails,
            bone_parents,
            normals,
            model_dir,
            model_id,
            device_req,
        )
    except Exception as exc:
        _emit('error', 0, str(exc), error=str(exc))
        return 1

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    _emit('saving', 95, 'Writing predicted neural skinning weights')
    np.savez_compressed(
        output_npz,
        weights=weights,
        backend=np.array(backend_used),
        elapsed_ms=np.array(elapsed_ms, dtype=np.float64),
        meta_json=np.array(json.dumps(meta, ensure_ascii=False)),
    )
    _emit(
        'done',
        100,
        f'Completed in {elapsed_ms:.0f}ms ({backend_used})',
        backend=backend_used,
        meta=meta,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
