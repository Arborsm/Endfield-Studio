"""queue.* methods: session-level batch conversion queue.

The queue is intentionally memory-only (per the plan: conversions queues do
not persist across sessions). Items are conversion option objects identical
to ``efmi.convert`` params plus an id and display name. ``queue.start``
runs pending items sequentially, one conversion job at a time, emitting
``queue.changed`` notifications on every mutation.
"""
from __future__ import annotations

import itertools
import os
import shutil
import threading
import time
from pathlib import Path

from studio.core.characters import CharacterDetectionBatch
from studio.core.conversion_summary import build_conversion_summary
from studio.core.mod_library.drop import STAGED_MARKER, classify_and_prepare_drop
from studio.paths import Work
from studio.server.context import ServerContext
from studio.server.methods.efmi import build_convert_command
from studio.server.rpc import invalid_params

_METADATA_KEYS = {
    'queueId', 'name', 'status', 'addedAt', 'finishedAt', 'durationSec',
    'jobId', 'error', 'enabled', 'detectedCharacter', 'detectionReason',
    'artifacts', 'summary', '_forceOutOnce',
}
_EDITABLE_KEYS = {
    'enabled', 'modDir', 'character', 'eff', 'installDir', 'out', 'lods',
    'switches', 'colors', 'ttl', 'ttlMaterialToken', 'physics',
    'bakeShapes', 'shapeProbe', 'bodyBase', 'adapters', 'regenerateSource',
    'dropParts', 'collapseSwitches', 'switchKeys', 'switchLabels',
    'backend', 'legacyMultiprocess', 'keepBlends', 'forceOut', 'profile',
    'audit', 'maxTextureSize', 'allowDownload', 'targetEcosystem',
    'optimizeTextures', 'textureTier', 'textureMipPolicy', 'textureCompressRgba',
    'textureGenerateMips',
    'autoLod', 'autoLodPreset', 'autoLodProtectFace', 'autoLodProtectHair', 'autoLodLockBorder',
    'generateStudioPanel', 'cutoutMode', 'cutoutMaxDim', 'materialHighlightPolicy',
    'deploy', 'autoEnable', 'staticOnly', 'bemName', 'bemAuthor', 'bemDir',
    'sourceArchiveId', 'sourceOriginPath', 'sourceGbModId', 'sourceGbFileId',
}


def _migrate_texture_mip_fields(item: dict) -> None:
    """Migrate legacy ``textureGenerateMips`` booleans to ``textureMipPolicy``.

    Older profiles and RPC clients sent ``textureGenerateMips``: ``True`` meant
    "generate the full chain" (now ``full``), ``False`` meant "leave the stored
    count" (now ``keep``).  An explicit ``textureMipPolicy`` always wins.
    """
    policy = str(item.get('textureMipPolicy') or '').strip().lower()
    if policy in ('auto', 'keep', 'full'):
        item['textureMipPolicy'] = policy
        item.pop('textureGenerateMips', None)
        return
    legacy = item.pop('textureGenerateMips', None)
    if isinstance(legacy, bool):
        item['textureMipPolicy'] = 'full' if legacy else 'keep'
    else:
        item.pop('textureMipPolicy', None)


def _norm_mod_key(raw: str) -> str:
    try:
        return os.path.normcase(str(Path(str(raw)).resolve()))
    except OSError:
        return os.path.normcase(str(raw).strip())


