/** Shared toolbar strip for EFF / EFMI / BEM mod libraries: conflict indicator, exclusive-per-char toggle, and Mod Profiles. */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Input,
  Menu,
  MenuDivider,
  MenuItem,
  MenuList,
  MenuPopover,
  MenuTrigger,
  Text,
} from '@fluentui/react-components';
import { call } from '../rpc/client';
import type {
  LibraryConflicts,
  ModConflictInfo,
  ModProfileRecord,
} from '../rpc/schema';
import { SaveIcon, TrashIcon } from './Icons';
import { PillToggle } from './StudioPrimitives';

export type { LibraryConflicts, ModConflictInfo, ModProfileRecord };

const EXCLUSIVE_STORAGE_KEY = 'studio.library.exclusivePerChar';

export function useExclusivePerCharacter(): [boolean, (next: boolean) => void] {
  const [exclusive, setExclusiveState] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(EXCLUSIVE_STORAGE_KEY) === '1';
    } catch {
      return false;
    }
  });
  const setExclusive = useCallback((next: boolean) => {
    setExclusiveState(next);
    try {
      window.localStorage.setItem(EXCLUSIVE_STORAGE_KEY, next ? '1' : '0');
    } catch {
      // Ignore storage errors.
    }
  }, []);
  return [exclusive, setExclusive];
}

