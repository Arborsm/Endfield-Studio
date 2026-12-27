"""OS native credential storage for AI provider API keys.

Uses Python's ``keyring`` library to store secrets in the host operating
system's native credential manager:

* Windows: Windows Credential Locker (``WinVaultKeyring``)
* Linux: Secret Service / GNOME Keyring / KWallet (``SecretService`` / ``kwallet``)
* macOS: macOS Keychain (``Keychain``)

When no OS keyring daemon is available (for example headless Linux containers
or test sandboxes without D-Bus), falls back cleanly to a ``0600``-permissioned
local vault file under ``<data_root>/work/config/ai/ai-credentials.vault.json`` rather
than storing secrets in ``gui-settings.json``, and reports the active backend
explicitly to the UI.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import os
from pathlib import Path
from typing import Any

from studio.paths import data_root as default_data_root
from studio.paths import Work

__all__ = [
    'SERVICE_NAME',
    'delete_provider_secret',
    'get_provider_secret',
    'get_provider_secret_metadata',
    'is_os_keyring_locked',
    'keyring_status',
    'mask_secret',
    'migrate_legacy_plaintext_key',
    'set_provider_secret',
]

SERVICE_NAME = 'Endfield-Studio'


def _account_name(provider_id: str) -> str:
    return f'ai-provider:{str(provider_id or "").strip().lower()}'


def _vault_path(data_root: Path | None = None) -> Path:
    root = Path(data_root) if data_root is not None else default_data_root()
    return root / Work.AI_VAULT


def _meta_path(data_root: Path | None = None) -> Path:
    """Non-secret presence/mask index so UI never blocks on OS keyring unlock."""
    root = Path(data_root) if data_root is not None else default_data_root()
    return root / Work.AI_CREDENTIALS


_KEYRING_DETECT_CACHE: tuple[bool, str, str] | None = None


def _read_meta(data_root: Path | None = None) -> dict[str, dict[str, Any]]:
    path = _meta_path(data_root)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(raw, dict):
            return {
                str(k): dict(v)
                for k, v in raw.items()
                if isinstance(v, dict) and v.get('stored')
            }
    except (OSError, ValueError):
        pass
    return {}


def _write_meta(data: dict[str, dict[str, Any]], data_root: Path | None = None) -> None:
    path = _meta_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def _record_meta_entry(
    pid: str,
    *,
    masked: str,
    source: str,
    detail: str,
    data_root: Path | None = None,
) -> None:
    try:
        meta = _read_meta(data_root)
        entry = {'stored': True, 'masked': masked, 'source': source, 'detail': detail}
        if meta.get(pid) != entry:
            meta[pid] = entry
            _write_meta(meta, data_root)
    except OSError:
        pass


def _delete_meta_entry(pid: str, *, data_root: Path | None = None) -> None:
    try:
        meta = _read_meta(data_root)
        if pid in meta:
            del meta[pid]
            _write_meta(meta, data_root)
    except OSError:
        pass


def _detect_os_keyring() -> tuple[bool, str, str]:
    """Return ``(is_native, backend_class, human_label)`` (cached per process)."""
    global _KEYRING_DETECT_CACHE
    if _KEYRING_DETECT_CACHE is not None:
        return _KEYRING_DETECT_CACHE
    try:
        import keyring

        kr = keyring.get_keyring()
        cls_name = f'{type(kr).__module__}.{type(kr).__name__}'
        short = type(kr).__name__
        if (
            'fail' in cls_name.lower()
            or 'null' in cls_name.lower()
            or getattr(kr, 'priority', 0) <= 0
        ):
            _KEYRING_DETECT_CACHE = (False, cls_name, short)
            return _KEYRING_DETECT_CACHE
        if 'winvault' in cls_name.lower():
            label = 'Windows Credential Manager'
        elif 'mac' in cls_name.lower() or 'keychain' in cls_name.lower():
            label = 'macOS Keychain'
        elif 'secretservice' in cls_name.lower():
            label = 'Linux Secret Service'
        elif 'kwallet' in cls_name.lower():
            label = 'KDE KWallet'
        else:
            label = short
        _KEYRING_DETECT_CACHE = (True, cls_name, label)
        return _KEYRING_DETECT_CACHE
    except Exception:
        _KEYRING_DETECT_CACHE = (False, 'unavailable', 'Unavailable')
        return _KEYRING_DETECT_CACHE


def is_os_keyring_locked() -> bool:
    """Best-effort non-interactive check for whether Linux keyring would prompt for a password."""
    is_native, cls_name, _label = _detect_os_keyring()
    if not is_native:
        return False
    low = cls_name.lower()
    if 'secretservice' in low:
        try:
            import secretstorage

            conn = secretstorage.dbus_init()
            try:
                coll = secretstorage.get_default_collection(conn)
                return bool(coll.is_locked())
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        except Exception:
            return True
    if 'kwallet' in low:
        # KWallet prompts interactively on read if the wallet is closed; avoid probing on UI mount.
        return True
    return False


def keyring_status() -> dict[str, Any]:
    """Describe the active credential storage backend for UI display."""
    is_native, cls_name, label = _detect_os_keyring()
    return {
        'isOsNative': is_native,
        'backend': 'os-keyring' if is_native else 'local-vault-fallback',
        'backendName': label if is_native else 'Local Vault (0600)',
        'backendClass': cls_name,
        'serviceName': SERVICE_NAME,
    }


def mask_secret(secret: str) -> str:
    """Return a non-reversible masked preview of ``secret`` for UI display."""
    s = str(secret or '').strip()
    if not s:
        return ''
    if s.startswith('$'):
        return s
    if len(s) <= 8:
        return '•' * len(s)
    return f'{s[:4]}••••{s[-4:]}'


def _read_vault(data_root: Path | None = None) -> dict[str, str]:
    path = _vault_path(data_root)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}
    except (OSError, ValueError):
        pass
    return {}


def _write_vault(data: dict[str, str], data_root: Path | None = None) -> None:
    path = _vault_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _resolve_env_reference(raw: str) -> tuple[str, str]:
    """Resolve ``$ENV_VAR`` syntax if used; return ``(value, env_name_or_empty)``."""
    s = str(raw or '').strip()
    if s.startswith('$') and len(s) > 1:
        var_name = s[1:].strip('{} ')
        return os.environ.get(var_name, '').strip(), var_name
    return s, ''


def set_provider_secret(
    provider_id: str,
    secret: str,
    *,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Persist ``secret`` for ``provider_id`` in OS keyring (or 0600 fallback)."""
    pid = str(provider_id or '').strip().lower()
    if not pid:
        raise ValueError('provider_id is required')
    cleaned = str(secret or '').strip()
    if not cleaned:
        delete_provider_secret(pid, data_root=data_root)
        return {'stored': False, 'backend': keyring_status()['backend'], 'masked': ''}

    is_native, _cls, label = _detect_os_keyring()
    if is_native:
        try:
            import keyring

            keyring.set_password(SERVICE_NAME, _account_name(pid), cleaned)
            # Clean any stale fallback entry for this provider.
            vault = _read_vault(data_root)
            if pid in vault:
                del vault[pid]
                _write_vault(vault, data_root)
            masked = mask_secret(cleaned)
            _record_meta_entry(
                pid, masked=masked, source='keyring', detail=label, data_root=data_root
            )
            return {
                'stored': True,
                'backend': 'os-keyring',
                'backendName': label,
                'masked': masked,
            }
        except Exception:
            pass

    vault = _read_vault(data_root)
    vault[pid] = cleaned
    _write_vault(vault, data_root)
    masked = mask_secret(cleaned)
    _record_meta_entry(
        pid,
        masked=masked,
        source='vault',
        detail='Local Vault (0600)',
        data_root=data_root,
    )
    return {
        'stored': True,
        'backend': 'local-vault-fallback',
        'backendName': 'Local Vault (0600)',
        'masked': masked,
    }


