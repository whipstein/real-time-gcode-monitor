// Live follow: windows from the printer's layer / percent, and the clock that stays inside them.
// Needs bambu.gcode (python3 gen_gcode.py bambu bambu.gcode).
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');

const job = C.parseGcode(fs.readFileSync(__dirname + '/bambu.gcode', 'utf8'));
C.planJob(job);
const N = C.layerCount(job);
assert.strictEqual(N, 50, 'layer count');
console.log('layers', N, 'total', job.total.toFixed(1), 's, m73', job.m73.length);

// ---- layer windows: start block, then contiguous layers
const w0 = C.layerWindow(job, 0), w1 = C.layerWindow(job, 1);
assert.ok(job.layers[0].start, 'a start block exists');
assert.strictEqual(w0.lo, job.layers[0].t0);
assert.ok(Math.abs(w0.hi - w1.lo) < 1e-9, 'start block runs into layer 1');
for (let L = 1; L < N; L++) {
  const a = C.layerWindow(job, L), b = C.layerWindow(job, L + 1);
  assert.ok(a.lo <= a.hi && Math.abs(a.hi - b.lo) < 1e-9, 'layers are contiguous at ' + L);
}
assert.ok(Math.abs(C.layerWindow(job, N).hi - job.total) < 1e-6, 'the last layer ends the print');
assert.deepStrictEqual(C.layerWindow(job, 999), C.layerWindow(job, N), 'a layer past the end clamps');

// ---- percent windows: contiguous, increasing, covering the print
let prev = C.percentWindow(job, 0);
assert.strictEqual(prev.lo, 0);
for (let p = 1; p <= 99; p++) {
  const w = C.percentWindow(job, p);
  assert.ok(w.lo >= prev.lo - 1e-9 && w.hi >= w.lo, 'percent window ' + p + ' is ordered');
  assert.ok(w.lo <= prev.hi + 1e-6 && w.hi > w.lo, 'percent windows touch or overlap, and have a length, at ' + p + ': ' + prev.hi + ' vs ' + w.lo);
  const exact = job.m73.find((mk) => mk.p === p), before = job.m73.filter((mk) => mk.p < p).pop(), after = job.m73.find((mk) => mk.p > p);
  if (!exact && before && after) {        // a percent the file has no marker for (the printer counted it itself): between the markers on either side
    const tb = job.t0[before.move], ta = after.move < job.moves ? job.t0[after.move] : job.total;
    assert.ok(Math.abs(w.lo - tb) < 1e-6 && w.hi >= ta - 1e-6, 'percent ' + p + ' without a marker: ' + JSON.stringify(w) + ' vs ' + tb + '..' + ta);
  }
  prev = w;
}
assert.ok(Math.abs(C.percentWindow(job, 99).hi - job.total) < 1e-6 || C.percentWindow(job, 99).hi <= job.total);
assert.strictEqual(C.percentWindow({ m73: [], total: 10 }, 5), null, 'no markers, no percent window');
assert.strictEqual(C.percentWindow(job, -1), null);

// ---- a truthful printer: report layer and percent for true time T
const so = job.layers[0].start ? 1 : 0;
function printerAt(T) {
  const k = C.moveAt(job, T);
  const layer = Math.max(0, job.layer[k] + 1 - so);
  let percent = 0;
  for (const mk of job.m73) { if (mk.move < job.moves && job.t0[mk.move] <= T) percent = mk.p; else break; }
  return { state: 'running', layer, total: N, percent };
}

// the window we derive must contain the true time
let held = 0;
for (let T = 0.5; T < job.total; T += job.total / 400) {
  const r = C.liveWindow(job, printerAt(T));
  assert.ok(r.matches && r.win, 'window at ' + T);
  if (r.setup) {                          // getting ready: the clock waits at the last place the printer is known to have reached
    assert.ok(T < C.setupEnd(job) + 1e-6 && r.win.lo <= T + 1e-6 && r.win.hi === r.win.lo && r.rate === 0, 'held in setup at ' + T); held++; continue;
  }
  assert.ok(T >= r.win.lo - 1e-6 && T <= r.win.hi + 1e-6, `T=${T.toFixed(2)} outside window ${r.win.lo.toFixed(2)}..${r.win.hi.toFixed(2)}`);
}

// ---- states
const mid = job.total / 2, mst = printerAt(mid);
assert.strictEqual(C.liveWindow(job, Object.assign({}, mst, { state: 'paused' })).rate, 0, 'paused stops the clock');
assert.strictEqual(C.liveWindow(job, mst).rate, 1);
const fin = C.liveWindow(job, { state: 'finished', layer: N, total: N, percent: 100 });
assert.deepStrictEqual(fin.win, { lo: job.total, hi: job.total });
assert.strictEqual(C.liveWindow(job, { state: 'idle', layer: 0, total: 0, percent: 0 }).win, null);
assert.strictEqual(C.liveWindow(job, { state: 'failed', layer: 3, total: N, percent: 4 }).win, null);
const heat = C.liveWindow(job, { state: 'prepare', layer: 0, total: N, percent: 0 });
assert.ok(heat.win && heat.win.hi <= C.layerWindow(job, 1).lo + 1e-9, 'heating stays in the start block');

