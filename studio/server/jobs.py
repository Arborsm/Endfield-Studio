"""Backend job manager: subprocess lifecycle, progress parsing, cancellation.

Every long-running operation in the backend is a job: conversions, dependency
installations, downloads, batch queue items. Jobs are never executed inside
an RPC handler thread; handlers only start/query/cancel them.

Notifications emitted:
- ``job.progress`` ``{jobId, ...payload}`` for ``[PROGRESS]`` lines
- ``job.log`` ``{jobId, lines: [...]}`` batched at most every ~80 ms
- ``job.done`` ``{jobId, status, exitCode, durationSec, artifacts, error}``
"""
from __future__ import annotations

import itertools
import os
import re
import subprocess
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Callable

from studio.core.procstream import child_env, kill_process_tree, parse_artifact_line, parse_progress_line

NotifyFn = Callable[[str, Any], None]

_LOG_BATCH_INTERVAL = 0.08
_LOG_RING_LIMIT = 500

_NOISE_ERROR_LINE_RE = re.compile(
    r'^(?:'
    r'\[progress\](?:\s|$)'
    r'|RESULT\s'
    r'|Blender\s+\d+\.\d+'
    r'|Blender\s+quit\b'
    r'|Read\s+(?:blend|prefs):'
    r'|Saved\s+session\s+recovery'
    r'|Writing:\s'
    r'|Traceback\s+\(most\s+recent\s+call\s+last\):'
    r'|File\s+"[^"]+",\s+line\s+\d+'
    r')',
    re.IGNORECASE,
)
_EXPLICIT_ERROR_LINE_RE = re.compile(
    r'(?:'
    r'^(?:[A-Za-z_][\w.]*(?:Error|Exception)|Error)\s*:\s*.+'
    r'|^\[(?:error|fail|fatal)\]\s*.+'
    r'|^(?:ERROR|FATAL|FAILED)\b.*'
    r')',
    re.IGNORECASE,
)
_GENERIC_WRAPPER_ERROR_RE = re.compile(
    r'(?:CalledProcessError|returned\s+non-zero\s+exit\s+status)',
    re.IGNORECASE,
)


def _pick_job_error_line(log_lines: Sequence[str]) -> str:
    """Extract the most informative failure line from a job's trailing log output.

    Blender often flushes banner/shutdown lines (``Blender 5.2.2 LTS ...``,
    ``Blender quit``) after a Python script raises ``RuntimeError: ...``, so
    blindly picking the last log line hides the root cause from JSON-RPC callers.
    """
    tail = [str(ln).strip() for ln in log_lines[-80:] if str(ln).strip()]
    if not tail:
        return ''
    meaningful = [ln for ln in tail if not _NOISE_ERROR_LINE_RE.match(ln)]
    explicit = [ln for ln in meaningful if _EXPLICIT_ERROR_LINE_RE.match(ln)]
    specific = [ln for ln in explicit if not _GENERIC_WRAPPER_ERROR_RE.search(ln)]
    if specific:
        return specific[-1]
    if explicit:
        return explicit[-1]
    if meaningful:
        return meaningful[-1]
    return tail[-1]


class Job:
    def __init__(self, job_id: str, kind: str, label: str, cmd: list[str]) -> None:
        self.id = job_id
        self.kind = kind
        self.label = label
        self.cmd = [str(c) for c in cmd]
        self.status = 'running'
        self.created = time.time()
        self.finished: float | None = None
        self.exit_code: int | None = None
        self.error = ''
        self.artifacts: dict[str, str] = {}
        self.progress: dict[str, Any] = {}
        self.proc: subprocess.Popen | None = None
        self.cancel_requested = False
        self.completed = threading.Event()
        self.committing = False
        self.log_ring: list[str] = []
        self.lock = threading.Lock()

    def summary(self) -> dict[str, Any]:
        with self.lock:
            return {
                'jobId': self.id,
                'kind': self.kind,
                'label': self.label,
                'status': self.status,
                'created': self.created,
                'finished': self.finished,
                'exitCode': self.exit_code,
                'error': self.error,
                'artifacts': dict(self.artifacts),
                'progress': dict(self.progress),
                'command': self.cmd,
            }


