import { describe, expect, it } from 'vitest';
import {
  isLossyTextureTier,
  mipPolicyFromGenerateMips,
  normalizeTextureMipPolicy,
  normalizeTextureTier,
  textureSkipReasonKey,
  textureTierCapDim,
  textureTierIsDisabled,
} from './texturePolicy';

describe('texture policy contract', () => {
  it('defaults to smart and migrates legacy tier ids', () => {
    expect(normalizeTextureTier(undefined)).toBe('smart');
    expect(normalizeTextureTier('lossless')).toBe('strict');
    expect(normalizeTextureTier('tight4k')).toBe('4k');
    expect(normalizeTextureTier('bogus')).toBe('smart');
  });

  it('only treats resolution caps as lossy and keeps original write-free', () => {
    expect(isLossyTextureTier('smart')).toBe(false);
    expect(isLossyTextureTier('strict')).toBe(false);
    expect(isLossyTextureTier('original')).toBe(false);
    expect(isLossyTextureTier('4k')).toBe(true);
    expect(isLossyTextureTier('2k')).toBe(true);
    expect(isLossyTextureTier('1k')).toBe(true);
    expect(textureTierCapDim('smart')).toBeUndefined();
    expect(textureTierCapDim('4k')).toBe(4096);
    expect(textureTierCapDim('2k')).toBe(2048);
    expect(textureTierCapDim('1k')).toBe(1024);
    expect(textureTierIsDisabled('original')).toBe(true);
  });

  it('defaults mip policy to auto and maps the legacy toggle explicitly', () => {
    expect(normalizeTextureMipPolicy(undefined)).toBe('auto');
    expect(normalizeTextureMipPolicy('keep')).toBe('keep');
    expect(normalizeTextureMipPolicy('nope')).toBe('auto');
    expect(mipPolicyFromGenerateMips(true)).toBe('full');
    expect(mipPolicyFromGenerateMips(false)).toBe('keep');
    expect(mipPolicyFromGenerateMips(undefined)).toBe('auto');
  });

  it('localizes catalogued skip reasons and falls back for unknown graph codes', () => {
    expect(textureSkipReasonKey('uv-wrap')).toBe('library.texdiag.skip.uv-wrap');
    expect(textureSkipReasonKey('UV-WRAP')).toBe('library.texdiag.skip.uv-wrap');
    expect(textureSkipReasonKey('unsafe_texture_path')).toBe(
      'library.texdiag.skip.unsafe_texture_path',
    );
    expect(textureSkipReasonKey('incomplete_uv_closure')).toBe(
      'library.texdiag.skip.incomplete_uv_closure',
    );
    expect(textureSkipReasonKey('graph:cycle-7')).toBe('library.texdiag.skip.other');
  });
});
