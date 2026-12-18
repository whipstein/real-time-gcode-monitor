// A printer that takes its own time over each kind of line, and a way to watch it print (used by time_model_test.js): a G-code file with
// the kinds of line the learned timing tells apart, a start block and AMS filament changes; the printer's real times (a model with known
// coefficients applied to a second copy of the file); and the reports it sends, run through the tracker the way the tab does.
const C = require('../src/core.js');
function lcg(seed) { let s = seed; return () => (s = (s * 1664525 + 1013904223) % 4294967296) / 4294967296; }
const FIL = 1.75, H = 0.2, W = 0.42, EPM = H * (W - H * (1 - Math.PI / 4)) / (Math.PI * (FIL / 2) ** 2);

function makeRich(layers, seed, opt) {
  opt = opt || {};
  const rnd = lcg(seed || 5), g = [], f = (v) => v.toFixed(3);
  g.push('G90', 'M83', 'M73 P0 R120');
  // the start G-code: moves, a wait and a purge line, before the first layer
  g.push('G1 X10 Y10 F12000', 'G1 X230 Y10 F6000', 'G4 P20000', 'G1 X20 Y5 F6000', 'G1 X120 Y5 E' + f(100 * EPM * 2) + ' F1200', 'G1 X20 Y8 F9000', 'G1 X200 Y8 E' + f(180 * EPM * 2) + ' F1200');
  const lay = [];
  let total = 0;
  for (let L = 0; L < layers; L++) {
    const bottom = L < 3, top = L % 20 >= 17, sup = L >= 5 && L < 15;
    const p = { walls: 1 + Math.floor(rnd() * 3), infill: bottom || top ? 0 : 8 + Math.floor(rnd() * 40), surf: bottom || top ? 10 + Math.floor(rnd() * 25) : 0, sup: sup ? Math.floor(rnd() * 20) : 0, bottom, top,
               change: !!(opt.changeEvery && L > 0 && L % opt.changeEvery === 0) };
    lay.push(p); total += p.walls * 8 + p.infill + p.surf + p.sup + (p.change ? 12 : 0);
  }
  let cum = 0, lastPct = 0, chg = 0;
  const seg = (type, n, w, x0, y0, feed) => {
    g.push(';TYPE:' + type);
    let x = x0, y = y0;
    for (let i = 0; i < n; i++) {
      const nx = (i % 2 === 0) ? x0 + w : x0, ny = y0 + (i + 1) * 0.8;
      g.push('G1 X' + f(nx) + ' Y' + f(ny) + ' E' + f(Math.hypot(nx - x, ny - y) * EPM) + ' F' + feed); x = nx; y = ny;
      cum++; const pct = Math.min(99, Math.floor(100 * cum / total));
      if (pct > lastPct) { lastPct = pct; g.push('M73 P' + pct + ' R' + Math.max(1, Math.round(120 * (1 - cum / total)))); }
    }
  };
  for (let L = 0; L < layers; L++) {
    const z = H * (L + 1), p = lay[L];
    g.push(';LAYER_CHANGE', ';Z:' + z.toFixed(2), ';HEIGHT:0.2', 'M73 L' + (L + 1), 'G1 Z' + z.toFixed(2) + ' F600');
    g.push('G0 X20 Y20 F12000');
    if (p.change) {
      chg++;
      g.push('; toolchange #' + chg, 'G1 E-2 F1800', 'M620 S' + (chg % 2) + 'A', 'G1 Z' + (z + 3.4).toFixed(2) + ' F1200', 'G1 X267 F18000', 'M620.11 S0', 'T' + (chg % 2),
             'M620.10 A1 F429 L72', 'G1 Y128 F9000', '; FLUSH_START', 'G1 E23.7 F429', 'G1 E1 F50', 'G1 E11 F429', '; FLUSH_END', 'G1 E-2 F1800',
             'G1 X-38.2 F18000', 'G1 X-48.2 F3000', 'G1 X-38.2 F18000', 'M621 S' + (chg % 2) + 'A', 'G1 X70 Y52 F18000', 'G1 Z' + z.toFixed(2) + ' F1200', 'G0 X20 Y20 F12000');
      seg('Prime tower', 12, 40, 200, 150, 4800);
    }
    if (p.bottom) seg('Bottom surface', p.surf, 100, 20, 20, 2400);
    seg('Outer wall', p.walls * 8, 120, 20, 20, 3000);
    seg('Inner wall', p.walls * 4, 110, 22, 22, 6000);
    if (p.sup) seg('Support', p.sup, 60, 100, 100, 6000);
    if (p.infill) seg('Sparse infill', p.infill, 100, 30, 30, 9000);
    if (p.top) seg('Top surface', p.surf, 100, 20, 20, 2400);
  }
  g.push('; machine_unload_filament_time = 29', '; machine_load_filament_time = 25');
  return g.join('\n');
}

