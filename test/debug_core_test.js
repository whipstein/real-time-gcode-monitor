// The Live debug recording's pieces that need no browser: the fingerprint of a G-code's plan, and the offline replay tool (tools/replay_debug.js), which has to
// reproduce what the tab believed from the log, and has to be able to run another tracker over the same log.
'use strict';
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');
const L = require('./live_track_lib.js');
const R = require('../tools/replay_debug.js');

// ---- the hash
assert.strictEqual(C.fnvHash(''), '811c9dc5'); assert.strictEqual(C.fnvHash('a'), 'e40c292c'); assert.strictEqual(C.fnvHash('foobar'), 'bf9cf968'); assert.strictEqual(C.fnvHash('hello'), '4f9f2cab');
assert.notStrictEqual(C.fnvHash('G1 X1'), C.fnvHash('G1 X2'));

// ---- the fingerprint of a plan
const jb = L.makeJob(60, 3), fp = C.jobFingerprint(jb);
assert.strictEqual(fp.layers, C.layerCount(jb)); assert.strictEqual(fp.plan.length, fp.layers); assert.strictEqual(fp.moves, jb.moves);
assert.ok(Math.abs(fp.total - jb.total) < 1e-3 && /^[0-9a-f]{8}$/.test(fp.hash));
for (let i = 0; i < fp.plan.length; i++) {
  const [t0, t1, ln] = fp.plan[i], w = C.layerWindow(jb, i + 1);
  assert.ok(Math.abs(t0 - w.lo) < 1e-3 && Math.abs(t1 - w.hi) < 1e-3 && t1 >= t0 && ln > 0, 'each layer: its window, and its first G-code line');
  if (i) assert.ok(Math.abs(fp.plan[i - 1][1] - t0) < 1e-3, 'layers follow each other');
}
assert.ok(fp.pct.length > 50 && fp.pct.every((x, i) => i === 0 || (x[0] >= fp.pct[i - 1][0] && x[1] >= fp.pct[i - 1][1])), 'the percent markers, in order');
assert.ok(fp.lines.length > 100 && fp.lines.every((x, i) => i === 0 || (x[0] > fp.lines[i - 1][0] && x[1] >= fp.lines[i - 1][1])), 'a map from time to line');
// what the map says is what lineTime says
for (const [t, ln] of fp.lines.slice(5, 40)) assert.ok(Math.abs(C.lineTime(jb, ln) - t) < 3, 'the map and lineTime agree');
assert.strictEqual(C.jobFingerprint(jb).hash, fp.hash, 'the same plan, the same hash');
assert.notStrictEqual(C.jobFingerprint(L.makeJob(60, 4)).hash, fp.hash, 'another file, another hash');
const jb2 = L.makeJob(60, 3); jb2.layers[10].t1 += 0.01; assert.notStrictEqual(C.jobFingerprint(jb2).hash, fp.hash, 'a hundredth of a second in one layer changes it');
const big = C.parseGcode(fs.readFileSync(__dirname + '/big.gcode', 'utf8')); C.planJob(big);
const fb = C.jobFingerprint(big); assert.ok(fb.lines.length <= 7000 && fb.lines.length > 500, 'however long the print, the map stays small: ' + fb.lines.length);
const bam = C.parseGcode(fs.readFileSync(__dirname + '/bambu.gcode', 'utf8')); C.planJob(bam, { align: true });
const fa = C.jobFingerprint(bam); assert.strictEqual(fa.plan.length, C.layerCount(bam), 'a file with start G-code before the first layer: layers are counted as the printer counts them');
assert.ok(bam.layers[0].start, 'this file has start G-code before its first layer');
fa.plan.forEach((x, i) => { const w = C.layerWindow(bam, i + 1); assert.ok(Math.abs(x[0] - w.lo) < 1e-3 && Math.abs(x[1] - w.hi) < 1e-3, 'layer ' + (i + 1) + ' is the printer\'s layer ' + (i + 1)); });
console.log('fingerprint: ok (' + fp.layers + ' layers, ' + fp.pct.length + ' markers, ' + fp.lines.length + ' line points, hash ' + fp.hash + ')');

