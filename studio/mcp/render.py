"""Host the production Studio Viewer in a private headless browser."""
from __future__ import annotations

import base64
import math
import mimetypes
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from playwright.sync_api import sync_playwright

from studio.version import APP_NAME, APP_VERSION

APP_HOST = 'studio-viewer.invalid'
ASSET_HOST = 'studiofs.localhost'
BRIDGE = """
(() => {
  let cursor = 0;
  const callbacks = new Map();
  const events = new Map();
  function unregister(event, id) {
    events.get(event)?.delete(id);
    callbacks.delete(id);
  }
  window.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener: unregister };
  window.__TAURI_INTERNALS__ = {
    metadata: { currentWindow: { label: 'main' },
      currentWebview: { label: 'main', windowLabel: 'main' } },
    transformCallback(callback, once) {
      const id = ++cursor;
      callbacks.set(id, (payload) => {
        if (once) callbacks.delete(id);
        callback(payload);
      });
      return id;
    },
    unregisterCallback(id) { callbacks.delete(id); },
    isTauri: true,
    async invoke(command, args = {}) {
      if (command === 'plugin:event|listen') {
        if (!events.has(args.event)) events.set(args.event, new Set());
        events.get(args.event).add(args.handler);
        return args.handler;
      }
      if (command === 'plugin:event|unlisten') {
        unregister(args.event, args.eventId);
        return;
      }
      if (command === 'studio_invoke') {
        const payload = await window.studioMcpRpc(args.message);
        for (const id of events.get('studio-rpc') ?? []) {
          callbacks.get(id)?.({ event: 'studio-rpc', id, payload });
        }
        return;
      }
      throw new Error('Command unavailable in the offline Studio viewer: ' + command);
    },
  };
  localStorage.setItem('viewer.autoPlayDefaultClip', '0');
})();
"""
READY = "() => Boolean(window.__studioViewer?.getState)"