export function LibraryProfileBar({
  ecosystem,
  conflicts,
  exclusive,
  onChangeExclusive,
  onApplied,
  onSelectConflict,
  hideExclusive = false,
  activeModIds,
}: {
  ecosystem: 'eff' | 'efmi' | 'bem';
  conflicts?: LibraryConflicts | null;
  exclusive: boolean;
  onChangeExclusive: (next: boolean) => void;
  onApplied: (scan?: unknown) => void;
  onSelectConflict?: (conflict: ModConflictInfo) => void;
  hideExclusive?: boolean;
  activeModIds?: string[];
}) {
  const { t } = useTranslation();
  const [profiles, setProfiles] = useState<ModProfileRecord[]>([]);
  const [newName, setNewName] = useState('');
  const [busy, setBusy] = useState(false);

  const matchedProfile = useMemo(() => {
    if (!activeModIds || profiles.length === 0) return null;
    const activeSet = new Set(activeModIds.map((s) => s.toLowerCase()));
    for (const p of profiles) {
      if (p.activeMods.length !== activeSet.size) continue;
      if (p.activeMods.every((m) => activeSet.has(m.toLowerCase()))) {
        return p;
      }
    }
    return null;
  }, [activeModIds, profiles]);

  const refreshProfiles = useCallback(() => {
    call('library.profiles.list', { ecosystem })
      .then((res) => setProfiles(res.profiles ?? []))
      .catch(() => setProfiles([]));
  }, [ecosystem]);

  useEffect(() => {
    refreshProfiles();
  }, [refreshProfiles]);

  const handleSave = async () => {
    const clean = newName.trim();
    if (!clean || busy) {
      return;
    }
    setBusy(true);
    try {
      const res = await call('library.profiles.save', {
        name: clean,
        ecosystem,
      });
      setProfiles(res.profiles ?? []);
      setNewName('');
    } finally {
      setBusy(false);
    }
  };

  const handleApply = async (id: string) => {
    if (busy) {
      return;
    }
    setBusy(true);
    try {
      const res = await call('library.profiles.apply', { id, ecosystem, exclusive });
      onApplied((res as { scan?: unknown } | undefined)?.scan);
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (id: string) => {
    if (busy) {
      return;
    }
    setBusy(true);
    try {
      const res = await call('library.profiles.delete', {
        id,
        ecosystem,
      });
      setProfiles(res.profiles ?? []);
    } finally {
      setBusy(false);
    }
  };

  const conflictEntries = Object.entries(conflicts?.byCharacter ?? {}).map(([key, info]) => ({
    ...info,
    key: info.key ?? key,
  }));
  const conflictCount = conflicts?.totalConflicts ?? conflictEntries.length;

  return (
    <div className="lib-head-group">
      {conflictCount > 0 ? (
        <Menu>
          <MenuTrigger disableButtonEnhancement>
            <button
              type="button"
              className="lib-head-btn lib-head-btn-warn"
              title={conflictEntries
                .map((c) => `${c.character}: ${(c.mods ?? []).join(', ')}`)
                .join('\n')}
            >
              <span className="lib-head-dot is-warn" aria-hidden="true" />
              <span>
                {t('library.conflictCount', {
                  count: conflictCount,
                  defaultValue: `${conflictCount} 角色冲突`,
                })}
              </span>
            </button>
          </MenuTrigger>
          <MenuPopover>
            <MenuList>
              {conflictEntries.map((c) => (
                <MenuItem key={c.key} onClick={() => onSelectConflict?.(c)}>
                  <div>
                    <Text weight="semibold" size={200}>
                      {c.character}
                    </Text>
                    <div style={{ fontSize: 11, opacity: 0.72 }}>
                      {(c.mods ?? []).join(' / ')}
                    </div>
                  </div>
                </MenuItem>
              ))}
            </MenuList>
          </MenuPopover>
        </Menu>
      ) : null}

      {!hideExclusive ? (
        <div className="lib-head-chip">
          <span>{t('library.exclusivePerChar', '同角色互斥')}</span>
          <PillToggle
            checked={exclusive}
            onChange={onChangeExclusive}
            label={t('library.exclusivePerChar', '同角色互斥')}
          />
        </div>
      ) : null}

      <Menu>
        <MenuTrigger disableButtonEnhancement>
          <button
            type="button"
            className={`lib-head-btn lib-profile-btn ${matchedProfile ? 'is-matched' : ''}`}
            disabled={busy}
            title={
              matchedProfile
                ? `${t('library.profiles', '方案预设')}：${matchedProfile.name}`
                : t('library.profiles', '方案预设')
            }
          >
            {matchedProfile ? (
              <span className="lib-head-dot is-ok" aria-hidden="true" />
            ) : null}
            <span className="lib-profile-label">
              {matchedProfile
                ? matchedProfile.name
                : t('library.profiles', '方案预设')}
            </span>
            {!matchedProfile && profiles.length > 0 ? (
              <span className="lib-head-badge">{profiles.length}</span>
            ) : null}
            <svg
              width="10"
              height="10"
              viewBox="0 0 12 12"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              aria-hidden="true"
              style={{ opacity: 0.65, flexShrink: 0 }}
            >
              <path d="M3 4.5l3 3 3-3" />
            </svg>
          </button>
        </MenuTrigger>
        <MenuPopover>
          <div
            style={{
              padding: '6px 8px',
              display: 'flex',
              gap: 6,
              alignItems: 'center',
              minWidth: 230,
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <Input
              size="small"
              style={{ flex: 1 }}
              value={newName}
              onChange={(_ev, d) => setNewName(d.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  void handleSave();
                }
              }}
              placeholder={t('library.profilePlaceholder', '保存当前启用为方案…')}
            />
            <Button
              size="small"
              appearance="primary"
              icon={<SaveIcon size={12} />}
              disabled={!newName.trim() || busy}
              onClick={() => void handleSave()}
            />
          </div>
          {profiles.length > 0 ? <MenuDivider /> : null}
          <MenuList>
            {profiles.length === 0 ? (
              <MenuItem disabled>{t('library.noProfiles', '暂无已保存方案')}</MenuItem>
            ) : (
              profiles.map((p) => (
                <MenuItem key={p.id} onClick={() => void handleApply(p.id)}>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 10,
                      width: '100%',
                    }}
                  >
                    <span>
                      {p.name} <small style={{ opacity: 0.65 }}>({p.activeMods.length})</small>
                    </span>
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={<TrashIcon size={12} />}
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleDelete(p.id);
                      }}
                    />
                  </div>
                </MenuItem>
              ))
            )}
          </MenuList>
        </MenuPopover>
      </Menu>
    </div>
  );
}
