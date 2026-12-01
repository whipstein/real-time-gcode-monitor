// Build 53: the learned timing and the live pace, against what a multi-colour print on a real printer showed.
//  - a visit to the tab is not a print: prints are counted by the printer's job, the model forgets nothing, and its error is a running figure, not the last fold's
//  - filament changes a few layers apart used to fit one window together, so none was ever timed ("0 changes" in 31 prints)
//  - the diagnostics count what the watch saw, so that a printer that does not report as expected shows it
//  - a pace from two anchors after a change used to run the clock at x2
const assert = require('assert');
const C = require('../src/core.js');
const M = require('./time_model_lib.js');
const near = (a, b, tol, msg) => assert.ok(Math.abs(a - b) <= tol, `${msg}: ${a} vs ${b} (within ${tol})`);

// ---- prints, forgetting nothing, and the error figure
{
  const row = (y) => { const x = new Array(C.TM_D).fill(0); x[0] = 10; return { x: x, y: y, s2: 1, key: 'p|2', f: 1 }; };
  // the first rows ever are a print, even when the caller says not to forget (a tab left before the print ended)
  const a = C.tmStore(); C.tmFold(a, [row(10)], 1, false);
  assert.strictEqual(a.models['p|2'].prints, 1, 'the first fold makes the entry a print');
  C.tmFold(a, [row(10)], 2, false); C.tmFold(a, [row(10)], 3, false);
  assert.strictEqual(a.models['p|2'].prints, 1, 'more visits in the same print: still one');
  const n3 = a.models['p|2'].n; C.tmFold(a, [row(10)], 4, true);
  assert.strictEqual(a.models['p|2'].prints, 2, 'a print that ended counts'); near(a.models['p|2'].n, n3 + 1, 1e-9, 'and nothing fades');
  // the error is over everything folded, not the last fold: 50 rows the plan gets 100% wrong, then one it gets right
  const b = C.tmStore(), bad = []; for (let i = 0; i < 50; i++) bad.push(row(20));
  C.tmFold(b, bad, 1, false); const out = C.tmFold(b, [row(10)], 2, false);
  near(b.models['p|2'].e0, Math.sqrt((50 * 100) / (50 * 400 + 100)), 1e-9, 'the plan\'s error is over all the rows');
  assert.strictEqual(out['p|2'].f0, 0, 'the last fold alone had none');
  assert.ok(b.models['p|2'].e0 > 0.4, 'which is not what the last fold alone says');
  // the sums keep everything, as the weights do
  const sy = b.models['p|2'].sy; C.tmFold(b, [row(10)], 3, true); near(b.models['p|2'].sy, sy + 100, 1e-9, 'the error sums add up and do not fade');
  // which print: by the printer's job and when it was first seen, whatever the caller says about it
  const c = C.tmStore();
  C.tmFold(c, [row(10)], 1, false, 'job|60@1'); C.tmFold(c, [row(10)], 2, false, 'job|60@1'); C.tmFold(c, [row(10)], 3, true, 'job|60@1');
  assert.strictEqual(c.models['p|2'].prints, 1, 'the same print however often, and whatever the caller says');
  C.tmFold(c, [row(10)], 4, false, 'job|60@2'); assert.strictEqual(c.models['p|2'].prints, 2, 'another print, even when told it is not');
  C.tmFold(c, [row(10)], 5, true, ''); assert.strictEqual(c.models['p|2'].prints, 3, 'no id: the caller\'s word');
  assert.strictEqual(c.models['p|2'].pid, 'job|60@2', 'and no id does not erase the last one');
  C.tmFold(c, [row(10)], 6, false, 'job|60@2'); assert.strictEqual(c.models['p|2'].prints, 3, 'the print that was last seen goes on');
  // an entry saved before the sums existed starts them now
  const old = C.tmStore(); C.tmFold(old, [row(20), row(20)], 1); delete old.models['p|2'].sy; delete old.models['p|2'].s0; delete old.models['p|2'].s1;
  C.tmFold(old, [row(20)], 2, false); assert.ok(Number.isFinite(old.models['p|2'].e0) && old.models['p|2'].e0 > 0, 'an older entry is read');
}
console.log('prints, forgetting nothing, and the error figure: ok');

