// A synthetic printer and a way to score a live clock against it (used by live_track_test.js).
const C = require('../src/core.js');
function makeGcode(layers, seed) {
  let s = seed || 7; const rnd = () => (s = (s * 1664525 + 1013904223) % 4294967296) / 4294967296;
  const FIL = 1.75, H = 0.2, W = 0.42, epm = H * (W - H * (1 - Math.PI / 4)) / (Math.PI * (FIL / 2) ** 2);
  const g = ['G90', 'M83', 'M73 P0 R120'];
  // plan: lengths per layer, so percent markers sit where the time is
  const lens = []; let tot = 0;
  for (let L = 0; L < layers; L++) { const n = 12 + Math.floor(rnd() * 70); lens.push(n); tot += n; }
  let cum = 0;
  for (let L = 0; L < layers; L++) {
    const z = H * (L + 1);
    g.push(';LAYER_CHANGE', ';Z:' + z.toFixed(2), ';HEIGHT:0.2', 'M73 L' + (L + 1), 'G1 Z' + z.toFixed(2) + ' F600', ';TYPE:Sparse infill', 'G0 X20 Y20 F12000');
    let x = 20, y = 20;
    for (let i = 0; i < lens[L]; i++) {
      const nx = (i % 2 === 0) ? 120 : 20, ny = 20 + (i + 1) * 1.0;
      g.push('G1 X' + nx + ' Y' + ny.toFixed(2) + ' E' + (Math.hypot(nx - x, ny - y) * epm).toFixed(5) + ' F4800'); x = nx; y = ny;
      cum++;
      const pct = Math.floor(100 * cum / tot);
      if (pct !== Math.floor(100 * (cum - 1) / tot)) g.push('M73 P' + pct + ' R' + Math.max(0, Math.round(120 * (1 - cum / tot))));
    }
  }
  return g.join('\n');
}
function makeJob(layers, seed) { const job = C.parseGcode(makeGcode(layers, seed)); C.planJob(job); return job; }
function lcg(seed) { let s = seed; return () => (s = (s * 1664525 + 1013904223) % 4294967296) / 4294967296; }

// the printer's state for true plan time T
function reportAt(job, T, extra) {
  const so = job.layers[0].start ? 1 : 0, N = C.layerCount(job);
  const k = C.moveAt(job, T);
  const layer = Math.max(0, job.layer[k] + 1 - so);
  let percent = 0;
  for (const mk of job.m73) { if (mk.move < job.moves && job.t0[mk.move] <= T) percent = mk.p; else break; }
  return Object.assign({ state: 'running', layer, total: N, percent, stage: 0, speed_pct: 100, line: job.line ? job.line[k] : 0 }, extra || {});
}
module.exports = { makeGcode, makeJob, lcg, reportAt };
