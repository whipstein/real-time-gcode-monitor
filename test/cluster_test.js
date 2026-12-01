// The shell as separate pieces (shellClusters), the sizes the model may have without some of them (targetAlternatives) and the
// per-feature measure for the problem report (featureStats). Makes its own G-code: a model, and a tower printed apart from it
// whose lines count as shell (the case in a user's report: the shell was bigger than the model, at one corner).
const assert = require('assert');
const C = require('../src/core.js');

function gcode(boxes, layers, tag) {
  const L = ['M83', 'G1 X10 Y10 Z0.3 F18000'];
  for (let z = 0; z < layers; z++) {
    L.push('; CHANGE_LAYER', 'G1 Z' + (0.2 * (z + 1)).toFixed(3) + ' F1200');
    for (const [i, b] of boxes.entries()) {
      L.push('; FEATURE: ' + (tag[i] || 'Outer wall'));
      L.push('G1 X' + b[0] + ' Y' + b[1] + ' F30000');
      for (const [x, y] of [[b[2], b[1]], [b[2], b[3]], [b[0], b[3]], [b[0], b[1]]]) L.push('G1 X' + x + ' Y' + y + ' E1.2 F9000');
      L.push('; FEATURE: Sparse infill', 'G1 X' + (b[0] + 3) + ' Y' + (b[1] + 3) + ' F30000', 'G1 X' + (b[2] - 3) + ' Y' + (b[3] - 3) + ' E1.5 F9000');
    }
  }
  return L.join('\n') + '\n';
}
function measure(boxes, layers, tag) {
  const job = C.parseGcode(gcode(boxes, layers, tag || [])); C.planJob(job);
  const segMove = []; for (let k = 0; k < job.moves; k++) if (!(job.flags[k] & C.FL_SKIP) && (job.flags[k] & C.FL_EXTRUDE)) segMove.push(k);
  const SM = Uint32Array.from(segMove), sh = C.shellSegments(job, SM);
  return { job, SM, sh };
}

const model = [57, 59, 171, 178.5], tower = [39, 199, 74, 234];
let m = measure([tower, model], 6);                      // the tower is printed first: the pieces are sorted by length, not by when they appear
let b = C.shellBounds(m.job, m.SM, m.sh, 0.2);
assert.ok(Math.abs(b.dims[0] - 132) < 0.01 && Math.abs(b.dims[1] - 175) < 0.01, 'the tower stretches the shell: ' + b.dims);
let pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 2, 'the model and the tower are two pieces');
assert.ok(pieces[0].len > pieces[1].len, 'longest first');
assert.ok(Math.abs(pieces[0].dims[0] - 114) < 0.01 && Math.abs(pieces[0].dims[1] - 119.5) < 0.01, 'the model: ' + pieces[0].dims);
assert.ok(Math.abs(pieces[1].dims[0] - 35) < 0.01 && Math.abs(pieces[1].dims[1] - 35) < 0.01, 'the tower: ' + pieces[1].dims);
assert.ok(Math.abs(pieces[0].center[0] - 114) < 0.01 && Math.abs(pieces[0].center[1] - 118.75) < 0.01, 'centre ' + pieces[0].center);
assert.ok(Math.abs(pieces[0].top - 1.2) < 1e-6, 'top ' + pieces[0].top);
assert.strictEqual(pieces.reduce((a, c) => a + c.segs, 0), m.sh.count, 'every shell line is in one piece');
const alts = C.targetAlternatives(pieces, 0.42, 24, 0.46);
assert.ok(alts.length >= 1 && alts.length <= 24, 'some alternatives: ' + alts.length);
const hit = alts.find((a) => Math.abs(a.dims[0] - 114) < 0.01 && Math.abs(a.dims[1] - 119.5) < 0.01);
assert.ok(hit, 'one alternative is the shell without the tower');
assert.ok(Math.abs(hit.center[0] - 114) < 0.01 && Math.abs(hit.center[1] - 118.75) < 0.01 && Math.abs(hit.top - 1.2) < 1e-6 && hit.line === 0.42, JSON.stringify(hit));
assert.strictEqual(hit.wall, 0.46, 'the wall width goes along'); assert.ok(Math.abs(hit.bottom - pieces[0].min[2]) < 1e-9, 'and the bottom: ' + hit.bottom);
assert.strictEqual(C.targetAlternatives(pieces, 0.42)[0].wall, undefined, 'no wall width known, none sent');
assert.ok(/without one separate piece/.test(hit.note) && /35\.0 x 35\.0/.test(hit.note), hit.note);
for (const a of alts) assert.ok(a.dims.every((d) => d > 0) && a.center.length === 2 && isFinite(a.top) && typeof a.note === 'string', 'a well formed alternative');
console.log('a model and a tower: 2 pieces,', alts.length, 'alternative(s): ok');

