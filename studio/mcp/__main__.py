"""Local MCP tools for an isolated Endfield Studio workspace."""
from __future__ import annotations

import argparse
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from functools import partial, wraps
from itertools import chain
import json
import os
from pathlib import Path
import re
import shutil
import stat
from typing import Literal
from unicodedata import normalize
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

from studio.ai.context import (
    build_ai_context,
    inspect_conversion_report as inspect_conversion_report_slice,
    list_ini_sections as list_mod_ini_sections_raw,
    read_ini_sections as read_mod_ini_sections_raw,
)
from studio.ai.trial_convert import (
    run_trial_conversion as run_trial_conversion_raw,
    simulate_slot_map as simulate_slot_map_raw,
)
from studio.core.characters import list_characters, load_mod_profile
from studio.core.mod_library.efmi_scan import looks_like_efmi_character_mod
from studio.core.mod_library.importer import discover_eff_packages_in_tree
from studio.deps.native_tools import LOCAL_TOOLS_ONLY_ENV, NATIVE_TOOL_FILES, is_nativepack_dir
from studio.ecosystems.bem.reader import classify_bem_file
from studio import paths
from studio.pipeline.supplement import (
    SUPPLEMENT_SCHEMA_VERSION,
    extract_supplement,
    validate_supplement as validate_supplement_spec,
)
from studio.server.__main__ import _prewarm_native_imports
from studio.server.context import ServerContext
from studio.server.jobs import JobManager
from studio.server.methods import jobs, queue, viewer
from studio.viewer.package_descriptor import parse_package_ini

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