// coefficient order: Walls, Infill, Surfaces, Supports, Tower and purge, Other, Travel, Waits | layer change | change: fixed, motion | start: fixed, motion
const TRUTH = [1.15, 0.90, 1.25, 1.10, 1.30, 1.00, 1.05, 1.00, 0.7, 22, 1.1, 95, 1.2, 0, 0];      // (the last two: the first layer goes as the others do)
const model = (theta, key) => ({ theta: theta, f: 1, key: key || 'p|2', n: 100, prints: 3 });
function plan(text, align) { const j = C.parseGcode(text); C.planJob(j, { align: !!align }); return j; }
function truthJob(text, theta) { const j = plan(text, false); if (!C.applyLearned(j, model(theta || TRUTH))) throw new Error('truth model rejected'); return j; }

// the printer's state when it has been printing for T real seconds (the truth job's clock)
function stateAt(truth, T, extra) {
  const so = truth.layers[0].start ? 1 : 0, N = C.layerCount(truth);
  if (T >= truth.total) return Object.assign({ state: 'finished', layer: N, total: N, percent: 100, stage: 255, speed_pct: 100, speed_level: 2 }, extra || {});
  const k = C.moveAt(truth, T), layer = Math.max(0, truth.layer[k] + 1 - so);
  let percent = 0;
  for (const mk of truth.m73) { if (mk.move < truth.moves && truth.t0[mk.move] <= T) percent = mk.p; else break; }
  const inChange = (truth.changes || []).some((c) => T >= c.t0 && T < c.t1);
  const stage = layer === 0 ? 2 : inChange ? 4 : 0;
  return Object.assign({ state: 'running', layer, total: N, percent, stage, speed_pct: 100, speed_level: 2, line: -1 }, extra || {});
}
// where the truth job is, as a time of another timing of the same file
function otherTime(truth, other, T) {
  const k = C.moveAt(truth, T), d = truth.dur[k], f = d > 0 ? Math.max(0, Math.min(1, (T - truth.t0[k]) / d)) : 0;
  return other.t0[k] + f * other.dur[k];
}
function realTime(truth, job, t) {      // the printer's time at which it is where `job` has its clock at t
  const k = C.moveAt(job, t), d = job.dur[k], f = d > 0 ? Math.max(0, Math.min(1, (t - job.t0[k]) / d)) : 0;
  return truth.t0[k] + f * truth.dur[k];
}

/* One print, watched: the tracker, the learned timing's rows, and a replay clock kept the way the tab keeps it. Returns the tracker, the clock's
   error in real seconds, and what became of the rows. text: the file; mdl: the model the job is timed with (null = the plan); */
function watch(text, mdl, seed, opt) {
  opt = opt || {};
  const rnd = lcg(seed || 3), job = plan(text, false), truth = truthJob(text, opt.truth);
  if (mdl) assert(C.applyLearned(job, mdl), 'the model is accepted');
  const trk = C.liveTracker();
  const errs = [], errT = [], lat = 0.4, dt = 0.1, idle = 12;
  let w = 0, nextRep = 0, win = null, rate = 0, simT = 0, st = null;
  const start = idle, so = truth.layers[0].start ? 1 : 0, printing = so ? truth.layers[so].t0 + 2 : 0;      // (measured from layer 1 on: in the setup before it the clock waits for the printer)
  while (w < start + truth.total + 40 && w < 40000) {
    w += dt;
    const T = w - start;                       // the printer's own seconds into the print
    if (w >= nextRep) {
      nextRep = w + 1 + rnd() * 0.7;
      st = T < lat ? { state: 'idle', layer: -1, total: 0, percent: -1, stage: 0, speed_pct: 100, speed_level: 2 } : stateAt(truth, T - lat);
      if (st.state === 'running' || st.state === 'finished') st.total = C.layerCount(job);
      const r = C.liveWindow(job, st); win = r.win; rate = r.rate;
      const steady = st.state === 'running' && [-1, 0, 255].includes(st.stage);
      C.liveObserve(trk, job, st, win, w, C.liveSpeed(st, job), steady);
    }
    if (win && st && st.state === 'running') {
      simT = C.liveClock(trk, simT, dt, w, win, rate * trk.k);
      if (T > Math.max(30, printing) && T < truth.total - 5) { errs.push(realTime(truth, job, simT) - T); errT.push(T); }
    }
  }
  const rms = Math.sqrt(errs.reduce((s, e) => s + e * e, 0) / Math.max(1, errs.length));
  return { trk, job, truth, rms, errs, errT, rows: trk.tm.rows.length, eps: trk.tm.eps.length };
}
const assert = require('assert');
module.exports = { makeRich, TRUTH, model, plan, truthJob, stateAt, watch, lcg, otherTime, realTime };