// pieces that are close are one: two parts 3 mm apart, and a part split by a gap bigger than the cells is two
m = measure([[10, 10, 50, 50], [53, 10, 90, 50]], 3);
assert.strictEqual(C.shellClusters(m.job, m.SM, m.sh, 0.2).length, 1, 'parts 3 mm apart are one piece');
m = measure([[10, 10, 50, 50], [70, 10, 110, 50]], 3);
assert.strictEqual(C.shellClusters(m.job, m.SM, m.sh, 0.2).length, 2, 'parts 20 mm apart are two');
// one piece: nothing to try instead
m = measure([[10, 10, 50, 50]], 3);
pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 1); assert.deepStrictEqual(C.targetAlternatives(pieces, 0.4), [], 'one piece, no alternatives');
assert.deepStrictEqual(C.targetAlternatives([], 0.4), []); assert.deepStrictEqual(C.targetAlternatives(null, 0.4), []);
// a piece that is most of the shell is never dropped (a tiny tower beside it may be)
m = measure([[10, 10, 100, 100], [150, 10, 152, 12]], 3);
pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 2);
let big = C.targetAlternatives(pieces, 0.4);
assert.ok(big.length === 1 && Math.abs(big[0].dims[0] - 90) < 0.01, 'only the big piece is left as an alternative: ' + JSON.stringify(big.map((a) => a.dims)));
// three pieces: every one dropped alone and in pairs (that keep enough), without repeats
m = measure([[10, 10, 60, 60], [100, 10, 130, 40], [10, 100, 40, 130]], 3);
pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 3);
big = C.targetAlternatives(pieces, 0.4);
const ids = big.map((a) => a.dims.map((d) => d.toFixed(1)).join('x') + '@' + a.center.map((d) => d.toFixed(1)).join(','));
assert.strictEqual(new Set(ids).size, ids.length, 'no repeats');
assert.ok(big.length >= 3, 'each piece dropped alone: ' + big.length);
assert.ok(C.targetAlternatives(pieces, 0.4, 2).length === 2, 'the number of alternatives is capped');
const first = C.targetAlternatives(pieces, 0.4, 1);
assert.ok(first.length === 1 && !/50\.0 x 50\.0/.test(first[0].note), 'when the number is capped, those that leave the most of the shell come first: ' + first[0].note);
console.log('pieces and alternatives: ok');

// capped: what leaves the most of the shell comes first (the big piece is not the one to drop)
m = measure([[10, 10, 60, 60], [100, 10, 130, 40], [100, 100, 130, 130]], 3);
pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 3);
const top1 = C.targetAlternatives(pieces, 0.4, 1);
assert.ok(top1.length === 1 && !/50\.0 x 50\.0/.test(top1[0].note) && /30\.0 x 30\.0/.test(top1[0].note), 'the smaller piece goes first: ' + top1[0].note);
assert.ok(C.targetAlternatives(pieces, 0.4).some((a) => /50\.0 x 50\.0/.test(a.note)), 'the big one is an alternative too, further down');
// two pieces have to go: the model with two towers
m = measure([[10, 10, 60, 60], [200, 10, 210, 20], [10, 200, 20, 210]], 3);
pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 3);
big = C.targetAlternatives(pieces, 0.4);
assert.ok(big.some((a) => Math.abs(a.dims[0] - 50) < 0.01 && Math.abs(a.dims[1] - 50) < 0.01 && /2 separate pieces/.test(a.note)), 'without both towers: ' + JSON.stringify(big.map((a) => a.dims)));
// a piece inside the others' box changes nothing when it is dropped: that is no alternative, and sets that give the same box are one
m = measure([[10, 10, 100, 100], [40, 40, 44, 44], [150, 10, 154, 14]], 3);
pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 3);
big = C.targetAlternatives(pieces, 0.4);
assert.strictEqual(big.length, 1, 'only the big piece alone: ' + JSON.stringify(big.map((a) => a.dims)));
assert.ok(Math.abs(big[0].dims[0] - 90) < 0.01 && Math.abs(big[0].dims[1] - 90) < 0.01);
// the lines of one part may pass another part at a distance that no line's end shows: a long wall with a part 3 mm from its middle
m = measure([[10, 10, 50, 50], [53, 25, 60, 35]], 3);
assert.strictEqual(C.shellClusters(m.job, m.SM, m.sh, 0.2).length, 1, 'a part beside the middle of a long wall is one piece with it');