def delete_provider_secret(
    provider_id: str,
    *,
    data_root: Path | None = None,
) -> None:
    """Remove any stored credential for ``provider_id`` from keyring and vault."""
    pid = str(provider_id or '').strip().lower()
    if not pid:
        return
    is_native, _cls, _label = _detect_os_keyring()
    if is_native:
        try:
            import keyring

            keyring.delete_password(SERVICE_NAME, _account_name(pid))
        except Exception:
            pass
    vault = _read_vault(data_root)
    if pid in vault:
        del vault[pid]
        _write_vault(vault, data_root)
    _delete_meta_entry(pid, data_root=data_root)


def get_provider_secret_metadata(
    provider_id: str,
    *,
    env_var: str = '',
    data_root: Path | None = None,
) -> tuple[bool, str, str, str]:
    """Non-blocking credential presence check: ``(has_secret, masked, source, detail)``.

    Reads only the local non-secret metadata index, local ``0600`` vault, and
    process environment variables — NEVER calls ``keyring.get_password()``, so
    rendering the Settings UI never triggers an OS keyring unlock dialog.
    """
    pid = str(provider_id or '').strip().lower()
    if pid:
        meta = _read_meta(data_root).get(pid)
        if isinstance(meta, dict) and meta.get('stored'):
            return (
                True,
                str(meta.get('masked') or '••••••••'),
                str(meta.get('source') or 'keyring'),
                str(meta.get('detail') or ''),
            )
        vault = _read_vault(data_root)
        stored_vault = vault.get(pid, '').strip()
        if stored_vault:
            val, ref_env = _resolve_env_reference(stored_vault)
            if ref_env:
                return bool(val), (ref_env if val else ''), ('env' if val else 'none'), f'ENV:{ref_env}'
            return True, mask_secret(val), 'vault', 'Local Vault (0600)'

    if env_var:
        env_val = os.environ.get(env_var, '').strip()
        if env_val:
            return True, mask_secret(env_val), 'env', f'ENV:{env_var}'

    return False, '', 'none', ''


