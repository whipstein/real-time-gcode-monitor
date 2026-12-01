// Bambu AMS filament changes (M620 S<n>A ... M621 S<n>A): found by the parser, given the unload and load time the slicer books for
// them, split into phases (cut, unload, load, flush, wipe, return), and timed. Needs bambu.gcode (python3 gen_gcode.py bambu bambu.gcode).
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');

// ---- a small file shaped like the A1's change block; the config block (with the times) comes at the END, as in OrcaSlicer's files
const CONFIG = '; machine_unload_filament_time = 29\n; machine_load_filament_time = 25\n';
function file(withConfig, extra) {
  return `; HEADER
; CHANGE_LAYER
; Z_HEIGHT: 0.2
; LAYER_HEIGHT: 0.2
G90
M83
M620 S0A
M204 S9000
T0
M621 S0A
G1 X50 Y50 Z0.2 F12000
;TYPE:Outer wall
G1 X60 Y50 E0.4 F3000
G1 X70 Y50 E0.4
; toolchange #1
G1 E-2 F1800
M620 S1A
G1 Z3.6 F1200
G1 X267 F18000
M620.11 S0
T1
M620.10 A1 F429 L72
G1 Y128 F9000
; FLUSH_START
G1 E23.7 F429
G1 E1 F50
G1 E11 F429
; FLUSH_END
G1 E-2 F1800
G1 X-38.2 F18000
G1 X-48.2 F3000
G1 X-38.2 F18000
M621 S1A
G1 X70 Y52 F18000
G1 Z0.2 F1200
;TYPE:Outer wall
G1 X80 Y52 E0.4 F3000
${extra || ''}M620 S255
T255
M621 S255
${withConfig ? CONFIG : ''}`;
}
const PH = { NONE: 0, PREP: 1, UNLOAD: 2, LOAD: 3, FLUSH: 4, WIPE: 5, RETURN: 6 };

{
  const job = C.parseGcode(file(true)); C.planJob(job);
  assert.strictEqual(job.changes.length, 1, 'one change: the load of the first filament at the start and the end-of-print M620 S255 are not changes');
  const c = job.changes[0];
  assert.strictEqual(c.from, 0); assert.strictEqual(c.to, 1);
  assert.ok(c.unload >= 0 && c.load === c.unload + 1, 'the cut-and-unload and the load are two waits, one after the other');
  for (const k of [c.unload, c.load]) assert.ok(job.flags[k] & C.FL_DWELL, 'a wait, no motion');
  assert.strictEqual(job.tool[c.unload], 0, 'the unload happens with the old filament'); assert.strictEqual(job.tool[c.load], 1, 'the load with the new one');
  assert.strictEqual(job.wait[c.unload], 29, 'unload time from machine_unload_filament_time, read from the config block at the end of the file');
  assert.strictEqual(job.wait[c.load], 25, 'load time from machine_load_filament_time');
  assert.strictEqual(job.dur[c.unload], 29); assert.strictEqual(job.dur[c.load], 25);
  // phases, in file order
  const seen = []; for (let k = c.start; k < c.ret; k++) if (seen[seen.length - 1] !== job.phase[k]) seen.push(job.phase[k]);
  assert.deepStrictEqual(seen, [PH.PREP, PH.UNLOAD, PH.LOAD, PH.FLUSH, PH.WIPE, PH.RETURN], 'cut, unload, load, flush, wipe, return: in that order, each once');
  assert.strictEqual(job.phase[c.start - 1], PH.NONE, 'the print before it is not part of it'); assert.strictEqual(job.phase[c.ret], PH.NONE, 'nor is the print after');
  assert.ok(job.flags[c.ret] & C.FL_EXTRUDE, 'the return ends at the first extrusion');
  for (let k = c.flushA; k <= c.flushB; k++) if (job.feat[k] === 18) assert.strictEqual(job.phase[k], PH.FLUSH, 'the flush moves are the flush phase');
  // times
  assert.ok(Math.abs(c.t1 - c.t0 - c.segs.reduce((a, g) => a + g.t1 - g.t0, 0)) < 1e-6, 'the phases add up to the change');
  assert.deepStrictEqual(c.segs.map((g) => g.ph), [PH.PREP, PH.UNLOAD, PH.LOAD, PH.FLUSH, PH.WIPE, PH.RETURN].filter((p) => c.segs.some((g) => g.ph === p)), 'segments are in order');
  const un = c.segs.find((g) => g.ph === PH.UNLOAD), ld = c.segs.find((g) => g.ph === PH.LOAD);
  assert.ok(Math.abs(un.t1 - un.t0 - 29) < 1e-6, 'the unload phase lasts the unload time');
  assert.ok(ld.t1 - ld.t0 >= 25 && ld.t1 - ld.t0 < 26, 'the load phase lasts the load time plus the short drive to the purge spot');
  assert.strictEqual(C.changeAt(job, (c.t0 + c.t1) / 2), c, 'a time inside it finds it'); assert.strictEqual(C.changeAt(job, c.t0 - 1), null); assert.strictEqual(C.changeAt(job, c.t1 + 0.001), null);
  console.log('change found, phased and timed: unload', un.t1 - un.t0, 's, load', (ld.t1 - ld.t0).toFixed(1), 's');

  // the slicer books these seconds, so the plain (not slicer-aligned) timeline carries them: exactly 54 s more than without the config
  const bare = C.parseGcode(file(false)); C.planJob(bare);
  assert.ok(!job.aligned && !bare.aligned);
  assert.ok(Math.abs((job.total - bare.total) - 54) < 1e-6, 'the printer\'s cut, unload and load add the 54 s: ' + (job.total - bare.total));
  assert.strictEqual(bare.changes.length, 1); assert.ok(!bare.changes[0].segs.some((g) => g.ph === PH.UNLOAD), 'with no time to book there is no unload phase to show');
}