class SessionQueue:
    def __init__(self, ctx: ServerContext) -> None:
        self.ctx = ctx
        self._items: list[dict] = []
        self._counter = itertools.count(1)
        self._lock = threading.Lock()
        self._running = False
        self._single_queue_id: str | None = None
        self._current_job = None
        self._thread: threading.Thread | None = None

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._items]

    def _changed(self) -> None:
        self.ctx.notify('queue.changed', {
            'items': self.snapshot(),
            'running': self._running,
            'currentJobId': self._current_job.id if self._current_job else None,
        })

    def add_detailed(self, entries: list[dict]) -> tuple[list[dict], list[dict]]:
        """Add entries and report active duplicates separately from unrecognized input."""
        added = []
        duplicates = []
        with self._lock:
            seen_active = {
                _norm_mod_key(i['modDir'])
                for i in self._items
                if i.get('status') in ('pending', 'running') and i.get('modDir')
            }
            for entry in entries:
                mod_key = _norm_mod_key(str(entry.get('modDir') or ''))
                if mod_key in seen_active:
                    mod_dir = str(entry.get('modDir') or '')
                    duplicates.append({
                        'path': mod_dir,
                        'name': str(entry.get('name') or Path(mod_dir).name),
                        'reason': 'already_queued',
                    })
                    continue
                seen_active.add(mod_key)
                item = dict(entry)
                item['queueId'] = f'q{next(self._counter)}'
                item.setdefault('name', Path(str(item.get('modDir') or 'mod')).name)
                item.setdefault('enabled', True)
                # Enable fidelity-first texture optimization (smart tier: no
                # downscale, safe BC7 conversion, auto mips) and quality auto-LOD
                # by default for EFF conversions.
                if item.get('targetEcosystem') != 'bem':
                    _migrate_texture_mip_fields(item)
                    item.setdefault('generateStudioPanel', True)
                    item.setdefault('optimizeTextures', True)
                    item.setdefault('textureTier', 'smart')
                    item.setdefault('textureMipPolicy', 'auto')
                    item.setdefault('textureCompressRgba', True)
                    item.setdefault('autoLod', True)
                    item.setdefault('autoLodPreset', 'quality')
                    item.setdefault('autoLodProtectFace', True)
                    item.setdefault('autoLodProtectHair', True)
                    item.setdefault('autoLodLockBorder', True)
                item['status'] = 'pending'
                item['addedAt'] = time.time()
                self._items.append(item)
                added.append(dict(item))
        if added:
            self._changed()
        return added, duplicates

    def add(self, entries: list[dict]) -> list[dict]:
        added, _duplicates = self.add_detailed(entries)
        return added

    def _staged_root_for(self, mod_dir_raw: str) -> Path | None:
        """Return the top-level ``work/jobs/dropped-efmi/<stem>`` staged dir if *mod_dir_raw* lives inside it."""
        if not mod_dir_raw:
            return None
        staging_base = (self.ctx.data_root / Work.DROPPED).resolve()
        try:
            mod_path = Path(str(mod_dir_raw)).resolve()
            rel = mod_path.relative_to(staging_base)
        except (OSError, ValueError):
            return None
        if not rel.parts:
            return None
        candidate = staging_base / rel.parts[0]
        if candidate.is_dir() and (candidate / STAGED_MARKER).is_file():
            return candidate
        return None

    def _cleanup_unreferenced_staging(self, candidate_roots: list[Path]) -> None:
        """Delete staged dropped-efmi folders that no queue item still references."""
        if not candidate_roots:
            return
        with self._lock:
            still_needed: set[str] = set()
            for item in self._items:
                root = self._staged_root_for(str(item.get('modDir') or ''))
                if root is not None:
                    still_needed.add(os.path.normcase(str(root)))
        seen: set[str] = set()
        for root in candidate_roots:
            key = os.path.normcase(str(root))
            if key in seen or key in still_needed:
                continue
            seen.add(key)
            if root.is_dir() and (root / STAGED_MARKER).is_file():
                shutil.rmtree(root, ignore_errors=True)

    def remove(self, queue_id: str) -> bool:
        removed_roots: list[Path] = []
        with self._lock:
            before = len(self._items)
            kept = []
            for i in self._items:
                if i['queueId'] == queue_id and i['status'] != 'running':
                    sr = self._staged_root_for(str(i.get('modDir') or ''))
                    if sr is not None:
                        removed_roots.append(sr)
                else:
                    kept.append(i)
            self._items = kept
        changed = len(self._items) != before
        if removed_roots:
            self._cleanup_unreferenced_staging(removed_roots)
        if changed:
            self._changed()
        return changed

    def update(self, queue_id: str, patch: dict) -> bool:
        changed = False
        with self._lock:
            for item in self._items:
                if item['queueId'] == queue_id:
                    if item.get('status') == 'running':
                        return False
                    for key, value in patch.items():
                        if key in _EDITABLE_KEYS:
                            item[key] = value
                            changed = True
                    break
        if changed:
            self._changed()
        return changed

    def clear(self, only_finished: bool = False) -> int:
        removed_roots: list[Path] = []
        with self._lock:
            before = len(self._items)
            kept = []
            for i in self._items:
                drop_it = (
                    i.get('status') in ('done', 'error', 'cancelled')
                    if only_finished
                    else i.get('status') != 'running'
                )
                if drop_it:
                    sr = self._staged_root_for(str(i.get('modDir') or ''))
                    if sr is not None:
                        removed_roots.append(sr)
                else:
                    kept.append(i)
            self._items = kept
            cleared = before - len(self._items)
        if removed_roots:
            self._cleanup_unreferenced_staging(removed_roots)
        if cleared:
            self._changed()
        return cleared

    def retry_failed(self, *, force_out: bool = False) -> int:
        retried = 0
        with self._lock:
            for item in self._items:
                if item.get('status') in ('error', 'cancelled'):
                    prev_err = str(item.get('error') or '')
                    if force_out or '--force-out' in prev_err or 'not empty' in prev_err.lower():
                        item['_forceOutOnce'] = True
                    item['status'] = 'pending'
                    item.pop('error', None)
                    item.pop('jobId', None)
                    item.pop('artifacts', None)
                    item.pop('summary', None)
                    item.pop('durationSec', None)
                    item.pop('finishedAt', None)
                    retried += 1
        if retried:
            self._changed()
        return retried

    def reorder(self, queue_ids: list[str]) -> None:
        with self._lock:
            order = {qid: idx for idx, qid in enumerate(queue_ids)}
            self._items.sort(key=lambda i: order.get(i['queueId'], len(order)))
        self._changed()

    def start(self, queue_id: str | None = None, *, force_out: bool = False) -> bool:
        target_qid = str(queue_id or '').strip() or None
        with self._lock:
            if self._running:
                return False
            if target_qid is not None:
                found = next((i for i in self._items if i['queueId'] == target_qid), None)
                if found is None:
                    return False
                was_finished = found.get('status') in ('done', 'error', 'cancelled')
                if was_finished:
                    found['status'] = 'pending'
                    found.pop('error', None)
                    found.pop('jobId', None)
                    found.pop('artifacts', None)
                    found.pop('summary', None)
                    found.pop('durationSec', None)
                    found.pop('finishedAt', None)
                if force_out or was_finished:
                    found['_forceOutOnce'] = True
                self._single_queue_id = target_qid
            else:
                pending_items = [
                    i for i in self._items
                    if i['status'] == 'pending' and i.get('enabled', True) is not False
                ]
                if not pending_items:
                    return False
                if force_out:
                    for it in pending_items:
                        it['_forceOutOnce'] = True
                self._single_queue_id = None
            self._running = True
        self._thread = threading.Thread(target=self._run_loop, name='queue-runner', daemon=True)
        self._thread.start()
        self._changed()
        return True

    def cancel(self) -> None:
        with self._lock:
            self._running = False
            job = self._current_job
        if job is not None:
            self.ctx.jobs.cancel(job.id)
        self._changed()

    def _set_item(self, queue_id: str, **patch) -> None:
        with self._lock:
            for item in self._items:
                if item['queueId'] == queue_id:
                    item.update(patch)

    def _run_loop(self) -> None:
        while True:
            with self._lock:
                if not self._running:
                    break
                if self._single_queue_id is not None:
                    item = next(
                        (
                            i for i in self._items
                            if i['queueId'] == self._single_queue_id and i['status'] == 'pending'
                        ),
                        None,
                    )
                else:
                    item = next(
                        (i for i in self._items if i['status'] == 'pending' and i.get('enabled', True) is not False),
                        None,
                    )
            if item is None:
                break
            force_once = False
            with self._lock:
                for cur in self._items:
                    if cur['queueId'] == item['queueId']:
                        force_once = bool(cur.pop('_forceOutOnce', False))
                        break
            self._set_item(item['queueId'], status='running')
            self._changed()
            started_mono = time.perf_counter()
            opts = {k: v for k, v in item.items() if k not in _METADATA_KEYS}
            if force_once:
                opts['forceOut'] = True
            target_eco = str(opts.get('targetEcosystem') or 'eff').strip().lower()
            try:
                if target_eco == 'bem':
                    from studio.ecosystems.bem.adapter import build_bem_convert_command
                    cmd = build_bem_convert_command(self.ctx, opts)
                    job = self.ctx.jobs.start('bem-convert', cmd, cwd=self.ctx.resource_root, label=item['name'])
                else:
                    if not str(opts.get('installDir') or '').strip():
                        default_install = str(self.ctx.settings().get('install_dir') or '').strip()
                        if default_install:
                            opts['installDir'] = default_install
                    cmd = build_convert_command(self.ctx, opts)
                    job = self.ctx.jobs.start('convert', cmd, cwd=self.ctx.resource_root, label=item['name'])
                self._current_job = job
                self._set_item(item['queueId'], jobId=job.id)
                self._changed()
                while job.status == 'running':
                    if not self._running:
                        self.ctx.jobs.cancel(job.id)
                    job.completed.wait(0.2)
                status = 'done' if job.status == 'done' else ('cancelled' if job.status == 'cancelled' else 'error')
                artifacts = dict(getattr(job, 'artifacts', {}) or {})
                finished_at = getattr(job, 'finished', None) or time.time()
                created_at = getattr(job, 'created', None)
                if isinstance(created_at, (int, float)) and finished_at >= created_at:
                    duration_sec = round(float(finished_at - created_at), 2)
                else:
                    duration_sec = round(time.perf_counter() - started_mono, 2)
                log_tail = list(getattr(job, 'log_ring', []) or [])[-40:]
                summary = build_conversion_summary(
                    status=status,
                    target_ecosystem=target_eco,
                    artifacts=artifacts,
                    options=opts,
                    error=job.error or '',
                    duration_sec=duration_sec,
                    log_tail=log_tail,
                )
                self._set_item(
                    item['queueId'],
                    status=status,
                    error=job.error or '',
                    artifacts=artifacts,
                    durationSec=duration_sec,
                    finishedAt=finished_at,
                    summary=summary,
                )
                # Keep staged dropped-efmi directories alive while the finished item
                # remains in the queue so Profile editing, AI diagnosis, and one-click
                # re-conversion still have access to the source mod; ``queue.remove``
                # and ``queue.clear`` reclaim unreferenced staging folders cleanly.
            except Exception as exc:  # noqa: BLE001 - Broad catch: queue item isolation boundary
                duration_sec = round(time.perf_counter() - started_mono, 2)
                finished_at = time.time()
                summary = build_conversion_summary(
                    status='error',
                    target_ecosystem=target_eco,
                    artifacts={},
                    options=opts,
                    error=str(exc),
                    duration_sec=duration_sec,
                )
                self._set_item(
                    item['queueId'],
                    status='error',
                    error=str(exc),
                    durationSec=duration_sec,
                    finishedAt=finished_at,
                    summary=summary,
                )
            self._current_job = None
            self._changed()
            if self._single_queue_id is not None:
                break
        with self._lock:
            self._running = False
            self._single_queue_id = None
            self._current_job = None
        self._changed()


