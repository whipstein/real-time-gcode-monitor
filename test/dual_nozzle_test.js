// A two-nozzle printer (X2D, H2D): each nozzle holds its own filament (filament_map: 1 the left, 2 the right). A tool change to the other
// nozzle, when it holds the filament wanted, is a nozzle switch (nothing cut, unloaded, loaded or flushed; it takes machine_tool_change_time),
// not a filament change; a change to a filament the nozzle does not hold is a filament change. The time model times a switch as its moves.
const assert = require('assert');
const C = require('../src/core.js');

function file(map, tools) {
  const g = ['; HEADER_BLOCK_START', '; total layer number: ' + (tools.length + 1), '; HEADER_BLOCK_END', 'G28', 'G90', 'M83'];
  const layer = (L, tool) => {
    g.push('; CHANGE_LAYER', '; Z_HEIGHT: ' + (0.2 * L).toFixed(2), 'G1 Z' + (0.2 * L).toFixed(2) + ' F600');
    for (let i = 0; i < 10; i++) g.push('G1 X' + (i % 2 ? 60 : 10) + ' Y' + (10 + i) + ' E1 F3000');
  };
  layer(1, 0);
  let cur = 0;
  tools.forEach((t, i) => {
    g.push('; toolchange #' + (i + 1), 'M620 S' + t + 'A B H-1', 'G1 Z5 F1200', 'M400', 'T' + t + ' H-1', 'M400', 'M621 S' + t + 'A B');
    cur = t; layer(i + 2, t);
  });
  g.push('; filament_map = ' + map.join(','), '; machine_unload_filament_time = 29', '; machine_load_filament_time = 29', '; machine_tool_change_time = 5');
  return g.join('\n') + '\n';
}
const plan = (text) => { const j = C.parseGcode(text); C.planJob(j, { align: false }); return j; };

// Matt's print: filaments 1-3 on the left nozzle, 4 on the right. 1 -> 4 -> 1 -> 4 -> 1: nozzle switches
let j = plan(file([1, 1, 1, 2], [3, 0, 3, 0]));
assert.deepStrictEqual(j.changes.map((c) => c.kind), ['nozzle', 'nozzle', 'nozzle', 'nozzle']);
assert.deepStrictEqual(j.changes.map((c) => c.sides.join('>')), ['left>right', 'right>left', 'left>right', 'right>left']);
for (const c of j.changes) {
  assert(Math.abs(c.t1 - c.t0 - 5) < 2, 'about the tool change time, not two filament loads: ' + (c.t1 - c.t0).toFixed(1));
  assert(c.segs.every((g) => [C.CHANGE_PHASES.indexOf('Switching nozzles'), C.CHANGE_PHASES.indexOf('Returning to the print')].includes(g.ph)), 'its only phase is the switch');
}
assert.deepStrictEqual(j.events.filter((e) => e.kind === 'tool').map((e) => e.label), ['Nozzle switch → right (filament 4)', 'Nozzle switch → left (filament 1)', 'Nozzle switch → right (filament 4)', 'Nozzle switch → left (filament 1)']);
console.log('one filament on each side: nozzle switches of a few seconds: ok');

// a change on the same nozzle is a filament change; and 1 -> 2 when 2 shares the right nozzle with 3: the right nozzle is loaded with it
j = plan(file([1, 2, 2], [1, 0, 2, 1]));
// 1 -> 2: the right nozzle, which 2 and 3 share: loaded (a filament change); 2 -> 1: the left holds 1 (a switch); 1 -> 3: the right holds 2 (a
// filament change); 3 -> 2: on the same nozzle (a filament change)
assert.deepStrictEqual(j.changes.map((c) => c.kind), ['filament', 'nozzle', 'filament', 'filament'], j.changes.map((c) => c.kind));
const fil = j.changes[0], sw = j.changes[1];
assert(fil.t1 - fil.t0 > 55, 'a filament change: unload and load ' + (fil.t1 - fil.t0).toFixed(1));
assert(fil.segs.some((g) => g.ph === C.CHANGE_PHASES.indexOf('Unloading the old filament')));
console.log('two filaments on one side: a change on that side is a filament change: ok');

// the time model: a switch is not a filament change (no change cost, not looked for when the printer says stage 4)
j = plan(file([1, 1, 1, 2], [3, 0]));
const T = C.tmPrep(j);
assert(T.B.every((b) => b === 0), 'no change region for a nozzle switch');
const sw0 = j.changes[0], inLayer = j.layer[sw0.start] + 1 - (j.layers[0].start ? 1 : 0);
const st = { state: 'running', stage: 4, layer: inLayer, total: C.layerCount(j), percent: -1 };
const w = C.liveWindow(j, st).win, lw = C.layerWindow(j, inLayer);
assert(sw0.t0 >= lw.lo && sw0.t0 < lw.hi, 'the switch is in that layer');
assert(w.lo === lw.lo, 'the printer\'s stage 4 does not pin the clock to a switch');
console.log('the time model: a switch is its moves: ok');

// a printer with one nozzle (no filament_map, or one nozzle in it): changes as before
j = plan(file([1, 1, 1, 1], [3, 0]));
assert(j.changes.every((c) => c.kind === undefined) && j.changes[0].t1 - j.changes[0].t0 > 55);
const a1 = plan(file([], [2]).replace(/; filament_map = \n/, ''));
assert(a1.changes.length === 1 && a1.changes[0].kind === undefined);
console.log('one nozzle: filament changes as before: ok');
console.log('OK');
