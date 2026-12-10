"""Local MCP tools for an isolated Endfield Studio workspace."""
from __future__ import annotations

import argparse
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from functools import partial, wraps
from itertools import chain
import os
from pathlib import Path
import re
import shutil
import stat
from typing import Literal
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

from studio.core.mod_library.efmi_scan import looks_like_efmi_character_mod
from studio.core.mod_library.importer import discover_eff_packages_in_tree
from studio.ecosystems.bem.reader import classify_bem_file
from studio import paths
from studio.server.__main__ import _prewarm_native_imports
from studio.server.context import ServerContext
from studio.server.methods import jobs, queue, viewer

RESOURCE_ROOT = Path(__file__).resolve().parents[2]
LINK = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
PATH_FIELD = re.compile(
    r'^\s*(filename|path|include(?:_recursive)?)\s*=\s*(.*?)\s*$',
    re.IGNORECASE | re.MULTILINE,
)


def child(base: Path, name: str) -> Path:
    if not name or name in ('.', '..') or name[-1] in '. ' or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise ValueError('Use a single name inside the configured workspace')
    candidate = base / name
    if os.path.isreserved(name) or candidate.resolve() != candidate:
        raise ValueError('Reserved names and filesystem links are unsupported')
    return candidate


def check_tree(source: Path) -> None:
    for path in chain((source,), source.rglob('*')):
        info = path.lstat()
        if getattr(info, 'st_file_attributes', 0) & LINK or path.is_symlink():
            raise ValueError(f'Unsupported filesystem link: {path.name}')
        if path.is_file() and path.suffix.lower() == '.ini':
            raw = path.read_bytes()
            encoding = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
            for _, field in PATH_FIELD.findall(raw.decode(encoding, errors='replace')):
                value = field.partition(';')[0].strip().strip("'\"").replace('\\', '/')
                ref = Path(value)
                if ref.anchor or ':' in value or any(part.endswith(('.', ' ')) for part in ref.parts):
                    raise ValueError(f'External INI reference in {path.name}')


class OfflineContext(ServerContext):
    def notify(self, method, params=None):
        # The frontend adapter pulls state; ES sidecar notifications use a different protocol.
        pass

    def settings(self):
        return {}


