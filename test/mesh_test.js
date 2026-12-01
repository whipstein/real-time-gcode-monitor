// The shadow's drawing: smooth normals that keep sharp edges (meshCorners) and the measure of the print (shellBounds).
// shellBounds needs bambu.gcode (python3 gen_gcode.py bambu bambu.gcode).
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');

// ---------------------------------------------------------------- a box: every face stays flat, its edges stay sharp
const V = Float32Array.from([-1, -1, -1, 1, -1, -1, 1, 1, -1, -1, 1, -1, -1, -1, 1, 1, -1, 1, 1, 1, 1, -1, 1, 1]);
const T = Uint32Array.from([0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7]);
let m = C.meshCorners(V, T, 40);
assert.strictEqual(m.count, 12); assert.strictEqual(m.positions.length, 108); assert.strictEqual(m.normals.length, 108);
assert.ok(m.positions instanceof Float32Array && m.normals instanceof Int8Array);
for (let f = 0; f < 12; f++) {
  const n = [0, 1, 2].map((k) => Array.from(m.normals.subarray(f * 9 + k * 3, f * 9 + k * 3 + 3)));
  assert.deepStrictEqual(n[0], n[1], 'a flat face has one normal'); assert.deepStrictEqual(n[1], n[2]);
  assert.strictEqual(n[0].filter((x) => x !== 0).length, 1, 'axis aligned: the 90 degree edges are sharp at a 40 degree crease');
  assert.strictEqual(Math.max(...n[0].map(Math.abs)), 127);
  const c = [0, 1, 2].map((k) => (m.positions[f * 9 + k] + m.positions[f * 9 + 3 + k] + m.positions[f * 9 + 6 + k]) / 3);
  assert.ok(n[0][0] * c[0] + n[0][1] * c[1] + n[0][2] * c[2] > 0, 'the normal points out of the box');
}
for (let f = 0; f < 12; f++) for (let k = 0; k < 3; k++) for (let c = 0; c < 3; c++)
  assert.strictEqual(m.positions[f * 9 + k * 3 + c], V[T[f * 3 + k] * 3 + c], 'each triangle carries its own corners');
// with no crease limit the same box is smooth everywhere (its corners get the diagonal)
m = C.meshCorners(V, T, 180);
for (let i = 0; i < 12 * 3; i++) {                                                // (area-weighted: which way a face is split changes the exact direction)
  const n = Array.from(m.normals.subarray(i * 3, i * 3 + 3)), p = Array.from(m.positions.subarray(i * 3, i * 3 + 3));
  assert.ok(n.every((x) => Math.abs(x) >= 25), 'a smoothed box corner leans on all three faces: ' + n);
  assert.ok(Math.abs(Math.hypot(...n) - 127) <= 2, 'unit length');
  assert.ok(n[0] * p[0] + n[1] * p[1] + n[2] * p[2] > 0, 'and points out of the corner');
}
// crease 0: nothing is averaged, whatever the surface
m = C.meshCorners(V, T, 0);
for (let f = 0; f < 12; f++) assert.deepStrictEqual(Array.from(m.normals.subarray(f * 9, f * 9 + 3)), Array.from(m.normals.subarray(f * 9 + 6, f * 9 + 9)));
console.log('box: sharp edges stay sharp: ok');