// ---- other shapes of file
{
  const j = C.parseGcode('G90\nM83\nG1 X10 Y10 F3000\nG1 X20 Y10 E1\nM620 S1A\nT1\nG1 X30 Y10 F3000\nM621 S1A\nG1 X40 Y10 E1\n' + CONFIG); C.planJob(j);
  assert.strictEqual(j.changes.length, 1, 'a change with no flush is still a change (a swap)');
  assert.deepStrictEqual([j.changes[0].flushA, j.changes[0].flushB], [-1, -1]);
  const k2 = C.parseGcode('G90\nM83\nG1 X10 Y10 F3000\nG1 X20 Y10 E1\nT1\nG1 X30 Y10 E1\n' + CONFIG); C.planJob(k2);
  assert.strictEqual(k2.changes.length, 0, 'a plain T1 with no M620 is not an AMS change (and gets no unload/load wait)');
  assert.ok(!Array.prototype.some.call(k2.flags, (f) => f & C.FL_DWELL));
  const m = C.parseGcode(fs.readFileSync(__dirname + '/marlin.gcode', 'utf8')); C.planJob(m);
  assert.strictEqual(m.changes.length, 0, 'no M620 in a Marlin file: no changes');
  const un = C.parseGcode('G90\nM83\nG1 X10 Y10 F3000\nG1 X20 Y10 E1\nM620 S1A\nG1 Z3\nT1\nG1 X30\n'); C.planJob(un);
  assert.strictEqual(un.changes.length, 1, 'an M620 that never closes ends where the file does'); assert.ok(un.changes[0].end <= un.moves);
}

// ---- the generated A1 mini file (layer 25): found, and its waits keep their length when the slicer's own clock is used
{
  const txt = fs.readFileSync(__dirname + '/bambu.gcode', 'utf8');
  const a = C.parseGcode(txt); C.planJob(a);
  assert.strictEqual(a.changes.length, 1, 'one change in the generated Bambu file'); assert.ok(a.aligned, 'it has slicer markers, so its clock is the slicer\'s');
  const b = C.parseGcode(txt + CONFIG); C.planJob(b);
  assert.strictEqual(b.changes.length, 1);
  const c = b.changes[0];
  assert.ok(Math.abs(b.dur[c.unload] - 29) < 1e-3 && Math.abs(b.dur[c.load] - 25) < 1e-3, 'fixed waits keep their length in the slicer-aligned clock: ' + b.dur[c.unload] + ', ' + b.dur[c.load]);
  assert.ok(c.t1 > c.t0 + 54, 'the whole change lasts longer than its two waits');
  // everything else still tiles the timeline: no gaps, no overlaps, strictly ordered
  for (let k = 1; k < b.moves; k++) assert.ok(b.t0[k] + 1e-9 >= b.t0[k - 1] + b.dur[k - 1] - 1e-6, 'moves do not overlap at ' + k);
  assert.ok(Math.abs(b.t0[b.moves - 1] + b.dur[b.moves - 1] - b.total) < 1e-3, 'and they end at the total');
  console.log('generated file: unload', b.dur[c.unload], 'load', b.dur[c.load], 'change', (c.t1 - c.t0).toFixed(1), 's of', b.total.toFixed(1));
}
console.log('change core: ok');
