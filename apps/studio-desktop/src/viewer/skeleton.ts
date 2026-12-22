/**
 * Skeleton reconstruction from EFFMESH bone palettes.
 *
 * Facts verified against Lino author snapshots (2026-03):
 * - `bindposes` are INVERSE bind matrices in the game coordinate system,
 *   stored row-major for the row-vector convention `v' = v * M`
 *   (translation lives in the last ROW, DirectX style). Verified: inverting
 *   the Bip001_Head palette entry places the bone at z=1.47m in the z-up
 *   game frame — the anatomically correct head height — while reading the
 *   raw matrix as forward places it at x=1.47, which is impossible.
 * - `bone_paths` are `/`-separated hierarchy paths; parent path is the path
 *   minus its last segment. Several palette entries may share one bone only
 *   in theory — in practice paths are unique per mesh.
 * - Multiple meshes in one package reference the same shared skeleton; the
 *   viewer rebuilds one skeleton per package and maps each mesh's palette
 *   onto it by path.
 *
 * Coordinate conversion matches coords.ts: positions map as (x,y,z) ->
 * (-x, z, -y). For matrices this is the change of basis M' = C * M * C^-1
 * with C orthonormal (det -1, hence the winding reversal already applied to
 * geometry). Because the source matrices are row-vector, converting to
 * three.js column-vector storage also requires a transpose.
 */
import * as THREE from 'three';
import type { MeshConversionMode } from './coords';

// Change-of-basis matrix for the verified mesh conversion (x,y,z) -> (-x,y,z).
// Official EFFMESH vertex arrays and inverse binds match Warfarin GLB exactly
// after this mirror-X handedness conversion; the older Z-up permutation was an
// incorrect inference from intermediate export data.
const C = new THREE.Matrix4().set(
  -1, 0, 0, 0,
  0, 1, 0, 0,
  0, 0, 1, 0,
  0, 0, 0, 1,
);
const C_INV = C.clone().invert();

// Unity world/object transforms are already Y-up; only handedness changes
// when moving them into three.js. Do not reuse C here: C includes the extra
// Y/Z permutation required by serialized mesh buffers. Verified against the
// official Ardelia postmodel: mirror-X rest worlds agree with skinned inverse
// binds to ~0.05 mm mean error.
const UNITY_TO_VIEWER = new THREE.Matrix4().set(
  -1, 0, 0, 0,
  0, 1, 0, 0,
  0, 0, 1, 0,
  0, 0, 0, 1,
);
const UNITY_TO_VIEWER_INV = UNITY_TO_VIEWER.clone().invert();

/** Convert one row-vector game-space inverse-bind matrix (16 floats,
 * row-major) into a three.js column-vector Matrix4 in converted space.
 * The same change-of-basis applies to inverse binds: v_bone = M*v_world in
 * game space becomes C*M*C^-1 in viewer space. */
export function convertBindMatrix(rowMajor16: ArrayLike<number>, mode: MeshConversionMode = 'legacy-z-up'): THREE.Matrix4 {
  // The source array is row-major for a row-vector matrix (translation in
  // the last row). Reinterpreting the same flat array as column-major
  // storage IS the transpose into the column-vector convention: element
  // (r,c) of the column-vector matrix reads src[c*4+r], which is exactly
  // M_row(c,r) as required for M_col = M_row^T.
  const gameSpace = new THREE.Matrix4();
  gameSpace.elements = Array.from(rowMajor16) as unknown as THREE.Matrix4Tuple;
  // Change of basis into viewer space.
  if (mode === 'mirror-x') {
    return new THREE.Matrix4().multiplyMatrices(C, gameSpace).multiply(C_INV);
  }
  const legacy = new THREE.Matrix4().set(
    -1, 0, 0, 0,
    0, 0, 1, 0,
    0, -1, 0, 0,
    0, 0, 0, 1,
  );
  const legacyInv = legacy.clone().invert();
  return new THREE.Matrix4().multiplyMatrices(legacy, gameSpace).multiply(legacyInv);
}

export interface RebuiltSkeleton {
  root: THREE.Bone;
  bones: THREE.Bone[];
  /** Map from full bone path to bone index in `bones`. */
  indexByPath: Map<string, number>;
  /** Inverse bind matrices indexed like `bones`. */
  inverseBinds: THREE.Matrix4[];
  /** Converted meshes already share model-space positions. */
  useSharedRest?: boolean;
}

export interface EffSkeletonRestNode {
  path: string;
  parentIndex: number;
  position: THREE.Vector3;
  quaternion: THREE.Quaternion;
  scale: THREE.Vector3;
}