class JobManager:
    def __init__(self, notify: NotifyFn) -> None:
        self._notify = notify
        self._counter = itertools.count(1)
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def _publish_done(self, job: Job, started: float) -> None:
        try:
            summary = job.summary()
            summary['durationSec'] = round(time.perf_counter() - started, 3)
            self._notify('job.done', summary)
        finally:
            job.completed.set()

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = list(self._jobs.values())
        return [job.summary() for job in jobs]

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(str(job_id))

    def clear_finished(self) -> int:
        with self._lock:
            finished_ids = [job_id for job_id, job in self._jobs.items() if job.status != 'running']
            for job_id in finished_ids:
                self._jobs.pop(job_id, None)
        return len(finished_ids)

    def start(
        self,
        kind: str,
        cmd: list[str],
        *,
        cwd: str | Path | None = None,
        env_extra: dict[str, str] | None = None,
        label: str = '',
        on_exit: Callable[[bool], None] | None = None,
    ) -> Job:
        """Run on_exit(success) before publishing a terminal state; verification may reject success."""
        job_id = f'job-{next(self._counter)}'
        job = Job(job_id, kind, label or (Path(str(cmd[0])).name if cmd else kind), [str(c) for c in cmd])
        with self._lock:
            self._jobs[job_id] = job

        thread = threading.Thread(
            target=self._run, args=(job, job.cmd, cwd, env_extra, on_exit),
            name=f'{job_id}-runner', daemon=True,
        )
        thread.start()
        return job

    def start_callable(
        self,
        kind: str,
        label: str,
        fn: Callable[[Job, Callable[[dict[str, Any]], None], Callable[[str], None]], dict[str, str] | None],
    ) -> Job:
        """Run an in-process Python task with the same job.progress / job.log / job.done lifecycle."""
        job_id = f'job-{next(self._counter)}'
        job = Job(job_id, kind, label or kind, [])
        with self._lock:
            self._jobs[job_id] = job

        def _runner() -> None:
            started = time.perf_counter()

            def emit_progress(payload: dict[str, Any]) -> None:
                with job.lock:
                    job.progress = dict(payload)
                self._notify(
                    'job.progress',
                    {'jobId': job.id, 'kind': job.kind, 'label': job.label, **payload},
                )

            def emit_log(line: str) -> None:
                with job.lock:
                    job.log_ring.append(line)
                    if len(job.log_ring) > _LOG_RING_LIMIT:
                        del job.log_ring[:-_LOG_RING_LIMIT]
                self._emit_log(job, [line])

            try:
                artifacts = fn(job, emit_progress, emit_log) or {}
                if artifacts:
                    with job.lock:
                        job.artifacts.update({str(k): str(v) for k, v in artifacts.items()})
                job.exit_code = -1 if job.cancel_requested else 0
                job.status = 'cancelled' if job.cancel_requested else 'done'
            except Exception as exc:  # noqa: BLE001 - Broad catch: job worker isolation boundary
                job.exit_code = -1 if job.cancel_requested else 1
                job.status = 'cancelled' if job.cancel_requested else 'error'
                job.error = str(exc)
            finally:
                job.finished = time.time()
                self._publish_done(job, started)

        thread = threading.Thread(target=_runner, name=f'{job_id}-callable', daemon=True)
        thread.start()
        return job

    def cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None:
            return False
        with job.lock:
            if job.status != 'running' or job.committing:
                return False
            job.cancel_requested = True
        if job.cmd:
            # A cancel right after start() can land before Popen() has published the
            # handle; the runner re-checks cancel_requested once it has it.
            deadline = time.monotonic() + 2.0
            while job.proc is None and job.status == 'running' and time.monotonic() < deadline:
                time.sleep(0.01)
            kill_process_tree(job.proc)
        return True

    def _emit_log(self, job: Job, lines: list[str]) -> None:
        if lines:
            self._notify('job.log', {'jobId': job.id, 'lines': lines})

    def _run(self, job: Job, cmd: list[str], cwd, env_extra, on_exit: Callable[[bool], None] | None) -> None:
        started = time.perf_counter()
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if subprocess.os.name == 'nt' else 0
        pending_lines: list[str] = []
        flush_lock = threading.Lock()
        flush_stop = threading.Event()

        def take_batch() -> list[str]:
            with flush_lock:
                batch = list(pending_lines)
                pending_lines.clear()
            return batch

        def flusher() -> None:
            # Time-based flush so sparse output still reaches the frontend
            # within ~80 ms instead of waiting for the next burst.
            while not flush_stop.wait(_LOG_BATCH_INTERVAL):
                self._emit_log(job, take_batch())

        def push_line(line: str) -> None:
            with flush_lock:
                pending_lines.append(line)
                job.log_ring.append(line)
                if len(job.log_ring) > _LOG_RING_LIMIT:
                    del job.log_ring[: len(job.log_ring) - _LOG_RING_LIMIT]

        def flush_remaining() -> None:
            flush_stop.set()
            self._emit_log(job, take_batch())

        flush_thread = threading.Thread(target=flusher, name=f'{job.id}-logflush', daemon=True)
        flush_thread.start()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd) if cwd else None,
                env=child_env(env_extra),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1,
                creationflags=flags,
                # POSIX: give the job its own process group so cancelling it
                # also stops Wine/Blender grandchildren (killpg).
                start_new_session=os.name != 'nt',
            )
            job.proc = proc
            if job.cancel_requested:
                # cancel() arrived between start() and Popen(): stop it now.
                kill_process_tree(proc)
            assert proc.stdout is not None
            last_progress_log_key = None
            for raw in proc.stdout:
                line = raw.rstrip('\n')
                progress = parse_progress_line(line)
                if progress is not None:
                    with job.lock:
                        job.progress = dict(progress)
                    payload = {'jobId': job.id, 'kind': job.kind, 'label': job.label}
                    payload.update(progress)
                    self._notify('job.progress', payload)
                    try:
                        percent = int(progress.get('percent') or 0)
                    except (TypeError, ValueError):
                        percent = 0
                    stage = str(progress.get('stage') or '')
                    name = str(progress.get('name') or stage or 'progress')
                    progress_log_key = (stage, name, percent // 10)
                    if progress_log_key != last_progress_log_key:
                        push_line(f'[progress] {percent}% {name}')
                        last_progress_log_key = progress_log_key
                    continue
                artifact = parse_artifact_line(line)
                if artifact is not None:
                    key, value = artifact
                    with job.lock:
                        job.artifacts[key] = value
                push_line(line)
            proc.stdout.close()
            job.exit_code = proc.wait()
            if job.exit_code != 0 and not job.cancel_requested:
                err_line = _pick_job_error_line(job.log_ring)
                job.error = f'exit code {job.exit_code}' + ((': ' + err_line[:200]) if err_line else '')
        except Exception as exc:  # noqa: BLE001 - job worker isolation boundary
            job.exit_code = 1
            job.error = str(exc)
        finally:
            if on_exit is not None:
                try:
                    on_exit(job.exit_code == 0 and not job.cancel_requested)
                except Exception as exc:  # noqa: BLE001 - a failed postcondition must still emit job.done
                    job.exit_code = job.exit_code or 1
                    job.error = job.error or str(exc)
                    push_line(job.error)
            flush_remaining()
            if job.cancel_requested:
                job.exit_code = -1
            job.finished = time.time()
            job.status = 'cancelled' if job.cancel_requested else ('done' if job.exit_code == 0 else 'error')
            self._publish_done(job, started)

    def cancel_all(self) -> None:
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            if job.status == 'running':
                job.cancel_requested = True
                kill_process_tree(job.proc)
