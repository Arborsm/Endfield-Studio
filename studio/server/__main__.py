"""Entry point for the studio JSON-RPC backend sidecar.

Usage (development)::

    python -m studio.server --resource-root <repo> --data-root <dir>

The process speaks newline-delimited JSON-RPC 2.0 on stdin/stdout. stderr is
free-form diagnostics. Nothing but protocol frames may reach stdout.

Concurrency model: the stdin reader loop dispatches every request to a
worker thread; responses may complete out of order (JSON-RPC allows this).
Long-running work is never done inline — it is job-ified. stdout writes are
serialized through the context write lock.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys

from studio.paths import ALT_DATA_ROOT_ENV, DATA_ROOT_ENV, Work, export_data_root_env
from studio.server import rpc
from studio.server.context import ServerContext


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog='studio.server')
    frozen = getattr(sys, 'frozen', False)
    parser.add_argument(
        '--resource-root',
        required=not frozen,
        default=None,
        help='read-only program resource root (frozen builds self-resolve when omitted)',
    )
    parser.add_argument(
        '--data-root',
        default=None,
        help='writable user data root (defaults to studio.paths.data_root())',
    )
    parser.add_argument('--lang', default=None, help='override UI/report language')
    return parser.parse_args(argv)


def _prewarm_native_imports() -> None:
    """Import heavy native-extension modules on the MAIN thread.

    numpy's OpenBLAS backend initializes its thread pool inside DllMain;
    loading it for the first time from a worker thread on Windows can
    deadlock against the loader lock. Keeping numpy in sys.modules before
    the RPC worker pool starts eliminates that deadlock without paying to
    import pure-Python pipeline modules during startup.
    """
    try:
        import numpy  # noqa: F401
    except ImportError:
        pass


def _run_texopt_worker(argv: list[str]) -> int:
    """Frozen-build escape hatch for running texture optimization as a worker process."""
    idx = argv.index('--texopt-worker')
    forwarded = argv[idx + 1 :]
    _prewarm_native_imports()
    from studio.core.texture_optimizer import run_texopt_cli
    return run_texopt_cli(forwarded)


def _run_bem_convert_worker(argv: list[str]) -> int:
    """Frozen-build escape hatch for the pure-Python BEM conversion worker."""
    idx = argv.index('--bem-convert-worker')
    forwarded = argv[idx + 1 :]
    _prewarm_native_imports()
    from studio.ecosystems.bem.worker import run_bem_convert_cli
    return run_bem_convert_cli(forwarded)


def _isolate_protocol_stdout():
    """Reserve the original stdout fd exclusively for JSON-RPC frames.

    Any stray Python ``print()``, C ``printf()``, or .NET ``Console.WriteLine()``
    is redirected to stderr so it can never interleave with or corrupt a JSON-RPC
    line on the protocol pipe.
    """
    try:
        stdout_fd = sys.stdout.fileno()
        stderr_fd = sys.stderr.fileno()
        proto_fd = os.dup(stdout_fd)
        os.set_inheritable(proto_fd, False)
        os.dup2(stderr_fd, stdout_fd)
        sys.stdout = sys.stderr
        return os.fdopen(proto_fd, 'wb')
    except (AttributeError, OSError, ValueError):
        proto = getattr(sys.stdout, 'buffer', sys.stdout)
        sys.stdout = sys.stderr
        return proto


def _isolate_protocol_stdin():
    """Move the JSON-RPC stdin pipe off fd 0 onto a private non-inheritable fd.

    On Windows, anonymous pipes are synchronous: while the RPC reader thread holds
    a blocking ``ReadFile`` on fd 0, any child process that inherits fd 0 deadlocks
    in the kernel I/O lock inside ``Py_Initialize`` / ``fstat(0)``.  Replacing fd 0
    with ``os.devnull`` guarantees child processes can never inherit or block on
    the JSON-RPC pipe.
    """
    try:
        stdin_fd = sys.stdin.fileno()
        proto_fd = os.dup(stdin_fd)
        os.set_inheritable(proto_fd, False)
        devnull_fd = os.open(os.devnull, os.O_RDONLY)
        try:
            os.dup2(devnull_fd, stdin_fd)
        finally:
            os.close(devnull_fd)
        return os.fdopen(proto_fd, 'rb')
    except (AttributeError, OSError, ValueError):
        return getattr(sys.stdin, 'buffer', sys.stdin)


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if '--texopt-worker' in argv:
        return _run_texopt_worker(list(argv))
    if '--bem-convert-worker' in argv:
        return _run_bem_convert_worker(list(argv))
    from studio.server.methods import build_registry

    args = parse_args(argv)
    data_root_explicit = bool(args.data_root) or bool(
        (os.environ.get(ALT_DATA_ROOT_ENV) or os.environ.get(DATA_ROOT_ENV, '')).strip()
    )
    if args.resource_root:
        resource_root = Path(args.resource_root).resolve()
    else:
        from studio.paths import resource_root as detect_resource_root
        resource_root = detect_resource_root()
    if args.data_root:
        data_root = Path(args.data_root).resolve()
    else:
        from studio.paths import data_root as detect_data_root
        data_root = detect_data_root()

    if args.lang:
        os.environ['EFMI2EFF_LANG'] = args.lang
        from studio.i18n import set_language
        set_language(args.lang)

    # Children spawned by jobs must resolve the same data root even when
    # they cannot re-derive this process layout (Blender embedded Python).
    export_data_root_env(data_root)
    from studio.core.settings import apply_wine_environment
    apply_wine_environment()

    proto_stdin = _isolate_protocol_stdin()
    proto_stdout = _isolate_protocol_stdout()
    ctx = ServerContext(resource_root, data_root, proto_stdout, data_root_explicit=data_root_explicit)
    ctx.roots.register('resource', resource_root)
    ctx.roots.register('data', data_root)
    for sub_id, rel in (
        ('character-sources', ('inputs', 'eff-character-sources')),
        ('outputs', ('outputs',)),
        ('work', Work.ROOT.parts),
    ):
        candidate = data_root.joinpath(*rel)
        if candidate.is_dir():
            ctx.roots.register(sub_id, candidate)

    handlers = build_registry()
    methods = {name: _bind(ctx, fn) for name, fn in handlers.items()}

    # The root announcement must be the first frame on stdout.
    ctx.emit_roots()

    # Prewarm numpy on the main thread before any RPC worker thread starts.
    _prewarm_native_imports()

    # Keep lightweight handshake/metadata RPCs on a dedicated fast lane so
    # startup scans or network checks never delay backend readiness.
    fast_methods = frozenset(
        {
            'app.info',
            'app.launcherState',
            'app.setLanguage',
            'fs.roots',
            'settings.get',
            'queue.list',
            'job.status',
        }
    )
    fast_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='rpc-fast')
    executor = ThreadPoolExecutor(max_workers=10, thread_name_prefix='rpc')

    def handle(message) -> None:
        def work() -> None:
            response = rpc.dispatch(methods, message)
            if response is not None:
                ctx.write(response)

        method_name = message.get('method') if isinstance(message, dict) else None
        pool = fast_executor if method_name in fast_methods else executor
        pool.submit(work)

    try:
        for message in rpc.read_messages(proto_stdin):
            if ctx.shutdown_event.is_set():
                break
            if _is_shutdown_request(message):
                response = rpc.dispatch(methods, message)
                if response is not None:
                    ctx.write(response)
                ctx.shutdown_event.set()
                break
            handle(message)
    finally:
        ctx.shutdown_event.set()
        ctx.jobs.cancel_all()
        fast_executor.shutdown(wait=False, cancel_futures=True)
        executor.shutdown(wait=False, cancel_futures=True)
    return 0


def _bind(ctx: ServerContext, fn):
    def bound(params):
        return fn(ctx, params)

    return bound


def _is_shutdown_request(message) -> bool:
    return (
        isinstance(message, dict)
        and message.get('method') == 'app.shutdown'
        and 'id' in message
    )


if __name__ == '__main__':
    sys.exit(main())
