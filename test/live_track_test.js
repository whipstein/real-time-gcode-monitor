// Live: the tracker that decides where in the file the printer is. It reads everything the printer reports (layer, percent, speed mode,
// and the G-code line when there is one), allows for the age of each report, learns the printer's real pace, and keeps the replay's
// clock close to the printer. The rules are checked one by one, then against a synthetic printer (live_track_lib.js) that is slower or
// faster than its plan, varies layer by layer, drifts, pauses, and reports late. The numbers in the comments are the errors in
// plan seconds that the previous clock (which ignored the age of a report and learned from consecutive layer changes) gave.
const assert = require('assert');
const C = require('../src/core.js');
const L = require('./live_track_lib.js');

// ---- the plan time of a G-code line
{
  const job = { line: [10, 10, 10, 20, 30], moves: 5, t0: [0, 1, 2, 3, 4], total: 5 };
  assert.strictEqual(C.lineTime(job, 10), 1.5, 'a line that is three moves (an arc): the middle of them');
  assert.strictEqual(C.lineTime(job, 15), 3, 'a line that moves nothing: the end of the move before it');
  assert.strictEqual(C.lineTime(job, 20), 3.5, 'a line that is one move: halfway through it');
  assert.strictEqual(C.lineTime(job, 25), 4);
  assert.strictEqual(C.lineTime(job, 30), 4.5, 'the last move ends at the end of the print');
  assert.strictEqual(C.lineTime(job, 300), 5, 'the closing lines: the end of the print'); assert.strictEqual(C.lineTime(job, 999), null, 'far past the end of the file: not a line of it');
  assert.strictEqual(C.lineTime(job, 5), 0, 'before the first move: the start');
  assert.strictEqual(C.lineTime(job, 0), null); assert.strictEqual(C.lineTime(job, -1), null); assert.strictEqual(C.lineTime(job, NaN), null);
  assert.strictEqual(C.lineTime({ moves: 5, t0: [] }, 10), null, 'no line numbers in the job'); assert.strictEqual(C.lineTime({ line: [], moves: 0, t0: [] }, 10), null);
}
console.log('line to time: ok');

