// The model shadow: which extrusion segments are the model's shell, and how many are left to print at any point.
// Needs bambu.gcode (python3 gen_gcode.py bambu bambu.gcode).
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');

function load(file) {
  const job = C.parseGcode(fs.readFileSync(__dirname + '/' + file, 'utf8')); C.planJob(job);
  // the extrusion segments in print order, the way the viewer lists them (blocks the printer would skip are left out)
  const segMove = [];
  for (let k = 0; k < job.moves; k++) if (!(job.flags[k] & C.FL_SKIP) && (job.flags[k] & C.FL_EXTRUDE)) segMove.push(k);
  return { job, segMove: Uint32Array.from(segMove) };
}

const { job, segMove } = load('bambu.gcode');
const sh = C.shellSegments(job, segMove);
const names = new Set(C.SHELL_FEATURES);
const featName = (s) => C.FEATURES[job.feat[segMove[s]]][0];
const shellNames = new Set(), otherNames = new Set();
for (let s = 0; s < segMove.length; s++) (sh.keep[s] ? shellNames : otherNames).add(featName(s));
console.log('segments', segMove.length, '| shell', sh.count, '| shell features', [...shellNames].join(', '), '| not shell', [...otherNames].join(', '));

// what is in the shell and what is not
assert.ok(sh.count > 0 && sh.count < segMove.length, 'the shell is some of the print, not all or none');
for (const n of shellNames) assert.ok(names.has(n), n + ' is not a shell feature');
for (const n of names) assert.ok(!otherNames.has(n), n + ' segments must all be in the shell');
assert.ok(shellNames.has('Outer wall'), 'the outer walls are the shell');
assert.ok(otherNames.size > 0, 'the file has lines that are not the shell (infill, inner walls), so this test can tell');
for (const inner of ['Inner wall', 'Sparse infill', 'Support', 'Skirt', 'Brim', 'Prime tower']) assert.ok(!shellNames.has(inner), inner + ' is not the model surface');
let manual = 0; for (let s = 0; s < segMove.length; s++) if (names.has(featName(s))) manual++;
assert.strictEqual(sh.count, manual, 'count matches a plain count');

// the running count
assert.strictEqual(sh.keep.length, segMove.length); assert.strictEqual(sh.before.length, segMove.length + 1);
assert.strictEqual(sh.before[0], 0); assert.strictEqual(sh.before[segMove.length], sh.count);
for (let s = 0; s < segMove.length; s++) assert.strictEqual(sh.before[s + 1] - sh.before[s], sh.keep[s], 'before[] grows by exactly the segments that are shell, at ' + s);

// what is left to print at a point of the print: count - before[done]  (done = segments finished)
for (const f of [0, 0.01, 0.25, 0.5, 0.77, 0.999, 1]) {
  const done = Math.floor(segMove.length * f);
  let left = 0; for (let s = done; s < segMove.length; s++) left += sh.keep[s];
  assert.strictEqual(sh.count - sh.before[done], left, 'left to print at ' + f);
}
assert.strictEqual(sh.count - sh.before[0], sh.count, 'at the start, all of the shadow is still to come');
assert.strictEqual(sh.count - sh.before[segMove.length], 0, 'at the end there is none left');

// a file with no feature comments has no shell to show; nothing breaks
const plain = load('marlin.gcode'), none = C.shellSegments(plain.job, plain.segMove);
console.log('marlin.gcode: segments', plain.segMove.length, '| shell', none.count);
assert.ok(none.count === 0 || none.count < plain.segMove.length);
assert.strictEqual(none.before[plain.segMove.length], none.count);
const empty = C.shellSegments(job, new Uint32Array(0)); assert.strictEqual(empty.count, 0); assert.strictEqual(empty.before.length, 1);
console.log('shadow: ok');
