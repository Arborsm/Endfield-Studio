"""Subprocess bridge invoking the local UniRig AI skinning model."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from studio.deps.ai_rigging import (
    get_ai_rigging_status,
    resolve_ai_rigging_paths,
    sync_ai_rigging_worker_files,
)
from studio.paths import Work, export_data_root_env
from studio.workshop.autorig.rig_gen import GeneratedBone


class AiRiggingUnavailableError(RuntimeError):
    """Raised when local AI runtime or requested model is not installed."""

    def __init__(self, code: str, message: str, *, model_id: str = ''):
        super().__init__(message)
        self.code = code
        self.model_id = model_id


def solve_ai_cloth_weights(
    data_root: Path,
    positions: np.ndarray,
    triangles: np.ndarray,
    active_mask: np.ndarray,
    bones: list[GeneratedBone],
    *,
    normals: np.ndarray | None = None,
    model_id: str = 'unirig-skin-v1',
    mode: str = 'skinning',
    device: str = 'auto',
    timeout_sec: int = 180,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run local AI rigging worker in an isolated subprocess to predict cloth weights (or skeleton+weights).

    Exchanges arrays via ``Work.AUTO_RIG_JOBS/<job_id>/{input,output}.npz`` and reads
    JSONL progress events from stdout. Exits immediately on completion so GPU VRAM is
    reclaimed cleanly before returning to the game.
    """
    status = get_ai_rigging_status(data_root)
    if not status['runtime']['installed']:
        raise AiRiggingUnavailableError(
            'runtime_not_installed',
            '本地 AI 推理运行时尚未安装，请先在「设置 → AI → 本地自动骨骼/权重模型」中安装，或改用内置几何引擎。',
            model_id=model_id,
        )
    model_entry = next((m for m in status['models'] if m['id'] == model_id), None)
    if not model_entry or not model_entry['installed']:
        raise AiRiggingUnavailableError(
            'model_not_installed',
            f'模型 {model_id} 尚未下载，请先在设置页下载/导入该模型，或改用内置几何引擎。',
            model_id=model_id,
        )

    paths = resolve_ai_rigging_paths(data_root)
    sync_ai_rigging_worker_files(paths)
    py_exe = Path(status['runtime']['pythonPath'])
    worker_script = paths['worker_script']
    if not worker_script.is_file():
        worker_script = Path(__file__).resolve().parent / 'worker' / 'ai_rigging_worker.py'

    job_dir = Path(data_root).resolve() / Work.AUTO_RIG_JOBS / f'ai_{int(time.time() * 1000)}_{os.getpid()}'
    job_dir.mkdir(parents=True, exist_ok=True)
    input_npz = job_dir / 'input.npz'
    output_npz = job_dir / 'output.npz'
    req_json = job_dir / 'request.json'

    active_idx = np.flatnonzero(active_mask).astype(np.int32)
    bone_heads = np.array([b.head for b in bones], dtype=np.float32) if bones else np.empty((0, 3), dtype=np.float32)
    bone_tails = np.array([b.tail for b in bones], dtype=np.float32) if bones else np.empty((0, 3), dtype=np.float32)
    bone_names = np.array([b.name for b in bones], dtype=object)
    path_to_idx = {b.path: idx for idx, b in enumerate(bones)}
    bone_parents = np.array(
        [path_to_idx.get(b.parent_path, -1) for b in bones],
        dtype=np.int64,
    )

    npz_inputs: dict[str, Any] = {
        'positions': np.asarray(positions, dtype=np.float32),
        'triangles': np.asarray(triangles, dtype=np.int32),
        'active_indices': active_idx,
        'bone_heads': bone_heads,
        'bone_tails': bone_tails,
        'bone_parents': bone_parents,
        'bone_names': bone_names,
    }
    if normals is not None and len(normals) == len(positions):
        npz_inputs['normals'] = np.asarray(normals, dtype=np.float32)
    np.savez_compressed(input_npz, **npz_inputs)
    req_payload = {
        'modelId': model_id,
        'modelDir': str(Path(model_entry['path']).resolve()),
        'mode': mode,
        'device': device,
        'inputNpz': str(input_npz),
        'outputNpz': str(output_npz),
    }
    req_json.write_text(json.dumps(req_payload, ensure_ascii=False, indent=2), encoding='utf-8')

    export_data_root_env(data_root)
    env = os.environ.copy()
    env['PYTHONUTF8'] = '1'
    env['PYTHONUNBUFFERED'] = '1'
    env['PYTORCH_CUDA_ALLOC_CONF'] = 'expandable_segments:True'

    cmd = [str(py_exe), str(worker_script), '--request', str(req_json)]
    popen_kwargs: dict[str, Any] = {
        'stdin': subprocess.DEVNULL,
        'stdout': subprocess.PIPE,
        'stderr': subprocess.STDOUT,
        'text': True,
        'encoding': 'utf-8',
        'errors': 'replace',
        'env': env,
    }
    if os.name == 'nt':
        popen_kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    proc = subprocess.Popen(cmd, **popen_kwargs)
    stderr_lines: list[str] = []
    last_event: dict[str, Any] = {}
    started = time.monotonic()
    timed_out = threading.Event()

    def _kill_on_timeout() -> None:
        timed_out.set()
        try:
            proc.kill()
        except OSError:
            pass

    watchdog = threading.Timer(float(timeout_sec), _kill_on_timeout)
    watchdog.daemon = True
    watchdog.start()

    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            if timed_out.is_set() or time.monotonic() - started > timeout_sec:
                proc.kill()
                raise RuntimeError(f'AI rigging worker timed out after {timeout_sec}s')
            s = line.strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
                if isinstance(ev, dict):
                    last_event = ev
                    if on_progress is not None:
                        on_progress(ev)
            except json.JSONDecodeError:
                stderr_lines.append(s)
        if timed_out.is_set():
            raise RuntimeError(f'AI rigging worker timed out after {timeout_sec}s')
        rc = proc.wait(timeout=max(5, int(timeout_sec - (time.monotonic() - started))))
    finally:
        watchdog.cancel()
        try:
            proc.stdout.close()
        except Exception:
            pass

    if rc != 0 or not output_npz.is_file():
        err_msg = last_event.get('error') or '\n'.join(stderr_lines[-8:]) or f'worker exited with code {rc}'
        if 'out of memory' in err_msg.lower() or 'cuda oom' in err_msg.lower():
            raise AiRiggingUnavailableError(
                'cuda_oom',
                f'GPU 显存不足（CUDA OOM）：{err_msg}。建议释放显存、降采样或一键切换内置几何引擎。',
                model_id=model_id,
            )
        raise RuntimeError(f'AI rigging worker failed: {err_msg}')

    with np.load(output_npz, allow_pickle=True) as data:
        weights = np.asarray(data['weights'], dtype=np.float32)
        backend_used = str(data['backend'].item()) if 'backend' in data else 'unknown'
        elapsed_ms = float(data['elapsed_ms'].item()) if 'elapsed_ms' in data else 0.0
        meta: dict[str, Any] = {}
        if 'meta_json' in data:
            try:
                meta = json.loads(str(data['meta_json'].item()))
            except Exception:
                meta = {}

    out = np.zeros((len(positions), len(bones)), dtype=np.float32)
    if weights.shape == (len(active_idx), len(bones)):
        out[active_idx] = weights
    elif weights.shape == (len(positions), len(bones)):
        out = weights
    else:
        raise RuntimeError(f'AI worker returned unexpected weight shape: {weights.shape}')

    return {
        'weights': out,
        'backend': backend_used,
        'elapsedMs': round(elapsed_ms, 1),
        'jobDir': str(job_dir),
        'meta': meta,
    }