/** Parse AnimeStudio's binary EFFSKEL rest-hierarchy sidecar.
 *
 * Authoritative layout (AnimeStudio EiemPackageWriter.WriteSkeleton):
 * `EFFSKEL\0 | int32 version=2 | string coordinateSpace | int32 nodeCount`,
 * then `string path | int32 parentIndex | vec3 translation | quat rotation |
 * vec3 scale` for each node.  BinaryWriter strings use unsigned LEB128 lengths.
 * The trailing palette/provenance tables are intentionally not consumed here.
 * The prefab-owner root is serialized as an empty path; the viewer's path-keyed
 * skeleton does not use that synthetic node, so it is filtered out while the
 * original parent indices are retained for diagnostics.
 */
export function parseEffSkeleton(buffer: ArrayBuffer): EffSkeletonRestNode[] {
  const bytes = new Uint8Array(buffer);
  if (bytes.length < 16 || String.fromCharCode(...bytes.slice(0, 7)) !== 'EFFSKEL') {
    return [];
  }

  const view = new DataView(buffer);
  const decoder = new TextDecoder('utf-8');
  let pos = 8;
  const readVarint = (): number => {
    let value = 0;
    let shift = 0;
    for (; ;) {
      if (pos >= bytes.length) {
        throw new Error('truncated EFFSKEL varint');
      }
      const b = bytes[pos++];
      value |= (b & 0x7f) << shift;
      if ((b & 0x80) === 0) {
        break;
      }
      shift += 7;
      if (shift > 28) {
        throw new Error('invalid EFFSKEL varint');
      }
    }
    return value;
  };
  const readString = (): string => {
    const length = readVarint();
    if (length < 0 || length > 65535 || pos + length > bytes.length) {
      throw new Error('invalid EFFSKEL string');
    }
    const value = decoder.decode(bytes.slice(pos, pos + length));
    pos += length;
    return value;
  };

  try {
    const version = view.getInt32(pos, true);
    pos += 4;
    const coordinate = readString();
    if (version !== 2 || coordinate !== 'unity-y-up-left-handed') {
      return [];
    }
    const count = view.getInt32(pos, true);
    pos += 4;
    if (count <= 0 || count > 16384) {
      return [];
    }

    const nodes: EffSkeletonRestNode[] = [];
    for (let index = 0; index < count; index++) {
      const path = readString();
      if (pos + 44 > bytes.length) {
        throw new Error('truncated EFFSKEL node');
      }
      const parentIndex = view.getInt32(pos, true);
      pos += 4;
      const values: number[] = [];
      for (let i = 0; i < 10; i++) {
        values.push(view.getFloat32(pos, true));
        pos += 4;
      }
      if (!path) {
        continue;
      }
      const unityLocal = new THREE.Matrix4().compose(
        new THREE.Vector3(values[0], values[1], values[2]),
        new THREE.Quaternion(values[3], values[4], values[5], values[6]),
        new THREE.Vector3(values[7], values[8], values[9]),
      );
      // EFFSKEL stores Unity-space local TRS. Unlike mesh buffers this
      // data is already Y-up, so conversion to the viewer is mirror-X
      // handedness only.
      const viewerLocal = new THREE.Matrix4().multiplyMatrices(UNITY_TO_VIEWER, unityLocal).multiply(UNITY_TO_VIEWER_INV);
      const position = new THREE.Vector3();
      const quaternion = new THREE.Quaternion();
      const scale = new THREE.Vector3();
      viewerLocal.decompose(position, quaternion, scale);
      nodes.push({ path, parentIndex, position, quaternion, scale });
    }
    return nodes;
  } catch {
    return [];
  }
}

/**
 * Rebuild a shared skeleton from the union of one or more meshes' bone
 * palettes. Paths appearing in any mesh become bones; hierarchy is derived
 * from the path structure. Nodes referenced as parents but absent from all
 * palettes (e.g. `Root` itself) are created with identity-relative bind
 * transforms derived from their first child — in practice `Root` is the
 * identity node.
 */
