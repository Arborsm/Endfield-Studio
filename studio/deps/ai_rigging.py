"""Optional local AI auto-rigging/skinning runtime & model manager.

Uses the mainstream isolated-venv (``uv`` when available, otherwise ``venv`` + ``pip``)
and resumable multi-mirror model download workflow under
``<data_root>/dependencies/ai-rigging/``, keeping the main app bundle lean and
never mixing large weights into wipeable ``work/cache/`` buckets.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from studio.deps.ai_rigging_catalog import (
    AI_RIGGING_MODELS,
    MIRROR_PROFILES,
    PYTORCH_WHEEL_INDEXES,
    get_model_spec,
    resolve_model_file_urls,
)
from studio.deps.progress import emit_progress
from studio.paths import Work, data_root as resolve_data_root, resolve_deps_dir

_WORKER_DIR_SRC = Path(__file__).resolve().parents[1] / 'workshop' / 'autorig' / 'worker'
_WORKER_SRC = _WORKER_DIR_SRC / 'ai_rigging_worker.py'
_WORKER_FILES = ('ai_rigging_worker.py', 'unirig_skin_model.py')


def resolve_ai_rigging_paths(data_root: Path | None = None) -> dict[str, Path]:
    """Return canonical paths for the isolated AI rigging runtime, models, and downloads."""
    droot = Path(data_root).resolve() if data_root is not None else resolve_data_root()
    base = resolve_deps_dir(droot) / 'ai-rigging'
    runtime_dir = base / 'runtime'
    venv_dir = runtime_dir / 'venv'
    py_exe = venv_dir / ('Scripts' if os.name == 'nt' else 'bin') / ('python.exe' if os.name == 'nt' else 'python')
    return {
        'base': base,
        'registry': base / 'registry.json',
        'runtime_dir': runtime_dir,
        'venv_dir': venv_dir,
        'python_exe': py_exe,
        'runtime_meta': runtime_dir / 'runtime_meta.json',
        'worker_dir': runtime_dir / 'worker',
        'worker_script': runtime_dir / 'worker' / 'ai_rigging_worker.py',
        'models_dir': base / 'models',
        'downloads_dir': droot / Work.AI_RIGGING_DOWNLOADS,
    }


def detect_hardware_capabilities() -> dict[str, Any]:
    """Probe local NVIDIA CUDA GPU, DirectML/AMD/Intel GPUs, and CPU threads."""
    cpu_count = os.cpu_count() or 4
    gpus: list[dict[str, Any]] = []
    nvidia_found = False
    max_vram_mb = 0
    max_compute_cap = 0.0
    cuda_driver = ''

    # 1. Probe NVIDIA GPU via nvidia-smi
    nvidia_smi = shutil.which('nvidia-smi')
    if nvidia_smi:
        try:
            cp = subprocess.run(
                [nvidia_smi, '--query-gpu=name,memory.total,driver_version,compute_cap', '--format=csv,noheader,nounits'],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if cp.returncode != 0 or not cp.stdout.strip():
                cp = subprocess.run(
                    [nvidia_smi, '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader,nounits'],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
            if cp.returncode == 0:
                for line in cp.stdout.splitlines():
                    parts = [p.strip() for p in line.split(',')]
                    if len(parts) >= 2:
                        name = parts[0]
                        try:
                            vram_mb = int(float(parts[1]))
                        except ValueError:
                            vram_mb = 0
                        driver = parts[2] if len(parts) >= 3 else ''
                        try:
                            cc = float(parts[3]) if len(parts) >= 4 else 0.0
                        except ValueError:
                            cc = 0.0
                        gpus.append({
                            'name': name,
                            'vendor': 'nvidia',
                            'vramMb': vram_mb,
                            'driver': driver,
                            'computeCap': cc,
                        })
                        nvidia_found = True
                        max_vram_mb = max(max_vram_mb, vram_mb)
                        max_compute_cap = max(max_compute_cap, cc)
                        cuda_driver = cuda_driver or driver
        except (OSError, subprocess.SubprocessError):
            pass

    # 2. Check Windows non-NVIDIA GPU for DirectML suggestion
    directml_candidate = False
    if not nvidia_found and os.name == 'nt':
        try:
            cp = subprocess.run(
                ['powershell', '-NoProfile', '-Command',
                 'Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name'],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if cp.returncode == 0:
                for line in cp.stdout.splitlines():
                    name = line.strip()
                    if not name:
                        continue
                    low = name.lower()
                    vendor = 'amd' if ('amd' in low or 'radeon' in low) else ('intel' if 'intel' in low else 'other')
                    if vendor in ('amd', 'intel'):
                        directml_candidate = True
                    gpus.append({'name': name, 'vendor': vendor, 'vramMb': 0, 'driver': ''})
        except (OSError, subprocess.SubprocessError):
            pass

    vram_gb = round(max_vram_mb / 1024.0, 1) if max_vram_mb > 0 else 0.0
    # Blackwell (RTX 50xx, sm_120, compute_cap >= 12.0) requires PyTorch CUDA 12.8 wheels.
    needs_cuda128 = max_compute_cap >= 10.0 or any(
        any(tok in str(g.get('name', '')).lower() for tok in ('rtx 50', '5090', '5080', '5070', '5060', 'b200', 'b100'))
        for g in gpus
    )
    preferred_cuda = 'cuda128' if needs_cuda128 else 'cuda124'
    if nvidia_found and vram_gb >= 7.5:
        recommended_backend = preferred_cuda
        tier = 'gpu_full'
        cuda_tag = 'CUDA 12.8 (Blackwell)' if preferred_cuda == 'cuda128' else 'CUDA 12.4'
        summary = f'NVIDIA GPU ({vram_gb} GB VRAM) · 推荐安装 {cuda_tag} 运行时加速 UniRig（约 2–5 秒）'
    elif nvidia_found and vram_gb >= 3.5:
        recommended_backend = preferred_cuda
        tier = 'gpu_low_vram'
        summary = f'NVIDIA GPU ({vram_gb} GB VRAM) · 支持低显存推理（推理后立即释放显存）'
    elif directml_candidate:
        recommended_backend = 'directml'
        tier = 'directml'
        summary = '检测到 AMD/Intel GPU · 支持 DirectML 加速，日常裙摆推荐优先使用毫秒级内置几何引擎'
    else:
        recommended_backend = 'cpu'
        tier = 'cpu_only'
        summary = '未检测到独显 · 强烈推荐直接使用内置几何引擎（纯 CPU 毫秒级，无需下载大模型）'

    return {
        'cpuThreads': cpu_count,
        'gpus': gpus,
        'hasNvidia': nvidia_found,
        'vramGb': vram_gb,
        'cudaDriver': cuda_driver,
        'directmlCandidate': directml_candidate,
        'recommendedBackend': recommended_backend,
        'tier': tier,
        'summary': summary,
        'uvAvailable': bool(shutil.which('uv')),
    }


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += (Path(dirpath) / fn).stat().st_size
            except OSError:
                pass
    return total


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def sync_ai_rigging_worker_files(paths: dict[str, Path]) -> None:
    paths['worker_dir'].mkdir(parents=True, exist_ok=True)
    for fname in _WORKER_FILES:
        src = _WORKER_DIR_SRC / fname
        if src.is_file():
            shutil.copy2(src, paths['worker_dir'] / fname)


_sync_worker_script = sync_ai_rigging_worker_files


def resolve_preferred_skinning_engine(data_root: Path | None = None) -> dict[str, Any]:
    """Return the highest-priority ready skinning engine without triggering slow GPU probes.

    When the isolated AI rigging runtime and ``unirig-skin-v1`` are already installed, returns
    ``engine='ai_skinning'`` so callers prioritize GPU/local neural skinning over CPU geometry.
    """
    st = get_ai_rigging_status(data_root, probe_hardware=False)
    rt = st.get('runtime') or {}
    pkgs = rt.get('packages') or {}
    installed_models = [m for m in (st.get('models') or []) if m.get('installed')]
    if rt.get('installed') and installed_models:
        preferred = next(
            (m for m in installed_models if m['id'] == 'unirig-skin-v1'),
            None,
        )
        if preferred is not None:
            backend = str(rt.get('backend') or '')
            cuda_device = str(pkgs.get('cudaDevice') or '')
            return {
                'engine': 'ai_skinning',
                'modelId': preferred['id'],
                'ready': True,
                'backend': backend,
                'cudaDevice': cuda_device,
            }
    return {
        'engine': 'geometry',
        'modelId': 'unirig-skin-v1',
        'ready': False,
        'backend': '',
        'cudaDevice': '',
    }


def get_ai_rigging_status(
    data_root: Path | None = None,
    *,
    probe_hardware: bool = True,
) -> dict[str, Any]:
    """Return full status of hardware, isolated AI rigging runtime, and local models."""
    paths = resolve_ai_rigging_paths(data_root)
    hw = detect_hardware_capabilities() if probe_hardware else {'recommendedBackend': 'cpu', 'summary': ''}

    py_exe = paths['python_exe']
    meta_file = paths['runtime_meta']
    runtime_meta: dict[str, Any] = {}
    if meta_file.is_file():
        try:
            runtime_meta = json.loads(meta_file.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            runtime_meta = {}
    runtime_installed = py_exe.is_file() and bool(runtime_meta.get('ready', True))
    runtime_bytes = _dir_size_bytes(paths['runtime_dir']) if runtime_installed else 0

    models_out: list[dict[str, Any]] = []
    total_model_bytes = 0
    for spec in AI_RIGGING_MODELS:
        mdir = paths['models_dir'] / spec['id']
        manifest_path = mdir / 'manifest.json'
        manifest: dict[str, Any] = {}
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            except (OSError, json.JSONDecodeError):
                manifest = {}
        weight_files = (
            list(mdir.glob('*.safetensors'))
            + list(mdir.glob('*.ckpt'))
            + list(mdir.glob('*.pt'))
            + list(mdir.glob('*.onnx'))
        ) if mdir.is_dir() else []
        installed = bool(weight_files)
        size_bytes = _dir_size_bytes(mdir) if installed else 0
        total_model_bytes += size_bytes
        models_out.append({
            'id': spec['id'],
            'name': spec['name'],
            'family': spec['family'],
            'mode': spec['mode'],
            'version': spec['version'],
            'paper': spec['paper'],
            'repo': spec['repo'],
            'license': spec['license'],
            'minVramGb': spec['minVramGb'],
            'recommendedVramGb': spec['recommendedVramGb'],
            'approxSizeMb': spec['approxSizeMb'],
            'description': spec['description'],
            'installed': installed,
            'path': str(mdir),
            'sizeBytes': size_bytes,
            'sizeMb': round(size_bytes / (1024 * 1024), 1),
            'source': str(manifest.get('source') or ''),
            'installedAt': str(manifest.get('installedAt') or ''),
            'verifiedSha256': bool(manifest.get('verifiedSha256')),
        })

    return {
        'baseDir': str(paths['base']),
        'hardware': hw,
        'mirrors': list(MIRROR_PROFILES.values()),
        'runtime': {
            'installed': runtime_installed,
            'backend': str(runtime_meta.get('backend') or ''),
            'pythonPath': str(py_exe),
            'workerPath': str(paths['worker_script']),
            'sizeBytes': runtime_bytes,
            'sizeMb': round(runtime_bytes / (1024 * 1024), 1),
            'installedAt': str(runtime_meta.get('installedAt') or ''),
            'packages': runtime_meta.get('packages') or {},
        },
        'models': models_out,
        'totalSizeBytes': runtime_bytes + total_model_bytes,
        'totalSizeMb': round((runtime_bytes + total_model_bytes) / (1024 * 1024), 1),
    }


def install_ai_rigging_runtime(
    data_root: Path | None = None,
    *,
    backend: str = 'auto',
    mirror: str = 'auto',
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Create an isolated venv in ``dependencies/ai-rigging/runtime/`` using uv (or venv+pip)."""
    def _progress(stage: str, pct: int, msg: str) -> None:
        emit_progress(stage=f'ai_rigging:{stage}', name=msg, percent=pct)
        if on_progress is not None:
            on_progress({'stage': stage, 'percent': pct, 'message': msg})

    paths = resolve_ai_rigging_paths(data_root)
    paths['runtime_dir'].mkdir(parents=True, exist_ok=True)
    hw = detect_hardware_capabilities()
    chosen_backend = hw['recommendedBackend'] if backend == 'auto' else str(backend).strip().lower()
    if chosen_backend not in ('cuda128', 'cuda124', 'directml', 'cpu'):
        chosen_backend = 'cpu'

    mirror_prof = MIRROR_PROFILES.get(mirror) or MIRROR_PROFILES['auto']
    pypi_indexes: list[str] = list(mirror_prof.get('pypiIndexes') or ['https://pypi.org/simple'])
    uv_exe = shutil.which('uv')

    _progress('create_venv', 12, f'创建隔离推理环境 ({chosen_backend})...')
    venv_dir = paths['venv_dir']
    if not paths['python_exe'].is_file():
        if uv_exe:
            cp = subprocess.run(
                [uv_exe, 'venv', str(venv_dir), '--python', sys.executable],
                capture_output=True,
                text=True,
                timeout=120,
            )
        else:
            cp = subprocess.run(
                [sys.executable, '-m', 'venv', str(venv_dir)],
                capture_output=True,
                text=True,
                timeout=180,
            )
        if cp.returncode != 0 or not paths['python_exe'].is_file():
            raise RuntimeError(f'创建隔离 Python 环境失败: {cp.stderr or cp.stdout}')

    py_exe = str(paths['python_exe'])
    _progress('install_core', 32, '安装基础张量与权重加载依赖 (numpy, scipy, safetensors, einops)...')
    base_pkgs = ['numpy', 'scipy', 'safetensors', 'einops', 'pyyaml']
    working_pypi = pypi_indexes[0]
    installed_base = False
    base_err = ''
    for idx in pypi_indexes:
        if uv_exe:
            cmd_base = [uv_exe, 'pip', 'install', '--python', py_exe, '-i', idx, *base_pkgs]
        else:
            cmd_base = [py_exe, '-m', 'pip', 'install', '-i', idx, *base_pkgs]
        cp_base = subprocess.run(cmd_base, capture_output=True, text=True, timeout=600)
        if cp_base.returncode == 0:
            installed_base = True
            working_pypi = idx
            break
        base_err = (cp_base.stderr or cp_base.stdout)[-600:]
    if not installed_base:
        raise RuntimeError(f'安装基础依赖失败: {base_err}')

    _progress('install_torch', 62, f'安装推理引擎 ({chosen_backend})...')
    torch_indexes = PYTORCH_WHEEL_INDEXES.get(chosen_backend) or PYTORCH_WHEEL_INDEXES['cpu']
    if chosen_backend == 'directml':
        torch_pkgs = ['torch', 'torch-directml', 'onnxruntime-directml']
    else:
        torch_pkgs = ['torch']

    last_err = ''
    installed_torch = False
    fallback_pypis = [working_pypi] + [u for u in pypi_indexes if u != working_pypi]
    for idx_url in torch_indexes:
        for extra_pypi in fallback_pypis:
            if uv_exe:
                # NOTE: In `uv pip install`, `--index` (higher priority) is searched BEFORE
                # `--default-index` (lowest priority), opposite of pip's `--extra-index-url`.
                cmd_t = [
                    uv_exe, 'pip', 'install', '--python', py_exe,
                    '--index', idx_url,
                    '--default-index', extra_pypi,
                    '--reinstall-package', 'torch',
                    *torch_pkgs,
                ]
            else:
                cmd_t = [
                    py_exe, '-m', 'pip', 'install',
                    '--force-reinstall',
                    '--index-url', idx_url,
                    '--extra-index-url', extra_pypi,
                    *torch_pkgs,
                ]
            cp_t = subprocess.run(cmd_t, capture_output=True, text=True, timeout=1800)
            if cp_t.returncode == 0:
                installed_torch = True
                break
            last_err = (cp_t.stderr or cp_t.stdout)[-600:]
        if installed_torch:
            break
    if not installed_torch:
        raise RuntimeError(f'安装 PyTorch ({chosen_backend}) 失败: {last_err}')

    _progress('verify', 90, '同步推理 Worker 并校验环境...')
    _sync_worker_script(paths)
    probe_cp = subprocess.run(
        [py_exe, str(paths['worker_script']), '--probe'],
        capture_output=True,
        text=True,
        timeout=30,
    )
    probe_data: dict[str, Any] = {}
    if probe_cp.returncode == 0:
        try:
            probe_data = json.loads(probe_cp.stdout)
        except json.JSONDecodeError:
            pass
    if chosen_backend.startswith('cuda') and not probe_data.get('cudaKernelOk'):
        raise RuntimeError(
            f'PyTorch CUDA 校验失败 (backend={chosen_backend}, torch={probe_data.get("torch")}, '
            f'cudaAvailable={probe_data.get("cudaAvailable")}, err={probe_data.get("cudaProbeError", "")})'
        )

    meta = {
        'ready': True,
        'backend': chosen_backend,
        'mirror': mirror,
        'installedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'packages': probe_data,
    }
    paths['runtime_meta'].write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    _progress('done', 100, 'AI 推理运行时安装完成')
    return get_ai_rigging_status(data_root, probe_hardware=True)


