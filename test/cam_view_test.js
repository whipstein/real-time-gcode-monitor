/* The view from the printer's camera: the pose is the one the camera mount was designed with, and the plate lands in the picture where the design's
   own picture of it (the Pivot Pro's camera_view_sim.png: 4:3, 66 degrees wide, the plate's four corners) has it. */
'use strict';
const assert = require('assert');
const C = require('../src/core.js');

const bed = { x0: 0, x1: 256, y0: 0, y1: 256 };
const cfg = C.camViewCfg({});
assert.deepStrictEqual(cfg, C.CAM_VIEW, 'nothing saved: the mount as designed');

/* a pinhole camera at `pos` looking along `dir`, level (Z up), `fov` degrees wide across a w x h picture: the pixel of a point */
function project(pos, dir, fovWide, w, h, pt) {
  const n = (v) => { const l = Math.hypot(...v); return v.map((x) => x / l); };
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const f = n(dir), r = n(cross(f, [0, 0, 1])), u = cross(r, f);
  const d = [pt[0] - pos[0], pt[1] - pos[1], pt[2] - pos[2]], z = dot(d, f);
  const fpx = (w / 2) / Math.tan(fovWide * Math.PI / 360);
  return [w / 2 + fpx * dot(d, r) / z, h / 2 - fpx * dot(d, u) / z];
}

/* the design's picture is 755 x 566 pixels; its plate corners were measured on it (front-left, front-right, back-right, back-left) */
const W = 755, H = 566;
const measured = { '0,0': [91.1, 193.5], '256,0': [251.3, 554.6], '256,256': [702.5, 290.8], '0,256': [425.7, 90.2] };
// the bed slides: with the nozzle over bed Y = CAM_REF_Y (the design's picture) the bed sits (middle - CAM_REF_Y) from where it is with the nozzle in the middle
const slid = (bed.y0 + bed.y1) / 2 - C.CAM_REF_Y;
const pose = C.camViewPose(bed, cfg, true);
for (const [k, px] of Object.entries(measured)) {
  const [x, y] = k.split(',').map(Number);
  const got = project(pose.pos, pose.dir, cfg.fov, W, H, [x, y + slid, 0]);
  const err = Math.hypot(got[0] - px[0], got[1] - px[1]);
  assert(err < 1.5, `plate corner ${k}: at ${got.map((v) => v.toFixed(1))}, the design's picture has it at ${px} (${err.toFixed(2)} px off)`);
}
console.log('the plate lands where the design\'s picture has it (bed sliding): ok');

// the bed standing still (the Fixed view): the same picture, with no sliding to account for
const still = C.camViewPose(bed, cfg, false);
for (const [k, px] of Object.entries(measured)) {
  const [x, y] = k.split(',').map(Number);
  const got = project(still.pos, still.dir, cfg.fov, W, H, [x, y, 0]);
  assert(Math.hypot(got[0] - px[0], got[1] - px[1]) < 1.5, `still bed, corner ${k}`);
}
console.log('and with the bed standing still: ok');

// the lens: 90.6 mm right of the plate, in line with its front edge, 223 mm up; the axis meets the plate 312 mm away, a little right of and in front of the middle
assert(Math.abs(still.pos[0] - 346.6) < 1e-9 && Math.abs(still.pos[1] - (-1)) < 1e-9 && still.pos[2] === 223);
const reach = Math.hypot(still.target[0] - still.pos[0], still.target[1] - still.pos[1], still.target[2] - still.pos[2]);
assert(Math.abs(reach - 311.2) < 1, reach);
assert(Math.abs(still.target[0] - 161.7) < 1 && Math.abs(still.target[1] - 112.3) < 1 && still.target[2] === 0, still.target);
assert(Math.abs(still.dir[2] + Math.sin(45.75 * Math.PI / 180)) < 1e-12 && Math.abs(Math.hypot(...still.dir) - 1) < 1e-12);

// a bed that is not at the origin: the lens keeps its place against the plate
const off = C.camViewPose({ x0: -10, x1: 246, y0: 5, y1: 261 }, cfg, false);
assert(Math.abs(off.pos[0] - 336.6) < 1e-9 && Math.abs(off.pos[1] - 4) < 1e-9);
console.log('the lens, the aim and a bed with another origin: ok');

// the field of view: the 4:3 picture fills the height of a wider window and the width of a narrower one
const vt = 2 * Math.atan(Math.tan(33 * Math.PI / 180) * 3 / 4) * 180 / Math.PI;
assert(Math.abs(C.camViewFov(cfg, 4 / 3) - vt) < 1e-9 && Math.abs(vt - 51.9) < 0.05);
assert(Math.abs(C.camViewFov(cfg, 2) - vt) < 1e-9, 'a wide window: the same height');
assert(Math.abs(C.camViewFov(cfg, 1) - 2 * Math.atan(Math.tan(33 * Math.PI / 180)) * 180 / Math.PI) < 1e-9, 'a square window: the same width');
assert(C.camViewFov(C.camViewCfg({ fov: 90 }), 4 / 3) > vt);
console.log('the field of view fits the picture to the window: ok');

// settings: a sensible number is used, anything else is the mount's
const c2 = C.camViewCfg({ fov: 80, h: 'x', pitch: NaN, head: 400, lensX: 350, front: null, aspect: 16 / 9 });
assert.strictEqual(c2.fov, 80); assert.strictEqual(c2.h, 223); assert.strictEqual(c2.pitch, 45.75); assert.strictEqual(c2.head, 31.5); assert.strictEqual(c2.lensX, 350); assert.strictEqual(c2.front, 179); assert.strictEqual(c2.aspect, 16 / 9);
assert.deepStrictEqual(C.camViewCfg('x'), C.CAM_VIEW); assert.deepStrictEqual(C.camViewCfg(null), C.CAM_VIEW); assert.deepStrictEqual(C.camViewCfg([1, 2]), C.CAM_VIEW);
assert.strictEqual(C.camViewCfg({ pitch: 2 }).pitch, 45.75, 'a lens pointing along the plate has no place to meet it'); assert.strictEqual(C.camViewCfg({ fov: 5 }).fov, 66);
console.log('settings: ok');

// only the A1's plate
assert(C.camViewApplies(bed) && C.camViewApplies({ x0: 0, x1: 255.5, y0: 0, y1: 256 }));
assert(!C.camViewApplies({ x0: 0, x1: 180, y0: 0, y1: 180 }) && !C.camViewApplies({ x0: 0, x1: 256, y0: 0, y1: 220 }) && !C.camViewApplies(null));
console.log('only the 256 mm plate: ok');
console.log('cam view core: all ok');