// ---- a log written the way the tab writes it, from a synthetic printer that is 20% slower than its mode says and has layers of very different lengths
function makeLog(job, scn) {
  const rnd = L.lcg(scn.seed || 5), nominal = 1, fac = []; for (let i = 0; i < 400; i++) fac.push(1 + (scn.spread || 0) * (rnd() * 2 - 1));
  const so = job.layers[0].start ? 1 : 0, trk = C.liveTracker(), recs = [
    { k: 'hdr', format: 'rgp-live-debug', v: 1, build: 'synthetic', timing: 'aligned', flags: {} },
    Object.assign({ k: 'job', t: 0, name: 'synthetic', timing: 'aligned', textLen: 0, textHash: '' }, C.jobFingerprint(job)), { k: 'live', t: 0, on: true }];
  const clk = []; let awayDone = false, coasted = false, w = 0, T = 0, nextRep = 0, nextC = 0, win = null, rate = 0, simT = 0, st = null, evSeen = 0; const dt = 0.1, lat = 0.4, hist = [];
  const trueAt = (ww) => { for (let i = hist.length - 1; i >= 0; i--) if (hist[i][0] <= ww) return hist[i][1]; return 0; };
  const layerNow = () => Math.max(0, job.layer[C.moveAt(job, T)] + 1 - so);
  while (T < job.total - 30 && w < 20000) {
    if (scn.away && !awayDone && w >= scn.away[0]) {                  // the tab is away: nothing is written and the clock stands, the printer goes on; on return the clock moves on
      awayDone = true; const gap = scn.away[1] - scn.away[0], was = !!win && rate > 0 && st && st.state === 'running';
      recs.push({ k: 'ev', t: w, what: 'away', why: 'test' });
      for (let q = 0; q < Math.round(gap / dt); q++) { T += nominal * scn.real * (fac[layerNow()] || 1) * dt; w += dt; hist.push([w, T]); }
      let coast; if (was) { simT = coast = C.liveCoast(trk, simT, gap, rate, job.total); win = null; rate = 0; coasted = true; }
      recs.push({ k: 'ev', t: w, what: 'back', why: 'test', gap, coast }); nextRep = w + 0.5; nextC = w; continue;
    }
    const layer = layerNow();
    T += nominal * scn.real * (fac[layer] || 1) * dt; w += dt; hist.push([w, T]);
    if (w >= nextRep) {
      nextRep = w + 1 + rnd();
      st = L.reportAt(job, trueAt(w - lat), { speed_pct: 100, state: 'running' }); st.line = -1;
      const r = C.liveWindow(job, st); win = r.win; rate = r.rate;
      if (coasted && win) { coasted = false; simT = Math.min(win.hi, Math.max(win.lo, simT)); }
      C.liveObserve(trk, job, st, win, w, C.liveSpeed(st), st.state === 'running' && st.stage === 0);
      recs.push({ k: 'rep', w, t: w, e: 0, obs: true, st: Object.assign({}, st), win: [win.lo, win.hi], rate, ok: true, c: simT,
                  trk: { k: trk.k, n: trk.anchors.length, ev: trk.event.seq, ln: { trusted: trk.line.trusted } } });
      if (trk.event.seq !== evSeen) { evSeen = trk.event.seq; const e = C.replayError(clk, trk.event.w, trk.event.p, rate * trk.k); if (e !== null) recs.push({ k: 'err', t: w, w: trk.event.w, p: trk.event.p, err: e, seq: trk.event.seq }); }
    }
    if (win) {
      simT = C.liveClock(trk, simT, dt, w, win, rate * trk.k); clk.push([w, simT]);
      if (w >= nextC) { nextC = w + 0.5; recs.push({ k: 'c', t: w, c: simT, lo: win.lo, hi: win.hi, r: rate * trk.k }); }
    }
  }
  return recs;
}
const jr = L.makeJob(120, 11), recs = makeLog(jr, { real: 0.8, spread: 0.25 });
const nrep = recs.filter((r) => r.k === 'rep').length; assert.ok(nrep > 200 && recs.some((r) => r.k === 'err'), 'a log with reports and errors: ' + nrep);

