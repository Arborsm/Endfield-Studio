import { describe, expect, it } from 'vitest';
import type { QueueItemRecord } from '../../rpc/schema';
import { buildCliPreview, countItemOverrides } from './QueueItemConfigPane';

const BASE: QueueItemRecord = {
  queueId: 'q1',
  name: 'mod',
  modDir: 'D:/mods/mod',
  status: 'pending',
};

describe('buildCliPreview forceOut', () => {
  it('only passes --force-out when the option is on', () => {
    expect(buildCliPreview({ ...BASE, forceOut: true }, 'eff')).toContain('--force-out');
    expect(buildCliPreview(BASE, 'eff')).not.toContain('--force-out');
    expect(buildCliPreview({ ...BASE, forceOut: false }, 'eff')).not.toContain('--force-out');
  });

  it('counts forceOut as a customization', () => {
    expect(countItemOverrides({ ...BASE, forceOut: true })).toBe(countItemOverrides(BASE) + 1);
  });
});