def queue_for(ctx: ServerContext) -> SessionQueue:
    existing = getattr(ctx, '_session_queue', None)
    if existing is None:
        existing = SessionQueue(ctx)
        ctx._session_queue = existing  # noqa: SLF001 - deliberate cross-module cache
    return existing


def register(registry: dict) -> None:

    def queue_list(ctx: ServerContext, params):
        q = queue_for(ctx)
        return {'items': q.snapshot(), 'running': q._running}

    def queue_add(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('queue.add expects an object')
        entries = params.get('items')
        if entries is None and params.get('modDir'):
            entries = [{k: v for k, v in params.items() if k != 'items'}]
        if not isinstance(entries, list) or not entries:
            raise invalid_params('queue.add requires a non-empty "items" list')
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get('modDir'):
                raise invalid_params('every queue item requires "modDir"')
        return {'added': queue_for(ctx).add(entries)}

    def queue_remove(ctx: ServerContext, params):
        qid = str((params or {}).get('queueId') or '')
        if not qid:
            raise invalid_params('queue.remove requires "queueId"')
        return {'removed': queue_for(ctx).remove(qid)}

    def queue_reorder(ctx: ServerContext, params):
        ids = (params or {}).get('queueIds') if isinstance(params, dict) else None
        if not isinstance(ids, list):
            raise invalid_params('queue.reorder requires "queueIds" list')
        queue_for(ctx).reorder([str(x) for x in ids])
        return {'ok': True}

    def queue_ingest(ctx: ServerContext, params):
        if not isinstance(params, dict) or not isinstance(params.get('paths'), list):
            raise invalid_params('queue.ingest requires a "paths" list')
        staging_root = ctx.data_root / Work.DROPPED
        staging_root.mkdir(parents=True, exist_ok=True)
        shared_opts: dict = {}
        for key in (
            'installDir', 'lods', 'switches', 'colors', 'ttl', 'physics',
            'audit', 'maxTextureSize', 'allowDownload', 'targetEcosystem',
            'optimizeTextures', 'textureTier', 'textureMipPolicy', 'textureCompressRgba',
            'textureGenerateMips',
            'autoLod', 'autoLodPreset', 'autoLodProtectFace', 'autoLodProtectHair', 'autoLodLockBorder',
            'generateStudioPanel', 'cutoutMode', 'cutoutMaxDim', 'materialHighlightPolicy',
            'deploy', 'autoEnable', 'bemDir',
        ):
            if key in params and params[key] not in (None, ''):
                shared_opts[key] = params[key]
        entries: list[dict] = []
        eff_paths: list[str] = []
        unknown: list[str] = []
        total_paths = len(params['paths'])

        def notify(path: Path, index: int, phase: str, bytes_done: int = 0, bytes_total: int = 0) -> None:
            try:
                ctx.notify('drop.progress', {
                    'path': str(path),
                    'name': path.name,
                    'index': index,
                    'total': total_paths,
                    'phase': phase,
                    'bytesDone': bytes_done,
                    'bytesTotal': bytes_total,
                })
            except Exception:  # noqa: BLE001 - Broad catch: progress notification must never abort ingest loop
                pass

        detector = CharacterDetectionBatch()
        for index, raw in enumerate(params['paths'], 1):
            src = Path(str(raw))
            if not src.exists():
                unknown.append({'path': str(raw), 'name': src.name, 'reason': 'missing'})
                continue
            notify(src, index, 'scan')

            def progress(phase: str, done: int, total: int, _src: Path = src, _index: int = index) -> None:
                notify(_src, _index, phase, done, total)

            try:
                kind, targets, reason = classify_and_prepare_drop(src, staging_root, progress=progress)
            except Exception as exc:  # noqa: BLE001 - Broad catch: per-path isolation
                unknown.append({'path': str(src), 'name': src.name, 'reason': str(exc)[:160]})
                notify(src, index, 'error')
                continue
            if kind == 'eff':
                eff_paths.extend(str(t) for t in (targets or [src]))
            elif kind == 'efmi':
                for mod_dir in targets:
                    dpath = Path(mod_dir)
                    notify(src, index, 'detect')
                    try:
                        det, reason = detector.detect(dpath)
                    except (OSError, ValueError, RuntimeError):
                        det, reason = None, ''
                    entry = {
                        **shared_opts,
                        'modDir': str(dpath),
                        'name': dpath.name,
                        'character': det or '',
                        'detectedCharacter': det or '',
                        'detectionReason': reason or '',
                        'enabled': True,
                    }
                    entries.append(entry)
            else:
                unknown.append({'path': str(src), 'name': src.name, 'reason': reason or 'not_mod_dir'})
            notify(src, index, 'done')
        added, duplicates = queue_for(ctx).add_detailed(entries) if entries else ([], [])
        return {
            'added': added,
            'effPaths': eff_paths,
            'unknown': unknown,
            'duplicates': duplicates,
        }

    def queue_update(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('queue.update expects an object')
        qid = str(params.get('queueId') or '')
        patch = params.get('patch')
        if not qid or not isinstance(patch, dict):
            raise invalid_params('queue.update requires "queueId" and "patch" object')
        return {'updated': queue_for(ctx).update(qid, patch)}

    def queue_clear(ctx: ServerContext, params):
        only_finished = bool((params or {}).get('onlyFinished')) if isinstance(params, dict) else False
        return {'cleared': queue_for(ctx).clear(only_finished=only_finished)}

    def queue_retry_failed(ctx: ServerContext, params):
        return {'retried': queue_for(ctx).retry_failed()}

    def queue_start(ctx: ServerContext, params):
        qid = str(params.get('queueId') or '').strip() if isinstance(params, dict) else ''
        force_out = bool(params.get('forceOut')) if isinstance(params, dict) else False
        return {'started': queue_for(ctx).start(queue_id=qid or None, force_out=force_out)}

    def queue_cancel(ctx: ServerContext, params):
        queue_for(ctx).cancel()
        return {'ok': True}

    registry['queue.list'] = queue_list
    registry['queue.add'] = queue_add
    registry['queue.ingest'] = queue_ingest
    registry['queue.update'] = queue_update
    registry['queue.clear'] = queue_clear
    registry['queue.retryFailed'] = queue_retry_failed
    registry['queue.remove'] = queue_remove
    registry['queue.reorder'] = queue_reorder
    registry['queue.start'] = queue_start
    registry['queue.cancel'] = queue_cancel