// ---- the tool reproduces what was recorded
const rp = R.replay(recs, jr);
assert.strictEqual(rp.reps, nrep); assert.strictEqual(rp.kMismatch, 0, 'the same pace from the same reports'); assert.strictEqual(rp.evMismatch, 0, 'the same crossings'); assert.strictEqual(rp.lineMismatch, 0);
const cd = R.stats(rp.clkDiff); assert.ok(cd.n > 100 && cd.rms < 0.35, 'a clock close to the recorded one (stepped at the page\'s frame rate, not the log\'s): ' + cd.rms.toFixed(3));
assert.ok(rp.simErrs.length >= rp.recErrs.length - 2 && rp.recErrs.length > 20, 'the errors at the crossings: ' + rp.simErrs.length + ' / ' + rp.recErrs.length);
const dd = rp.events.filter((e) => e.recErr !== null && e.err !== null).map((e) => Math.abs(e.err - e.recErr)).sort((a, b) => a - b);
assert.ok(dd[dd.length >> 1] < 0.5 && dd[Math.floor(dd.length * 0.9)] < 1.5, 'and nearly the same errors: median ' + dd[dd.length >> 1].toFixed(2) + ', 90% under ' + dd[Math.floor(dd.length * 0.9)].toFixed(2));
assert.ok(rp.events.every((e, i) => i === 0 ? e.dPlan === null : e.dPlan > 0 && e.dWall > 0), 'the stretch between crossings, in the plan and in real time');
const noObs = recs.slice(); let seen = 0; for (let i = 0; i < noObs.length; i++) if (noObs[i].k === 'rep' && ++seen === 10) noObs[i] = Object.assign({}, noObs[i], { obs: false });
assert.strictEqual(R.replay(noObs, jr).observed, nrep - 1, 'a report the tab did not feed to the tracker is not fed to it here either');
const rs = R.replay(recs, jr, { resync: true }); assert.ok(R.stats(rs.clkDiff).rms < cd.rms + 1e-9, 'resyncing never makes it worse');
// the log says where a recording stopped being watched
const away = recs.slice(); const mid = away.findIndex((r) => r.k === 'c' && r.t > 300);
away.splice(mid, 0, { k: 'ev', t: 300, what: 'away' }, { k: 'ev', t: 330, what: 'back', gap: 30 });
assert.strictEqual(R.replay(away, jr).away, 1, 'away is noticed');
console.log('replay: reproduces the log (' + nrep + ' reports; clock rms ' + cd.rms.toFixed(2) + ' s; errors median off by ' + dd[dd.length >> 1].toFixed(2) + ' s)');

// ---- without the G-code: the plan stored in the log is enough for a printer that reports no line numbers
const jlog = recs.find((r) => r.k === 'job'), jf = R.jobFromFingerprint(jlog), rf = R.replay(recs, jf);
assert.strictEqual(C.layerCount(jf), jlog.layers, 'the layers the log stores'); assert.ok(rf.kMaxDiff < 2e-3, 'from the plan alone: the same pace (the log keeps the plan to a thousandth of a second): ' + rf.kMaxDiff); assert.strictEqual(rf.evMismatch, 0, 'and the same crossings');
assert.ok(rf.simErrs.length === rp.simErrs.length && rf.simErrs.every((e, i) => Math.abs(e - rp.simErrs[i]) < 0.05), 'and the same errors as with the whole job');
const near = (a, b, m) => assert.ok(Math.abs(a.lo - b.lo) < 1e-3 && Math.abs(a.hi - b.hi) < 1e-3, m + ': ' + JSON.stringify(a) + ' against ' + JSON.stringify(b));
for (const r of [0, 1, 2, 5, 20, 41]) near(C.layerWindow(jf, r), C.layerWindow(jr, r), 'layer ' + r + ' has its window');
for (const pct of [0, 1, 7, 50, 99]) near(C.percentWindow(jf, pct), C.percentWindow(jr, pct), pct + '% has its window');

