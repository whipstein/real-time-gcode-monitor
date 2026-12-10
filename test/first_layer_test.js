// The first layer in the learned timing (build 89): a printer whose first layer starts late and runs slower than its other layers. The step
// from the start G-code into layer 1 is a crossing (an anchor and the start of a timed stretch, not an error reading); the two first-layer
// terms are learned from print to print; a model learned before they existed keeps what it learned; and a new print timed with what was
// learned is closer to the printer in its first layer.
const assert = require('assert');
const C = require('../src/core.js');
const M = require('./time_model_lib.js');
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, what + ': ' + a + ' vs ' + b + ' (within ' + tol + ')');
const L1A = C.TM_L1_A, L1B = C.TM_L1_B;

// the printer: as the library's, but 25 s late at the start of layer 1 and its first layer 15% slower than its kinds of line say
const TRUTH = M.TRUTH.slice(); TRUTH[L1A] = 25; TRUTH[L1B] = 0.15;
const files = [M.makeRich(40, 31), M.makeRich(45, 32), M.makeRich(38, 33), M.makeRich(42, 34), M.makeRich(44, 35)];

{
  // the step into layer 1 is a crossing: one stretch starts there, and it carries the first layer's fixed cost
  const w = M.watch(files[0], null, 7, { truth: TRUTH });
  const fixedRows = w.trk.tm.rows.filter((r) => r.x[L1A] > 0);
  assert.strictEqual(fixedRows.length, 1, 'one stretch starts where layer 1 starts: ' + fixedRows.length);
  near(fixedRows[0].x[L1A], 1, 1e-9, 'it holds the fixed cost once');
  assert.ok(w.trk.tm.rows.filter((r) => r.x[L1B] > 0).length >= 2, 'the first layer\'s stretches carry its plan seconds');
  // ...but no error reading: the first one comes from a crossing in layer 1 itself
  assert.strictEqual(w.trk.anchorsMade - w.trk.event.seq, 1, 'every crossing is an error reading but the start of layer 1 (the printer reports no line here)');
  console.log('the step into layer 1 is a crossing: ok');
}
{
  // learned from print to print: each print teaches the two terms, and they come near the printer's
  const store = C.tmStore();
  for (let i = 0; i < 4; i++) {
    const mdl = C.tmModelFor(store, 'p', 2, 1);
    const w = M.watch(files[i], mdl, 11 + i, { truth: TRUTH });
    C.tmFold(store, w.trk.tm.rows.concat(w.trk.tm.eps), 1000 + i, true, 'print' + i);
  }
  const m = C.tmModelFor(store, 'p', 2, 1);
  assert.ok(m, 'a model after four prints');
  near(m.theta[L1A], TRUTH[L1A], 8, 'the first layer\'s late start is learned');
  near(m.theta[L1B], TRUTH[L1B], 0.08, 'and how much slower it runs');
  // a new print, timed with it: in its first layer the clock is closer to the printer than with the same model blind to the first layer
  const blind = Object.assign({}, m, { theta: m.theta.slice() }); blind.theta[L1A] = 0; blind.theta[L1B] = 0;
  const firstLayer = (w) => { const T = C.tmPrep(w.truth), lo = w.truth.t0[T.l1], hi = w.truth.layers[T.l1Layer].t1; const e = w.errs.filter((x, i) => w.errT[i] >= lo && w.errT[i] < hi); return Math.sqrt(e.reduce((s, x) => s + x * x, 0) / Math.max(1, e.length)); };
  const withIt = M.watch(files[4], m, 21, { truth: TRUTH }), without = M.watch(files[4], blind, 21, { truth: TRUTH });
  const a = firstLayer(withIt), b = firstLayer(without);
  console.log('  first layer, clock off by (rms): ' + a.toFixed(2) + ' s with the first layer learned, ' + b.toFixed(2) + ' s without');
  assert.ok(a < b * 0.6, 'the first layer is followed more closely: ' + a.toFixed(2) + ' vs ' + b.toFixed(2));
  console.log('learned from print to print: ok');
}
{
  // a model learned before the first layer had its terms keeps what it learned, and goes on learning from there
  const store = C.tmStore();
  const rows = M.watch(files[0], null, 5).trk.tm.rows.concat(M.watch(files[1], null, 6).trk.tm.rows).map((r) => Object.assign({}, r, { x: r.x.map((v, i) => (i >= C.TM_D_OLD ? 0 : v)) }));
  C.tmFold(store, rows, 1, true, 'a');
  const now = C.tmTheta(store, 'p|2');
  // the same entry as build 88 stored it: 13 terms
  const e = store.models['p|2'], D = C.TM_D, d = C.TM_D_OLD, A = [];
  for (let i = 0; i < d; i++) for (let j = 0; j < d; j++) A.push(e.A[i * D + j]);
  const old = JSON.parse(JSON.stringify(store)); old.models['p|2'].A = A; old.models['p|2'].b = e.b.slice(0, d);
  const back = C.tmTheta(old, 'p|2');
  assert.ok(back, 'an old entry is still used');
  for (let i = 0; i < D; i++) near(back.theta[i], now.theta[i], 1e-9, 'coefficient ' + C.TM_NAMES[i] + ' as it was');
  const n0 = old.models['p|2'].n, rows2 = M.watch(files[2], null, 8).trk.tm.rows;
  const old2 = JSON.parse(JSON.stringify(store)); old2.models['p|2'].A = A.slice(); old2.models['p|2'].b = e.b.slice(0, d);
  C.tmFold(old2, rows2, 2, true, 'b');
  assert.ok(old2.models['p|2'].n > n0, 'folding into an old entry adds to it rather than starting again: ' + old2.models['p|2'].n + ' vs ' + n0);
  assert.strictEqual(old2.models['p|2'].A.length, D * D);
  // the store as a whole, as the tab reads it
  const old3 = JSON.parse(JSON.stringify(old)); C.tmUpgradeStore(old3); assert.strictEqual(old3.models['p|2'].b.length, D, 'the whole store is brought up to date');
  // damage is left alone
  const dmg = { models: { x: { A: [1, 2], b: [3] } } }; C.tmUpgradeStore(dmg); assert.deepStrictEqual(dmg.models.x.A, [1, 2]);
  console.log('an old model keeps what it learned: ok');
}
{
  // applied to a job: the fixed cost sits on layer 1's first move that takes time, the extra on all of layer 1, nothing else changes
  const text = files[0], j0 = M.plan(text, false), j1 = M.plan(text, false);
  const th = M.TRUTH.slice(); C.applyLearned(j0, M.model(th));
  th[L1A] = 30; th[L1B] = 0.2; C.applyLearned(j1, M.model(th));
  const T = C.tmPrep(j1), L1 = T.l1Layer, len = (j, L) => j.layers[L].t1 - j.layers[L].t0;
  near(len(j1, L1) - len(j0, L1), 30 + 0.2 * T.S[L1], 1e-3, 'layer 1 is longer by the fixed cost and the extra');
  near(len(j1, L1 + 1), len(j0, L1 + 1), 1e-6, 'layer 2 is as it was');
  near(j1.t0[T.l1], j0.t0[T.l1], 1e-6, 'everything before layer 1 is as it was');
  console.log('applied to a job: ok');
}
{
  // another speed mode: the first layer's extra is a share of the plan's seconds, so it goes with the lines' speed; its late start does not
  const th = M.TRUTH.slice(); th[L1A] = 30; th[L1B] = 0.2;
  const sport = C.tmTransfer(th, 1, 1.24);
  near(sport[L1B], 0.2 / 1.24, 1e-9, 'the extra at Sport speed'); near(sport[L1A], 30, 1e-9, 'the late start the same');
  console.log('speed modes: ok');
}
console.log('first layer: all ok');