// ---- which change: several fit the window
{
  const job = { total: 1000, changes: [{ t0: 0, t1: 50 }, { t0: 100, t1: 160 }, { t0: 200, t1: 300 }] };       // no layer and no percent: every change fits
  const st = { layer: -1, percent: -1 }, tm = (o) => Object.assign({ seen: {}, last: -1 }, o || {});
  assert.deepStrictEqual(C.tmChangeCandidates(job, st), [0, 1, 2]);
  const P = (B, t) => C.tmPickChange(job, st, t || tm(), { B: B });
  assert.strictEqual(P([50, 60, 100]).idx, -1, 'unlike changes, and nothing to say which: not timed'); assert.strictEqual(P([50, 60, 100]).why, 'ambiguous');
  let p = P([50, 60, 100], tm({ seen: { 2: true } }));
  assert.ok(p.idx >= 0 && p.how === 'alike' && Math.abs(p.plan - 55) < 1e-9, 'alike changes stand for each other, at their mean: ' + JSON.stringify(p));
  p = P([50, 60, 100], tm({ last: 0 })); assert.ok(p.idx === 1 && p.how === 'next' && p.plan === 60, 'the change after the last one timed: ' + JSON.stringify(p));
  p = P([0, 60, 0]); assert.ok(p.idx === 1 && p.how === 'unique', 'a change with no plan time is not one: ' + JSON.stringify(p));
  p = P([50, 60, 100], tm({ seen: { 0: true, 1: true, 2: true } })); assert.ok(p.idx === -1 && p.why === 'none', 'all timed: ' + JSON.stringify(p));
  p = P([50, 60, 100], tm({ last: 2 })); assert.strictEqual(p.idx, -1, 'the one after the last timed is not among them: not guessed');
  assert.strictEqual(C.tmWhichChange(job, st), -1, 'tmWhichChange keeps its meaning: one or none');
  assert.strictEqual(C.tmWhichChange({ total: 10, changes: [{ t0: 1, t1: 5 }] }, st), 0);
}
console.log('which change: ok');

// ---- a print with changes in nearly every layer: each is timed, and the watch counts what it saw
{
  const text = M.makeRich(60, 5, { changeEvery: 2 });
  const w = M.watch(text, null, 3), TR = M.TRUTH, tm0 = C.tmPrep(w.job), dg = w.trk.tm.diag;
  const n = w.job.changes.length, got = w.trk.tm.eps.filter((e) => e.kind === 'change');
  assert.ok(n >= 25, 'a change in every other layer: ' + n);
  assert.ok(got.length >= n * 0.8, 'most of them are timed, not none: ' + got.length + ' of ' + n);
  for (const e of got) near(e.y, TR[9] + TR[10] * e.x[10], 4, 'a change of ' + e.x[10].toFixed(1) + ' plan seconds, timed');
  assert.strictEqual(dg.timed, got.length, 'the count is the episodes'); assert.ok(dg.begun >= dg.timed, 'begun at least as many as timed');
  assert.ok(dg.unique + dg.guessed >= dg.timed && dg.unique + dg.guessed + dg.ambiguous + dg.noPlan === dg.begun, 'every begun change is accounted for: ' + JSON.stringify(dg));
  assert.ok(dg.stages['0'] > 100 && dg.stages['4'] > 20, 'the stages seen while printing are counted: ' + JSON.stringify(dg.stages));
  assert.ok(Object.keys(dg.stages).every((k) => Number.isInteger(+k)), 'by stage number');
  // folded, they are learned: the model now has the changes
  const store = C.tmStore(); C.tmFold(store, w.trk.tm.rows.concat(w.trk.tm.eps), 1);
  assert.ok(store.models['p|2'].eps.change >= n * 0.8, 'the model counts them: ' + store.models['p|2'].eps.change);
}
console.log('changes close together: ok');

// ---- the pace after a change: two anchors do not say x2
{
  const job = M.plan(M.makeRich(60, 5, { changeEvery: 15 }));
  const ST = { state: 'running', layer: -1, total: 0, percent: 0, line: -1, stage: 0 }, W = (lo) => ({ lo: lo, hi: lo + 10 });
  const t = C.liveTracker(); let lo = 0, wall = 0;
  for (let i = 0; i < 90; i++) { C.liveObserve(t, job, ST, W(lo), wall, 1, true); lo += 5; wall += 5; }
  near(t.k, 1, 0.02, 'a print at the plan\'s pace'); near(t.slow, 1, 0.1, 'for minutes');
  // a filament change: not steady, the anchors go. Afterwards the printer is seen at a place, and 25 s later at another that is 2.4x as far on in the plan: two anchors
  C.liveObserve(t, job, ST, W(lo), wall, 1, false); wall += 60; assert.strictEqual(t.anchors.length, 0);
  let kmax = 0;
  const report = (secs, jump) => { for (let s = 0; s < secs; s += 1.5) { if (jump && s === 0) lo += jump; C.liveObserve(t, job, ST, W(lo), wall, 1, true); kmax = Math.max(kmax, t.k); wall += 1.5; } };
  report(25, 0); report(25, 60); report(25, 60);                // the window, then two places crossed 25 s apart, each 60 plan seconds on
  assert.ok(t.anchors.length === 2, 'two anchors: ' + t.anchors.length);
  assert.ok(kmax < 1.08, 'two anchors a short way apart do not run the clock at x2: ' + kmax.toFixed(3));
  // but a real change of pace, seen for long enough, is followed
  for (let i = 0; i < 14; i++) report(25, 60);
  assert.ok(t.k > 1.8, 'a pace that goes on is the pace: ' + t.k.toFixed(3));
}
console.log('pace after a change: ok');
console.log('learn fix: ok');