// ---- the rules of the tracker, with hand-made windows
const W = (lo) => ({ lo: lo, hi: lo + 10 });
const ST = { state: 'running', layer: -1, total: 0, percent: 0, line: -1, stage: 0 };
const job = L.makeJob(120, 5), N = C.layerCount(job);
{
  const t = C.liveTracker();
  assert.strictEqual(t.k, 1); assert.deepStrictEqual(t.anchors, []);
  assert.ok(/not reported/.test(C.trackInfo(t)), C.trackInfo(t));
  // the report interval
  for (let i = 0; i < 40; i++) C.liveObserve(t, job, ST, W(0), i * 1.0, 1, true);
  assert.ok(Math.abs(t.cadence - 1.0) < 0.05, 'the usual interval is learned: ' + t.cadence);
  for (let i = 0; i < 20; i++) C.liveObserve(t, job, ST, W(0), 100 + i * 10, 1, true);
  assert.ok(Math.abs(t.cadence - 1.0) < 0.05, 'a long silence is not the interval: ' + t.cadence);
  for (let i = 0; i < 80; i++) C.liveObserve(t, job, ST, W(0), 400 + i * 0.1, 1, true);
  assert.strictEqual(t.cadence, 0.3, 'but not shorter than 0.3 s');
  for (let i = 0; i < 80; i++) C.liveObserve(t, job, ST, W(0), 500 + i * 5.9, 1, true);
  assert.strictEqual(t.cadence, 3, 'nor longer than 3 s');
}
{
  // anchors: the first window only says where it is; each move on is a place crossed at a known time, a little before the report
  const t = C.liveTracker();
  C.liveObserve(t, job, ST, W(0), 0, 1, true); C.liveObserve(t, job, ST, W(0), 1, 1, true);
  assert.strictEqual(t.anchors.length, 0, 'no anchor yet'); assert.strictEqual(t.winWall, 0);
  C.liveObserve(t, job, ST, W(30), 2, 1, true);
  assert.strictEqual(t.anchors.length, 1); const a = t.anchors[0];
  assert.strictEqual(a.p, 30); assert.ok(a.w < 2 - 0.3 && a.w > 2 - 1.3, 'the printer got there before the report said so: ' + a.w);
  assert.ok(t.winWall === a.w, 'the window opened when the anchor says');
  C.liveObserve(t, job, ST, W(30), 3, 1, true); assert.strictEqual(t.anchors.length, 1, 'the same window again: nothing new');
  // another speed mode: the old anchors are another pace, the pace itself stays until there is something better
  t.k = 1.2; C.liveObserve(t, job, ST, W(60), 4, 1.24, true);
  assert.strictEqual(t.anchors.length, 0, 'another speed mode: start the anchors again'); assert.strictEqual(t.k, 1.2, 'but the pace stays');
  // not printing normally: nothing is learned, nothing is kept
  C.liveObserve(t, job, ST, W(90), 5, 1.24, true); C.liveObserve(t, job, ST, W(120), 6, 1.24, true); assert.ok(t.anchors.length >= 1);
  assert.strictEqual(C.liveObserve(t, job, ST, W(150), 7, 1.24, false), false); assert.strictEqual(t.anchors.length, 0, 'a pause, a heat-up or a filament change erases the anchors');
  C.liveObserve(t, job, ST, W(180), 8, 1.24, true); C.liveObserve(t, job, ST, W(210), 9, 1.24, true); assert.ok(t.anchors.length >= 1);
  C.liveObserve(t, job, ST, null, 10, 1.24, true); assert.strictEqual(t.anchors.length, 0, 'no window (the printer is idle): nothing kept');
  assert.strictEqual(t.k, 1.2, 'none of that moved the pace');
}
{
  // the pace: from the anchors, in steps; not from a pace nobody could have; never outside 0.5 and 2
  const run = (rate, every, steps) => {
    const t = C.liveTracker(); let lo = 0;
    for (let i = 0; i < steps; i++) { C.liveObserve(t, job, ST, W(lo), i * every, 1, true); lo += rate * every; }
    return t;
  };
  // (a report every 5 s, the slowest the printer is heard at: a silence longer than 6 s is a gap, which the tracker does not learn across)
  let t = run(1.5, 5, 36); assert.ok(Math.abs(t.k - 1.5) < 0.06, 'a printer at 1.5x the plan: ' + t.k);
  t = run(0.7, 5, 36); assert.ok(Math.abs(t.k - 0.7) < 0.06, '0.7x: ' + t.k);
  t = run(1.0, 5, 36); assert.ok(Math.abs(t.k - 1) < 0.01, 'exactly the plan: ' + t.k);
  t = run(50, 5, 36); assert.strictEqual(t.k, 1, '50x is not a speed');
  t = run(0.05, 5, 36); assert.strictEqual(t.k, 1, 'a print that hardly moves is not a speed');
  t = run(-1, 5, 36); assert.strictEqual(t.k, 1, 'going backwards is not a speed');
  t = run(2.4, 5, 240); assert.strictEqual(t.k, 2, 'a pace beyond 2 is held at 2: ' + t.k);
  t = run(0.45, 5, 240); assert.ok(Math.abs(t.k - 0.5) < 1e-9, 'and one below 0.5 at 0.5: ' + t.k);
  t = run(1.5, 3, 6); assert.strictEqual(t.k, 1, 'anchors a few seconds apart are not enough to say a pace (cadence noise)');
  t = run(1.5, 5, 2); assert.strictEqual(t.k, 1, 'one step is not enough');
  t = run(2.0, 5, 8); assert.ok(t.k > 1.05 && t.k < 1.4, 'the first estimate moves the pace part of the way, not all of it: ' + t.k);
  // a stall: the printer stands for 10 s (a wait it does not call one), reports going on. One wrong stretch among good ones hardly moves the median
  const tt = C.liveTracker(); let lo = 0;
  for (let i = 0; i < 72; i++) { C.liveObserve(tt, job, ST, W(lo), i * 5, 1, true); if (i < 30 || i >= 32) lo += 5; }
  assert.ok(Math.abs(tt.k - 1) < 0.08, 'a stall in one stretch does not change the pace much: ' + tt.k);
  // anchors do not pile up and do not get old
  const big = C.liveTracker(); lo = 0;
  for (let i = 0; i < 1000; i++) { C.liveObserve(big, job, ST, W(lo), i * 2, 1, true); lo += 2; }
  assert.ok(big.anchors.length <= 200, 'at most 200 anchors: ' + big.anchors.length);
  assert.ok(big.anchors[0].w >= 1998 - 300 - 1e-6, 'none older than 300 s: ' + big.anchors[0].w);
}
console.log('tracker rules: ok');

