// The X2D's G-code (OrcaSlicer 2.5.x): its progress markers end before the end G-code, which holds two 3-minute air-purification waits in
// blocks the printer runs only when that option is on. They are not in the slicer's estimate. Aligned to the slicer, the plan used to make room for
// them by squeezing the stretches before the last marker: the last layers of a print took a second each in the plan, so the replay raced
// through them and the time left reached zero minutes before the printer finished. And its flags have a third value (J2 blocks): one of the J1
// and J2 blocks runs, never both. And it reports each step of its start by number, which the learned timing now takes as the start.
const assert = require('assert');
const C = require('../src/core.js');

function x2d(layers, opt) {
  opt = opt || {};
  const g = ['; HEADER_BLOCK_START', '; model printing time: 10m 0s; total estimated time: 20m 0s', '; total layer number: ' + layers, '; HEADER_BLOCK_END',
             'M73 P0 R20', 'G28', 'M1002 judge_flag g29_before_print_flag', 'M622 J1', 'G29 A1 X10 Y10 I50 J50', 'M400', 'M623',
             'M622 J2', 'G29 A2 X10 Y10 I50 J50', 'M400', 'M623', 'M622 J0', 'G28', 'M623', 'G4 S120', 'M73 P50 R10', 'G90', 'M83'];
  const per = 600 / layers;                                 // ten minutes of printing, the slicer says
  for (let L = 0; L < layers; L++) {
    g.push('; CHANGE_LAYER', '; Z_HEIGHT: ' + (0.2 * (L + 1)).toFixed(2), 'M73 L' + (L + 1), 'G1 Z' + (0.2 * (L + 1)).toFixed(2) + ' F600');
    for (let i = 0; i < 20; i++) g.push('G1 X' + (i % 2 ? 60 : 10) + ' Y' + (10 + i) + ' E1 F3000');
    const p = Math.min(99, 50 + Math.floor(49 * (L + 1) / layers));
    g.push('M73 P' + p + ' R' + Math.max(0, Math.round(10 - (L + 1) * per / 60)));
  }
  g.push('; filament end gcode', ';======== X2D end gcode ==========', 'M400', 'G1 Z20 F900', 'M622.1 S0', 'M1002 judge_flag print_finish_air_filt_flag',
         'M622 J1', 'M106 P10 S255', 'M400 S180', 'M106 P10 S0', 'M623', 'M622 J2', 'M106 P3 S255', 'M400 S180', 'M106 P3 S0', 'M623', 'M400 S1', 'M73 P100 R0');
  return g.join('\n') + '\n';
}
const text = x2d(30);
const plan = (flags) => { const j = C.parseGcode(text, { flags: flags || {} }); C.planJob(j, { align: true }); return j; };
const layerTimes = (j) => j.layers.slice(1).map((l) => l.t1 - l.t0);

// 1. aligned: the layers keep their share of the slicer's time; nothing is squeezed to make room for the waits it left out
let j = plan();
assert(j.aligned, 'aligned to the slicer');
const lt = layerTimes(j), mean = lt.reduce((a, b) => a + b, 0) / lt.length;
assert(Math.min(...lt) > mean * 0.5 && Math.max(...lt) < mean * 2, 'every layer near the mean ' + mean.toFixed(1) + ' s: ' + lt.map((x) => x.toFixed(1)).join(' '));
assert(Math.abs(lt.slice(1).reduce((a, b) => a + b, 0) + lt[0] - 600) < 60, 'the layers fill the slicer\'s ten minutes of printing');
assert(Math.abs(j.total - 1200) < 5, 'the print lasts what the slicer says (air purification off): ' + j.total.toFixed(0));
console.log('the last layers are not squeezed for waits the slicer left out: ok');

// 2. air purification on: its wait comes after the estimate, the printing is timed as before
const on = plan({ print_finish_air_filt_flag: true });
const lt2 = layerTimes(on);
assert(lt2.slice(0, -1).every((x, i) => Math.abs(x - lt[i]) < 1e-6), 'the layers are timed the same (the last one holds the end G-code)');
assert(Math.abs(on.total - j.total - 180) < 15, 'one 3-minute wait (J1 or J2, not both) after the end: ' + (on.total - j.total).toFixed(0) + ' s more');
console.log('air purification on: three minutes more at the end, the layers as they were: ok');

// 3. J1 and J2: one runs; J0 when off
const both = C.parseGcode(text); C.planJob(both, { align: false });
const off = C.parseGcode(text, { flags: { g29_before_print_flag: false } }); C.planJob(off, { align: false });
const startOn = both.layers[0].t1, startOff = off.layers[0].t1;
assert(startOn > startOff, 'bed leveling on takes longer than off');
const tl = text.split('\n'), timedG29 = (job) => { let n = 0; for (let k = 0; k < job.moves; k++) if (!(job.flags[k] & C.FL_SKIP) && job.dur[k] > 30 && /^G29 /.test(tl[job.line[k] - 1] || '')) n++; return n; };
assert.strictEqual(timedG29(both), 1, 'bed leveling on: one G29 budget timed, not the J1 and the J2 ones both');
assert.strictEqual(timedG29(off), 0, 'off: none');
console.log('one of the J1 / J2 blocks: ok');

// 4. the start, as the X2D reports it: running, layer 0, each step by its number (13 homing, 11, 73, 4 loading filament ...), then printing
const N = C.layerCount(j), so = j.layers[0].start ? 1 : 0, trk = C.liveTracker();
const reps = [];
let w = 1000;
for (const [stage, n] of [[13, 30], [11, 20], [73, 20], [4, 40], [54, 60], [0, 5]]) for (let i = 0; i < n; i++) reps.push({ state: 'running', layer: 0, total: N, percent: 0, stage: stage, speed_pct: 100, speed_level: 2, w: (w += 1.5) });
for (let i = 0; i < 40; i++) reps.push({ state: 'running', layer: 1, total: N, percent: 51, stage: 0, speed_pct: 100, speed_level: 2, w: (w += 1.5) });
for (const st of reps) { const r = C.liveWindow(j, st); C.liveObserve(trk, j, st, r.win, st.w, C.liveSpeed(st, j), st.stage === 0 && st.layer >= 1); }
const starts = trk.tm.eps.filter((e) => e.kind === 'start');
assert.strictEqual(starts.length, 1, 'the start is timed');
assert(Math.abs(starts[0].y - 175 * 1.5) < 3, 'from the first report of the start to the first layer: ' + starts[0].y);
console.log('the X2D\'s start, reported step by step, is learned: ok');
console.log('OK');