// ---- the setup (everything before layer 1) takes as long as it takes: the clock waits for the printer, and does not run through it
assert.ok(held > 0, 'some of the print is setup');
{
  const end = C.setupEnd(job);
  assert.ok(end > 0 && Math.abs(end - C.layerWindow(job, 1).lo) < 1e-6, 'setup ends where layer 1 begins: ' + end);
  const run = (t, st, secs) => { const trk = C.liveTracker(); for (let i = 0; i < secs; i++) { const s = Object.assign({ state: 'running', total: N, percent: 0, speed_pct: 100 }, st), r = C.liveWindow(job, s);
    C.liveObserve(trk, job, s, r.win, 100 + i, 1, false); t = C.liveClock(trk, t, 1, 100 + i, r.win, r.rate); } return t; };
  for (const stage of [2, 13, 14, 49, 54, 1, 8, 24, 22, 0, -1]) assert.strictEqual(run(0, { layer: 0, stage }, 600), 0, 'ten minutes of stage ' + stage + ' before layer 1: the clock has not moved');
  // a new print while the clock is still at the end of the one before: the clock goes to the beginning of the setup, not to the end of it
  assert.strictEqual(run(job.total, { layer: 0, stage: 13 }, 2), 0, 'from the end of the print before');
  // "preparing": the printer still says the layer and percent of the print before
  const prep = C.liveWindow(job, { state: 'prepare', layer: N, total: N, percent: 100, stage: 255 });
  assert.deepStrictEqual([prep.win, prep.rate, prep.setup], [{ lo: 0, hi: 0 }, 0, true], 'the last print\'s layer and percent are not this print\'s');
  // layer 1: running again
  const one = C.liveWindow(job, { state: 'running', layer: 1, total: N, percent: 0, stage: 0 });
  assert.ok(one.setup === false && one.rate === 1 && one.win.hi > one.win.lo, 'layer 1: the clock runs');
  // in the print: cleaning the nozzle, heating, levelling hold the clock; printing and the filament changes the plan has do not
  for (const stage of [14, 49, 1, 2, 8, 10]) assert.strictEqual(C.liveWindow(job, Object.assign({}, mst, { stage })).rate, 0, 'stage ' + stage + ' in the print: not printing, the clock waits');
  for (const stage of [0, -1, 255, 4, 22, 24, undefined]) assert.strictEqual(C.liveWindow(job, Object.assign({}, mst, { stage })).rate, 1, 'stage ' + stage + ' in the print: the clock runs');
}

// a different file than the one printing: layer counts differ, so only the percent is trusted
const wrong = C.liveWindow(job, Object.assign({}, mst, { total: N + 7 }));
assert.strictEqual(wrong.matches, false);
const pw = C.percentWindow(job, mst.percent);
assert.deepStrictEqual(wrong.win, pw, 'mismatch falls back to the percent window');
// unknown total (older firmware): treated as matching
assert.strictEqual(C.liveWindow(job, Object.assign({}, mst, { total: 0 })).matches, true);

// ---- the clock
const win = { lo: 100, hi: 160 };
assert.strictEqual(C.liveAdvance(130, 0.5, win, 1), 130.5, 'runs inside the window');
assert.strictEqual(C.liveAdvance(159.9, 0.5, win, 1), 160, 'stops at the end of the window');
assert.strictEqual(C.liveAdvance(160, 0.5, win, 1), 160, 'waits at the end');
assert.strictEqual(C.liveAdvance(130, 0.5, win, 0), 130, 'paused: no motion');
assert.strictEqual(C.liveAdvance(10, 0.016, win, 1), 100, 'far behind: jump');
const eased = C.liveAdvance(98, 0.016, win, 1);
assert.ok(eased > 98 && eased <= 100, 'a little behind: ease up');
assert.strictEqual(C.liveAdvance(162, 0.5, win, 1), 162, 'a little ahead: wait');
assert.strictEqual(C.liveAdvance(400, 0.5, win, 1), 160, 'far ahead: drop back');
assert.strictEqual(C.liveAdvance(5, 0.5, null, 1), 5, 'no window: hold');

