// The pace a print starts from (build 128). Matt: "Learned, Replay at and Error keep starting at x1, x1 and 0.0 when first loading or
// viewing. If it's really learning, it should start at the multiplier that has been learned from all the previous prints."
//   - applyLearned says how fast the learned timing has the printing itself go (job.learned.pace), the start and filament changes left out
//   - a tracker can start from a pace (liveTracker(seed)); it measures how long it has followed the printer printing (trk.paced)
//   - paceFold keeps where a print's pace settled, per key, a print counted once; paceSeed gives it to the next print; paceUndo takes a print back
// Run after `python3 build.py` (needs bambu.gcode: gen_gcode.py).
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, (what || '') + ': ' + a + ' vs ' + b);

// ---- the learned timing's pace of the printing
const job = C.parseGcode(fs.readFileSync(__dirname + '/bambu.gcode', 'utf8'), {});
C.planJob(job, { align: false });
const model = (theta) => ({ key: 'p1:p|2', theta: theta, f: 1, n: 50, prints: 3, from: '' });
const same = C.tmPrior(1);
assert.ok(C.applyLearned(job, model(same)));
near(job.learned.pace, 1, 1e-9, 'a model that is the plan: the printing goes at the plan\'s pace');
const slow = same.map((v, i) => (i <= 7 ? v * 1.2 : v));
assert.ok(C.applyLearned(job, model(slow)));
const paceSlow = job.learned.pace, totalSlow = job.total;
near(paceSlow, 1 / 1.2, 1e-6, 'lines that take 1.2 times the plan: x0.833');
const slowStart = slow.slice(); slowStart[C.TM_D - 4] = 60;             // (Start, fixed: a minute of heating the plan does not have)
assert.ok(C.TM_NAMES[C.TM_D - 4] === 'Start, fixed (s)');
assert.ok(C.applyLearned(job, model(slowStart)));
assert.ok(job.total > totalSlow + 50, 'the start takes longer');
near(job.learned.pace, paceSlow, 1e-9, 'but the printing\'s pace is the same: the start is not a speed');
C.applyLearned(job, null);
assert.ok(job.learned === null, 'no model: nothing learned (the card uses x1)');
console.log('learned pace of the printing: x' + paceSlow.toFixed(3) + ' for lines at 1.2x the plan, the start left out: ok');

// ---- a tracker that starts from a pace
assert.ok(C.liveTracker().k === 1 && C.liveTracker().seed === 1 && C.liveTracker().paced === 0, 'without a seed: x1');
const t9 = C.liveTracker(0.93);
assert.ok(t9.k === 0.93 && t9.slow === 0.93 && t9.seed === 0.93, 'a seed is where the pace and its slow average start');
assert.ok(C.liveTracker(7).k === 1 && C.liveTracker(0.1).k === 1 && C.liveTracker(NaN).k === 1, 'a seed outside what a pace can be is not used');

// ---- the printer prints at 0.93 of the plan: reports every 1.5 s, the layer from where it really is
const lay = job.layers, so = lay[0].start ? 1 : 0, nl = lay.length - so, PACE = 0.93;
function follow(trk, secs, fromT, steadyFn) {
  let t = fromT; const ks = [];
  for (let w = 0; w < secs; w += 1.5) {
    t += 1.5 * PACE;
    let layer = 1; for (let n = 1; n <= nl; n++) if (lay[n - 1 + so].t0 <= t) layer = n;
    const st = { state: 'running', stage: 0, layer: layer, total: nl, percent: -1, speed_pct: 100, line: -1 };
    const r = C.liveWindow(job, st), steady = steadyFn ? steadyFn(w) : true;
    C.liveObserve(trk, job, st, r.win, 1000 + w, C.liveSpeed(st, job), steady);
    ks.push(trk.k);
  }
  return ks;
}
const T0 = lay[so + 1].t0, longEnough = lay[lay.length - 1].t1 - T0;
assert.ok(longEnough > 200, 'a print long enough to follow: ' + JSON.stringify([longEnough]));
const fresh = C.liveTracker(), seeded = C.liveTracker(PACE);
const kf = follow(fresh, 180, T0), ks = follow(seeded, 180, T0);
assert.ok(kf[0] === 1 && ks[0] === PACE, 'the first report: x1 from nothing, the earlier prints\' pace from a seed: ' + JSON.stringify([kf[0], ks[0]]));
assert.ok(ks.slice(0, 40).every((k) => Math.abs(k - PACE) < 0.03), 'seeded, the first minute stays near the printer\'s pace: ' + JSON.stringify([ks.slice(0, 40)]));
assert.ok(Math.abs(kf[10] - 1) < 0.005, 'unseeded, the first reports say x1 until a few crossings are seen: ' + JSON.stringify([kf[10]]));
assert.ok(fresh.paced > 120 && fresh.paced <= 180, 'the time the pace was measured: from the first crossings on (about 20 s in), every steady report: ' + JSON.stringify([fresh.paced]));
const part = C.liveTracker(); follow(part, 90, T0, (w) => w < 30 || w >= 60);
const full90 = C.liveTracker(); follow(full90, 90, T0);
assert.ok(part.paced < full90.paced - 25, 'not while it is not printing normally (30 s of 90 out, and the crossings seen again after): ' + part.paced + ' s against ' + full90.paced + ' s');
console.log('seeded tracker: x' + ks[0].toFixed(3) + ' from the first report (unseeded x' + kf[0].toFixed(3) + ', x' + kf[kf.length - 1].toFixed(3) + ' after 3 min): ok');

