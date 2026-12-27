/**
 * Version comparison and section filtering helpers for the post-update
 * "What's New" changelog dialog.
 */
import type { ChangelogEntry } from '../../rpc/schema';

export interface PostUpdatePrompt {
  previousVersion: string;
  currentVersion: string;
  sections: ChangelogEntry[];
  isPreview?: boolean;
}

export function normalizeVersion(raw: string): string {
  let value = String(raw || '').trim();
  if (value.startsWith('[') && value.endsWith(']')) {
    value = value.slice(1, -1).trim();
  }
  if (/^v\d/i.test(value)) {
    value = value.slice(1);
  }
  return value.trim();
}

export function parseVersionTuple(raw: string): number[] {
  const norm = normalizeVersion(raw);
  const matches = norm.match(/\d+/g);
  return matches && matches.length > 0 ? matches.map((n) => Number.parseInt(n, 10)) : [0];
}

export function compareVersions(a: string, b: string): number {
  const ta = parseVersionTuple(a);
  const tb = parseVersionTuple(b);
  const len = Math.max(ta.length, tb.length);
  for (let i = 0; i < len; i += 1) {
    const va = ta[i] ?? 0;
    const vb = tb[i] ?? 0;
    if (va !== vb) {
      return va > vb ? 1 : -1;
    }
  }
  return 0;
}

/**
 * Select all CHANGELOG sections strictly newer than ``previousVersion`` and up
 * to ``currentVersion``, ordered newest-first.
 */
export function selectUpdatedChangelogSections(
  sections: ChangelogEntry[],
  previousVersion: string,
  currentVersion: string,
): ChangelogEntry[] {
  const curNorm = normalizeVersion(currentVersion);
  const prevNorm = normalizeVersion(previousVersion);
  if (!curNorm || !prevNorm || compareVersions(curNorm, prevNorm) <= 0) {
    return [];
  }

  const clean = sections.filter((s) => {
    const v = normalizeVersion(s.version).toLowerCase();
    return Boolean(v) && v !== 'unreleased' && v !== '未发布' && Boolean(s.body?.trim());
  });

  const between = clean
    .filter(
      (s) =>
        compareVersions(s.version, prevNorm) > 0 &&
        compareVersions(s.version, curNorm) <= 0,
    )
    .sort((a, b) => compareVersions(b.version, a.version));

  if (between.length > 0) {
    return between;
  }

  // Fallback when CHANGELOG.md only carries the current release entry.
  return clean.filter((s) => normalizeVersion(s.version).toLowerCase() === curNorm.toLowerCase());
}

/**
 * Build a multi-version preview payload for Shift+click manual testing in Settings.
 */
export function buildSimulatedPostUpdatePrompt(
  sections: ChangelogEntry[],
  currentVersion: string,
  maxVersions = 3,
): PostUpdatePrompt | null {
  const clean = sections
    .filter((s) => {
      const v = normalizeVersion(s.version).toLowerCase();
      return Boolean(v) && v !== 'unreleased' && v !== '未发布' && Boolean(s.body?.trim());
    })
    .sort((a, b) => compareVersions(b.version, a.version));

  if (clean.length === 0) {
    return null;
  }

  const curNorm = normalizeVersion(currentVersion) || normalizeVersion(clean[0].version);
  const eligible = clean.filter((s) => compareVersions(s.version, curNorm) <= 0);
  const pool = eligible.length > 0 ? eligible : clean;
  const count = Math.max(1, Math.min(maxVersions, pool.length));
  const shown = pool.slice(0, count);
  const baseline = pool[count]?.version ?? shown[shown.length - 1].version;

  return {
    previousVersion: normalizeVersion(baseline),
    currentVersion: normalizeVersion(shown[0].version) || curNorm,
    sections: shown,
    isPreview: true,
  };
}
