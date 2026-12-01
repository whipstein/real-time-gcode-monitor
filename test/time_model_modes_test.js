// Speed modes share what does not depend on speed: a mode with too little of its own is timed from what another mode taught, its lines at
// its own speed and its waits, changes and start as long; what it learns of its own then starts from that. Run after `python3 build.py`.
const assert = require('assert');
const C = require('../src/core.js');
const M = require('./time_model_lib.js');
const near = (a, b, tol, what) => assert.ok(Math.abs(a - b) <= tol, (what || '') + ': ' + a + ' vs ' + b);
const D = C.TM_D;

// a store with a learned Standard model whose lines take 1.2 times the plan and whose fixed costs are far from the plan's
function rowsFor(theta, f, key, n, seed) {
  let s = seed || 7; const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647);
  const out = [];
  for (let i = 0; i < n; i++) {
    const x = new Array(D).fill(0);
    for (let c = 0; c < 7; c++) x[c] = rnd() < 0.6 ? rnd() * 30 : 0;
    x[8] = rnd() < 0.5 ? 1 + rnd() : 0;
    let y = 0; for (let c = 0; c < D; c++) y += theta[c] * x[c];
    if (!(y > 0)) { i--; continue; }
    out.push({ x: x, y: y * (1 + (rnd() - 0.5) * 0.02), s2: 0.72 + 0.0009 * y * y, key: key, f: f });
  }
  return out;
}
assert.ok(C.TM_NAMES && C.TM_NAMES.length === D, 'names of the coefficients');
const truthStd = C.tmPrior(1).map((v, i) => (i < 7 ? v * 1.2 : v)); truthStd[8] = 4;
const store = C.tmStore();
C.tmFold(store, rowsFor(truthStd, 1, 'p|2', 400), 1, true, 'print-1');
const std = C.tmModelFor(store, 'p', 2, 1);
assert.ok(std && std.key === 'p|2' && std.from === '' && std.f === 1, 'Standard: its own model');

// Sport has nothing: Standard's model, its lines at Sport speed, the rest the same
const sport = C.tmModelFor(store, 'p', 3, 1.24);
assert.ok(sport && sport.key === 'p|3' && sport.from === 'p|2' && sport.f === 1.24, ('Sport borrows from Standard', sport));
for (let i = 0; i < D; i++) near(sport.theta[i], i < 7 ? std.theta[i] / 1.24 : std.theta[i], 1e-9, 'coefficient ' + C.TM_NAMES[i]);
const silent = C.tmModelFor(store, 'p', 1, 0); assert.ok(silent.f === 0.5 && Math.abs(silent.theta[0] - std.theta[0] * 2) < 1e-9, 'a mode not reported takes its usual speed');
assert.strictEqual(C.tmModelFor(store, 'a', 3, 1.24), null, 'the slicer-aligned models are another family: nothing there');
assert.strictEqual(C.tmModelFor(C.tmStore(), 'p', 2, 1), null, 'nothing learned: no model');

// on a job: Sport is shorter in its lines, not in its waits
{
  const text = M.makeRich(40, 5, { changeEvery: 15 });
  const a = M.plan(text), b = M.plan(text);
  assert.ok(C.applyLearned(a, std) && C.applyLearned(b, sport));
  assert.ok(b.total < a.total && b.total > a.total / 1.24 - 1e-6, ('Sport is faster, but not in everything', a.total, b.total));
  assert.ok(b.learned.from === 'p|2' && b.speedBase === 1.24 && C.liveSpeed({ speed_pct: 124 }, b) === 1, 'timed for Sport: the clock runs at the plan pace in Sport');
}

