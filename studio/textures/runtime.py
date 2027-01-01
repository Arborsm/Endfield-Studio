"""Optional standalone UI texture plugin installation, ownership and local refresh protocol."""
from hashlib import file_digest, sha256
import json
import os
import re
import shutil
import subprocess
import time
from uuid import uuid4

from studio.textures.packages import write_json
from studio.textures.manifest import child, identifier

DLL = 'eff_ui_textures.dll'
HOST = 'eff.dll'


def digest(path):
    if not path.is_file():
        return ''
    with path.open('rb') as file:
        return file_digest(file, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text('utf-8-sig')) if path.is_file() else {}


def running():
    if os.name != 'nt':
        return False
    output = subprocess.check_output(['tasklist.exe', '/FI', 'IMAGENAME eq Endfield.exe', '/NH'],
                                     creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
    return b'endfield.exe' in output.lower()


def recover(plugin):
    """Replay rollback after interruption. Never overwrite a later external edit."""
    state = child(plugin, 'ui_texture_state')
    journal = child(state, 'pending.json')
    transaction = read(journal)
    for entry in transaction['files'].values():
        if not (re.fullmatch(r'[0-9a-f]{32}\.bak', entry['backup']) and
                re.fullmatch(r'[0-9a-f]{32}\.new', entry['stage'])):
            raise ValueError('Invalid installation journal')
    record = child(state, 'installation.json')
    if read(record) not in (transaction['before'], transaction['after']):
        raise ValueError('安装记录已被修改，请检查 ' + str(state))
    for key, entry in reversed(transaction['files'].items()):
        if key not in (DLL, HOST):
            raise ValueError('Invalid installation journal')
        path = child(plugin, key)
        old = child(state, entry['backup'])
        current = digest(path)
        if current == entry['before']:
            continue
        if current and current != entry['after']:
            raise ValueError('文件已被其他程序修改：' + str(path))
        if entry['before']:
            if digest(old) != entry['before']:
                raise ValueError('Invalid rollback copy: ' + key)
            old.replace(path)
        else:
            path.unlink(missing_ok=True)
    if read(record) != transaction['before']:
        write_json(record, transaction['before'])
    journal.unlink()
    _cleanup(state, transaction, False)


def _cleanup(state, transaction, committed):
    for key, entry in transaction['files'].items():
        for name in (entry['stage'], entry['backup']):
            if committed and name == transaction['after'].get(key+'Backup'):
                continue
            try:
                child(state, name).unlink(missing_ok=True)
            except OSError:
                pass  # A locked leftover must not invalidate a completed transaction.


def _is_standalone_manifest(manifest):
    return manifest.get('mode') == 'standalone' or (bool(manifest.get(DLL)) and not manifest.get(HOST))


def change(plugin, bundle, remove, confirmed=False):
    del confirmed
    state = child(plugin, 'ui_texture_state')
    state.mkdir(exist_ok=True)
    journal = child(state, 'pending.json')
    if journal.exists():
        raise ValueError('请先恢复中断的安装')
    record = child(state, 'installation.json')
    owned = read(record)
    after = {} if remove else owned.copy()
    changes = {}
    files = {}
    transaction = dict(before=owned, after=after, files=files)
    if not remove:
        manifest = read(bundle/'version.json')
        if not manifest.get('version') or not _is_standalone_manifest(manifest):
            raise ValueError('Invalid bundled texture plugin manifest')
        after['version'] = manifest['version']
        # Clear any legacy v1.0.0 host-bridge tracking once migrated to standalone mode.
        for legacy_key in (HOST, HOST+'Backup', HOST+'Original'):
            after.pop(legacy_key, None)

    legacy_host_backup_to_remove = None

    def _queue_legacy_host_restore():
        nonlocal legacy_host_backup_to_remove
        path = child(plugin, HOST)
        current = digest(path)
        if not current or current != owned.get(HOST):
            return
        if remove and any(p.name.lower() not in (DLL, HOST, 'eff_mod_switcher.dll') for p in plugin.glob('*.dll')):
            return
        original = owned.get(HOST+'Backup')
        if not original:
            return
        src = child(state, original)
        target = owned.get(HOST+'Original') or ''
        if not target or digest(src) != target:
            raise ValueError('Invalid backup: ' + HOST)
        changes[path] = src
        files[HOST] = dict(before=current, after=target, backup=uuid4().hex+'.bak', stage=uuid4().hex+'.new')
        legacy_host_backup_to_remove = src

    if remove:
        dll_path = child(plugin, DLL)
        current_dll = digest(dll_path)
        if current_dll and current_dll == owned.get(DLL):
            changes[dll_path] = None
            files[DLL] = dict(before=current_dll, after='', backup=uuid4().hex+'.bak', stage=uuid4().hex+'.new')
        if not (plugin/DLL).exists() or (plugin/DLL) in changes:
            _queue_legacy_host_restore()
    else:
        # If upgrading from a legacy v1.0.0 host-bridge installation whose bridged eff.dll
        # is still deployed, automatically restore the user's original eff.dll backup.
        _queue_legacy_host_restore()
        dll_path = child(plugin, DLL)
        current_dll = digest(dll_path)
        src = bundle/DLL
        target = digest(src)
        if not target or target != manifest.get(DLL):
            raise ValueError('Invalid bundled file: ' + DLL)
        if current_dll != target:
            changes[dll_path] = src
            files[DLL] = dict(before=current_dll, after=target, backup=uuid4().hex+'.bak', stage=uuid4().hex+'.new')
        after[DLL] = target

    write_json(journal, transaction)
    try:
        for path, src in changes.items():
            entry = files[path.name]
            stage = state/entry['stage']
            if src:
                shutil.copy2(src, stage)
                if digest(stage) != entry['after']:
                    raise ValueError('Invalid staged file: ' + path.name)
            if digest(path) != entry['before']:
                raise ValueError('安装期间文件已变化：' + str(path))
            if entry['before']:
                path.rename(state/entry['backup'])
            if src:
                stage.rename(path)
        write_json(record, after)
        journal.unlink()
    except BaseException:
        recover(plugin)
        raise
    _cleanup(state, transaction, True)
    if legacy_host_backup_to_remove is not None:
        try:
            legacy_host_backup_to_remove.unlink(missing_ok=True)
        except OSError:
            pass


def runtime(ctx, plugin, action, p):
    bundle = ctx.resource_root/'plugins/eff-ui-textures/bin'
    manifest = read(bundle/'version.json')
    status = dict(state='unconfigured', bundled=manifest.get('version', ''), game=str(plugin or ''))
    if not plugin:
        if action != 'status':
            raise ValueError('Select a game directory')
        return status
    state = child(plugin, 'ui_texture_state')
    heartbeat = state/'heartbeat.json'
    live = read(heartbeat) if heartbeat.exists() and 0 <= time.time()-heartbeat.stat().st_mtime < 5 else {}
    busy = bool(live) or running()
    owned = read(state/'installation.json')
    tag = read(plugin/'.eff-runtime-version.json').get('tag', '')
    host = digest(plugin/HOST)
    dll = digest(plugin/DLL)
    # Standalone mode never replaces eff.dll and works with any installed EFF runtime.
    compatible = bool(host)
    legacy_bridge_active = bool(owned.get(HOST) and host and host == owned.get(HOST))
    pending = digest(child(state, 'pending.json'))
    snapshot = [str(plugin.resolve()), manifest, tag, host, dll, owned, pending]
    preview = sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    status.update(
        busy=busy,
        preview=preview,
        replaceHost=False,
        managed=bool(owned),
        tag=tag,
        installed=(owned.get('version', '') if dll and dll == owned.get(DLL)
                   else manifest.get('version', '') if dll and dll == manifest.get(DLL) else ''),
    )
    if pending:
        code = 'interrupted'
    elif not compatible:
        code = 'incompatible'
    elif not dll and not owned:
        code = 'missing'
    elif not dll or dll not in (owned.get(DLL), manifest.get(DLL)):
        code = 'broken'
    elif (manifest and dll != manifest.get(DLL)) or legacy_bridge_active:
        code = 'update'
    else:
        code = 'connected' if live else 'disconnected' if busy else 'offline'
    status.update(state=code, live=live)
    if action == 'plugin':
        if busy:
            raise ValueError('请退出游戏后安装或更新')
        if p.get('preview') != preview:
            raise ValueError('游戏目录或插件文件已变化，请重新检测后确认')
        if p.get('recover') and pending:
            recover(plugin)
            return runtime(ctx, plugin, 'status', {})
        if not compatible and not p.get('remove'):
            raise ValueError('请先安装 EFF 运行时框架')
        change(plugin, bundle, p.get('remove'), p.get('confirmHost'))
        return runtime(ctx, plugin, 'status', {})
    if action == 'refresh':
        if not live.get('instance'):
            return dict(result='unconfirmed')
        request = dict(requestId=uuid4().hex, instance=live['instance'], id=identifier(p['id']),
                       revision=identifier(p['revision']))
        if p.get('disabled'):
            request['operation'] = 'disable'
        write_json(state/'request.json', request)
        for _ in range(30):
            time.sleep(.1)
            reply = read(state/'reply.json')
            if not all(reply.get(k) == v for k, v in request.items()):
                continue
            if reply.get('operation', '') != request.get('operation', ''):
                continue
            terminal = ('disabled', 'stale', 'failed') if p.get('disabled') else (
                'applied', 'partial', 'skipped', 'waiting', 'failed', 'conflict', 'stale')
            if reply.get('result') in terminal:
                if read(heartbeat).get('instance') != request['instance'] or read(state/'request.json') != request:
                    return dict(result='unconfirmed')
                return reply
        return dict(result='unconfirmed')
    return status
