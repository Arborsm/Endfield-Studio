import { describe, expect, it } from 'vitest';
import type { ChangelogEntry } from '../../rpc/schema';
import {
  buildSimulatedPostUpdatePrompt,
  compareVersions,
  normalizeVersion,
  selectUpdatedChangelogSections,
} from './postUpdateChangelog';

const SAMPLE: ChangelogEntry[] = [
  { version: '1.7.0', date: '2026-12-27', body: '- v1.7.0 notes' },
  { version: '1.6.2', date: '2026-12-26', body: '- v1.6.2 notes' },
  { version: '1.6.1', date: '2026-12-26', body: '- v1.6.1 notes' },
  { version: '1.6.0', date: '2026-12-26', body: '- v1.6.0 notes' },
  { version: '1.5.0', date: '2026-12-20', body: '- v1.5.0 notes' },
];

describe('postUpdateChangelog', () => {
  it('normalizes and compares semver strings', () => {
    expect(normalizeVersion('v1.7.0')).toBe('1.7.0');
    expect(normalizeVersion('[1.6.2]')).toBe('1.6.2');
    expect(compareVersions('1.7.0', '1.6.2')).toBe(1);
    expect(compareVersions('1.6.2', 'v1.6.2')).toBe(0);
    expect(compareVersions('1.6.1', '1.6.10')).toBe(-1);
  });

  it('collects every intermediate version between previous and current newest-first', () => {
    const out = selectUpdatedChangelogSections(SAMPLE, '1.6.0', '1.7.0');
    expect(out.map((s) => s.version)).toEqual(['1.7.0', '1.6.2', '1.6.1']);
  });

  it('returns empty when version did not advance or downgraded', () => {
    expect(selectUpdatedChangelogSections(SAMPLE, '1.7.0', '1.7.0')).toEqual([]);
    expect(selectUpdatedChangelogSections(SAMPLE, '1.7.0', '1.6.2')).toEqual([]);
    expect(selectUpdatedChangelogSections(SAMPLE, '', '1.7.0')).toEqual([]);
  });

  it('builds a multi-version preview payload for Shift+click testing', () => {
    const preview = buildSimulatedPostUpdatePrompt(SAMPLE, '1.7.0', 3);
    expect(preview).not.toBeNull();
    expect(preview?.isPreview).toBe(true);
    expect(preview?.currentVersion).toBe('1.7.0');
    expect(preview?.previousVersion).toBe('1.6.0');
    expect(preview?.sections.map((s) => s.version)).toEqual(['1.7.0', '1.6.2', '1.6.1']);
  });

  it('handles small changelogs gracefully in preview mode', () => {
    const preview = buildSimulatedPostUpdatePrompt(SAMPLE.slice(0, 1), '1.7.0', 3);
    expect(preview).not.toBeNull();
    expect(preview?.sections.map((s) => s.version)).toEqual(['1.7.0']);
    expect(preview?.previousVersion).toBe('1.7.0');
  });
});