export function rebuildSkeleton(
  palettes: Array<{ bonePaths: string[]; bindposes: ArrayLike<number>[] }>,
  restNodes: EffSkeletonRestNode[] = [],
  conversionMode: MeshConversionMode = 'legacy-z-up',
): RebuiltSkeleton {
  // Collect inverse bind matrices (viewer space) by path. First writer
  // wins; meshes sharing the skeleton agree on shared bones in practice.
  const invBindByPath = new Map<string, THREE.Matrix4>();
  for (const palette of palettes) {
    for (let i = 0; i < palette.bonePaths.length; i++) {
      const path = palette.bonePaths[i];
      const bind = palette.bindposes[i];
      if (!invBindByPath.has(path) && bind && bind.length === 16) {
        invBindByPath.set(path, convertBindMatrix(bind, conversionMode));
      }
    }
  }
  // Rest-pose bone world matrices are the inverses of the inverse binds.
  const worldByPath = new Map<string, THREE.Matrix4>();
  for (const [path, invBind] of invBindByPath) {
    worldByPath.set(path, invBind.clone().invert());
  }

  // AnimeStudio's EFFSKEL sidecar is the authoritative rest hierarchy;
  // parseEffSkeleton has already converted its Unity-space TRS into viewer
  // space. It is essential for animated nodes such as `scale_jnt` that
  // have no skin weights and therefore no inverse-bind entry. First writer
  // wins for shared roots when a character and companion package are merged.
  const restByPath = new Map<string, EffSkeletonRestNode>();
  for (const node of restNodes) {
    if (!restByPath.has(node.path)) {
      restByPath.set(node.path, node);
    }
  }
  const restWorldByPath = new Map<string, THREE.Matrix4>();
  const orderedRest = [...restByPath.entries()].sort(
    (a, b) => a[0].split('/').length - b[0].split('/').length || a[0].localeCompare(b[0]),
  );
  for (const [path, node] of orderedRest) {
    const slash = path.lastIndexOf('/');
    const parentWorld = slash >= 0 ? restWorldByPath.get(path.slice(0, slash)) : undefined;
    const local = new THREE.Matrix4().compose(node.position, node.quaternion, node.scale);
    restWorldByPath.set(path, parentWorld ? parentWorld.clone().multiply(local) : local);
  }

  // Build the full node set including intermediate hierarchy nodes.
  const allPaths = new Set<string>();
  for (const path of restWorldByPath.keys()) {
    const segments = path.split('/');
    for (let i = 1; i <= segments.length; i++) {
      allPaths.add(segments.slice(0, i).join('/'));
    }
  }
  for (const path of worldByPath.keys()) {
    const segments = path.split('/');
    for (let i = 1; i <= segments.length; i++) {
      allPaths.add(segments.slice(0, i).join('/'));
    }
  }

  // Order so parents precede children.
  const ordered = [...allPaths].sort((a, b) => a.split('/').length - b.split('/').length || a.localeCompare(b));
  const bones: THREE.Bone[] = [];
  const indexByPath = new Map<string, number>();
  const inverseBinds: THREE.Matrix4[] = [];

  const worldOf = (path: string): THREE.Matrix4 => {
    const direct = worldByPath.get(path);
    if (direct) {
      return direct;
    }
    // Pass-through containers (e.g. `face_Head` under `Bip001_Head`) have an
    // identity local in the EFFSKEL rest hierarchy — they exist purely as
    // organizational parents. Deriving their local from the rest world would
    // inject the parent chain's rest-vs-bind deviation into them, which both
    // misplaces them and breaks the face rig's unbound-bone detection (it keys
    // off an identity rest pose). Keep them glued to the nearest ancestor
    // world instead, exactly like containers missing from EFFSKEL entirely.
    const restNode = restByPath.get(path);
    const restIsIdentity = !!restNode
      && restNode.position.lengthSq() < 1e-8
      && Math.abs(Math.abs(restNode.quaternion.w) - 1) < 1e-5
      && Math.abs(restNode.scale.x - 1) < 1e-5
      && Math.abs(restNode.scale.y - 1) < 1e-5
      && Math.abs(restNode.scale.z - 1) < 1e-5;
    const rest = restWorldByPath.get(path);
    if (rest && !restIsIdentity) {
      return rest;
    }
    // Inherit the nearest available ancestor world transform so child facial
    // joints keep game-accurate local rest poses.
    let cursor = path;
    while (cursor.includes('/')) {
      cursor = cursor.slice(0, cursor.lastIndexOf('/'));
      const ancestor = worldOf(cursor);
      if (ancestor) {
        return ancestor;
      }
    }
    return new THREE.Matrix4();
  };

  const boneForPath = new Map<string, THREE.Bone>();
  for (const path of ordered) {
    const bone = new THREE.Bone();
    bone.name = path.split('/').pop() ?? path;
    indexByPath.set(path, bones.length);
    bones.push(bone);
    boneForPath.set(path, bone);
  }

  // Attach hierarchy and set local transforms from bind worlds.
  for (const path of ordered) {
    const bone = boneForPath.get(path);
    if (!bone) {
      continue;
    }
    const slash = path.lastIndexOf('/');
    const parentPath = slash >= 0 ? path.slice(0, slash) : '';
    const parent = parentPath ? boneForPath.get(parentPath) : undefined;
    const world = worldOf(path);
    if (parent) {
      parent.add(bone);
      // Always derive the local transform as parentWorld^-1 * world.
      // EFFSKEL rest TRS and inverse-bind rest worlds are two different
      // pose conventions (per-bone rotation deltas are not constant, so
      // they are not a fixed frame change): copying EFFSKEL locals onto
      // unweighted nodes (e.g. Bip001_L_Thigh, which carries no skin
      // weights because legs are skinned through twist/corrective bones)
      // underneath a bind-derived parent silently breaks the world
      // transform of every bound descendant — feet end up displaced by
      // decimeters and legs cross (chr_0040_sweetpie). Recomputing the
      // local here keeps each bone's actual world matrix identical to
      // worldOf(path), so weighted bones always match their inverse
      // binds exactly regardless of which data source the parent used.
      const parentWorld = worldOf(parentPath);
      const local = new THREE.Matrix4().copy(parentWorld).invert().multiply(world);
      local.decompose(bone.position, bone.quaternion, bone.scale);
    } else {
      localRootAttach(bone, world);
    }
    const invBind = invBindByPath.get(path);
    inverseBinds.push(invBind ? invBind.clone() : world.clone().invert());
  }

  for (const bone of bones) {
    bone.userData.effRest = {
      p: bone.position.clone(),
      q: bone.quaternion.clone(),
      s: bone.scale.clone(),
    };
  }

  const root = bones[0] ?? new THREE.Bone();
  return { root, bones, indexByPath, inverseBinds };
}