// a wall that is long and thin and the cells in the negative corner of the bed
m = measure([[-20, -20, 5, -10], [200, 200, 230, 215]], 2);
pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 2, 'negative coordinates too');
assert.ok(pieces.some((c) => Math.abs(c.min[0] + 20) < 1e-6 && Math.abs(c.max[1] + 10) < 1e-6), 'bounds of the piece with negative coordinates');

// the speed: a hundred thousand lines
const lines = ['M83', 'G1 X10 Y10 Z0.3 F18000'];
for (let i = 0; i < 100000; i++) { lines.push('; FEATURE: Outer wall'); lines.push('G1 X' + (10 + (i % 200)) + ' Y' + (10 + ((i * 7) % 200)) + ' E0.5 F9000'); }
const bigJob = C.parseGcode(lines.join('\n') + '\n'); C.planJob(bigJob);
const sm = []; for (let k = 0; k < bigJob.moves; k++) if (bigJob.flags[k] & C.FL_EXTRUDE) sm.push(k);
const SMb = Uint32Array.from(sm), shb = C.shellSegments(bigJob, SMb);
let t0 = Date.now(); const pb = C.shellClusters(bigJob, SMb, shb, 0.2); const ms = Date.now() - t0;
assert.ok(pb.length >= 1 && ms < 3000, 'a hundred thousand lines took ' + ms + ' ms');
t0 = Date.now(); const stats = C.featureStats(bigJob, SMb); assert.ok(Date.now() - t0 < 3000);
assert.strictEqual(stats[0].name, 'Outer wall');
console.log('a hundred thousand lines in', ms, 'ms: ok');

// per-feature measure
m = measure([model, tower], 4, ['Outer wall', 'Prime tower']);
const fs = C.featureStats(m.job, m.SM);
const row = (n) => fs.find((r) => r.name === n);
assert.ok(row('Outer wall') && row('Prime tower') && row('Sparse infill'), fs.map((r) => r.name).join());
assert.ok(Math.abs(row('Prime tower').max[1] - 234) < 1e-6 && Math.abs(row('Prime tower').min[0] - 39) < 1e-6, 'the tower is measured on its own: ' + JSON.stringify(row('Prime tower')));
assert.ok(Math.abs(row('Outer wall').max[1] - 178.5) < 1e-6, 'and the model on its own');
assert.ok(row('Outer wall').segs === 4 * 4 && row('Outer wall').len > 0);
assert.ok(fs.every((r, i) => i === 0 || fs[i - 1].len >= r.len), 'longest first');
// the tower tagged as a tower is not shell: one piece
pieces = C.shellClusters(m.job, m.SM, m.sh, 0.2);
assert.strictEqual(pieces.length, 1, 'a tagged tower is not part of the shell');
console.log('feature stats: ok');


