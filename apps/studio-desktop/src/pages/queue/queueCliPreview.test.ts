import { describe, expect, it } from 'vitest';
import type { QueueItemRecord } from '../../rpc/schema';
import { buildCliPreview, countItemOverrides } from './QueueItemConfigPane';

const BASE: QueueItemRecord = {
  queueId: 'q1',
  name: 'mod',
  modDir: 'D:/mods/mod',
  status: 'pending',
};

describe('Queue export options', () => {
  it('only passes --force-out when the option is on', () => {
    expect(buildCliPreview({ ...BASE, forceOut: true }, 'eff')).toContain('--force-out');
    expect(buildCliPreview(BASE, 'eff')).not.toContain('--force-out');
    expect(buildCliPreview({ ...BASE, forceOut: false }, 'eff')).not.toContain('--force-out');
  });

  it('counts forceOut as a customization', () => {
    expect(countItemOverrides({ ...BASE, forceOut: true })).toBe(countItemOverrides(BASE) + 1);
  });

  it('keeps the default smart/auto texture policy silent and emits explicit overrides', () => {
    const defaults = buildCliPreview({ ...BASE, textureTier: 'smart', textureMipPolicy: 'auto' }, 'eff');
    expect(defaults).toContain('--optimize-textures');
    expect(defaults).not.toContain('--texture-tier');
    expect(defaults).not.toContain('--texture-mips');
    expect(buildCliPreview({ ...BASE, textureTier: '2k' }, 'eff')).toContain('--texture-tier 2k');
    expect(buildCliPreview({ ...BASE, textureMipPolicy: 'full' }, 'eff')).toContain('--texture-mips full');
    expect(buildCliPreview({ ...BASE, textureMipPolicy: 'keep' }, 'eff')).toContain('--texture-mips keep');
    expect(countItemOverrides({ ...BASE, textureMipPolicy: 'keep' })).toBe(countItemOverrides(BASE) + 1);
    expect(countItemOverrides({ ...BASE, textureTier: 'smart', textureMipPolicy: 'auto' })).toBe(countItemOverrides(BASE));
  });

  it('maps the appearance panel option to the CLI preview', () => {
    expect(buildCliPreview({ ...BASE, generateStudioPanel: false }, 'eff')).toContain('--no-studio-panel');
    expect(buildCliPreview({ ...BASE, generateStudioPanel: true }, 'eff')).not.toContain('--no-studio-panel');
    expect(countItemOverrides({ ...BASE, generateStudioPanel: false }, 'eff')).toBe(countItemOverrides(BASE, 'eff') + 1);
    expect(buildCliPreview({ ...BASE, generateStudioPanel: false }, 'bem')).toBe(buildCliPreview(BASE, 'bem'));
    expect(countItemOverrides({ ...BASE, generateStudioPanel: false }, 'bem')).toBe(countItemOverrides(BASE, 'bem'));
  });

  it('maps the material highlight policy to the CLI preview only when overridden', () => {
    expect(buildCliPreview({ ...BASE, materialHighlightPolicy: 'auto' }, 'eff')).not.toContain(
      '--material-highlight-policy',
    );
    expect(buildCliPreview({ ...BASE, materialHighlightPolicy: 'neutral' }, 'eff')).toContain(
      '--material-highlight-policy neutral',
    );
    expect(buildCliPreview({ ...BASE, materialHighlightPolicy: 'fabric' }, 'eff')).toContain(
      '--material-highlight-policy fabric',
    );
    expect(countItemOverrides({ ...BASE, materialHighlightPolicy: 'neutral' }, 'eff')).toBe(
      countItemOverrides(BASE, 'eff') + 1,
    );
    expect(countItemOverrides({ ...BASE, materialHighlightPolicy: 'neutral' }, 'bem')).toBe(
      countItemOverrides(BASE, 'bem'),
    );
  });

  it('maps cutout mode and cutout max dim options to the CLI preview', () => {
    expect(buildCliPreview({ ...BASE, cutoutMode: 'geometry' }, 'eff')).toContain('--cutout-mode geometry');
    expect(buildCliPreview({ ...BASE, cutoutMode: 'auto' }, 'eff')).not.toContain('--cutout-mode');
    expect(buildCliPreview({ ...BASE, cutoutMaxDim: 2048 }, 'eff')).toContain('--cutout-max-dim 2048');
    expect(buildCliPreview({ ...BASE, cutoutMaxDim: -1 }, 'eff')).toContain('--cutout-max-dim -1');
    expect(buildCliPreview({ ...BASE, cutoutMaxDim: 0 }, 'eff')).not.toContain('--cutout-max-dim');
    expect(countItemOverrides({ ...BASE, cutoutMode: 'geometry', cutoutMaxDim: 2048 }, 'eff')).toBe(
      countItemOverrides(BASE, 'eff') + 2,
    );
    expect(countItemOverrides({ ...BASE, cutoutMode: 'geometry', cutoutMaxDim: 2048 }, 'bem')).toBe(
      countItemOverrides(BASE, 'bem'),
    );
  });
});