// ---------------------------------------------------------------- a sphere: a curved surface shades smoothly
function icosphere(level, r) {
  const t = (1 + Math.sqrt(5)) / 2;
  let pts = [[-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t], [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1]];
  let tri = [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
             [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]];
  const unit = (p) => { const l = Math.hypot(...p); return p.map((x) => x / l); };
  pts = pts.map(unit);
  for (let i = 0; i < level; i++) {
    const cache = new Map(), mid = (a, b) => { const k = a < b ? a + '_' + b : b + '_' + a; if (!cache.has(k)) { pts.push(unit([0, 1, 2].map((c) => (pts[a][c] + pts[b][c]) / 2))); cache.set(k, pts.length - 1); } return cache.get(k); };
    const next = []; for (const [a, b, c] of tri) { const ab = mid(a, b), bc = mid(b, c), ca = mid(c, a); next.push([a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]); } tri = next;
  }
  return { V: Float32Array.from(pts.flat().map((x) => x * r)), T: Uint32Array.from(tri.flat()) };
}
const sp = icosphere(2, 10);
m = C.meshCorners(sp.V, sp.T, 40);
assert.strictEqual(m.count, 320);
for (let i = 0; i < 320 * 3; i++) {
  const p = [0, 1, 2].map((c) => m.positions[i * 3 + c]), n = [0, 1, 2].map((c) => m.normals[i * 3 + c] / 127), l = Math.hypot(...p);
  assert.ok((p[0] * n[0] + p[1] * n[1] + p[2] * n[2]) / l > 0.97, 'a corner of a sphere faces away from its centre, as the sphere does (' + i + ')');
  assert.ok(Math.abs(Math.hypot(...n) - 1) < 0.03, 'unit length');
}
m = C.meshCorners(sp.V, sp.T, 0);
let flatDiff = 0; for (let f = 0; f < 320; f++) { const a = Array.from(m.normals.subarray(f * 9, f * 9 + 3)), b = Array.from(m.normals.subarray(f * 9 + 3, f * 9 + 6)); if (a.some((x, i) => x !== b[i])) flatDiff++; }
assert.strictEqual(flatDiff, 0, 'with no crease allowed every face is flat');
const smooth = C.meshCorners(sp.V, sp.T, 40), flat = m;
let differ = 0; for (let i = 0; i < smooth.normals.length; i++) if (Math.abs(smooth.normals[i] - flat.normals[i]) > 4) differ++;
assert.ok(differ > smooth.normals.length / 4, 'smoothing changes the shading of a curved surface');
console.log('sphere: curved surfaces shade smoothly: ok');

// ---------------------------------------------------------------- awkward meshes
const dV = Float32Array.from([0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 0]);
const dT = Uint32Array.from([0, 1, 2, 3, 0, 4, 1, 3, 4]);                      // a triangle with no area, and two slivers sharing its points
m = C.meshCorners(dV, dT, 40);
assert.strictEqual(m.count, 3);
for (let i = 0; i < m.normals.length; i++) assert.ok(Number.isFinite(m.normals[i]) && Math.abs(m.normals[i]) <= 127, 'normals are finite bytes');
assert.deepStrictEqual(Array.from(m.normals.subarray(0, 3)), [0, 0, 127], 'a face with no area gets up');
for (let i = 0; i < m.positions.length; i++) assert.ok(Number.isFinite(m.positions[i]));
const none = C.meshCorners(new Float32Array(0), new Uint32Array(0), 40); assert.strictEqual(none.count, 0); assert.strictEqual(none.positions.length, 0);
// 100 thousand triangles are done in a moment
const N = 224, gV = new Float32Array((N + 1) * (N + 1) * 3), gT = new Uint32Array(N * N * 6);
for (let y = 0; y <= N; y++) for (let x = 0; x <= N; x++) { const i = (y * (N + 1) + x) * 3; gV[i] = x; gV[i + 1] = y; gV[i + 2] = Math.sin(x / 9) * Math.cos(y / 11) * 4; }
for (let y = 0, o = 0; y < N; y++) for (let x = 0; x < N; x++) { const a = y * (N + 1) + x, b = a + 1, c = a + N + 1, d = c + 1; gT.set([a, b, d, a, d, c], o); o += 6; }
const t0 = Date.now(); m = C.meshCorners(gV, gT, 40); const ms = Date.now() - t0;
assert.strictEqual(m.count, N * N * 2);
assert.ok(ms < 6000, 'a hundred thousand triangles took ' + ms + ' ms');
console.log('awkward meshes, ' + m.count + ' triangles in ' + ms + ' ms: ok');

// ---------------------------------------------------------------- the measure of the print
const job = C.parseGcode(fs.readFileSync(__dirname + '/bambu.gcode', 'utf8')); C.planJob(job);
const segMove = []; for (let k = 0; k < job.moves; k++) if (!(job.flags[k] & C.FL_SKIP) && (job.flags[k] & C.FL_EXTRUDE)) segMove.push(k);
const SM = Uint32Array.from(segMove), sh = C.shellSegments(job, SM);
const b = C.shellBounds(job, SM, sh, 0.2);
assert.ok(b && b.dims.every((d) => d > 1), 'a print has a size: ' + JSON.stringify(b && b.dims));
let lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
for (let s = 0; s < SM.length; s++) if (sh.keep[s]) { const k = SM[s]; for (const o of [0, 3]) for (let c = 0; c < 3; c++) {
  const h = c === 2 ? (job.beadH[k] > 0 ? job.beadH[k] : 0.2) : 0; lo[c] = Math.min(lo[c], job.pts[k * 3 + o + c] - h); hi[c] = Math.max(hi[c], job.pts[k * 3 + o + c]); } }