def _download_with_resume(
    urls: list[str],
    part_path: Path,
    *,
    expected_sha256: str = '',
    min_bytes: int = 16,
    on_bytes: Callable[[int, int], None] | None = None,
    timeout_sec: int = 90,
    max_retries_per_url: int = 8,
) -> tuple[str, str]:
    """Download a file across fallback mirror URLs with automatic HTTP Range resume and SHA256 verification."""
    part_path.parent.mkdir(parents=True, exist_ok=True)
    last_err = ''
    for url in urls:
        for attempt in range(max_retries_per_url):
            try:
                existing = part_path.stat().st_size if part_path.is_file() else 0
                headers = {'User-Agent': 'Endfield-Studio/AI-Rigging'}
                if existing > 0:
                    headers['Range'] = f'bytes={existing}-'
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                    status = getattr(resp, 'status', 200)
                    if status == 206:
                        mode = 'ab'
                        downloaded = existing
                        content_range = resp.headers.get('Content-Range', '')
                        total = int(content_range.rsplit('/', 1)[-1]) if '/' in content_range and content_range.rsplit('/', 1)[-1].isdigit() else 0
                    else:
                        mode = 'wb'
                        downloaded = 0
                        clen = resp.headers.get('Content-Length')
                        total = int(clen) if clen and clen.isdigit() else 0
                    last_emit_ts = 0.0
                    with part_path.open(mode) as dst:
                        while True:
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            dst.write(chunk)
                            downloaded += len(chunk)
                            now = time.monotonic()
                            if on_bytes is not None and (now - last_emit_ts >= 0.5 or (total > 0 and downloaded >= total)):
                                last_emit_ts = now
                                on_bytes(downloaded, total)
                if total > 0 and part_path.stat().st_size < total:
                    raise RuntimeError(f'Incomplete transfer ({part_path.stat().st_size}/{total} bytes)')
                if part_path.stat().st_size < min_bytes:
                    raise RuntimeError(f'Downloaded file too small ({part_path.stat().st_size} bytes)')
                digest = _sha256_file(part_path)
                if expected_sha256 and digest != expected_sha256.lower():
                    part_path.unlink(missing_ok=True)
                    raise RuntimeError(f'SHA256 mismatch: expected {expected_sha256}, got {digest}')
                return url, digest
            except urllib.error.HTTPError as exc:
                last_err = f'{url}: {exc}'
                # Hard HTTP failure (e.g. 404/403/502) -> immediately try next mirror
                if exc.code in (400, 401, 403, 404, 410, 502, 503):
                    break
                time.sleep(min(2 * (attempt + 1), 6))
            except (OSError, urllib.error.URLError, RuntimeError) as exc:
                last_err = f'{url}: {exc}'
                if 'SHA256 mismatch' in str(exc):
                    break
                time.sleep(min(2 * (attempt + 1), 6))
                continue
    raise RuntimeError(f'所有镜像源下载均失败: {last_err}')