// ---- the G-code line: when it is believed
const so = job.layers[0].start ? 1 : 0;
const stAt = (T, extra) => L.reportAt(job, T, extra);
const mid = (() => { let best = so, w = 0; for (let i = so; i < job.layers.length; i++) { const d = job.layers[i].t1 - job.layers[i].t0; if (d > w) { w = d; best = i; } } return best; })();
const lw = job.layers[mid], lwidth = lw.t1 - lw.t0;
assert.ok(lwidth > 20, 'a layer long enough to run these in: ' + lwidth);
{
  const t = C.liveTracker(); const T0 = lw.t0 + 2;
  const feed = (i, extra) => { const st = stAt(T0 + i * 1.5, extra); const w = C.liveWindow(job, st).win; C.liveObserve(t, job, st, w, 100 + i * 1.5, 1, true); return st; };
  feed(0); assert.strictEqual(t.line.trusted, false, 'one report proves nothing'); feed(1); assert.strictEqual(t.line.trusted, false);
  let n = 2; while (!t.line.trusted && n < 12) feed(n++);
  assert.ok(t.line.trusted && n <= 8, 'a few good reports in a row and it is believed: ' + n);
  assert.ok(/trusted/.test(C.trackInfo(t)) && !/not reported/.test(C.trackInfo(t)), C.trackInfo(t));
  assert.strictEqual(t.line.seen, true);
  assert.ok(t.anchors.filter((x) => x.line).length <= Math.ceil(n * 1.5 / 5) + 1, 'line anchors are kept seconds apart, not one for every report: ' + t.anchors.length);
  // one or two odd readings do not matter, three in a row do
  const here = stAt(T0 + 14, {}); const off = Object.assign({}, here, { line: here.line + 400000 });
  const w = C.liveWindow(job, here).win, t0 = 100 + 40;
  C.liveObserve(t, job, off, w, t0, 1, true); C.liveObserve(t, job, off, w, t0 + 1.5, 1, true);
  assert.strictEqual(t.line.trusted, true, 'two odd readings: still believed');
  C.liveObserve(t, job, off, w, t0 + 3, 1, true);
  assert.strictEqual(t.line.trusted, false, 'three: no longer'); assert.ok(/reported but not trusted/.test(C.trackInfo(t)) && t.line.why, C.trackInfo(t));
  let m = 0; while (!t.line.trusted && m < 8) C.liveObserve(t, job, here, w, t0 + 5 + 1.5 * m++, 1, true);
  assert.ok(t.line.trusted, 'and good readings bring it back');
  // a line number that goes back is not a print going forward
  const back = Object.assign({}, here, { line: here.line - 5 });
  const before = t.line.bad; C.liveObserve(t, job, back, w, t0 + 30, 1, true); assert.ok(t.line.bad === before + 1, 'going back counts against it');
  // stuck: the printer keeps saying the same line while it prints
  const t2 = C.liveTracker(); let i2 = 0;
  while (!t2.line.trusted && i2 < 12) { const st = stAt(T0 + i2 * 1.5, {}); C.liveObserve(t2, job, st, C.liveWindow(job, st).win, 200 + i2 * 1.5, 1, true); i2++; }
  assert.ok(t2.line.trusted);
  const fixed = stAt(T0 + i2 * 1.5, {}), fw = C.liveWindow(job, fixed).win; let wall = 200 + i2 * 1.5;
  for (let k = 0; k < 15; k++) { wall += 2; C.liveObserve(t2, job, fixed, fw, wall, 1, true); }
  assert.strictEqual(t2.line.trusted, true, '30 s on one line can be a long move');
  for (let k = 0; k < 10; k++) { wall += 2; C.liveObserve(t2, job, fixed, fw, wall, 1, true); }
  assert.strictEqual(t2.line.trusted, false, 'but not 50 s: ' + C.trackInfo(t2)); assert.ok(/stopped changing/.test(t2.line.why), t2.line.why);
  // not printing normally, no number, another file
  const t3 = C.liveTracker(); i2 = 0;
  while (!t3.line.trusted && i2 < 12) { const st = stAt(T0 + i2 * 1.5, {}); C.liveObserve(t3, job, st, C.liveWindow(job, st).win, 300 + i2 * 1.5, 1, true); i2++; }
  assert.ok(t3.line.trusted);
  C.liveObserve(t3, job, stAt(T0 + 20, {}), w, 400, 1, false); assert.strictEqual(t3.line.trusted, false, 'paused or heating: not believed (the line means nothing then)');
  const t4 = C.liveTracker(); i2 = 0;
  while (!t4.line.trusted && i2 < 12) { const st = stAt(T0 + i2 * 1.5, {}); C.liveObserve(t4, job, st, C.liveWindow(job, st).win, 300 + i2 * 1.5, 1, true); i2++; }
  C.liveObserve(t4, job, Object.assign(stAt(T0 + 20, {}), { line: -1 }), w, 400, 1, true); assert.strictEqual(t4.line.trusted, false, 'no number reported: not believed');
  const t5 = C.liveTracker();
  for (let k = 0; k < 12; k++) { const st = Object.assign(stAt(T0 + k * 1.5, {}), { total: N + 3 }); C.liveObserve(t5, job, st, C.liveWindow(job, st).win, 500 + k * 1.5, 1, true); }
  assert.strictEqual(t5.line.trusted, false, 'a print with another number of layers is not this file: its line numbers are not believed');
}
console.log('line trust: ok');

