import { describe, it, expect } from 'vitest';
import { PreviewPlayer } from './previewPlayer';

const ok = async () => {};

describe('texture timeline', () => {
  it.each([1, 2, 12, 100])('shuffles %i items without boundary repeats', async (count) => {
    const player = new PreviewPlayer(count, true);
    let last = -1;
    for (let round = 0; round < 4; round++) {
      const seen = new Set<number>();
      for (let i = 0; i < count; i++) {
        const item = await player.advance(ok);
        if (count > 1) expect(item).not.toBe(last);
        seen.add(item);
        last = item;
      }
      expect(seen.size).toBe(count);
    }
  });
  it('rejects the entire row before changing history', async () => {
    const player = new PreviewPlayer(4, false);
    const load = async (i: number) => {
      if (i === 1) throw Error('broken banner');
    };
    expect(await player.advance(load)).toBe(0);
    expect(await player.advance(load)).toBe(2);
    expect(player.failures.get(1)).toContain('broken banner');
    expect(await player.advance(load, true)).toBe(0);
    expect(await player.advance(load)).toBe(2);
  });
  it('keeps actual shuffle history and only commits after loading', async () => {
    const player = new PreviewPlayer(12, true);
    const first = await player.advance(ok);
    let ready!: () => void;
    const loading = player.advance(
      () =>
        new Promise<void>((resolve) => {
          ready = resolve;
        }),
    );
    expect(player.current).toBe(first);
    ready();
    const second = await loading;
    expect(second).not.toBe(first);
    expect(await player.advance(ok, true)).toBe(first);
    expect(await player.advance(ok)).toBe(second);
  });
  it.each([true, false])(
    'terminates after a single invalid round (shuffle %s)',
    async (shuffle) => {
      const player = new PreviewPlayer(12, shuffle);
      const seen: number[] = [];
      expect(
        await player.advance(async (row) => {
          seen.push(row);
          throw Error('bad');
        }),
      ).toBe(-1);
      expect(seen.length).toBe(12);
      expect(new Set(seen).size).toBe(12);
      expect(player.canGoBack).toBe(false);
    },
  );
});