// the walls measure the model, not the surfaces: a stray line tagged as a surface (a skirt loop, say) outside the walls changes nothing
{
  const L = ['M83', 'G1 X10 Y10 Z0.3 F18000'];
  for (let z = 0; z < 3; z++) {
    L.push('; CHANGE_LAYER', 'G1 Z' + (0.2 * (z + 1)).toFixed(3) + ' F1200', '; FEATURE: Outer wall', 'G1 X80 Y80 F30000');
    for (const [x, y] of [[110, 80], [110, 150], [80, 150], [80, 80]]) L.push('G1 X' + x + ' Y' + y + ' E1.2 F9000');
    L.push('; FEATURE: Bottom surface', 'G1 X76 Y90 F30000', 'G1 X76 Y140 E1.2 F9000');          // 4 mm outside the left wall
    L.push('; FEATURE: Top surface', 'G1 X85 Y85 F30000', 'G1 X105 Y85 E1.2 F9000');
  }
  const job = C.parseGcode(L.join('\n') + '\n'); C.planJob(job);
  const sm = []; for (let k = 0; k < job.moves; k++) if (!(job.flags[k] & C.FL_SKIP) && (job.flags[k] & C.FL_EXTRUDE)) sm.push(k);
  const SM = Uint32Array.from(sm), all = C.shellSegments(job, SM), fr = C.frameSegments(job, SM);
  assert.strictEqual(fr.count, 12, 'the outer walls only: 3 layers of 4 sides'); assert.ok(all.count > fr.count);
  assert.strictEqual(fr.keep.length, SM.length); assert.strictEqual(fr.before[SM.length], fr.count);
  for (let s = 0; s < SM.length; s++) assert.strictEqual(fr.before[s + 1] - fr.before[s], fr.keep[s], 'before[] counts the kept ones');
  const bAll = C.shellBounds(job, SM, all, 0.2), bFr = C.shellBounds(job, SM, fr, 0.2);
  assert.ok(Math.abs(bAll.dims[0] - 34) < 0.01, 'the whole shell is stretched by the stray line: ' + bAll.dims);
  assert.ok(Math.abs(bFr.dims[0] - 30) < 0.01 && Math.abs(bFr.dims[1] - 70) < 0.01 && Math.abs(bFr.center[0] - 95) < 0.01, 'the walls are not: ' + bFr.dims + ' ' + bFr.center);
  assert.strictEqual(C.shellClusters(job, SM, fr, 0.2).length, 1);
  // a print with no outer walls (only surfaces) is measured by what it has
  const J2 = C.parseGcode(['M83', 'G1 X10 Y10 Z0.3 F18000', '; CHANGE_LAYER', 'G1 Z0.2 F1200', '; FEATURE: Top surface', 'G1 X20 Y20 F30000', 'G1 X40 Y20 E1 F9000', 'G1 X40 Y40 E1 F9000'].join('\n') + '\n'); C.planJob(J2);
  const s2 = []; for (let k = 0; k < J2.moves; k++) if (!(J2.flags[k] & C.FL_SKIP) && (J2.flags[k] & C.FL_EXTRUDE)) s2.push(k);
  const S2 = Uint32Array.from(s2), f2 = C.frameSegments(J2, S2);
  assert.strictEqual(f2.count, C.shellSegments(J2, S2).count); assert.ok(f2.count > 0, 'no walls: the shell is what is measured');
  assert.strictEqual(C.frameSegments(J2, new Uint32Array(0)).count, 0);
  // overhang walls count with the outer ones
  const J3 = C.parseGcode(['M83', 'G1 X10 Y10 Z0.3 F18000', '; CHANGE_LAYER', 'G1 Z0.2 F1200', '; FEATURE: Overhang wall', 'G1 X20 Y20 F30000', 'G1 X40 Y20 E1 F9000', '; FEATURE: Sparse infill', 'G1 X50 Y50 E1 F9000'].join('\n') + '\n'); C.planJob(J3);
  const s3 = []; for (let k = 0; k < J3.moves; k++) if (!(J3.flags[k] & C.FL_SKIP) && (J3.flags[k] & C.FL_EXTRUDE)) s3.push(k);
  assert.strictEqual(C.frameSegments(J3, Uint32Array.from(s3)).count, 1);
  // and they are measured: an overhang wall beyond the outer walls is part of the outline
  const J4 = C.parseGcode(['M83', 'G1 X10 Y10 Z0.3 F18000', '; CHANGE_LAYER', 'G1 Z0.2 F1200', '; FEATURE: Outer wall', 'G1 X20 Y20 F30000', 'G1 X40 Y20 E1 F9000',
    '; FEATURE: Overhang wall', 'G1 X60 Y20 E1 F9000'].join('\n') + '\n'); C.planJob(J4);
  const s4 = []; for (let k = 0; k < J4.moves; k++) if (!(J4.flags[k] & C.FL_SKIP) && (J4.flags[k] & C.FL_EXTRUDE)) s4.push(k);
  const S4 = Uint32Array.from(s4), f4 = C.frameSegments(J4, S4);
  assert.strictEqual(f4.count, 2); assert.ok(Math.abs(C.shellBounds(J4, S4, f4, 0.2).dims[0] - 40) < 1e-6, 'the overhang wall is in the outline');
  console.log('measured by the walls: a stray surface line does not stretch the print: ok');
}