// ---- what a print teaches, and what the next one starts from
const store = C.tmStore();
const trk = (slowK, secs, key) => Object.assign(C.liveTracker(), { slow: slowK, paced: secs, paceKey: key === undefined ? 'p1:a|2' : key });
assert.ok(C.paceSeed(store, 'p1:a|2') === 0 && C.paceSeed(null, 'x') === 0, 'nothing kept: no seed');
assert.ok(!C.paceFold(store, trk(0.95, C.PACE_MIN_S - 1), 1, 'job@1'), 'a print followed for less than ten minutes teaches nothing');
assert.ok(!C.paceFold(store, trk(0.95, 900, ''), 1, 'job@1'), 'nor one without a key (learned timing off)');
assert.ok(!C.paceFold(store, trk(5, 900), 1, 'job@1'), 'nor a pace that is not one');
assert.ok(C.paceFold(store, trk(0.95, 900), 1, 'job@1'));
near(C.paceSeed(store, 'p1:a|2'), 0.95, 1e-12, 'the first print counts in full');
assert.ok(C.paceFold(store, trk(0.96, 1800), 2, 'job@1'));
assert.ok(store.pace['p1:a|2'].n === 1, 'the same print again: counted once');
near(C.paceSeed(store, 'p1:a|2'), 0.96, 1e-12, 'its last word replaces what it said before');
C.paceFold(store, trk(0.90, 900), 3, 'job@2');
near(C.paceSeed(store, 'p1:a|2'), 0.93, 1e-12, 'a second print: halfway');
C.paceFold(store, trk(0.99, 900), 4, 'job@3');
near(C.paceSeed(store, 'p1:a|2'), 0.95, 1e-12, 'a third: a third of the way');
for (let i = 0; i < 6; i++) C.paceFold(store, trk(0.90, 900), 5 + i, 'job@' + (10 + i));
const after = C.paceSeed(store, 'p1:a|2');
assert.ok(after < 0.91 && after > 0.9, 'after a few the newer prints count the most (0.3 each): a printer that changed is followed: ' + JSON.stringify([after]));
C.paceFold(store, trk(1.1, 900, 'p1:a|3'), 20, 'job@20');
near(C.paceSeed(store, 'p1:a|3'), 1.1, 1e-12, 'another speed mode: its own');
near(C.paceSeed(store, 'p1:a|2'), after, 1e-12, 'and Standard\'s is untouched');
assert.ok(C.paceSeed(store, 'p2:a|2') === 0, 'another printer: nothing');
console.log('starting pace kept per printer and mode, a print counted once: ok');

// ---- don't learn from this print: taken back
const back = C.paceUndo(store, 'p1', 'job@20');
assert.ok(back === 1 && C.paceSeed(store, 'p1:a|3') === 0 && !('p1:a|3' in store.pace), 'the only print of that key: nothing left: ' + JSON.stringify([back, store.pace]));
const before = store.pace['p1:a|2'].prev.k;
assert.ok(C.paceUndo(store, 'p1', 'job@15') === 1);
near(C.paceSeed(store, 'p1:a|2'), before, 1e-12, 'the last print of a key: back to what it was before it');
assert.ok(C.paceUndo(store, 'p1', 'job@14') === 0, 'a print folded in before the last one is not taken back');
assert.ok(C.paceUndo(store, 'p2', 'job@15') === 0, 'another printer\'s is not touched');
console.log('a print not learned from is taken back: ok');
console.log('pace_seed_test: all ok');