// ---- whole-print runs against printers that are on time, slow and fast.
// reports arrive once a second and half a second late; the clock draws at 60 fps
function run(speed, label) {
  const dt = 1 / 60;
  let truth = 0, t = 0, st = printerAt(0), r = C.liveWindow(job, st), lastReport = 0;
  const pending = [];
  let maxAhead = 0, maxBehind = 0, frames = 0;
  while (truth < job.total - 1) {
    truth += dt * speed; frames++;
    if (truth - lastReport >= 1) { lastReport = truth; pending.push({ at: truth + 0.5, st: printerAt(truth) }); }
    while (pending.length && pending[0].at <= truth) { st = pending.shift().st; r = C.liveWindow(job, st); }
    t = C.liveAdvance(t, dt, r.win, r.rate);
    if (truth < C.setupEnd(job) + 2 * speed) { assert.ok(truth > C.setupEnd(job) || t === 0, 'the clock waits in the setup'); continue; }      // (from layer 1 on: in the setup the clock waits)
    maxAhead = Math.max(maxAhead, t - truth); maxBehind = Math.max(maxBehind, truth - t);
  }
  console.log(`${label}: printer at ${speed}× plan -> clock never ahead by more than ${maxAhead.toFixed(2)} s, never behind by more than ${maxBehind.toFixed(2)} s`);
  return { maxAhead, maxBehind };
}
const longest = Math.max(...job.layers.map(l => l.t1 - l.t0));
const onTime = run(1, 'on time'), slow = run(0.9, 'slow   '), fast = run(1.15, 'fast   ');
assert.ok(onTime.maxAhead < 2 && onTime.maxBehind < 2, 'on-time printer: tight');
assert.ok(slow.maxAhead < 2.5, 'a slow printer never has the clock out in front of it');
assert.ok(fast.maxBehind <= longest + 2, 'a fast printer drags the clock back within a layer');
console.log('live core: ok');

// ---- the end of the print: while the printer still prints, the clock waits at the last line printed, not in the end G-code
{
  const fs = require('fs');
  const j = C.parseGcode(fs.readFileSync(__dirname + '/bambu.gcode', 'utf8')); C.planJob(j, { align: true });
  const N = C.layerCount(j), pe = C.printEnd(j);
  assert(pe < j.total - 1, 'the file has an end G-code after its last printed line (' + pe.toFixed(1) + ' of ' + j.total.toFixed(1) + ' s)');
  assert(j.flags[j._peK] & C.FL_EXTRUDE);
  for (let k = j._peK + 1; k < j.moves; k++) assert(!(j.flags[k] & C.FL_EXTRUDE), 'nothing prints after it');
  const run = C.liveWindow(j, { state: 'running', layer: N, total: N, percent: -1, stage: 0 }).win;
  assert(run.hi === pe && run.lo < pe, 'running in the last layer: up to the last printed line ' + JSON.stringify(run));
  const lastPrinted = j.m73.filter((mk) => j.t0[mk.move] < pe).pop().p;          // the percent the printer shows while it prints the last lines
  const pct = C.liveWindow(j, { state: 'running', layer: -1, total: 0, percent: lastPrinted, stage: 0 }).win;
  assert(pct.hi <= pe + 1e-9 && pct.lo < pe, 'the percent alone too ' + JSON.stringify(pct));
  const after = C.liveWindow(j, { state: 'running', layer: N, total: N, percent: 99, stage: 0 }).win;
  assert(after.lo >= pe && after.hi === j.total, 'a percent whose window is all end G-code: the printer is there ' + JSON.stringify(after));
  // a file whose markers stop short of the printer's percent: the printer is past the last one, not pinned to the very end
  const cut = Object.assign({}, j, { m73: j.m73.filter((mk) => mk.p <= 96) }), last = cut.m73[cut.m73.length - 1];
  const beyond = C.percentWindow(cut, 99);
  assert(Math.abs(beyond.lo - j.t0[last.move]) < 1e-9 && beyond.hi === j.total, 'past the last marker ' + JSON.stringify(beyond));
  const paused = C.liveWindow(j, { state: 'paused', layer: N, total: N, percent: -1, stage: 0 }).win;
  assert(paused.hi === pe);
  const fin = C.liveWindow(j, { state: 'finished', layer: N, total: N, percent: 100 }).win;
  assert(fin.lo === j.total && fin.hi === j.total, 'finished: the end of the print');
  const mid = C.liveWindow(j, { state: 'running', layer: 3, total: N, percent: 5, stage: 0 }).win, lw = C.layerWindow(j, 3);
  assert(mid.lo >= lw.lo && mid.hi <= lw.hi && mid.hi < pe, 'other layers as before');
  // the clock run on at the printer's pace stops there, and the time left is not zero
  const trk = C.liveTracker(); let t = run.lo;
  for (let i = 0; i < 4000; i++) t = C.liveClock(trk, t, 0.05, 1000 + i * 0.05, run, 1);
  assert(Math.abs(t - pe) < 1e-6 && j.total - t > 1, 'held at ' + t.toFixed(2) + ', ' + (j.total - t).toFixed(1) + ' s of end G-code left to play');
  // retimed (a learned model), the place moves with the times
  const before = C.printEnd(j);
  const m = { theta: [1.3, 1.3, 1.3, 1.3, 1.3, 1, 1.2, 1, 0, 0, 1, 0, 1], f: 1, key: 'p|2', n: 100, prints: 2 };
  if (C.applyLearned(j, m)) assert(Math.abs(C.printEnd(j) - before) > 1 && C.printEnd(j) === j.t0[j._peK] + j.dur[j._peK], 'follows a retiming');
  console.log('end of print: the clock waits at the last printed line (' + (j.total - pe).toFixed(1) + ' s of end G-code) until the printer finishes: ok');
}
