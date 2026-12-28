"""Prepare immutable shader facts on the host while Blender reconstructs the model."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
from threading import Event

from studio.pipeline.efmi.shader_ir import ShaderAnalysisCache, analyze_shader_file, _env_use_d3dcompiler
from studio.pipeline.efmi.shader_ir import ir


def _prepare(root: Path, dest: Path, stop: Event) -> None:
    from studio.pipeline.efmi.effect_planner import _discover_shader_files, build_pass_graph

    cache: ShaderAnalysisCache = {}
    for path in _discover_shader_files(root, build_pass_graph(root)):
        if stop.is_set():
            return
        try:
            analyze_shader_file(path, filename=path.relative_to(root).as_posix(), cache=cache)
        except Exception:
            # The actual planner owns failures and their diagnostics.
            continue
    if cache:
        rows = [(kind, label, digest.hex(), ir.to_json_dict(value))
                for (kind, label, digest), value in cache.items()]
        tmp = dest.with_suffix('.tmp')
        tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
        tmp.replace(dest)


@contextmanager
def prefetch_shaders(root: Path, *, enabled: bool):
    if not enabled or _env_use_d3dcompiler():
        yield None
        return
    with tempfile.TemporaryDirectory(prefix='eff_shaders_') as folder, ThreadPoolExecutor(max_workers=1) as pool:
        dest = Path(folder) / 'analysis.json'
        stop = Event()
        task = pool.submit(_prepare, root, dest, stop)
        try:
            yield dest
        finally:
            stop.set()
            if task.done() and task.exception():
                print('[shader] prefetch unavailable:', task.exception(), flush=True)


def _analysis(row: dict) -> ir.ShaderAnalysis:
    # Only decode known IR types. Lists in the public schema are immutable tuples.
    def fields(data):
        return {k: tuple(v) if isinstance(v, list) else v for k, v in data.items()}

    values = fields(row)
    values['stage'] = ir.ShaderStage(row['stage'])
    samples = []
    for sample in row['samples']:
        item = fields(sample)
        item['coord_space'] = ir.CoordSpace(item['coord_space'])
        samples.append(ir.TextureSampleFact(**item))
    values['samples'] = tuple(samples)
    outputs = []
    for output in row['outputs']:
        item = fields(output)
        item['alpha_origins'] = tuple(map(ir.AlphaOrigin, item['alpha_origins']))
        outputs.append(ir.OutputChannelFact(**item))
    values['outputs'] = tuple(outputs)
    for key, cls in [('vertex', ir.VertexOutputFact), ('transfer', ir.BufferTransfer), ('discard', ir.DiscardFact)]:
        if row.get(key) is not None:
            values[key] = cls(**fields(row[key]))
    return ir.ShaderAnalysis(**values)


def read_prefetch(path: Path) -> ShaderAnalysisCache:
    try:
        rows = json.loads(path.read_text(encoding='utf-8'))
        return {(kind, label, bytes.fromhex(digest)): _analysis(row) for kind, label, digest, row in rows}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}
