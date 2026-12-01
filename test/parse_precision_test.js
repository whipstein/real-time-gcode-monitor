// The parser keeps the head position in double precision. The points array is Float32 (4 microns off at X 64..128, 8 at 128..256), so a
// move measured against it from a point that is not exactly representable (X98.72) came out a few microns long: an unretract (`G1 E1`)
// after a travel there counted as an extrusion of "length" 0.000003, and was drawn as a disc as wide as three nozzles.
const C = require('../src/core.js');
let bad = 0;
const fail = (m) => { console.error('  FAIL', m); bad++; };
const count = (job, bit) => { let c = 0; for (let k = 0; k < job.moves; k++) if (job.flags[k] & bit) c++; return c; };
const parse = (lines) => C.parseGcode(['G90', 'M83', ...lines, '; filament_diameter = 1.75', '; nozzle_diameter = 0.4', ''].join('\n'), {});

// 1. the case from a real print: a travel, a Z hop, then the unretract
{
  const job = parse(['G1 X80 Y80 F12000', ';LAYER_CHANGE', ';Z:0.2', ';HEIGHT:0.2', 'G1 E-0.8 F1800', 'G0 X98.72 Y93.522 F12000', 'G1 Z.2 F600', 'G1 E0.8 F1800', ';TYPE:Outer wall',
    'G1 X105.1 Y93.522 E0.3 F3000', 'G1 X105.1 Y100.7 E0.3']);
  if (count(job, C.FL_EXTRUDE) !== 2) fail('the case from the print: expected 2 extrusions, got ' + count(job, C.FL_EXTRUDE));
  if (count(job, C.FL_EONLY) !== 2) fail('the case from the print: expected the retract and the unretract as E-only moves, got ' + count(job, C.FL_EONLY));
}
// 2. the same at many places on the bed: no unretract and no retract ever becomes an extrusion
{
  let seed = 12345; const rnd = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296;
  const lines = ['G1 X10 Y10 F12000', ';LAYER_CHANGE', ';Z:0.2', ';HEIGHT:0.2', ';TYPE:Outer wall'];
  let ext = 0;
  for (let i = 0; i < 400; i++) {
    const x = (rnd() * 250).toFixed(3), y = (rnd() * 250).toFixed(3);
    lines.push('G1 E-0.8 F1800', `G0 X${x} Y${y} F12000`, 'G1 E0.8 F1800');         // retract, travel, unretract
    const x2 = (rnd() * 250).toFixed(3);
    lines.push(`G1 X${x2} E0.2 F3000`); ext++;                                       // one real extrusion
  }
  const job = parse(lines);
  if (count(job, C.FL_EXTRUDE) !== ext) fail(`random bed positions: ${count(job, C.FL_EXTRUDE)} extrusions, expected ${ext}: an E-only move was taken for one`);
  if (count(job, C.FL_EONLY) !== 800) fail('random bed positions: expected 800 E-only moves, got ' + count(job, C.FL_EONLY));
  let maxBead = 0; for (let k = 0; k < job.moves; k++) if ((job.flags[k] & C.FL_EXTRUDE) && job.beadW) maxBead = Math.max(maxBead, job.beadW[k]);
  if (job.beadW && maxBead > 1.3) fail('a bead wider than three times the nozzle: ' + maxBead);
}
// 3. relative XYZ moves and G92 resets do not drift either
{
  const job = parse(['G91', 'G1 X0.1 F600', 'G1 X0.1', 'G1 X0.1', 'G90', 'M83', 'G92 X98.72 Y93.522', 'G1 E-0.8', 'G1 E0.8', 'G1 X99.5 E0.1']);
  if (count(job, C.FL_EXTRUDE) !== 1) fail('after G92: expected 1 extrusion, got ' + count(job, C.FL_EXTRUDE));
}
// 4. the head is put back right after a block the printer does not run
{
  const job = parse(['G1 X98.72 Y93.522 F12000', 'M1002 judge_flag g29_before_print_flag', 'M622 J1', 'G1 X20.31 Y30.17', 'M623',
    'G1 E-0.8 F1800', 'G1 E0.8 F1800', 'G1 X99.5 E0.1 F3000']);
  if (count(job, C.FL_EXTRUDE) !== 1) fail('after a skipped block: expected 1 extrusion, got ' + count(job, C.FL_EXTRUDE));
}
if (bad) { console.error('parse_precision_test: ' + bad + ' failure(s)'); process.exit(1); }
console.log('ok: parse_precision_test');