for (let c = 0; c < 3; c++) { assert.ok(Math.abs(b.min[c] - lo[c]) < 1e-6 && Math.abs(b.max[c] - hi[c]) < 1e-6, 'bounds, axis ' + c); assert.ok(Math.abs(b.dims[c] - (hi[c] - lo[c])) < 1e-6); }
assert.ok(Math.abs(b.center[0] - (lo[0] + hi[0]) / 2) < 1e-6 && Math.abs(b.center[1] - (lo[1] + hi[1]) / 2) < 1e-6, 'centre');
assert.strictEqual(b.top, hi[2], 'top is the nozzle height of the highest line');
assert.ok(b.min[2] < 0.5, 'the first layer is near the bed (' + b.min[2] + ')');
assert.ok(Number.isInteger(b.tool) && b.tool >= 0, 'the filament that printed most of the shell: ' + b.tool);
// the width of the outer walls as drawn: the average over the outer and overhang walls of the shell
let wsum = 0, wn = 0; for (let s = 0; s < SM.length; s++) if (sh.keep[s] && (job.feat[SM[s]] === 2 || job.feat[SM[s]] === 3) && job.beadW[SM[s]] > 0) { wsum += job.beadW[SM[s]]; wn++; }
assert.ok(wn > 0 && b.wall > 0.2 && b.wall < 1.5, 'the wall width: ' + b.wall);
assert.ok(Math.abs(b.wall - wsum / wn) < 1e-9, 'is the mean of the outer walls: ' + b.wall + ' vs ' + wsum / wn);
const empty = new Uint32Array(0); assert.strictEqual(C.shellBounds(job, empty, C.shellSegments(job, empty), 0.2), null, 'nothing to measure');
console.log('shell bounds: ok');
// any set of features, in the form of the shell: the shell itself gives the same, and the supports are found by their names
const same = C.featureSegments(job, SM, C.SHELL_FEATURES);
assert.strictEqual(same.count, sh.count); assert.deepStrictEqual(Array.from(same.keep), Array.from(sh.keep)); assert.deepStrictEqual(Array.from(same.before), Array.from(sh.before));
assert.strictEqual(C.featureSegments(job, SM, C.SUPPORT_FEATURES).count, 0, 'a print without supports has none');
{
  const g = [';LAYER_CHANGE', ';Z:0.2', 'G1 Z0.2 F600', ';TYPE:Outer wall', 'G0 X10 Y10', 'G1 X20 Y10 E1 F3000', ';TYPE:Support', 'G1 X30 Y10 E2', 'G1 X40 Y10 E3',
             ';TYPE:Support interface', 'G1 X50 Y10 E4', ';TYPE:Support transition', 'G1 X60 Y10 E5', ';TYPE:Inner wall', 'G1 X70 Y10 E6', ';TYPE:Top surface', 'G1 X80 Y10 E7'].join('\n') + '\n';
  const J = C.parseGcode(g); C.planJob(J); const sm = []; for (let k = 0; k < J.moves; k++) if (!(J.flags[k] & C.FL_SKIP) && (J.flags[k] & C.FL_EXTRUDE)) sm.push(k);
  const S = Uint32Array.from(sm), sup = C.featureSegments(J, S, C.SUPPORT_FEATURES), both = C.featureSegments(J, S, C.SHELL_FEATURES.concat(C.SUPPORT_FEATURES));
  assert.deepStrictEqual(Array.from(sup.keep), [0, 1, 1, 1, 1, 0, 0], 'support, its interface and its transition');
  assert.strictEqual(sup.count, 4); assert.deepStrictEqual(Array.from(sup.before), [0, 0, 1, 2, 3, 4, 4, 4], 'how many come before each segment');
  assert.deepStrictEqual(Array.from(both.keep), [1, 1, 1, 1, 1, 0, 1], 'the shell and the supports: not the inner wall'); assert.strictEqual(both.count, 6);
}
console.log('feature sets: ok');
console.log('mesh: all ok');
