import { Box3, Ray, Triangle, Vector3, type SkinnedMesh } from 'three';

// Count each garment triangle at most once per opposing layer. AABB overlap
// alone is not contact; require a segment to cross the other triangle.
const ray = new Ray();
const hit = new Vector3();
function crosses(a: Vector3, b: Vector3, t: Triangle) {
  ray.origin.copy(a);
  ray.direction.subVectors(b, a);
  return ray.intersectTriangle(t.a, t.b, t.c, false, hit) !== null &&
    hit.distanceToSquared(a) <= ray.direction.lengthSq();
}

function cuts(a: Triangle, b: Triangle) {
  return crosses(a.a,a.b,b) || crosses(a.b,a.c,b) || crosses(a.c,a.a,b);
}

class Bounds {
  box = new Box3();
  children?: Bounds[];
  constructor(private faces: Triangle[]) {
    for (const t of faces) this.box.expandByPoint(t.a).expandByPoint(t.b).expandByPoint(t.c);
    if (faces.length <= 8) return;
    const size = this.box.getSize(new Vector3());
    const axis = size.x > Math.max(size.y,size.z) ? 'x' : size.y > size.z ? 'y' : 'z';
    faces.sort((a,b) => a.a[axis] - b.a[axis]);
    const mid = faces.length >> 1;
    this.children = [new Bounds(faces.slice(0,mid)), new Bounds(faces.slice(mid))];
  }
  query(box: Box3, t: Triangle, touched: Set<Triangle>) {
    if (!this.box.intersectsBox(box)) return;
    if (this.children) {
      for (const child of this.children) child.query(box,t,touched);
    } else {
      for (const face of this.faces) {
        if (!touched.has(face) && (cuts(t,face) || cuts(face,t))) touched.add(face);
      }
    }
  }
}

export class ClothSurface {
  private points: Vector3[];
  private faces: Triangle[] = [];
  private edges: [Vector3, Vector3, number][] = [];
  constructor(readonly mesh: SkinnedMesh, measureEdges = false, excludeVerts?: Uint8Array) {
    const g = mesh.geometry;
    const pos = g.getAttribute('position');
    this.points = Array.from({length: pos.count}, (_, i) => new Vector3().fromBufferAttribute(pos,i));
    const seen = new Set<number>();
    for (let i = 0; i < (g.index?.count ?? pos.count); i += 3) {
      const ids = [i,i+1,i+2].map(j => g.index?.getX(j) ?? j);
      if (excludeVerts && (excludeVerts[ids[0]] || excludeVerts[ids[1]] || excludeVerts[ids[2]])) continue;
      this.faces.push(new Triangle(this.points[ids[0]],this.points[ids[1]],this.points[ids[2]]));
      if (!measureEdges) continue;
      for (let j=0; j<3; j++) {
        const a = ids[j], b = ids[(j+1)%3];
        const key = Math.min(a,b)*pos.count + Math.max(a,b);
        if (seen.has(key)) continue;
        seen.add(key);
        const len = this.points[a].distanceTo(this.points[b]);
        if (len > .002) this.edges.push([this.points[a],this.points[b],len]);
      }
    }
  }
  sample() {
    this.points.forEach((p,i) => {
      this.mesh.getVertexPosition(i,p).applyMatrix4(this.mesh.matrixWorld);
      if (!Number.isFinite(p.x+p.y+p.z)) throw Error('Invalid skinned vertex');
    });
  }
  measure(layers: Map<string, ClothSurface>) {
    this.sample();
    const tree = new Bounds(this.faces);
    const box = new Box3();
    const metrics: Record<string,number> = {
      strain: this.edges.filter(([a,b,len]) => Math.abs(a.distanceTo(b)/len - 1) > .30).length / this.edges.length,
    };
    for (const [name,layer] of layers) {
      layer.sample();
      const touched = new Set<Triangle>();
      for (const t of layer.faces) {
        box.makeEmpty().expandByPoint(t.a).expandByPoint(t.b).expandByPoint(t.c);
        tree.query(box,t,touched);
      }
      metrics[name] = touched.size;
    }
    return metrics;
  }
}