function localRootAttach(bone: THREE.Bone, world: THREE.Matrix4): void {
  world.decompose(bone.position, bone.quaternion, bone.scale);
}

/**
 * Build a Skeleton for one mesh: remap its palette onto the shared skeleton
 * bones and pick the matching inverse bind matrices.
 */
export function skeletonForMesh(
  shared: RebuiltSkeleton,
  bonePaths: string[],
  bindposes?: ArrayLike<number>[],
  conversionMode: MeshConversionMode = 'legacy-z-up',
): THREE.Skeleton {
  // Inverse binds are a property of the MESH/armature binding, never of
  // the shared skeleton (upstream: "belongs to the Mesh/armature binding,
  // never to the Armature resource"). Two meshes referencing the same bone
  // can legitimately carry different inverse binds, so each mesh converts
  // its own palette here; only the bone nodes are shared.
  const meshBones: THREE.Bone[] = [];
  const meshInverses: THREE.Matrix4[] = [];
  for (let i = 0; i < bonePaths.length; i++) {
    const path = bonePaths[i];
    const index = shared.indexByPath.get(path);
    if (index === undefined) {
      meshBones.push(shared.root);
      meshInverses.push(new THREE.Matrix4());
      continue;
    }
    meshBones.push(shared.bones[index]);
    const own = shared.useSharedRest ? undefined : bindposes?.[i];
    meshInverses.push(own && own.length === 16 ? convertBindMatrix(own, conversionMode) : shared.inverseBinds[index].clone());
  }
  return new THREE.Skeleton(meshBones, meshInverses);
}

/** Only split incompatible mesh spaces when no complete character rig exists.
 * The animator drives one root. Splitting an animated package freezes every
 * mesh except the first to finish loading. Keep its authored rest positions
 * by pairing the shared bones with their matching rest inverses.
 */
export function buildPackageRig(
  palettes: Parameters<typeof rebuildSkeleton>[0],
  nodes: EffSkeletonRestNode[],
  mode: MeshConversionMode,
) {
  const first = new Map<string, ArrayLike<number>>();
  let conflict = false;
  for (const { bonePaths, bindposes } of palettes) {
    bonePaths.forEach((path, i) => {
      const bind = bindposes[i];
      if (bind?.length !== 16) return;
      const previous = first.get(path);
      if (!previous) {
        first.set(path, bind);
        return;
      }
      // Float32 export noise is typically below 3e-4.
      for (let j = 0; j < 16; j++) {
        if (Math.abs(bind[j] - previous[j]) > 0.005) {
          conflict = true;
          break;
        }
      }
    });
  }
  const paths = new Set(nodes.map(node => node.path));
  const sharedRest = conflict && mode === 'legacy-z-up' &&
    palettes.every(p => p.bonePaths.every(path => paths.has(path)));
  // Async mesh completion order must not choose the reference pose.
  const ordered = sharedRest ? [...palettes].sort((a, b) =>
    b.bonePaths.length - a.bonePaths.length ||
    a.bonePaths.join('|').localeCompare(b.bonePaths.join('|')) ||
    a.bindposes.join('|').localeCompare(b.bindposes.join('|'))
  ) : palettes;
  const rig = rebuildSkeleton(ordered, nodes, mode);
  rig.useSharedRest = sharedRest;
  return { rig, split: conflict && !sharedRest };
}