def _inside(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if ':' in relative or not path.is_relative_to(root):
        raise ValueError('Asset is outside its configured root')
    return path


class StudioViewer:
    def __init__(self, studio):
        self.studio = studio
        self.bundle = studio.ctx.resource_root / 'apps' / 'studio-desktop' / 'dist'
        if not (self.bundle / 'index.html').is_file():
            raise ValueError('Build apps/studio-desktop before using the viewer')
        self.playwright = None
        self.browser = None
        self.page = None
        self.package = None
        self.ecosystem = None
        self.allowed_lods = {0}
        self.camera = None
        self.clips = {}

    def _open(self):
        if self.page is not None:
            return
        self.playwright = sync_playwright().start()
        try:
            self.browser = self.playwright.chromium.launch(
                channel='msedge', headless=True, args=['--enable-unsafe-swiftshader'],
            )
            context = self.browser.new_context(
                viewport={'width': 1280, 'height': 900}, service_workers='block',
            )
            context.route('**/*', self._route)
            page = context.new_page()
            page.expose_function('studioMcpRpc', self._rpc)
            page.add_init_script(BRIDGE)
            page.goto(f'http://{APP_HOST}/viewer', wait_until='domcontentloaded')
            page.wait_for_function(READY, timeout=15_000)
            self.page = page
        except Exception:
            self.close()
            raise

    def _route(self, route):
        request = route.request
        url = urlsplit(request.url)
        try:
            if request.method not in {'GET', 'HEAD'}:
                raise ValueError('Read-only asset request')
            relative = unquote(url.path).lstrip('/')
            headers = {}
            if url.hostname == APP_HOST:
                path = _inside(self.bundle, 'index.html' if relative in ('viewer', '') else relative)
            elif url.hostname == ASSET_HOST:
                root_id, _, file = relative.partition('/')
                root = self.studio.ctx.roots.path_for(root_id)
                if root is None or not (root.is_relative_to(self.studio.workspace)
                                       or root.is_relative_to(self.studio.ctx.resource_root)):
                    raise ValueError('Unknown asset root')
                path = _inside(root, file)
                headers['access-control-allow-origin'] = f'http://{APP_HOST}'
                headers['access-control-expose-headers'] = 'Content-Range, Accept-Ranges'
            else:
                route.abort()
                return
            content_type = mimetypes.guess_type(path)[0] or 'application/octet-stream'
            if path.suffix in ('.js', '.mjs'):
                content_type = 'text/javascript'
            size = path.stat().st_size
            status, first, count = 200, 0, size
            range_header = request.headers.get('range')
            if range_header:
                match = re.fullmatch(r'bytes=(\d+)-(\d*)', range_header)
                if match is None:
                    raise ValueError('Unsupported asset range')
                first = int(match[1])
                last = min(size - 1, int(match[2]) if match[2] else size - 1)
                if last < first:
                    route.fulfill(status=416, headers={**headers, 'content-range': f'bytes */{size}'})
                    return
                status, count = 206, last - first + 1
                headers['content-range'] = f'bytes {first}-{last}/{size}'
                headers['accept-ranges'] = 'bytes'
            headers['content-length'] = str(count)
            with path.open('rb') as source:
                source.seek(first)
                body = source.read(count) if request.method == 'GET' else b''
            route.fulfill(status=status, headers=headers, content_type=content_type, body=body)
        except (OSError, ValueError):
            route.fulfill(status=404)

    def _rpc(self, request):
        response = {'jsonrpc': '2.0', 'id': request['id']}
        try:
            response['result'] = self._viewer_rpc(request['method'], request.get('params') or {})
        except Exception as exc:
            response['error'] = {'code': -32000, 'message': str(exc)}
        return response

    def _viewer_rpc(self, method, params):
        if method == 'app.info':
            return {'name': APP_NAME, 'version': APP_VERSION, 'roots': []}
        if method == 'settings.get':
            return {'settings': {}}
        if method in ('fs.roots', 'app.launcherState'):
            return {}
        if method == 'viewer.listPackages':
            return {'packages': []}
        if method in ('viewer.stage', 'viewer.faceRig', 'viewer.decoClip', 'viewer.potential'):
            return None
        if method == 'viewer.describe':
            if self.package is None or params.get('path') != str(self.package):
                raise ValueError('Only the selected package can be described')
            model = self.studio.invoke(method, {'path': str(self.package), 'ecosystem': self.ecosystem})
            self.allowed_lods = {0, *(int(n) for n in (model.get('lodInfo') or {}).get('lodParts', {}))}
            return model
        if method == 'viewer.texture':
            directory = Path(params['packageDir']).resolve()
            if not directory.is_relative_to(self.studio.workspace):
                raise ValueError('Texture directory is outside the workspace')
            source = _inside(directory, params['dds'])
            return self.studio.invoke(method, {
                'packageDir': str(directory), 'dds': str(source.relative_to(directory)),
            })
        if method == 'viewer.clips':
            return self._list_clips(str(params.get('character', '')))
        if method == 'viewer.fetchClip':
            item = self.clips.get(params.get('file'))
            if not item:
                raise ValueError('Clip is not in the loaded offline catalog')
            return {'rootId': item['rootId'], 'relativePath': item['file']}
        raise ValueError(f'RPC unavailable in the offline Studio viewer: {method}')

    def _list_clips(self, actor):
        # Locally provisioned, named GLBs go through the original Studio clip cache and animator.
        self.clips = {}
        catalog = {
            'matched': actor, 'offline': True, 'potential': False, 'rootId': None, 'clips': [],
            'assets': {}, 'assetClips': {}, 'deco': {}, 'programs': {}, 'sounds': {},
            'tracks': {}, 'camera': {},
        }
        if not re.fullmatch(r'[a-zA-Z0-9_]+', actor):
            return catalog
        directory = _inside(self.studio.animations, actor.lower())
        if not directory.is_dir():
            return catalog
        root_id = self.studio.ctx.register_dynamic_root('mcp-animation', directory)
        for clip in sorted(directory.glob('*.glb')):
            if not clip.is_file() or clip.resolve().parent != directory:
                continue
            name = clip.stem
            self.clips[clip.name] = {
                'name': name, 'file': clip.name, 'rootId': root_id, 'source': 'offline',
                'downloaded': True, 'local': True, 'duration': 0, 'loop': False,
            }
        return {**catalog, 'rootId': root_id, 'clips': list(self.clips.values())}

    def load(self, package: Path, ecosystem: str) -> dict:
        self._open()
        self.package, self.ecosystem = package, ecosystem
        self.camera = None
        self.clips = {}
        self.page.evaluate(
            """async (params) => {
              const view = window.__studioViewer;
              await view.loadPackage(params);
              view.setTurntable(false);
            }""",
            {'path': str(package), 'ecosystem': ecosystem},
        )
        self.page.wait_for_function("""() => {
          const s = window.__studioViewer.getState();
          return !s.loading && !s.loadingClips && (s.partsCount || s.error);
        }""", timeout=30_000)
        state = self.state()
        if state['error'] or not state['partsCount']:
            raise ValueError(state['error'] or 'Studio loaded no renderable parts')
        return state

    def state(self) -> dict:
        if self.package is None:
            raise ValueError('No package loaded')
        state = self.page.evaluate("""() => {
          const { error, activeLodLevel, partsCount, visiblePartNames, partNames, playback,
                  clips, selectedClip, clipStatus, loading } = window.__studioViewer.getState();
          return { error, activeLodLevel, partsCount, visiblePartNames, partNames,
                   playback, clips, selectedClip, clipStatus, loading };
        }""")
        return {
            **state,
            'package': self.studio.relative(self.package),
            'ecosystem': self.ecosystem,
            'camera': self.camera,
            'availableLods': sorted(self.allowed_lods),
        }

    def configure(self, camera, lod, part, visible, clip, seconds):
        state = self.state()
        if state['error'] or not state['partsCount']:
            raise ValueError('Load a renderable package first')
        if lod is not None and lod not in self.allowed_lods:
            raise ValueError(f'LOD {lod} is absent from this package')
        if (part is None) != (visible is None):
            raise ValueError('Supply both a part name and a boolean visibility')
        if clip is not None and clip not in self.clips:
            raise ValueError('Use an animation file listed in viewer_state')
        if seconds is not None and (not math.isfinite(seconds) or seconds < 0
                                    or not (clip or state.get('selectedClip'))):
            raise ValueError('Choose an offline clip and a nonnegative time')
        if lod is not None and lod != state['activeLodLevel']:
            applied = self.page.evaluate('(lod) => window.__studioViewer.loadDiskLod(lod)', lod)
            if not applied:
                raise ValueError(f'Studio could not load LOD {lod}')
            self.page.wait_for_function(
                '(lod) => window.__studioViewer.getState().activeLodLevel === lod', arg=lod,
            )
            state = self.state()
        if part is not None and part not in state['partNames']:
            raise ValueError('The requested part is absent from the current LOD')
        if clip is not None:
            self.page.evaluate('(clip) => window.__studioViewer.selectClip(clip)', clip)
            self.page.wait_for_function("""(clip) => {
              const s = window.__studioViewer.getState();
              return s.selectedClip === clip && !s.loadingClipFile;
            }""", arg=clip, timeout=15_000)
            state = self.state()
            if not state.get('playback', {}).get('duration'):
                raise ValueError(state.get('clipStatus') or 'Clip does not animate the loaded skeleton')
        self.page.evaluate("""({ camera, part, visible, seconds }) => {
          const view = window.__studioViewer;
          if (camera !== null) view.setCameraPreset(camera);
          if (part !== null) view.setPartVisible(part, visible);
          if (seconds !== null) view.seekClip(seconds, true);
          return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }""", {'camera': camera, 'part': part, 'visible': visible, 'seconds': seconds})
        if camera is not None:
            self.camera = camera
        return self.state()

    def capture(self, part: str | None = None) -> bytes:
        state = self.state()
        if state['error'] or not state['partsCount']:
            raise ValueError('Load a renderable package before capturing')
        result = self.page.evaluate("""part => {
          const view = window.__studioViewer;
          try {
            return {png: part === null ? view.capturePng(1) : view.capturePartPng(part)};
          } catch (error) {
            return {error: error instanceof Error ? error.message : String(error)};
          }
        }""", part)
        if 'error' in result:
            raise ValueError(result['error'])
        capture = result['png']
        if not capture or not capture.startswith('data:image/png;base64,'):
            raise ValueError('Studio Viewer did not render a PNG')
        return base64.b64decode(capture.partition(',')[2], validate=True)

    def close(self):
        self.page = None
        try:
            if self.browser is not None:
                self.browser.close()
        finally:
            self.browser = None
            if self.playwright is not None:
                self.playwright.stop()
                self.playwright = None