def download_ai_rigging_model(
    model_id: str,
    data_root: Path | None = None,
    *,
    mirror: str = 'auto',
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Download and verify a catalog AI rigging model into ``dependencies/ai-rigging/models/<id>/``."""
    spec = get_model_spec(model_id)
    if spec is None:
        raise ValueError(f'Unknown AI rigging model: {model_id}')
    paths = resolve_ai_rigging_paths(data_root)
    paths['downloads_dir'].mkdir(parents=True, exist_ok=True)
    target_dir = paths['models_dir'] / spec['id']
    target_dir.mkdir(parents=True, exist_ok=True)

    files = spec.get('files') or []
    file_records: list[dict[str, Any]] = []
    n_files = max(len(files), 1)
    used_source = ''

    for f_idx, fspec in enumerate(files):
        fname = str(fspec['filename'])
        urls = resolve_model_file_urls(spec, fspec, mirror=mirror)
        part_file = paths['downloads_dir'] / f'{spec["id"]}__{fname}.part'
        final_file = target_dir / fname

        def _on_bytes(done: int, total: int, idx: int = f_idx, fn: str = fname) -> None:
            frac = (done / total) if total > 0 else 0.5
            pct = int(((idx + frac) / n_files) * 95)
            msg = f'下载 {fn} ({done / (1024 * 1024):.1f} MB' + (f' / {total / (1024 * 1024):.1f} MB)' if total > 0 else ')')
            emit_progress(stage='ai_rigging:download', name=msg, percent=pct)
            if on_progress is not None:
                on_progress({'stage': 'download', 'percent': pct, 'message': msg, 'doneBytes': done, 'totalBytes': total})

        src_url, digest = _download_with_resume(
            urls,
            part_file,
            expected_sha256=str(fspec.get('sha256') or ''),
            min_bytes=int(fspec.get('minBytes') or 16),
            on_bytes=_on_bytes,
        )
        os.replace(part_file, final_file)
        used_source = src_url
        file_records.append({
            'filename': fname,
            'sha256': digest,
            'sizeBytes': final_file.stat().st_size,
            'sourceUrl': src_url,
        })

    manifest = {
        'id': spec['id'],
        'version': spec['version'],
        'source': used_source,
        'mirror': mirror,
        'installedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'verifiedSha256': all(bool(r['sha256']) for r in file_records),
        'files': file_records,
    }
    (target_dir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    _sync_worker_script(paths)
    emit_progress(stage='ai_rigging:done', name=f'模型 {spec["name"]} 下载并校验完成', percent=100)
    return get_ai_rigging_status(data_root, probe_hardware=False)


def import_ai_rigging_model(
    model_id: str,
    source_path: str | Path,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Import a locally downloaded checkpoint file, directory, or zip archive for offline use."""
    spec = get_model_spec(model_id)
    if spec is None:
        raise ValueError(f'Unknown AI rigging model: {model_id}')
    src = Path(source_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f'Model source not found: {src}')

    paths = resolve_ai_rigging_paths(data_root)
    target_dir = paths['models_dir'] / spec['id']
    target_dir.mkdir(parents=True, exist_ok=True)

    imported_files: list[dict[str, Any]] = []
    valid_exts = {'.safetensors', '.ckpt', '.pt', '.onnx', '.yaml', '.yml', '.json'}

    if src.is_file() and src.suffix.lower() == '.zip':
        with zipfile.ZipFile(src, 'r') as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                name = Path(member.filename).name
                if not name or Path(name).suffix.lower() not in valid_exts:
                    continue
                dst = target_dir / name
                with zf.open(member, 'r') as s_f, dst.open('wb') as d_f:
                    shutil.copyfileobj(s_f, d_f)
                imported_files.append({
                    'filename': name,
                    'sha256': _sha256_file(dst),
                    'sizeBytes': dst.stat().st_size,
                })
    elif src.is_file():
        if src.suffix.lower() not in valid_exts:
            raise ValueError(f'Unsupported model file format: {src.suffix}')
        dst = target_dir / src.name
        shutil.copy2(src, dst)
        imported_files.append({
            'filename': dst.name,
            'sha256': _sha256_file(dst),
            'sizeBytes': dst.stat().st_size,
        })
    elif src.is_dir():
        for item in sorted(src.iterdir()):
            if item.is_file() and item.suffix.lower() in valid_exts:
                dst = target_dir / item.name
                shutil.copy2(item, dst)
                imported_files.append({
                    'filename': dst.name,
                    'sha256': _sha256_file(dst),
                    'sizeBytes': dst.stat().st_size,
                })

    if not any(Path(f['filename']).suffix.lower() in {'.safetensors', '.ckpt', '.pt', '.onnx'} for f in imported_files):
        raise ValueError('未在导入路径中找到有效权重文件（.safetensors / .ckpt / .pt / .onnx）')

    manifest = {
        'id': spec['id'],
        'version': spec['version'],
        'source': f'local:{src.name}',
        'installedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'verifiedSha256': True,
        'files': imported_files,
    }
    (target_dir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    _sync_worker_script(paths)
    return get_ai_rigging_status(data_root, probe_hardware=False)


def remove_ai_rigging_asset(
    target: str,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Remove a specific model (by model_id), ``'runtime'``, or ``'all'`` to reclaim disk space."""
    paths = resolve_ai_rigging_paths(data_root)
    clean = str(target or '').strip()
    if clean == 'all':
        if paths['base'].exists():
            shutil.rmtree(paths['base'], ignore_errors=True)
    elif clean == 'runtime':
        if paths['runtime_dir'].exists():
            shutil.rmtree(paths['runtime_dir'], ignore_errors=True)
    else:
        spec = get_model_spec(clean)
        if spec is not None:
            mdir = paths['models_dir'] / spec['id']
        elif clean in {'unirig-full-v1', 'magicarticulate-skin-v1'}:
            # Allow cleaning up retired placeholder model folders from older installs.
            mdir = paths['models_dir'] / clean
        else:
            raise ValueError(f'Unknown AI rigging removal target: {target}')
        if mdir.exists():
            shutil.rmtree(mdir, ignore_errors=True)
    return get_ai_rigging_status(data_root, probe_hardware=False)
