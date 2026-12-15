// The print's box (job.bed.model: what the views frame and the camera picture is kept clear of) is the print itself, not the start G-code's
// lines: an A1 draws a purge line along the front edge of the bed before every print (Matt, 15 Dec: only the A1's view shifted, because its box
// reached the front of the bed). The bed, when the G-code does not say its size, still takes in everything drawn.
const assert = require('assert');
const C = require('../src/core.js');

function gcode({ area = true, layers = true, square = true } = {}) {
  const L = ['; HEADER_BLOCK_START', '; HEADER_BLOCK_END'];
  if (area) L.push('; printable_area = 0x0,256x0,256x256,0x256');
  L.push('G90', 'M83', 'G1 Z0.8 F600');
  L.push('G1 X18 Y-0.5 F6000', 'G1 X168 Y-0.5 E12 F3000', 'G1 X168 Y0.5 E0.2', 'G1 X90 Y0.5 E6');      // the purge line along the front edge
  if (!square) return L.join('\n') + '\n';
  for (let i = 0; i < 3; i++) {
    const z = 0.2 * (i + 1);
    if (layers) L.push(';LAYER_CHANGE', ';Z:' + z.toFixed(1));
    L.push('G1 Z' + z.toFixed(1), 'G1 X100 Y100 F6000', 'G1 X150 Y100 E2 F1800', 'G1 X150 Y140 E2', 'G1 X100 Y140 E2', 'G1 X100 Y100 E2');
  }
  return L.join('\n') + '\n';
}
const r1 = (m) => Object.fromEntries(Object.entries(m).map(([k, v]) => [k, Math.round(v * 10) / 10]));

// with layer comments: the box is the square, the bed is the G-code's own
let j = C.parseGcode(gcode(), {});
assert.ok(j.layers[0].start, 'the start G-code is its own part');
assert.deepStrictEqual(r1(j.bed.model), { minX: 100, minY: 100, minZ: 0.2, maxX: 150, maxY: 140, maxZ: 0.6 }, 'the print\'s box leaves out the purge line');
assert.deepStrictEqual([j.bed.x0, j.bed.y0, j.bed.x1, j.bed.y1], [0, 0, 256, 256]);

// no bed size in the G-code: the bed is made around everything drawn (the purge line too), the box is still the print's
j = C.parseGcode(gcode({ area: false }), {});
assert.deepStrictEqual(r1(j.bed.model), { minX: 100, minY: 100, minZ: 0.2, maxX: 150, maxY: 140, maxZ: 0.6 });
assert.ok(j.bed.y0 <= -0.5 && j.bed.x0 <= 18 && j.bed.x1 >= 168 && j.bed.y1 >= 140, ('the bed takes in the purge line', j.bed));

// no layer comments (nothing says where the start ends): everything, as before
j = C.parseGcode(gcode({ layers: false }), {});
assert.strictEqual(Math.round(j.bed.model.minY * 10) / 10, -0.5, 'without layers the whole G-code is the print');

// only the start G-code draws anything: that is the box (not nothing)
j = C.parseGcode(gcode({ square: false }) + ';LAYER_CHANGE\n;Z:0.2\nG1 Z0.2\nG1 X50 Y50\n', {});
assert.strictEqual(Math.round(j.bed.model.minY * 10) / 10, -0.5, ('nothing printed after the start: its lines are the box', j.bed.model));
console.log('print box: ok');