class StudioTools:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.incoming = child(workspace, 'incoming')
        self.imports = child(workspace, 'imports')
        self.outputs = child(workspace, 'outputs')
        self.screenshots = child(workspace, 'screenshots')
        self.data = child(workspace, 'studio-data')
        self.animations = child(workspace, 'animations')
        for directory in (self.incoming, self.imports, self.outputs, self.screenshots, self.data,
                          self.animations):
            directory.mkdir(exist_ok=True)
        if (child(self.data, 'work') / 'gui-settings.json').exists():
            raise ValueError('Choose a dedicated workspace with no Studio settings file')
        os.environ[paths.DATA_ROOT_ENV] = str(self.data)
        os.environ[paths.ALT_DATA_ROOT_ENV] = str(self.data)
        for key in ('EFMI2EFF_DEPS_DIR', 'ENDFIELD_GAME_DIR', 'EFMI2EFF_GAME_DIR'):
            os.environ.pop(key, None)
        self.ctx = OfflineContext(RESOURCE_ROOT, self.data, None, data_root_explicit=True)
        self.ctx.roots.register('resource', RESOURCE_ROOT)
        self.ctx.roots.register('data', self.data)
        self.handlers = {}
        for module in (jobs, queue, viewer):
            module.register(self.handlers)
        self.imported = {}
        self.output_for = {}
        self.view = None

    def relative(self, path: Path) -> str:
        return path.relative_to(self.workspace).as_posix()

    def invoke(self, method: str, params: dict):
        return self.handlers[method](self.ctx, params)

    def import_mod(self, name: str) -> dict:
        """Copy and identify an authorized EFMI or EFF folder, or a .bem file, in incoming."""
        source = child(self.incoming, name)
        if not source.is_dir() and not (source.is_file() and source.suffix.lower() == '.bem'):
            raise ValueError('Place an EFMI/EFF folder or .bem file in the workspace incoming directory')
        check_tree(source)
        import_id = uuid4().hex
        container = self.imports / import_id
        container.mkdir()
        copy = container / source.name
        if source.is_dir():
            shutil.copytree(source, copy)
        else:
            shutil.copy2(source, copy)
        if copy.is_file() and classify_bem_file(copy) in {'bem', 'bem_zip'}:
            kind, target = 'bem', copy
        elif copy.is_dir():
            packages = discover_eff_packages_in_tree(copy)
            if len(packages) == 1:
                kind, target = 'eff', packages[0]
            elif not packages and looks_like_efmi_character_mod(copy) is not None:
                kind, target = 'efmi', copy
            else:
                raise ValueError('Supply one EFF package or one EFMI mod folder')
        else:
            raise ValueError('Studio could not recognize this BEM package')
        target = Path(target).resolve()
        if not target.is_relative_to(container):
            raise ValueError('Studio resolved the package outside its import directory')
        check_tree(target)
        self.imported[import_id] = kind, target
        return {'importId': import_id, 'ecosystem': kind, 'copy': self.relative(target)}

    def enqueue_conversion(self, import_id: str) -> dict:
        """Queue a real EFMI to BEM conversion with a new output path and deployment disabled."""
        imported = self.imported.get(import_id)
        if imported is None or imported[0] != 'efmi':
            raise ValueError('An imported EFMI package ID is required')
        _, source = imported
        output = self.outputs / f'{source.name}-{uuid4().hex[:12]}.bem'
        result = self.invoke('queue.add', {
            'modDir': str(source), 'out': str(output), 'targetEcosystem': 'bem',
            'allowDownload': False, 'deploy': False,
        })
        if not result['added']:
            raise ValueError('This import already has a pending or running conversion')
        queue_id = result['added'][0]['queueId']
        self.output_for[queue_id] = output
        return self.conversion_status(queue_id)

    def _queue_summary(self, item: dict) -> dict:
        keys = ('queueId', 'name', 'status', 'jobId', 'error')
        return {
            **{key: item[key] for key in keys if key in item},
            'output': self.relative(self.output_for[item['queueId']]),
        }

    def start_conversion(self, queue_id: str) -> dict:
        """Start one pending conversion; use conversion_status to follow the job."""
        if self.conversion_status(queue_id)['status'] != 'pending':
            raise ValueError('Only pending conversions can start. Enqueue again for a fresh output.')
        if not self.invoke('queue.start', {'queueId': queue_id})['started']:
            raise ValueError('Another conversion is already running')
        return self.conversion_status(queue_id)

    def list_conversions(self) -> dict:
        """List conversions and their states in this MCP session."""
        result = self.invoke('queue.list', {})
        return {'items': [self._queue_summary(item) for item in result['items']],
                'running': result['running']}

    def conversion_status(self, queue_id: str) -> dict:
        """Query the native conversion status, progress and final output for one queue ID."""
        for item in self.list_conversions()['items']:
            if item['queueId'] != queue_id:
                continue
            if item.get('jobId'):
                job = self.invoke('job.status', {'jobId': item['jobId']})['job']
                item['job'] = {
                    key: job[key] for key in
                    ('status', 'progress', 'progressStage', 'progressDetail', 'exitCode', 'error')
                    if key in job
                }
                if item['status'] == 'error':
                    item['logTail'] = job.get('logTail', [])[-8:]
            return item
        raise ValueError('Unknown conversion queue ID')

    def viewer_load(self, queue_id: str | None = None, import_id: str | None = None) -> dict:
        """Load completed conversion geometry, or an imported EFMI, EFF or BEM package."""
        if (queue_id is None) == (import_id is None):
            raise ValueError('Supply exactly one queue_id or import_id')
        if queue_id is not None:
            result = self.conversion_status(queue_id)
            package = self.output_for[queue_id]
            if result['status'] != 'done' or not package.is_file():
                raise ValueError('The conversion has no completed output')
            kind = 'bem'
        else:
            if import_id not in self.imported:
                raise ValueError('Unknown import ID')
            kind, package = self.imported[import_id]
        if self.view is None:
            from studio.mcp.render import StudioViewer
            self.view = StudioViewer(self)
        return self.view.load(package, kind)

    def viewer_set(
        self,
        camera: Literal['portrait', 'full', 'upper', 'face', 'back', 'left', 'right'] | None = None,
        lod: Literal[0, 1, 2, 3] | None = None,
        part: str | None = None,
        visible: bool | None = None,
        clip: str | None = None,
        seconds: float | None = None,
    ) -> dict:
        """Set the native camera preset, disk LOD, part visibility, or paused animation time."""
        return self._viewer().configure(camera, lod, part, visible, clip, seconds)

    def viewer_state(self) -> dict:
        """Read the loaded package, actual LOD, visible parts, and animation playback state."""
        return self._viewer().state()

    def viewer_capture(self, label: str = 'capture') -> list[TextContent | ImageContent]:
        """Render the current offline Studio scene and return its PNG plus saved path."""
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', label):
            raise ValueError('Use 1–40 letters, digits, hyphens or underscores for label')
        data = self._viewer().capture()
        path = self.screenshots / f'{label}-{uuid4().hex[:12]}.png'
        with path.open('xb') as output:
            output.write(data)
        return [
            TextContent(type='text', text=self.relative(path)),
            ImageContent(type='image', mimeType='image/png', data=base64.b64encode(data).decode('ascii')),
        ]

    def _viewer(self):
        if self.view is None:
            raise ValueError('Load a package into the viewer first')
        return self.view

    def close(self):
        session = queue.queue_for(self.ctx)
        session.cancel()
        self.ctx.jobs.cancel_all()
        if self.view is not None:
            self.view.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--workspace', type=Path, required=True)
    args = parser.parse_args()
    workspace = args.workspace.resolve(strict=True)
    if not workspace.is_dir():
        parser.error('the workspace must be a dedicated directory')
    _prewarm_native_imports()
    service = StudioTools(workspace)
    server = FastMCP('Endfield Studio')
    # Playwright's synchronous browser handles stay on one worker for the session.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='studio-mcp') as worker:
        def register(method):
            @wraps(method)
            async def call(*args, **kwargs):
                loop = asyncio.get_running_loop()
                return await loop.run_in_executor(worker, partial(method, *args, **kwargs))
            server.add_tool(call, structured_output=False if method.__name__ == 'viewer_capture' else None)

        for name in ('import_mod', 'enqueue_conversion', 'start_conversion', 'list_conversions',
                     'conversion_status', 'viewer_load', 'viewer_set', 'viewer_state',
                     'viewer_capture'):
            register(getattr(service, name))
        try:
            server.run(transport='stdio')
        finally:
            worker.submit(service.close).result()


if __name__ == '__main__':
    main()
