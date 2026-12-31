"""RPC method registry: each module exposes ``register(registry)``.

Heavy method modules are registered lazily behind lightweight dispatch wrappers
so backend startup returns ``fs.roots`` / ``app.info`` without importing the
full pipeline, AI, texture optimizer, or workshop stacks up front.
"""
from __future__ import annotations

import importlib
import threading
from typing import Any, Callable

_MODULE_METHODS: dict[str, tuple[str, ...]] = {
    'ai': (
        'ai.catalog',
        'ai.collectContext',
        'ai.deepseekAccountCancelSignIn',
        'ai.deepseekAccountSignIn',
        'ai.deepseekAccountSignOut',
        'ai.deepseekAccountStatus',
        'ai.deepseekBalance',
        'ai.deleteProvider',
        'ai.diagnose',
        'ai.externalClis',
        'ai.fetchModels',
        'ai.importOmp',
        'ai.providers',
        'ai.resetUsage',
        'ai.saveProvider',
        'ai.saveRoles',
        'ai.syncModelsDev',
        'ai.testConnection',
        'ai.usage',
    ),
    'app': (
        'app.cacheSummary',
        'app.changelog',
        'app.checkUpdates',
        'app.clearCache',
        'app.downloadSelfUpdate',
        'app.info',
        'app.launcherState',
        'app.openPath',
        'app.pickDirectory',
        'app.pickFile',
        'app.pickSaveFile',
        'app.setLanguage',
        'app.shutdown',
        'fs.roots',
    ),
    'settings': (
        'settings.get',
        'settings.getDataRoot',
        'settings.set',
        'settings.setDataRoot',
        'settings.setWallpaper',
    ),
    'env': ('env.probe',),
    'deps': (
        'deps.aiRigging.downloadModel',
        'deps.aiRigging.importModel',
        'deps.aiRigging.installRuntime',
        'deps.aiRigging.remove',
        'deps.aiRigging.status',
        'deps.cancel',
        'deps.install',
        'deps.list',
        'deps.wineStatus',
    ),
    'chars': ('chars.detect', 'chars.list'),
    'efmi': (
        'efmi.convert',
        'efmi.detectDirs',
        'efmi.inspect',
        'efmi.preparePaths',
        'efmi.scan',
    ),
    'eff_lod': (
        'eff.lod.generate',
        'eff.lod.inspect',
        'eff.lod.revert',
        'eff.optimize.clearBackup',
        'eff.optimize.inspect',
        'eff.optimize.revertTextures',
        'eff.optimize.textures',
        'eff.source.generate',
    ),
    'profile': ('profile.get', 'profile.save', 'profile.validate'),
    'queue': (
        'queue.add',
        'queue.cancel',
        'queue.clear',
        'queue.ingest',
        'queue.list',
        'queue.remove',
        'queue.reorder',
        'queue.retryFailed',
        'queue.start',
        'queue.update',
    ),
    'logs': ('logs.export', 'logs.exportDiagnostic', 'logs.list', 'logs.read'),
    'jobs': ('job.cancel', 'job.clearFinished', 'job.status'),
    'library': (
        'library.activate',
        'library.archive',
        'library.batchAction',
        'library.deactivate',
        'library.delete',
        'library.drop',
        'library.efmiBatch',
        'library.getSwitches',
        'library.groups.list',
        'library.groups.save',
        'library.ignore',
        'library.import',
        'library.modDetails',
        'library.optimizeTextures',
        'library.profiles.apply',
        'library.profiles.delete',
        'library.profiles.list',
        'library.profiles.save',
        'library.purge',
        'library.reconvert',
        'library.rename',
        'library.restore',
        'library.saveSwitches',
        'library.scan',
        'library.sourceArchive.clear',
        'library.sourceArchive.remove',
        'library.sourceArchive.summary',
        'library.textureDiagnostics',
        'library.trash.list',
        'library.unignore',
        'library.updateModMeta',
    ),
    'texture_perf': ('texturePerf.compare', 'texturePerf.import'),
    'textures': (
        'textures.batch',
        'textures.check',
        'textures.detail',
        'textures.export',
        'textures.list',
        'textures.load',
        'textures.material',
        'textures.package',
        'textures.pick',
        'textures.plugin',
        'textures.preview',
        'textures.publish',
        'textures.refresh',
        'textures.release',
        'textures.save',
        'textures.search',
        'textures.sources',
        'textures.status',
        'textures.thumbnail',
        'textures.variant',
        'textures.versions',
    ),
    'viewer': (
        'viewer.clips',
        'viewer.decoClip',
        'viewer.describe',
        'viewer.faceRig',
        'viewer.fetchClip',
        'viewer.listPackages',
        'viewer.motionAsset',
        'viewer.potential',
        'viewer.savePreview',
        'viewer.saveState',
        'viewer.stage',
        'viewer.texture',
    ),
    'gamebanana': (
        'gb.categories',
        'gb.detail',
        'gb.download.cancel',
        'gb.download.clear',
        'gb.download.list',
        'gb.download.redeploy',
        'gb.download.remove',
        'gb.download.start',
        'gb.feed',
        'gb.postReplies',
        'gb.posts',
        'gb.updates',
    ),
    'ecosystem': (
        'ecosystem.bem.saveSelection',
        'ecosystem.convert',
        'ecosystem.drop',
        'ecosystem.launchGame',
        'ecosystem.list',
        'ecosystem.mods.delete',
        'ecosystem.mods.import',
        'ecosystem.mods.scan',
        'ecosystem.mods.toggle',
        'ecosystem.status',
        'ecosystem.toggleRuntime',
    ),
    'workshop': (
        'workshop.ai.run',
        'workshop.apply',
        'workshop.autorig.apply',
        'workshop.autorig.detect',
        'workshop.autorig.solve',
        'workshop.estimateGlow',
        'workshop.extractMask',
        'workshop.inspect',
        'workshop.listBackups',
        'workshop.listPresets',
        'workshop.previewDiff',
        'workshop.restoreBackup',
    ),
}

_MODULE_LOCKS: dict[str, threading.Lock] = {name: threading.Lock() for name in _MODULE_METHODS}
_LOADED_HANDLERS: dict[str, dict[str, Callable[..., Any]]] = {}


def _load_module_handlers(module_name: str) -> dict[str, Callable[..., Any]]:
    cached = _LOADED_HANDLERS.get(module_name)
    if cached is not None:
        return cached
    lock = _MODULE_LOCKS[module_name]
    with lock:
        cached = _LOADED_HANDLERS.get(module_name)
        if cached is not None:
            return cached
        module = importlib.import_module(f'studio.server.methods.{module_name}')
        loaded: dict[str, Callable[..., Any]] = {}
        module.register(loaded)
        _LOADED_HANDLERS[module_name] = loaded
        return loaded


def _make_lazy_handler(module_name: str, method_name: str) -> Callable[..., Any]:
    def lazy_handler(ctx: Any, params: Any) -> Any:
        handler = _load_module_handlers(module_name)[method_name]
        return handler(ctx, params)

    lazy_handler.__name__ = method_name.replace('.', '_')
    return lazy_handler


def build_registry() -> dict:
    registry: dict = {}
    for module_name, method_names in _MODULE_METHODS.items():
        for method_name in method_names:
            registry[method_name] = _make_lazy_handler(module_name, method_name)
    return registry