def get_provider_secret(
    provider_id: str,
    *,
    env_var: str = '',
    raw_override: str = '',
    data_root: Path | None = None,
) -> tuple[str, str, str]:
    """Return ``(resolved_secret, source, detail)`` for ``provider_id``.

    ``source`` is one of ``'override'``, ``'keyring'``, ``'vault'``, ``'env'``,
    or ``'none'``.  When a stored value uses ``$ENV_VAR`` syntax, it is
    expanded from the process environment at read time.
    """
    if str(raw_override or '').strip():
        val, ref_env = _resolve_env_reference(raw_override)
        if ref_env:
            return val, ('env' if val else 'none'), f'ENV:{ref_env}'
        return val, 'override', ''

    pid = str(provider_id or '').strip().lower()
    if pid:
        is_native, _cls, label = _detect_os_keyring()
        if is_native:
            try:
                import keyring

                stored = keyring.get_password(SERVICE_NAME, _account_name(pid))
                if stored and stored.strip():
                    val, ref_env = _resolve_env_reference(stored)
                    if ref_env:
                        return val, ('env' if val else 'none'), f'ENV:{ref_env}'
                    _record_meta_entry(
                        pid,
                        masked=mask_secret(val),
                        source='keyring',
                        detail=label,
                        data_root=data_root,
                    )
                    return val, 'keyring', label
            except Exception:
                pass

        vault = _read_vault(data_root)
        stored_vault = vault.get(pid, '').strip()
        if stored_vault:
            val, ref_env = _resolve_env_reference(stored_vault)
            if ref_env:
                return val, ('env' if val else 'none'), f'ENV:{ref_env}'
            return val, 'vault', 'Local Vault (0600)'

    if env_var:
        env_val = os.environ.get(env_var, '').strip()
        if env_val:
            return env_val, 'env', f'ENV:{env_var}'

    return '', 'none', ''


def migrate_legacy_plaintext_key(
    settings: Mapping[str, Any] | None,
    merge_settings_fn: Callable[[dict[str, Any]], Any] | None = None,
    *,
    data_root: Path | None = None,
) -> bool:
    """Move any legacy plaintext ``ai_api_key`` out of ``gui-settings.json``."""
    if not isinstance(settings, Mapping):
        return False
    legacy_key = str(settings.get('ai_api_key') or '').strip()
    if not legacy_key:
        return False
    provider = str(settings.get('ai_provider') or 'deepseek').strip().lower() or 'deepseek'
    set_provider_secret(provider, legacy_key, data_root=data_root)
    if merge_settings_fn is not None:
        merge_settings_fn({'ai_api_key': ''})
    return True