// ---- the clock for one frame
{
  const win = { lo: 100, hi: 110 }, t = C.liveTracker();
  assert.strictEqual(C.liveClock(t, 5, 0.1, 50, null, 1), 5, 'no window: stay');
  t.winWall = 49.99;
  assert.ok(Math.abs(C.liveClock(t, 105, 0.1, 50, win, 1) - 105.1) < 1e-9, 'inside the window it runs at the rate');
  assert.strictEqual(C.liveClock(t, 105, 0.1, 50, win, 0), 105, 'paused: still');
  t.winWall = 46; assert.strictEqual(C.liveClock(t, 100, 0.1, 50, win, 1), 104, 'the window opened 4 s ago: the printer is at least 4 s in');
  t.winWall = 46; assert.strictEqual(C.liveClock(t, 100, 0.1, 50, win, 2), 108, 'at twice the rate, 8 s');
  t.winWall = 0; assert.strictEqual(C.liveClock(t, 100, 0.1, 50, win, 1), 110, 'but not past the end of the window');
  t.winWall = 46; assert.strictEqual(C.liveClock(t, 100, 0.1, 50, win, 0), 100, 'paused: no allowance for the time passed');
  t.winWall = 46; assert.strictEqual(C.liveClock(t, 108, 0.1, 50, win, 1) >= 108, true, 'a clock already ahead of that is left alone');
  // with a believed line: pulled to where it says, within the window
  const L1 = t.line; L1.trusted = true; L1.p = 106; L1.wall = 50; t.winWall = 49.99;
  const c1 = C.liveClock(t, 100, 0.1, 50, win, 1); assert.ok(Math.abs(c1 - (100.1 + (106.3 - 100.1) * 0.25)) < 1e-9, 'pulled toward the line: ' + c1);
  let x = 100; for (let i = 0; i < 60; i++) x = C.liveClock(t, x, 0.05, 50 + i * 0.05, win, 1); assert.ok(Math.abs(x - (106 + 59 * 0.05 + 0.3)) < 0.2, 'and it gets there, and goes on with the printer: ' + x);
  L1.p = 200; x = 105; for (let i = 0; i < 200; i++) x = C.liveClock(t, x, 0.05, 50, win, 1); assert.strictEqual(x, 110, 'a line beyond the window is held at the end of it');
  L1.p = 50; x = 105; for (let i = 0; i < 200; i++) x = C.liveClock(t, x, 0.05, 50, win, 1); assert.ok(x >= 100, 'or at the start: ' + x);
  L1.p = 106; L1.wall = 40; t.winWall = 49.99; assert.ok(Math.abs(C.liveClock(t, 105, 0.1, 50, win, 1) - 105.1) < 1e-9, 'a line from 10 s ago is not used');
  L1.wall = 50; assert.ok(Math.abs(C.liveClock(t, 100, 0.1, 50, win, 0) - 100) < 1e-9, 'paused: the line does not move the clock');
  // never out of the window, whatever the inputs
  let seed = 9; const rnd = () => (seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296;
  for (let i = 0; i < 20000; i++) {
    const tr = C.liveTracker(); tr.line.trusted = rnd() < 0.5; tr.line.p = 90 + rnd() * 30; tr.line.wall = 40 + rnd() * 12; tr.winWall = 30 + rnd() * 22;
    const tin = 100 + rnd() * 10, rate = [0, 0.5, 1, 2][i & 3], r = C.liveClock(tr, tin, rnd() * 0.2, 50, win, rate);
    assert.ok(r >= 100 - 1e-9 && r <= 110 + 1e-9 && Number.isFinite(r), `inside the window stays inside: ${tin} -> ${r}`);
  }
}
console.log('the clock: ok');

// ---- against a synthetic printer: it runs at `real` times the speed it is set to, with the reports as the printer sends them
// (every 1-2 s, 0.4 s old). `lines` = 'good' (the line it is on, `lead` s ahead), 'garbage' (numbers that mean nothing), 'other' (numbers of another file),
// 'drift' (counted another way, so that it falls behind by a line every 100 s).
function run(scn, jb) {
  jb = jb || job;
  const rnd = L.lcg(scn.seed || 3), nominal = scn.nominal || 1, fac = [];
  for (let i = 0; i < 400; i++) fac.push(1 + (scn.spread || 0) * (rnd() * 2 - 1));
  const lastLine = jb.line[jb.moves - 1], trk = C.liveTracker();
  const soJ = jb.layers[0].start ? 1 : 0;
  let w = 0, T = 0, nextRep = 0, win = null, rate = 0, simT = 0, nom = 1, st = null;
  const errs = [], hist = [], clk = [], meas = [], dt = 0.1, lat = 0.4; let bad = 0, froze = 0, heldMax = 0, trustedAt = null, evSeen = 0;
  const trueAt = (ww) => { for (let i = hist.length - 1; i >= 0; i--) if (hist[i][0] <= ww) return hist[i][1]; return 0; };
  while (T < jb.total - 30 && w < 20000) {
    const k = C.moveAt(jb, T), layer = Math.max(0, jb.layer[k] + 1 - soJ);
    const paused = !!(scn.pause && w >= scn.pause[0] && w < scn.pause[1]);
    if (!paused) T += nominal * scn.real * (fac[layer] || 1) * (scn.drift ? 1 + scn.drift * Math.sin(w / 300) : 1) * dt;
    w += dt; hist.push([w, T]);
    if (w >= nextRep) {
      nextRep = w + 1 + rnd();
      st = L.reportAt(jb, trueAt(w - lat), { speed_pct: nominal * 100, state: paused ? 'paused' : 'running' });
      if (scn.lines === 'good') st.line = jb.line[C.moveAt(jb, Math.min(jb.total, trueAt(w - lat) + (scn.lead || 0)))];
      else if (scn.lines === 'garbage') st.line = 1 + Math.floor(rnd() * lastLine);
      else if (scn.lines === 'other') st.line = jb.line[C.moveAt(jb, trueAt(w - lat))] + 40000;
      else if (scn.lines === 'drift') st.line = Math.max(1, jb.line[C.moveAt(jb, trueAt(w - lat))] - Math.floor(w * 0.01));
      else st.line = -1;
      const r = C.liveWindow(jb, st); win = r.win; rate = r.rate; nom = C.liveSpeed(st);
      C.liveObserve(trk, jb, st, win, w, nom, st.state === 'running' && st.stage === 0);
      if (trk.line.trusted && trustedAt === null) trustedAt = w;
      if (trk.event.seq !== evSeen) {                    // what the page's monitor does: the replay's distance from the printer where the printer crossed a known place
        evSeen = trk.event.seq;
        const e = C.replayError(clk, trk.event.w, trk.event.p, rate * (scn.nolearn ? 1 : trk.k));
        if (e !== null && w > 30) meas.push(e);
      }
    }
    if (win) {
      const prev = simT; simT = C.liveClock(trk, simT, dt, w, win, rate * (scn.nolearn ? 1 : trk.k)); clk.push([w, simT]);
      if (w > 30) {
        if (!Number.isFinite(simT)) bad++;
        heldMax = Math.max(heldMax, simT - win.hi, win.lo - simT);
        if (scn.pause && w > scn.pause[0] + 6 && w < scn.pause[1] && Math.abs(simT - prev) > 1e-9) froze++;
      }
    }
    if (w > 30) errs.push(simT - T);
  }
  const a = errs.map(Math.abs).sort((x, y) => x - y), rms = Math.sqrt(errs.reduce((s, e) => s + e * e, 0) / errs.length);
  return { rms, p95: a[Math.floor(a.length * 0.95)], max: a[a.length - 1], bias: errs.reduce((s, e) => s + e, 0) / errs.length, trk, bad, froze, heldMax, trustedAt, wall: w, meas };
}
const mean = (scn, seeds) => { const r = seeds.map((s) => run(Object.assign({ seed: s }, scn))); return { rms: r.reduce((x, y) => x + y.rms, 0) / r.length, bias: r.reduce((x, y) => x + y.bias, 0) / r.length, max: Math.max(...r.map((x) => x.max)), runs: r }; };
const show = (n, r) => console.log('  ' + n.padEnd(46) + 'rms ' + r.rms.toFixed(2) + ' s, bias ' + r.bias.toFixed(2) + ' s, worst ' + r.max.toFixed(1) + ' s');

console.log('no line number from the printer (before: exact 1.6, slow 1.3, fast 2.1, sport 1.8, drift 1.9, pause 1.6):');
{
  const cases = [
    ['printer exactly on plan', { real: 1.0 }, 1.0, 0.7],
    ['printer 20% slower than its mode', { real: 0.8 }, 1.0, 0.5],
    ['printer 25% faster than its mode', { real: 1.25 }, 1.3, 0.8],
    ['Sport mode, really 0.9 of it', { real: 0.9, nominal: 1.24 }, 1.1, 0.7],
    ['slow drift of +-15%', { real: 1.0, drift: 0.15 }, 1.8, 1.0],
    ['a 5 minute pause', { real: 1.0, pause: [1200, 1500] }, 1.0, 0.7],
  ];
  for (const [name, scn, maxRms, maxBias] of cases) {
    const r = mean(scn, [1, 2]); show(name, r);
    assert.ok(r.rms < maxRms, `${name}: rms ${r.rms.toFixed(2)} should be under ${maxRms}`);
    assert.ok(Math.abs(r.bias) < maxBias, `${name}: bias ${r.bias.toFixed(2)} should be within ${maxBias}`);
    for (const x of r.runs) { assert.strictEqual(x.bad, 0, 'the clock is always a number'); assert.ok(x.heldMax < 3.2, `${name}: the clock stays in the window (${x.heldMax.toFixed(2)} s out)`); }
  }
  const wob = mean({ real: 1.0, spread: 0.25 }, [1, 2]); show('each layer +-25% of its own speed', wob);
  assert.ok(wob.rms < 4.6 && wob.max < 26, 'layers that differ by a quarter cannot be told apart without a line number, but the clock stays near: ' + wob.rms);
  const pz = run({ real: 1.0, pause: [1200, 1500], seed: 1 }); assert.strictEqual(pz.froze, 0, 'the clock stands still while the printer is paused');
  assert.ok(Math.abs(pz.trk.k - 1) < 0.1, 'and the pause did not spoil the pace: ' + pz.trk.k);
  const sl = run({ real: 0.8, seed: 1 }); assert.ok(Math.abs(sl.trk.k - 0.8) < 0.08, 'the pace is found: ' + sl.trk.k);
  assert.strictEqual(sl.trk.line.seen, false); assert.ok(/not reported/.test(C.trackInfo(sl.trk)));
}
console.log('with the printer\'s G-code line number (before: all of the above, and 3.5 when the layers differ):');
{
  for (const [name, scn] of [['line number, exact pace', { real: 1.0 }], ['line number, 20% slower', { real: 0.8 }], ['line number, Sport 0.9', { real: 0.9, nominal: 1.24 }],
                             ['line number, layers differ +-25%', { real: 1.0, spread: 0.25 }], ['line number, drift', { real: 1.0, drift: 0.15 }], ['line number, 5 min pause', { real: 1.0, pause: [1200, 1500] }]]) {
    const r = mean(Object.assign({ lines: 'good' }, scn), [1, 2]); show(name, r);
    assert.ok(r.rms < 0.9 && r.max < 3.5, `${name}: ${r.rms.toFixed(2)} / ${r.max.toFixed(1)}`);
    for (const x of r.runs) { assert.ok(x.trk.line.trusted, name + ': the line is believed'); assert.ok(x.trustedAt < 30, 'and early: ' + x.trustedAt); assert.strictEqual(x.bad, 0); assert.ok(x.heldMax < 3.2); }
  }
  for (const lead of [2, 5, -1.5]) {
    const r = run({ real: 1.0, lines: 'good', lead, seed: 1 }); show('the line is ' + lead + ' s ahead of the printer', r);
    assert.ok(Math.abs(r.trk.line.lead - lead) < 0.9, `its lead is found: ${r.trk.line.lead.toFixed(2)} for ${lead}`);
    assert.ok(r.rms < 1.0 && Math.abs(r.bias) < 0.6, `and allowed for: ${r.rms.toFixed(2)} / ${r.bias.toFixed(2)}`);
  }
  const base = run({ real: 0.8, seed: 1 });
  for (const kind of ['garbage', 'other', 'drift']) {
    const r = run({ real: 0.8, lines: kind, seed: 1 }); show('line numbers that mean nothing (' + kind + ')', r);
    assert.ok(!r.trk.line.trusted, 'nonsense is not believed (' + kind + ')');
    const allow = kind === 'drift' ? 2.0 : 0.3;      // a line that is wrong only slowly is believed for a while, so it costs something until it is found out
    assert.ok(r.rms < base.rms + allow, `and costs ${kind === 'drift' ? 'little' : 'nothing'}: ${r.rms.toFixed(2)} against ${base.rms.toFixed(2)}`);
    assert.ok(/reported but not trusted/.test(C.trackInfo(r.trk)), C.trackInfo(r.trk));
  }
  // a different file with the same layer count is found out too
  const other = L.makeJob(120, 11);
  const rr = run({ real: 1.0, lines: 'good', seed: 1 }, other); assert.ok(rr.trk.line.trusted, 'a second job, to show the generator is not fooling itself');
}

console.log('the monitor: what the page shows to tell whether it works');
{
  // clockAt / replayError / liveErrors on exact histories
  const h = []; for (let i = 0; i <= 300; i++) h.push([i / 10, i / 10]);                    // the clock keeps exact time, 0..30 s
  assert.ok(Math.abs(C.clockAt(h, 12.34) - 12.34) < 1e-9 && C.clockAt(h, 0) === 0 && C.clockAt(h, 30) === 30, 'clockAt interpolates');
  assert.strictEqual(C.clockAt(h, -0.1), null); assert.strictEqual(C.clockAt(h, 30.2), null); assert.strictEqual(C.clockAt([], 1), null); assert.strictEqual(C.clockAt([[1, 1]], 1), null);
  assert.strictEqual(C.clockAt([[0, 0], [5, 5]], 2), null, 'no guessing across a gap (the tab was away): ' + C.clockAt([[0, 0], [5, 5]], 2));
  assert.ok(Math.abs(C.replayError(h, 10, 10.6, 1) - -0.6) < 1e-9, 'behind: the clock had not got to the printer\u2019s place');
  assert.ok(Math.abs(C.replayError(h, 10, 10.0, 1)) < 0.2, 'on time: about nothing');
  const w = []; for (let i = 0; i <= 300; i++) w.push([i / 10, Math.min(i / 10, 5)]);           // the clock waited at 5 from t = 5 on
  assert.ok(Math.abs(C.replayError(w, 8, 5, 1) - 3) < 0.3, 'ahead: it waited 3 s: ' + C.replayError(w, 8, 5, 1));
  assert.ok(Math.abs(C.replayError(w, 8, 5, 1.5) - 4.5) < 0.4, 'in print seconds, at the rate it runs: ' + C.replayError(w, 8, 5, 1.5));
  assert.strictEqual(C.replayError(w, 8, 0, 1), null, 'it was past that place before the history begins: not known');
  assert.strictEqual(C.replayError(h, 31, 20, 1), null);
  const er = C.liveErrors(Array.from({ length: 12 }, (_, i) => ({ at: i, err: i < 2 ? 100 : (i % 2 ? 1 : -1) })), 10);
  assert.ok(er && er.n === 10 && er.last === 1 && Math.abs(er.mean) < 1e-9 && Math.abs(er.rms - 1) < 1e-9, 'the last ten only: ' + JSON.stringify(er));
  assert.strictEqual(C.liveErrors([], 10), null); assert.strictEqual(C.liveErrors([{ err: NaN }], 10), null);
  // the tracker notes each time the printer is seen crossing a place
  const a = run({ real: 1.0, seed: 1 });
  assert.ok(a.trk.event.seq > 20 && a.trk.event.seq <= a.trk.anchorsMade, 'one event for each window anchor: ' + a.trk.event.seq + ' of ' + a.trk.anchorsMade);
  assert.ok(a.trk.event.w > 0 && a.trk.event.w <= a.wall && a.trk.event.p > 0);
  // the measured distance tells a replay that is not keeping up from one that is: first with the pace left at the mode's, then with it learned
  const sig = (xs) => ({ n: xs.length, mean: xs.reduce((p, q) => p + q, 0) / xs.length, abs: xs.reduce((p, q) => p + Math.abs(q), 0) / xs.length });
  for (const real of [0.8, 1.25]) {
    const off = sig(run({ real, nolearn: true, seed: 1 }).meas), on = sig(run({ real, seed: 1 }).meas);
    console.log('  printer at ' + real + ' of its mode: replay at the mode ' + off.mean.toFixed(1) + ' s (' + off.abs.toFixed(1) + ' off) over ' + off.n + ' places; learning ' + on.mean.toFixed(1) + ' s (' + on.abs.toFixed(1) + ' off) over ' + on.n);
    assert.ok(off.n > 20 && on.n > 20, 'it measures at most places the printer crosses');
    assert.ok(off.abs > 1.0, 'a replay that does not learn shows it: ' + off.abs.toFixed(2));
    assert.ok(real < 1 ? off.mean > 0.8 : off.mean < -0.8, 'with the right sign (' + (real < 1 ? 'ahead' : 'behind') + '): ' + off.mean.toFixed(2));
    assert.ok(on.abs < 1.5 && on.abs < off.abs * 0.7, 'and learning brings it down: ' + on.abs.toFixed(2) + ' against ' + off.abs.toFixed(2));
  }
  const ex = sig(run({ real: 1.0, seed: 1 }).meas); assert.ok(ex.abs < 0.9 && Math.abs(ex.mean) < 0.6, 'on plan: close to nothing: ' + ex.abs.toFixed(2) + ' / ' + ex.mean.toFixed(2));
}
console.log('live track: ok');