// ---- the tab was away: the tool moves the clock on as the tab did, and the log says what the tab moved it to
{
  const la = makeLog(jr, { real: 0.8, spread: 0.1, away: [300, 380] }), ra = R.replay(la, jr);
  const back = la.find((r) => r.k === 'ev' && r.what === 'back');
  assert.ok(back && Number.isFinite(back.coast) && back.gap === 80, 'the log carries the clock it was moved to: ' + JSON.stringify(back));
  assert.strictEqual(ra.away, 1); assert.strictEqual(ra.coasts.length, 1, 'the tool moves the clock on across the time away'); assert.strictEqual(ra.coastDiff.length, 1);
  assert.ok(Math.abs(ra.coastDiff[0]) < 0.15, 'to where the tab put it (the tool steps its clock at the page\'s frame rate): ' + ra.coastDiff[0]);
  assert.ok(ra.kMaxDiff < 1e-6, 'the same pace through it: ' + ra.kMaxDiff); assert.strictEqual(ra.evMismatch, 0, 'the same crossings through it');
  assert.ok(R.stats(ra.clkDiff).rms < 0.4, 'the clock stays with the recorded one through it: ' + R.stats(ra.clkDiff).rms.toFixed(2));
  const csAfter = la.filter((r) => r.k === 'c'), i0 = csAfter.findIndex((r) => r.t >= back.t);
  assert.ok(back.coast > la.find((r) => r.k === 'rep' && r.t > back.t).win[1] + 0.5 && Math.abs(ra.clkDiff[i0]) < 0.2, 'the first report puts the moved-on clock inside its window, in the tab and in the tool: ' + ra.clkDiff[i0]);
  assert.strictEqual(R.replay(la, jr, { asRecorded: true }).coasts.length, 0, 'unless asked for the clock as it was before that was added');
  // not coasting when it was not printing normally or not heard from: the tab does not, the tool does not
  const lb = la.map((r) => (r.k === 'ev' && r.what === 'back' ? { k: 'ev', t: r.t, what: 'back', gap: r.gap } : r));
  const inState = (state) => lb.map((r) => (r.k === 'rep' && r.t > 250 && r.t < 300 ? Object.assign({}, r, { st: Object.assign({}, r.st, { state }) }) : r));
  assert.strictEqual(R.replay(inState('paused'), jr).coasts.length, 0, 'it was paused when the tab left');
  assert.strictEqual(R.replay(inState('prepare'), jr).coasts.length, 0, 'it was preparing, not printing, when the tab left');
  assert.strictEqual(R.replay(lb.filter((r) => !(r.k === 'rep' && r.t > 285 && r.t < 300)), jr).coasts.length, 0, 'it had not been heard from for 15 s when the tab left');
  assert.strictEqual(R.replay(lb.filter((r) => !(r.k === 'rep' && r.t > 295 && r.t < 300)), jr).coasts.length, 1, 'but 5 s is fresh enough');
}
// ---- away again before the printer has reported since coming back: the clock goes on from where it was put (for up to 30 minutes in all)
{
  const la = makeLog(jr, { real: 0.8, spread: 0.1, away: [300, 380] }), bi = la.findIndex((r) => r.k === 'ev' && r.what === 'back'), bt = la[bi].t;
  const again = (log, pairs) => {                                     // pairs of (away, back) right after the return, before the next report
    const keep = log.filter((r) => !((r.k === 'rep' || r.k === 'c') && r.t > bt + 0.2 && r.t < bt + 0.2 + pairs.length * 3 + 0.5));
    const at = keep.findIndex((r) => r.k === 'ev' && r.what === 'back') + 1, ins = [];
    pairs.forEach((gap, n) => { ins.push({ k: 'ev', t: bt + 0.2 + n * 3, what: 'away', why: 'test' }, { k: 'ev', t: bt + 0.2 + n * 3 + 2.5, what: 'back', why: 'test', gap }); });
    keep.splice(at, 0, ...ins); return keep;
  };
  const r2 = R.replay(again(la, [6]), jr);
  assert.strictEqual(r2.away, 2); assert.strictEqual(r2.coasts.length, 2, 'the second absence moves the clock on too');
  const [c1, c2] = r2.coasts;
  assert.ok(Math.abs(c2.from - c1.to) < 1e-9, 'from where the clock was put: ' + c2.from + ' vs ' + c1.to);
  assert.ok(Math.abs((c2.to - c2.from) / c2.gap - (c1.to - c1.from) / c1.gap) < 1e-9, 'at the same pace: ' + ((c2.to - c2.from) / c2.gap) + ' vs ' + ((c1.to - c1.from) / c1.gap));
  assert.strictEqual(R.replay(again(la, [6]), jr, { asRecorded: true }).coasts.length, 0, 'unless asked for the clock as it was');
  const r3 = R.replay(again(la, [1000, 1000, 1000]), jr);
  assert.strictEqual(r3.coasts.length, 3, 'the first absence and two long ones after it are all carried on (the third pair would start after 2080 s, past the limit): ' + r3.coasts.length);
  const r4 = R.replay(again(la, [1000, 1000, 1000, 1000]), jr);
  assert.strictEqual(r4.coasts.length, 3, 'but with no report for more than 30 minutes in all, no more: ' + r4.coasts.length);
  // after a report the count starts again: a long chain, a report, then an ordinary absence and one more straight after it
  const ld = again(la, [1000, 1000]), jd = ld.findIndex((r) => r.k === 'rep' && r.t > bt + 0.2 + 2 * 3 + 0.5);
  const pr = (a, b, gap) => [{ k: 'ev', t: ld[jd].t + a, what: 'away', why: 'test' }, { k: 'ev', t: ld[jd].t + b, what: 'back', why: 'test', gap }];
  const le = ld.filter((r) => !((r.k === 'rep' || r.k === 'c') && r.t > ld[jd].t + 0.001 && r.t < ld[jd].t + 2)); le.splice(le.indexOf(ld[jd]) + 1, 0, ...pr(0.01, 0.5, 5), ...pr(0.6, 1.1, 5));
  assert.strictEqual(R.replay(le, jr).coasts.length, 5, 'the original absence, two chained, the one after a report and the one straight after it: ' + R.replay(le, jr).coasts.length);
  // a report in between starts it afresh: the chain is only for the time before the first report
  const lc = la.slice(), j = lc.findIndex((r) => r.k === 'rep' && r.t > bt + 0.4); lc.splice(j + 1, 0, { k: 'ev', t: lc[j].t + 0.01, what: 'away', why: 'test' }, { k: 'ev', t: lc[j].t + 0.02, what: 'back', why: 'test', gap: 5 });
  assert.strictEqual(R.replay(lc, jr).coasts.length, 2, 'after a report the printer\'s window is known, so it is the ordinary case again');
}
console.log('away again before a report: the clock goes on from where it was put');
console.log('away: the clock moves on across it, in the tab and in the tool');

// ---- another tracker can be tried on the same log: here one that never learns the pace, which must do worse on this slow printer
const noLearn = Object.assign({}, C, { liveObserve: (trk, j, s, win, wallS, nominal, steady) => { const k = trk.k; const r = C.liveObserve(trk, j, s, win, wallS, nominal, steady); trk.k = k; return r; } });
const rn = R.replay(recs, jr, { core: noLearn });
const e0 = R.stats(rp.simErrs), e1 = R.stats(rn.simErrs);
assert.ok(rn.kMismatch > 100, 'a different tracker is a different tracker: ' + rn.kMismatch);
assert.ok(e1.abs > e0.abs * 1.5 && e1.mean > 1.0, 'and the log shows it is worse (error ' + e1.abs.toFixed(1) + ' against ' + e0.abs.toFixed(1) + ' s, ahead by ' + e1.mean.toFixed(1) + '): the printer runs 20% slow');
console.log('trying another tracker on the log: ok (never learning: error ' + e1.abs.toFixed(1) + ' s against ' + e0.abs.toFixed(1) + ' s)');
console.log('debug core: ok');
