import type { DownloadRecord } from '../../stores/downloadStore';
import type { LibraryItem } from './libraryTypes';

export interface ModInfo {
  key: string;
  name: string;
  url: string;
  cover?: string;
}

type Entry = Pick<LibraryItem, 'ecosystem' | 'path' | 'id'>;

function normalize(path: string) {
  const key = path.replaceAll('\\', '/').replace(/\/+$/, '');
  return /^(?:[a-z]:\/|\/\/)/i.test(key) ? key.toLowerCase() : key;
}

// EFF moves a folder when archived. EFMI toggles its DISABLED prefix.
function logicalPath(path: string, eco: Entry['ecosystem']) {
  if (eco === 'eff') return path.replace(/\/(?:mods|mod_library)\/([^/]+)$/i, '/$1');
  if (eco === 'efmi') return path.replace(/\/disabled[\s_-]*([^/]+)$/i, '/$1');
  return path;
}

export function infoKey(item: Entry) {
  return item.ecosystem + ':' + normalize(item.path || item.id);
}

function groupKey(key: string) {
  const i = key.indexOf(':');
  const eco = key.slice(0, i) as Entry['ecosystem'];
  return eco + ':' + logicalPath(key.slice(i + 1), eco);
}

/** Stable logical key used for custom group membership (survives archive/activate moves). */
export function modLogicalKey(item: Entry) {
  return groupKey(infoKey(item));
}

// Prefer an exact location. Only follow a move when both sides are unique.
export function withModInfo(items: LibraryItem[], infos: ModInfo[]) {
  const exact = new Map(infos.map(info => [info.key, info]));
  const groups = new Map<string, ModInfo | undefined>();
  for (const info of infos) {
    const key = groupKey(info.key);
    groups.set(key, groups.has(key) ? undefined : info);
  }
  const counts = new Map<string, number>();
  for (const item of items) {
    const key = groupKey(infoKey(item));
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return items.map(item => {
    const key = infoKey(item);
    const group = groupKey(key);
    const unique = counts.get(group) === 1;
    const info = exact.get(key) ?? (unique ? groups.get(group) : undefined);
    return { ...item, info, name: info?.name ?? item.name, ambiguousPath: !unique };
  });
}

export function downloadUrl(item: Entry & { ambiguousPath?: boolean }, records: Pick<DownloadRecord, 'modId' | 'outcome'>[]) {
  const ids = new Set<number>();
  const target = normalize(item.path);
  if (!target) return '';
  const match = (path: string) => item.ambiguousPath
    ? normalize(path) === target
    : logicalPath(normalize(path), item.ecosystem) === logicalPath(target, item.ecosystem);
  for (const { modId, outcome } of records) {
    if (!modId || outcome?.ecosystem !== item.ecosystem) continue;
    const converted = (outcome.converted ?? []).flatMap(row =>
      row && typeof row === 'object' && 'imported' in row && Array.isArray(row.imported)
        ? row.imported : [],
    );
    for (const entry of [...(outcome.imported ?? []), ...converted]) {
      const path = typeof entry === 'object' && entry && 'path' in entry ? entry.path : entry;
      if (typeof path === 'string' && match(path)) ids.add(modId);
    }
  }
  return ids.size === 1 ? 'https://gamebanana.com/mods/' + [...ids][0] : '';
}

export function modInfoStore(): Promise<ModInfo[]>;
export function modInfoStore(change: ModInfo | string, previousKey?: string): Promise<void>;
export function modInfoStore(change?: ModInfo | string, previousKey?: string): Promise<ModInfo[] | void> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('studio-library-info', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('mods', { keyPath: 'key' });
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction('mods', change ? 'readwrite' : 'readonly');
      const store = tx.objectStore('mods');
      if (typeof change === 'string') store.delete(change);
      else if (change) {
        if (previousKey && previousKey !== change.key) store.delete(previousKey);
        store.put(change);
      }
      const rows = change ? undefined : store.getAll();
      tx.oncomplete = () => resolve(rows?.result);
      tx.onabort = () => reject(tx.error);
      db.close();
    };
  });
}