// Sport learns a little of its own: it starts from what Standard taught, not from the plan
const truthSport = C.tmTransfer(truthStd, 1, 1.24);
C.tmFold(store, rowsFor(truthSport, 1.24, 'p|3', 12, 3), 2, true, 'print-2');
const few = C.tmModelFor(store, 'p', 3, 1.24);
assert.ok(few.from === 'p|2' && few.n > 0 && few.entry, 'too few of its own: still borrowing, with its own rows in');
near(few.theta[8], 4, 0.6, 'the layer cost Standard learned is kept');
C.tmFold(store, rowsFor(truthSport, 1.24, 'p|3', 300, 5), 3, true, 'print-3');
const own = C.tmModelFor(store, 'p', 3, 1.24);
assert.ok(own.from === '' && own.key === 'p|3', 'enough of its own: its own model');
for (let i = 0; i < 7; i++) if (Math.abs(truthSport[i]) > 0.1) near(own.theta[i], truthSport[i], 0.05 * truthSport[i] + 0.02, 'Sport learned ' + C.TM_NAMES[i]);
// a mode with more than another lends to it, not the other way round
const stdNow = C.tmModelFor(store, 'p', 2, 1);
assert.ok(stdNow.from === '' && stdNow.key === 'p|2');
for (let i = 0; i < D; i++) near(stdNow.theta[i], std.theta[i], 1e-9, 'Standard has seen more than Sport: not moved by it');
// a damaged entry for the mode is not used: borrowing as if it had nothing
const dmg = JSON.parse(JSON.stringify(store)); dmg.models['p|3'].A.length = 3;
const d3 = C.tmModelFor(dmg, 'p', 3, 1.24); assert.ok(d3 && d3.from === 'p|2' && d3.entry === null && d3.n === 0 && d3.f === 1.24, 'damaged: borrowed, at the reported speed');
// a mode with its own model but fewer rows than another starts from what the other taught: a cost its own rows never show (here the layer
// change: Ludicrous rows without any) is the other mode's, not the plan's (0)
const truthLud = C.tmTransfer(truthStd, 1, 1.66); truthLud[8] = 4;
const noLayer = rowsFor(truthLud, 1.66, 'p|4', 60, 11).map((r) => { const x = r.x.slice(); let y = 0; x[8] = 0; for (let c = 0; c < D; c++) y += truthLud[c] * x[c]; return Object.assign({}, r, { x: x, y: y }); });
C.tmFold(store, noLayer, 4, true, 'print-4');
const lud = C.tmModelFor(store, 'p', 4, 1.66);
assert.ok(lud.from === '' && lud.n >= C.TM_MIN_N && lud.n < C.tmTheta(store, 'p|2').n, 'Ludicrous: its own, fewer rows than Standard');
near(lud.theta[8], 4, 0.6, 'the layer change cost it never saw is what Standard taught');
assert.ok(Math.abs(C.tmTheta(store, 'p|4').theta[8]) < 0.5, 'alone, it would be the plan\'s');

// while borrowing, the few rows a mode has are used: a mode whose lines are slower than the others suggest moves toward its own
const slowTruth = C.tmTransfer(truthStd, 1, 0.5).map((v, i) => (i < 7 ? v * 1.25 : v));
const st2 = C.tmStore(); C.tmFold(st2, rowsFor(truthStd, 1, 'p|2', 400), 1, true, 'a');
C.tmFold(st2, rowsFor(slowTruth, 0.5, 'p|1', 30, 13), 2, true, 'b');
const silent2 = C.tmModelFor(st2, 'p', 1, 0.5), pure = C.tmTransfer(C.tmModelFor(st2, 'p', 2, 1).theta, 1, 0.5);
assert.ok(silent2.from === 'p|2' && silent2.n > 0 && silent2.n < C.TM_MIN_N, 'borrowing, with rows of its own');
let moved = 0; for (let i = 0; i < 7; i++) if (pure[i] > 0.1) moved += (silent2.theta[i] - pure[i]) / pure[i];
assert.ok(moved > 0.2, 'its own rows pull its lines slower than the borrowed model: ' + moved);
console.log('speed modes: borrowed with the lines at their speed, then their own: ok');