class OfflineJobs(JobManager):
    """Keep the EFF author subprocess out of the user's Blender and EFF profiles."""

    def __init__(self, notify, profile: Path):
        super().__init__(notify)
        self.profile = profile

    def start(self, kind, cmd, *, cwd=None, env_extra=None, label=''):
        if kind == 'convert':
            profile = self.profile
            temporary = child(profile, 'tmp')
            temporary.mkdir(parents=True, exist_ok=True)
            env_extra = {
                **(env_extra or {}),
                'APPDATA': str(profile / 'roaming'),
                'LOCALAPPDATA': str(profile / 'local'),
                'TEMP': str(temporary),
                'TMP': str(temporary),
                'BLENDER_USER_RESOURCES': str(profile / 'blender'),
                'BLENDER_USER_CONFIG': str(profile / 'blender' / 'config'),
                'BLENDER_USER_EXTENSIONS': str(profile / 'blender' / 'extensions'),
                'BLENDER_USER_DATAFILES': str(profile / 'blender' / 'datafiles'),
                'EFF_RELOAD_GAME': '',
            }
        return super().start(kind, cmd, cwd=cwd, env_extra=env_extra, label=label)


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
        work = child(self.data, paths.Work.ROOT.name)
        if (work / 'gui-settings.json').exists() or (self.data / paths.Work.SETTINGS).exists():
            raise ValueError('Choose a dedicated workspace with no Studio settings file')
        self.deps = child(self.data, 'dependencies')
        self.eff_resources = child(self.deps, 'eff-resources')
        self.native_tools = child(child(self.eff_resources, 'tools'), 'EFF_Native_Tools')
        self.eff_sources = child(child(self.data, 'inputs'), 'eff-character-sources')
        jobs_dir = child(work, paths.Work.JOBS.name)
        self.converter_work = child(jobs_dir, paths.Work.MCP_CONVERSIONS.name)
        os.environ.update({
            paths.DATA_ROOT_ENV: str(self.data),
            paths.ALT_DATA_ROOT_ENV: str(self.data),
            paths.DEPS_DIR_ENV: str(self.deps),
            paths.ALT_DEPS_DIR_ENV: str(self.deps),
            'EFF_RESOURCE_ROOT': str(self.eff_resources),
            'EFF_NATIVE_TOOLS_DIR': str(self.native_tools),
            LOCAL_TOOLS_ONLY_ENV: '1',
        })
        for key in ('ENDFIELD_GAME_DIR', 'EFMI2EFF_GAME_DIR', 'EFMI2EFF_NATIVE_TOOLS_ARCHIVE'):
            os.environ.pop(key, None)
        self.ctx = OfflineContext(RESOURCE_ROOT, self.data, None, data_root_explicit=True)
        self.ctx.jobs = OfflineJobs(self.ctx.notify, child(jobs_dir, paths.Work.MCP_PROFILE.name))
        self.ctx.roots.register('resource', RESOURCE_ROOT)
        self.ctx.roots.register('data', self.data)
        self.handlers = {}
        for module in (jobs, queue, viewer):
            module.register(self.handlers)
        self.imported = {}
        self.output_for = {}
        self.work_for = {}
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

    def _eff_options(self, source_name: str | None, name: str) -> dict:
        if not source_name:
            raise ValueError('EFF conversion requires an eff_source directory name')
        reference = child(self.eff_sources, source_name)
        if (reference.suffix.casefold() != '.eff' or not reference.is_dir()
                or not (reference / 'mod.ini').is_file()
                or not (reference / 'source' / 'manifest.json').is_file()):
            raise ValueError('Provide an unpacked .eff EFFSOURCE in studio-data/inputs/eff-character-sources')
        check_tree(reference)

        blender = child(child(self.deps, 'blender'), 'blender.exe')
        addons = child(child(self.deps, 'addon-scripts'), 'addons')
        addon = child(addons, 'EFF_Blender')
        if not blender.is_file() or not child(addon, '__init__.py').is_file():
            raise ValueError('EFF needs local dependencies/blender and addon-scripts/addons/EFF_Blender')
        nativepack = child(self.native_tools, 'nativepack')
        for filename in NATIVE_TOOL_FILES:
            child(nativepack, filename)
        if not is_nativepack_dir(self.native_tools):
            raise ValueError('EFF needs local dependencies/eff-resources/tools/EFF_Native_Tools')
        work = self.converter_work / name
        return {
            'eff': str(reference), 'offlineSource': True, 'blender': str(blender),
            'eff_addon': str(addons), 'work': str(work), 'reports': str(work / 'reports'),
            'autoLod': False, 'optimizeTextures': False,
        }

    def enqueue_conversion(
        self, import_id: str, target: Literal['bem', 'eff'] = 'bem',
        eff_source: str | None = None,
    ) -> dict:
        """Queue EFMI conversion to BEM or EFF. EFF needs the name of a local .eff source directory."""
        imported = self.imported.get(import_id)
        if imported is None or imported[0] != 'efmi':
            raise ValueError('An imported EFMI package ID is required')
        _, source = imported
        name = f'{source.name}-{uuid4().hex[:12]}'
        opts = {}
        if target == 'eff':
            opts = self._eff_options(eff_source, name)
        elif eff_source is not None:
            raise ValueError('eff_source applies to EFF conversion')
        output = self.outputs / (f'{name}-eff' if target == 'eff' else f'{name}.bem')
        result = self.invoke('queue.add', {
            **opts, 'modDir': str(source), 'out': str(output), 'targetEcosystem': target,
            'allowDownload': False, 'deploy': False,
        })
        if not result['added']:
            raise ValueError('This import already has a pending or running conversion')
        queue_id = result['added'][0]['queueId']
        self.output_for[queue_id] = output
        if opts.get('work'):
            self.work_for[queue_id] = Path(opts['work'])
        return self.conversion_status(queue_id)

    def _queue_summary(self, item: dict) -> dict:
        keys = ('queueId', 'name', 'targetEcosystem', 'status', 'jobId', 'error')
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

    def _character_source(self, character: dict) -> Path | None:
        package = Path(character['official_package'])
        if not package.is_relative_to(self.data) or not package.resolve().is_relative_to(self.data):
            return None
        ini = package / 'mod.ini'
        if not ini.is_file() or ini.resolve() != ini:
            return None
        sections = {key.casefold(): value for key, value in parse_package_ini(ini).items()}
        prefab = character['prefab'].casefold()
        if 'mod' in sections or not any(
            name.startswith('prefab') and fields.get('path', '').replace('\\', '/').casefold() == prefab
            for name, fields in sections.items()
        ):
            return None

        # Native author-source exports identify themselves in the snapshot manifest.
        manifest = package / 'source' / 'manifest.json'
        if manifest.resolve() != manifest:
            return None
        if manifest.is_file():
            try:
                source = json.loads(manifest.read_text(encoding='utf-8-sig'))
            except (OSError, ValueError):
                return None
            if (isinstance(source, dict) and source.get('format') == 'EFFSOURCE'
                    and str(source.get('prefab', '')).replace('\\', '/').casefold() == prefab):
                return package
            return None
        if sections.get('source', {}).get('format', '').casefold() == 'effsource':
            return package
        return None

    def search_characters(self, query: str = '', limit: int = 20) -> dict:
        """Search Studio's character IDs, aliases and Chinese/English names. Limit 1–50."""
        if not 1 <= limit <= 50:
            raise ValueError('Use a limit between 1 and 50')

        def search_key(value: str) -> str:
            return normalize('NFKC', value).casefold().strip()

        query_key = search_key(query)
        exact, partial_matches = [], []
        for entry in list_characters():
            if entry['kind'] != 'character':
                continue
            names = [entry['internal'], entry['id'], *entry['aliases']]
            keys = [search_key(name) for name in names]
            if query_key in keys:
                exact.append(entry)
            elif any(query_key in key for key in keys):
                partial_matches.append(entry)
        matches = exact + partial_matches
        return {
            'total': len(matches),
            'items': [
                {'characterId': entry['internal'], 'shortId': entry['id'],
                 'displayNames': entry.get('display_names', {}),
                 'localSourceAvailable': self._character_source(entry) is not None}
                for entry in matches[:limit]
            ],
        }

    def viewer_load_official(self, character_id: str) -> dict:
        """Load a matching offline EFFSOURCE by the stable characterId from search_characters."""
        entry = next((entry for entry in list_characters()
                      if entry['kind'] == 'character' and entry['internal'] == character_id), None)
        if entry is None:
            raise ValueError('Unknown character ID. Use characterId from search_characters')
        package = self._character_source(entry)
        if package is None:
            raise ValueError('No matching offline EFFSOURCE for this character in the workspace')
        check_tree(package)
        return {**self._load_viewer(package, 'eff'), 'characterId': character_id}

    def viewer_load(self, queue_id: str | None = None, import_id: str | None = None) -> dict:
        """Load completed conversion geometry, or an imported EFMI, EFF or BEM package."""
        if (queue_id is None) == (import_id is None):
            raise ValueError('Supply exactly one queue_id or import_id')
        if queue_id is not None:
            result = self.conversion_status(queue_id)
            package = self.output_for[queue_id]
            kind = result['targetEcosystem']
            entry = package / 'mod.ini' if kind == 'eff' else package
            if result['status'] != 'done' or not entry.is_file():
                raise ValueError('The conversion has no completed output')
        else:
            if import_id not in self.imported:
                raise ValueError('Unknown import ID')
            kind, package = self.imported[import_id]
        return self._load_viewer(package, kind)

    def _load_viewer(self, package: Path, kind: str) -> dict:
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

    def viewer_capture(
        self, label: str = 'capture', part: str | None = None,
    ) -> list[TextContent | ImageContent]:
        """Return a PNG and saved path. Optionally frame one visible part by its exact viewer_state partNames ID."""
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', label):
            raise ValueError('Use 1–40 letters, digits, hyphens or underscores for label')
        data = self._viewer().capture(part)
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

    def _efmi_import_dir(self, import_id: str) -> Path:
        imported = self.imported.get(import_id)
        if imported is None or imported[0] != 'efmi':
            raise ValueError('An imported EFMI package ID is required')
        return imported[1]

    def _resolve_optional_eff_source(self, eff_source: str | None) -> Path | None:
        if not eff_source:
            return None
        reference = child(self.eff_sources, eff_source)
        if (
            reference.suffix.casefold() != '.eff'
            or not reference.is_dir()
            or not (reference / 'mod.ini').is_file()
            or not (reference / 'source' / 'manifest.json').is_file()
        ):
            raise ValueError('Provide an unpacked .eff EFFSOURCE in studio-data/inputs/eff-character-sources')
        check_tree(reference)
        return reference

    def _report_path_for_queue(self, queue_id: str | None) -> Path | None:
        if not queue_id:
            return None
        if queue_id not in self.output_for:
            raise ValueError('Unknown conversion queue ID')
        candidates: list[Path] = []
        work_dir = self.work_for.get(queue_id)
        if work_dir is not None:
            reports_dir = work_dir / 'reports'
            if reports_dir.is_dir():
                candidates.extend(
                    sorted(
                        (p for p in reports_dir.rglob('*.json') if p.is_file()),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                )
        out_path = self.output_for[queue_id]
        if out_path.is_dir():
            for name in ('conversion-report.json', 'efmi2eff-report.json'):
                cand = out_path / name
                if cand.is_file():
                    candidates.append(cand)
        return candidates[0] if candidates else None

    def diagnose_context(
        self,
        import_id: str,
        eff_source: str | None = None,
        queue_id: str | None = None,
    ) -> dict:
        """Build deterministic 5-ledger conversion gaps and mod context for an imported EFMI mod."""
        mod_root = self._efmi_import_dir(import_id)
        official = self._resolve_optional_eff_source(eff_source)
        report_path = self._report_path_for_queue(queue_id)
        return build_ai_context(
            mod_root,
            official_package=official,
            report_path=report_path,
        )

    def list_mod_ini_sections(self, import_id: str, filter_prefix: str = '') -> list[dict]:
        """List INI section names in an imported EFMI mod (optional case-insensitive substring filter)."""
        mod_root = self._efmi_import_dir(import_id)
        return list_mod_ini_sections_raw(mod_root, filter_prefix)

    def read_mod_ini_sections(self, import_id: str, names: list[str]) -> dict:
        """Read raw INI source lines for up to 20 named sections in an imported EFMI mod."""
        mod_root = self._efmi_import_dir(import_id)
        return read_mod_ini_sections_raw(mod_root, names)

    def inspect_conversion_report(
        self,
        queue_id: str,
        section: Literal['summary', 'materials', 'bindings', 'transfers', 'derived'] = 'summary',
        filter_text: str = '',
        max_items: int = 30,
    ) -> dict:
        """Inspect slices of a conversion report generated by an MCP EFF conversion job."""
        report_path = self._report_path_for_queue(queue_id)
        if report_path is None:
            raise ValueError('No conversion report found for this queue ID')
        return inspect_conversion_report_slice(
            report_path,
            section=section,
            filter_text=filter_text,
            max_items=max_items,
        )

    def validate_supplement(
        self,
        import_id: str,
        supplement: dict,
        eff_source: str | None = None,
    ) -> dict:
        """Deterministically validate a Supplement v2 rule object against an imported EFMI mod."""
        if not isinstance(supplement, dict):
            raise ValueError('supplement must be a JSON object')
        mod_root = self._efmi_import_dir(import_id)
        official = self._resolve_optional_eff_source(eff_source)
        payload = supplement if 'supplement' in supplement else {'supplement': supplement}
        return validate_supplement_spec(mod_root, payload, official_package=official)

    def simulate_slot_map(
        self,
        import_id: str,
        supplement: dict,
        eff_source: str | None = None,
    ) -> dict:
        """Run pure-Python build_bone_slot_map preview with a candidate Supplement v2."""
        if not isinstance(supplement, dict):
            raise ValueError('supplement must be a JSON object')
        mod_root = self._efmi_import_dir(import_id)
        official = self._resolve_optional_eff_source(eff_source)
        return simulate_slot_map_raw(mod_root, supplement, official_package=official)

    def trial_convert(
        self,
        import_id: str,
        supplement: dict,
        eff_source: str | None = None,
        timeout_sec: int = 150,
    ) -> dict:
        """Run an isolated LOD0 sandbox conversion + analyze.py audit for a candidate Supplement v2."""
        if not isinstance(supplement, dict):
            raise ValueError('supplement must be a JSON object')
        mod_root = self._efmi_import_dir(import_id)
        official = self._resolve_optional_eff_source(eff_source)
        return run_trial_conversion_raw(
            mod_root,
            supplement,
            official_package=official,
            resource_root=RESOURCE_ROOT,
            timeout_sec=timeout_sec,
        )

    def save_supplement(
        self,
        import_id: str,
        supplement: dict,
        notes: str = '',
        eff_source: str | None = None,
        validate: bool = True,
    ) -> dict:
        """Validate and save a Supplement v2 patch into efmi2eff.json of an imported EFMI mod."""
        if not isinstance(supplement, dict):
            raise ValueError('supplement must be a JSON object')
        mod_root = self._efmi_import_dir(import_id)
        official = self._resolve_optional_eff_source(eff_source)
        sup_inner = extract_supplement(supplement) if 'supplement' in supplement else supplement
        validation = validate_supplement_spec(
            mod_root,
            {'supplement': sup_inner},
            official_package=official,
        )
        if validate and not validation.get('valid'):
            return {
                'ok': False,
                'saved': False,
                'validation': validation,
            }
        existing, _ = load_mod_profile(None, mod_root)
        profile = dict(existing or {})
        profile['schema_version'] = SUPPLEMENT_SCHEMA_VERSION
        profile['supplement'] = sup_inner
        if notes.strip():
            profile['notes'] = notes.strip()
        saved_path = mod_root / 'efmi2eff.json'
        tmp_path = saved_path.with_name(saved_path.name + '.tmp')
        tmp_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp_path.replace(saved_path)
        return {
            'ok': True,
            'saved': True,
            'path': self.relative(saved_path),
            'validation': validation,
        }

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
                     'conversion_status', 'diagnose_context', 'list_mod_ini_sections',
                     'read_mod_ini_sections', 'inspect_conversion_report',
                     'validate_supplement', 'simulate_slot_map', 'trial_convert', 'save_supplement',
                     'viewer_load', 'viewer_set', 'viewer_state',
                     'viewer_capture', 'search_characters', 'viewer_load_official'):
            register(getattr(service, name))
        try:
            server.run(transport='stdio')
        finally:
            worker.submit(service.close).result()


if __name__ == '__main__':
    main()
