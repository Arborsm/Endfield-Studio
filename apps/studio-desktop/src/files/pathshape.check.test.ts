import { describe, expect, it } from 'vitest';
import { decodeEffMesh } from '../viewer/effmesh';
import { parseEffSkeleton, rebuildSkeleton } from '../viewer/skeleton';

interface NodeFsModule {
  existsSync(path: string): boolean;
  readFileSync(path: string): Uint8Array<ArrayBuffer>;
  readdirSync(path: string): string[];
}

interface NodePathModule {
  join(...paths: string[]): string;
}

const nodeFsSpecifier = 'node:fs';
const nodePathSpecifier = 'node:path';
const { existsSync, readFileSync, readdirSync } = (await import(
  /* @vite-ignore */ nodeFsSpecifier
)) as NodeFsModule;
const { join } = (await import(/* @vite-ignore */ nodePathSpecifier)) as NodePathModule;

const nodeUrlSpecifier = 'node:url';
const { fileURLToPath } = (await import(/* @vite-ignore */ nodeUrlSpecifier)) as {
  fileURLToPath(url: URL): string;
};
const ROOT = fileURLToPath(new URL('../../../../data/', import.meta.url));
const OLD_DIR = join(
  ROOT,
  'work/cache/viewer/official/529c2c2e768639271d7a/chr_0025_ardelia_postmodel.eff',
);
const NEW_DIR = join(
  ROOT,
  'work/archive/experiments/diff-inproc/assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/chr_0025_ardelia_postmodel.eff',
);
const HAS_FIXTURES = existsSync(OLD_DIR) && existsSync(NEW_DIR);

function loadPackage(dir: string) {
  const meshDir = join(dir, 'meshes');
  const skelDir = join(dir, 'skeletons');
  const palettes: Array<{ bonePaths: string[]; bindposes: ArrayLike<number>[] }> = [];
  for (const file of readdirSync(meshDir)) {
    if (!file.endsWith('_lod0.mesh')) {
      continue;
    }
    const buf = readFileSync(join(meshDir, file));
    const mesh = decodeEffMesh(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
    if (mesh.bonePaths.length && mesh.bindposes.length) {
      palettes.push({ bonePaths: mesh.bonePaths, bindposes: mesh.bindposes });
    }
  }
  const rest: ReturnType<typeof parseEffSkeleton> = [];
  for (const file of readdirSync(skelDir)) {
    if (!file.endsWith('.skeleton')) {
      continue;
    }
    const buf = readFileSync(join(skelDir, file));
    rest.push(...parseEffSkeleton(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength)));
  }
  return { palettes, rest };
}

function boneMap(dir: string): Map<string, { p: number[]; q: number[] }> {
  const { palettes, rest } = loadPackage(dir);
  const rebuilt = rebuildSkeleton(palettes, rest, 'legacy-z-up');
  const out = new Map<string, { p: number[]; q: number[] }>();
  rebuilt.bones.forEach((bone, i) => {
    const path = [...rebuilt.indexByPath.entries()].find(([, v]) => v === i)?.[0] ?? bone.name;
    out.set(path, {
      p: [bone.position.x, bone.position.y, bone.position.z],
      q: [bone.quaternion.x, bone.quaternion.y, bone.quaternion.z, bone.quaternion.w],
    });
  });
  return out;
}

describe('npc vs characters package shape', () => {
  it.skipIf(!HAS_FIXTURES)('bone locals match after prefix normalisation', () => {
    const a = boneMap(OLD_DIR);
    const b = boneMap(NEW_DIR);
    const report: string[] = [];
    let mismatched = 0;
    for (const [path, v] of b) {
      const oldPath = 'chr_0025_ardelia_postmodel/' + path;
      const o = a.get(oldPath);
      if (!o) {
        report.push(`missing-in-old: ${path}`);
        mismatched++;
        continue;
      }
      const dp = Math.max(...v.p.map((x, i) => Math.abs(x - o.p[i])));
      const dq = Math.max(...v.q.map((x, i) => Math.abs(x - o.q[i])));
      if (dp > 1e-3 || dq > 1e-3) {
        mismatched++;
        if (report.length < 12) {
          const newQ = v.q.map((x) => x.toFixed(3));
          const oldQ = o.q.map((x) => x.toFixed(3));
          report.push(
            `${path} dp=${dp.toFixed(4)} dq=${dq.toFixed(4)} new.q=[${newQ}] old.q=[${oldQ}]`,
          );
        }
      }
    }
    expect(mismatched).toBe(0);
    expect(report.slice(0, 3)).toEqual([]);
  });
});
