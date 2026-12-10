// The learned timing (core.js: tm* and applyLearned): what the plan is made of, how a job is timed with a model, how the model is fitted from rows,
// and, against a synthetic printer that has its own time for each kind of line (time_model_lib.js), that the tracker collects the rows and the
// start and filament changes, and that a model learned from a few prints puts the replay clock nearer to the printer than the plan does.
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');
const M = require('./time_model_lib.js');

const text = M.makeRich(60, 5, { changeEvery: 15 });
const near = (a, b, tol, msg) => assert.ok(Math.abs(a - b) <= tol, `${msg}: ${a} vs ${b} (within ${tol})`);

// ---- what the plan is made of
{
  const job = M.plan(text);
  assert.ok(job.baseDur && job.baseT0 && job.dur === job.baseDur, 'the plan keeps its own times');
  assert.strictEqual(job.changes.length, 3, 'a change in layers 15, 30 and 45: ' + job.changes.length);
  const T = C.tmPrep(job), F = job.flags;
  assert.ok(T.Bs > 30 && T.startEnd > 0, 'the start G-code has plan time: ' + T.Bs);
  for (let k = 0; k < job.moves; k++) {
    if (T.reg[k] === -2) assert.ok(k < T.startEnd, 'start moves come before the first layer');
    if (T.reg[k] >= 0) { const c = job.changes[T.reg[k]]; assert.ok(k >= c.start && k < c.ret, 'a change move is inside its change'); }
  }
  const catOf = (name) => { for (let k = 0; k < job.moves; k++) if (job.feat[k] === C.featureId(name) && (F[k] & C.FL_EXTRUDE) && T.reg[k] === -1) return T.cat[k]; return -9; };
  assert.deepStrictEqual(['Outer wall', 'Inner wall', 'Sparse infill', 'Top surface', 'Bottom surface', 'Support', 'Prime tower'].map(catOf), [0, 0, 1, 2, 2, 3, 4], 'kinds of line');
  let wait = 0, travel = 0; for (let k = 0; k < job.moves; k++) { if (F[k] & C.FL_DWELL) { wait++; assert.strictEqual(T.cat[k], 7); } else if (!(F[k] & C.FL_EXTRUDE)) { travel++; assert.strictEqual(T.cat[k], 6, 'moves that do not print are travel'); } }
  assert.ok(wait > 0 && travel > 0);
  // the layers' plan seconds, and the changes', add up to the job
  const sum = (a) => Array.prototype.reduce.call(a, (x, y) => x + y, 0);
  near(sum(T.S) + sum(T.B) + T.Bs, sum(job.baseDur), 1e-3, 'every move is in the layers, a change or the start');
  // a stretch is a row: rows of consecutive stretches add up to the row of the whole
  let seed = 7; const rnd = () => (seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296;
  for (let i = 0; i < 200; i++) {
    const p = [rnd() * job.total, rnd() * job.total, rnd() * job.total].sort((a, b) => a - b), [a, b, c] = p.map((v) => C.tmPos(job, v));
    const x1 = C.tmSpan(job, a, b, new Array(C.TM_D).fill(0)), x2 = C.tmSpan(job, b, c, new Array(C.TM_D).fill(0)), x3 = C.tmSpan(job, a, c, new Array(C.TM_D).fill(0));
    for (let j = 0; j < C.TM_D; j++) near(x1[j] + x2[j], x3[j], 1e-6, 'additive, coefficient ' + j);
  }
  const whole = C.tmSpan(job, { k: 0, f: 0 }, { k: job.moves - 1, f: 1 }, new Array(C.TM_D).fill(0));
  near(C.tmSpanPlan(whole), sum(job.baseDur), 1e-3, 'the whole print holds all the plan seconds');
  near(whole[8], C.layerCount(job), 1e-6, 'one layer change for each layer (the start is not a layer): ' + whole[8]);
  near(whole[9], job.changes.length, 1e-6, 'and one filament change for each change'); near(whole[11], 1, 1e-6, 'and one start');
}
console.log('what the plan is made of: ok');

// ---- timing a job with a model
{
  const job = M.plan(text), base = Float64Array.from(job.t0), baseTotal = job.total, lay = job.layers.map((l) => [l.t0, l.t1]);
  assert.ok(C.applyLearned(job, { theta: C.tmPrior(1), f: 1, key: 'p|2' }), 'the plan as a model');
  assert.ok(job.t0.every((v, i) => Math.abs(v - base[i]) < 1e-3) && Math.abs(job.total - baseTotal) < 1e-2, 'is the plan, to the millisecond');
  const th = M.TRUTH.slice();
  assert.ok(C.applyLearned(job, M.model(th)));
  // predicted real time of the whole print by the formula
  const whole = C.tmSpan(job, { k: 0, f: 0 }, { k: job.moves - 1, f: 1 }, new Array(C.TM_D).fill(0));
  const want = whole.reduce((s, v, i) => s + v * th[i], 0);
  near(job.total, want, 0.05, 'the predicted total is the model\'s sum over the print');
  assert.ok(job.learned && job.learned.key === 'p|2' && job.speedBase === 1);
  assert.ok(Math.abs(job.total - baseTotal) > 20, 'and is not the plan: ' + job.total + ' vs ' + baseTotal);
  // every layer and change time follows, the times are a clock
  for (let L = 0; L < job.layers.length; L++) assert.ok(job.layers[L].t1 >= job.layers[L].t0 && (L === 0 || Math.abs(job.layers[L].t0 - job.layers[L - 1].t1) < 1e-6), 'layers follow one another');
  for (let k = 1; k < job.moves; k++) assert.ok(Math.abs(job.t0[k] - (job.t0[k - 1] + job.dur[k - 1])) < 1e-2, 'move times are consecutive');
  const c0 = job.changes[0], tm0 = C.tmPrep(job);
  near(c0.t1 - c0.t0, th[9] + th[10] * tm0.B[0], 0.02, 'a filament change lasts what the model says: fixed + motion x its plan seconds');
  near(job.layers[1].t0, th[11] + th[12] * tm0.Bs, 0.02, 'and the start G-code what the model says');
  // the layer change overhead lands in each layer
  const L5 = job.layers[5], Sx = tm0.S[5], wx = C.tmSpan(job, C.tmPos(M.plan(text), lay[5][0]), C.tmPos(M.plan(text), lay[5][1]), new Array(C.TM_D).fill(0));
  near(L5.t1 - L5.t0, wx.reduce((s, v, i) => s + v * th[i], 0), 0.03, 'a layer lasts its kinds of line plus the layer change');
  // the motion inside a move follows its new length
  const k = Math.floor(job.moves / 2), mid = job.t0[k] + job.dur[k] / 2, s = C.stateIn(job, k, mid);
  assert.ok(s.frac > 0.3 && s.frac < 0.7, 'halfway through a move the nozzle is about halfway: ' + s.frac);
  // keeping the place across a retime
  const t1 = 1234.5, kk = C.moveAt(job, t1);
  const t2 = C.keepPlace(job, t1, () => C.applyLearned(job, null));
  assert.strictEqual(C.moveAt(job, t2), kk, 'the same move after the retime'); near(job.total, baseTotal, 1e-2, 'null is the plan again');
  assert.ok(job.dur === job.baseDur && job.learned === null && job.speedBase === 1);
  // a model that would make the print absurd is refused and changes nothing
  const bad = M.TRUTH.slice(); for (let i = 0; i < 8; i++) bad[i] = 6;
  assert.strictEqual(C.applyLearned(job, M.model(bad)), false, 'six times the plan: refused'); assert.ok(job.dur === job.baseDur, 'and nothing changed');
  // speed modes: a model for Sport is in Sport seconds, and the tracker's rate against it is 1
  const sport = M.plan(text); assert.ok(C.applyLearned(sport, { theta: C.tmPrior(1.24), f: 1.24, key: 'p|3' }));
  near(sport.total, baseTotal / 1.24 - 0, baseTotal * 0.2, 'Sport is faster in all but the waits and the changes');
  assert.strictEqual(C.liveSpeed({ speed_pct: 124 }, sport), 1, 'the speed mode the job was timed for is rate 1'); assert.strictEqual(C.liveSpeed({ speed_pct: 124 }), 1.24, 'and with no job it is as before');
  assert.strictEqual(C.liveSpeed({ speed_pct: 100 }, sport), 1 / 1.24 < 0.25 ? 0.25 : 1 / 1.24, 'another mode is relative to it');
  // timing the plan again (the timing option) starts from the plan, not from a model
  const j2 = M.plan(text); C.applyLearned(j2, M.model(th)); C.applyTiming(j2, false);
  assert.ok(j2.dur === j2.baseDur && j2.learned === null, 'applyTiming starts from the plan');
}
console.log('timing a job with a model: ok');

// ---- fitting
{
  const rnd = M.lcg(11), store = C.tmStore();
  const mkrow = (noise) => {
    const x = new Array(C.TM_D).fill(0); do { for (let i = 0; i < 8; i++) x[i] = rnd() < 0.6 ? rnd() * 40 : 0; } while (x.slice(0, 8).reduce((a, b) => a + b, 0) < 10);
    x[8] = rnd() * 1.5;
    const y = x.reduce((s, v, i) => s + v * M.TRUTH[i], 0) + noise * (rnd() * 2 - 1);
    return { x: x, y: y, s2: 0.72 + 0.0009 * y * y, key: 'p|2', f: 1 };
  };
  // no episodes: the start and the changes stay at the plan; the rest is found
  const rows = []; for (let i = 0; i < 400; i++) { const r = mkrow(1.0); r.x[8] = Math.min(r.x[8], 1.2); rows.push(r); }
  const out = C.tmFold(store, rows, 1);
  assert.ok(out['p|2'].rows === 400 && out['p|2'].e1 !== null, 'folded');
  const m = C.tmTheta(store, 'p|2'); assert.ok(m && m.n >= C.TM_MIN_N && m.prints === 1);
  for (let i = 0; i < 8; i++) near(m.theta[i], M.TRUTH[i], 0.06, 'coefficient ' + C.TM_NAMES[i]);
  near(m.theta[8], M.TRUTH[8], 0.35, 'the layer change');
  near(m.theta[9], 0, 1.5, 'no change seen: the fixed cost stays at the plan\'s'); near(m.theta[11], 0, 3, 'and the start');
  assert.ok(out['p|2'].e1 < 0.1, 'the plan alone is off by more than the fit: ' + out['p|2'].e0 + ' vs ' + out['p|2'].e1);
  assert.ok(out['p|2'].e0 > out['p|2'].e1 || out['p|2'].e0 > 0.03);
  // too few rows: not used
  const few = C.tmStore(); C.tmFold(few, rows.slice(0, 10), 1); assert.strictEqual(C.tmTheta(few, 'p|2'), null, 'ten rows are not enough');
  assert.strictEqual(C.tmTheta(store, 'a|2'), null, 'another key has nothing'); assert.strictEqual(C.tmTheta(null, 'p|2'), null); assert.strictEqual(C.tmTheta({}, 'p|2'), null);
  // it survives being stored as text, and a damaged store is ignored
  const back = JSON.parse(JSON.stringify(store)), m2 = C.tmTheta(back, 'p|2'); for (let i = 0; i < C.TM_D; i++) near(m2.theta[i], m.theta[i], 1e-6, 'stored and read back ' + i);
  const dmg = JSON.parse(JSON.stringify(store)); dmg.models['p|2'].A.length = 5; assert.strictEqual(C.tmTheta(dmg, 'p|2'), null, 'a damaged entry is not used');
  dmg.models['p|2'].A = new Array(C.TM_D * C.TM_D).fill('x'); dmg.models['p|2'].b = new Array(C.TM_D).fill(null); const worst = C.tmTheta(dmg, 'p|2');
  assert.ok(worst === null || worst.theta.every(Number.isFinite), 'nor does it make the model non-numbers');
  // bad rows are skipped
  const junk = C.tmStore(); C.tmFold(junk, [{ x: [1], y: 5, s2: 1, key: 'p|2', f: 1 }, { x: new Array(C.TM_D).fill(1), y: -3, s2: 1, key: 'p|2', f: 1 }, { x: new Array(C.TM_D).fill(1), y: 5, s2: 0, key: 'p|2', f: 1 }, null], 1);
  assert.deepStrictEqual(Object.keys(junk.models), [], 'rows that are not rows teach nothing');
  // the fixed costs: episodes of the start and of the changes teach them
  const eps = []; for (let i = 0; i < 12; i++) {
    const a = new Array(C.TM_D).fill(0); a[11] = 1; a[12] = 55 + rnd() * 4; eps.push({ kind: 'start', x: a, y: M.TRUTH[11] + M.TRUTH[12] * a[12] + (rnd() - 0.5) * 6, s2: 4.5 + 64, key: 'p|2', f: 1 });
    const c = new Array(C.TM_D).fill(0); c[9] = 1; c[10] = 74; eps.push({ kind: 'change', x: c, y: M.TRUTH[9] + M.TRUTH[10] * 74 + (rnd() - 0.5) * 4, s2: 4.5 + 0.0009 * 100 * 100, key: 'p|2', f: 1 });
  }
  C.tmFold(store, eps, 2); const m3 = C.tmTheta(store, 'p|2');
  const startErr = Math.abs((m3.theta[11] + m3.theta[12] * 57) - (M.TRUTH[11] + M.TRUTH[12] * 57)), chgErr = Math.abs((m3.theta[9] + m3.theta[10] * 74) - (M.TRUTH[9] + M.TRUTH[10] * 74));
  assert.ok(startErr < 8, 'the start, as a whole, is found: ' + startErr); assert.ok(chgErr < 3, 'and a filament change: ' + chgErr);
  assert.ok(store.models['p|2'].eps.start === 12 && store.models['p|2'].eps.change === 12, 'episodes are counted');
  // nothing is forgotten (build 53): folding the same print again, or the next print, adds to what was learned, and none of it fades
  const fs1 = C.tmStore(); C.tmFold(fs1, rows, 1); const n1 = fs1.models['p|2'].n; C.tmFold(fs1, rows.slice(0, 50), 2, false);
  near(fs1.models['p|2'].n, n1 + 50, 1e-9, 'a second fold of the same print adds'); assert.strictEqual(fs1.models['p|2'].prints, 1);
  C.tmFold(fs1, rows.slice(0, 50), 3); assert.strictEqual(fs1.models['p|2'].prints, 2); near(fs1.models['p|2'].n, n1 + 100, 1e-9, 'the next print adds, and the old count does not fade');
  // an entry made for another speed is not mixed with this one
  const sp = C.tmStore(); C.tmFold(sp, rows, 1); C.tmFold(sp, rows.map((r) => Object.assign({}, r, { f: 1.24 })), 2); assert.strictEqual(sp.models['p|2'].f, 1.24, 'a different speed starts the entry again');
}
console.log('fitting: ok');

// ---- the tracker collects rows, the start and the changes
{
  const w = M.watch(text, null, 3);
  assert.ok(w.rows > 60, 'a row for most of the places crossed: ' + w.rows);
  const kinds = w.trk.tm.eps.map((e) => e.kind).sort();
  assert.deepStrictEqual(kinds, ['change', 'change', 'change', 'start'], 'the start and the three changes: ' + kinds);
  const start = w.trk.tm.eps.find((e) => e.kind === 'start'), tm0 = C.tmPrep(w.job), TR = M.TRUTH;
  near(start.y, TR[11] + TR[12] * tm0.Bs, 3.5, 'the start, timed from the first report of the print to layer 1 (' + start.y.toFixed(1) + ' s)');
  w.trk.tm.eps.filter((e) => e.kind === 'change').forEach((e, i) => near(e.y, TR[9] + TR[10] * tm0.B[i], 3.5, 'change ' + (i + 1) + ' (' + e.y.toFixed(1) + ' s)'));
  // each row says what it was made of, and how long the printer really took
  const truth = w.truth; let checked = 0;
  for (const r of w.trk.tm.rows) {
    const want = r.x.reduce((s, v, i) => s + v * TR[i], 0);
    near(r.y, want, 2.2, 'a row\'s time against the printer\'s own'); checked++;
    assert.ok(r.y >= C.TM_D * 0 && r.s2 > 0 && r.key === 'p|2' && r.f === 1);
  }
  assert.ok(checked === w.trk.tm.rows.length);
  assert.ok(w.trk.tm.rows.every((r) => r.x[9] === 0 && r.x[11] === 0), 'normal printing holds no change and no start');
  // not learned: another file's layer count, a paused print, a printer that is not running
  const t = C.liveTracker(), job = M.plan(text);
  for (let i = 0; i < 40; i++) {
    const st = M.stateAt(w.truth, 100 + i * 8, { total: 999 }); const r = C.liveWindow(job, st);
    C.liveObserve(t, job, st, r.win, 500 + i * 8, 1, true);
  }
  assert.strictEqual(t.tm.rows.length, 0, 'a print with another number of layers is not this file');
  const t2 = C.liveTracker();
  for (let i = 0; i < 40; i++) { const st = M.stateAt(w.truth, 100 + i * 8, { state: 'paused' }); const r = C.liveWindow(job, st); C.liveObserve(t2, job, st, r.win, 500 + i * 8, 1, false); }
  assert.strictEqual(t2.tm.rows.length, 0, 'a paused printer teaches nothing');
  // a gap in the reports (the tab was away) does not make a row, nor an episode
  const t3 = C.liveTracker(); let wallS = 0;
  for (let i = 0; i < 30; i++) {
    const st = M.stateAt(w.truth, 200 + i * 6); const r = C.liveWindow(job, st); wallS += i === 15 ? 120 : 6;
    C.liveObserve(t3, job, st, r.win, wallS, 1, true);
  }
  assert.ok(t3.tm.rows.every((r) => r.y < 100), 'a stretch with a gap in it is not a row');
  // the start is not timed when the tab begins in the middle of it (no idle before), unless it is at the heating the bed
  const t4 = C.liveTracker();
  for (let i = 0; i < 80; i++) { const st = M.stateAt(w.truth, 20 + i * 2, { stage: 13 }); const r = C.liveWindow(job, st); C.liveObserve(t4, job, st, r.win, i * 2, 1, false); }
  assert.strictEqual(t4.tm.eps.length, 0, 'a start seen from the middle is not timed');
}
console.log('rows and episodes: ok');

// ---- learning across prints against the synthetic printer
{
  const store = C.tmStore(), files = [M.makeRich(60, 5, { changeEvery: 15 }), M.makeRich(70, 8, { changeEvery: 20 }), M.makeRich(50, 13, { changeEvery: 12 }), M.makeRich(65, 21, { changeEvery: 18 })];
  const probe = M.makeRich(64, 99, { changeEvery: 16 });
  const base = M.watch(probe, null, 7), baseTotal = base.job.total, trueTotal = base.truth.total;
  console.log('  the plan: ' + baseTotal.toFixed(0) + ' s, the printer ' + trueTotal.toFixed(0) + ' s, the replay clock ' + base.rms.toFixed(2) + ' s off (rms, in real seconds)');
  assert.ok(Math.abs(baseTotal - trueTotal) / trueTotal > 0.06, 'the printer is not the plan');
  let last = null;
  for (let i = 0; i < files.length; i++) {
    const m = C.tmTheta(store, 'p|2');
    const w = M.watch(files[i], m, 30 + i);
    const out = C.tmFold(store, w.trk.tm.rows.concat(w.trk.tm.eps), 1000 + i);
    const tot = Math.abs(w.job.total - w.truth.total) / w.truth.total;
    console.log('  print ' + (i + 1) + ': timed with ' + (m ? 'the model of ' + m.prints + ' print(s)' : 'the plan') + '; total ' + (100 * tot).toFixed(1) + '% off, clock ' + w.rms.toFixed(2) + ' s; rows ' + w.rows + ', episodes ' + w.eps +
                ', the model it had predicted its rows to ' + (100 * out['p|2'].e1).toFixed(1) + '% (the plan to ' + (100 * out['p|2'].e0).toFixed(1) + '%)');
    last = out['p|2'];
  }
  const m = C.tmTheta(store, 'p|2'); assert.ok(m && m.prints === 4);
  for (const i of [0, 1, 2, 3, 5, 6, 7]) near(m.theta[i], M.TRUTH[i], 0.08, 'learned ' + C.TM_NAMES[i]);
  assert.ok(m.theta[4] > 1.0 && m.theta[4] <= M.TRUTH[4], 'the prime tower is on only a few layers, so it is only partly learned, the right way: ' + m.theta[4]);
  near(m.theta[8], M.TRUTH[8], 0.5, 'learned the layer change');
  assert.ok(last.e1 < last.e0 * 0.5, 'by the fourth print the model predicts its rows more than twice as well as the plan: ' + last.e1 + ' vs ' + last.e0);
  const learned = M.watch(probe, m, 7);
  console.log('  a new print timed with the model: ' + learned.job.total.toFixed(0) + ' s against the printer\'s ' + trueTotal.toFixed(0) + ' s, the replay clock ' + learned.rms.toFixed(2) + ' s off');
  assert.ok(Math.abs(learned.job.total - trueTotal) / trueTotal < 0.02, 'the predicted total is within 2% of the printer\'s: ' + learned.job.total + ' vs ' + trueTotal);
  assert.ok(Math.abs(learned.job.total - trueTotal) < Math.abs(baseTotal - trueTotal) / 4, 'and at least four times nearer than the plan');
  assert.ok(learned.rms < base.rms * 0.6, 'the replay clock is much nearer the printer: ' + learned.rms.toFixed(2) + ' against ' + base.rms.toFixed(2));
  // the start and a change are predicted
  const tm0 = C.tmPrep(learned.job), c0 = learned.job.changes[0];
  near(learned.job.layers[1].t0, M.TRUTH[11] + M.TRUTH[12] * tm0.Bs, 12, 'the start G-code takes about what the printer takes');
  near(c0.t1 - c0.t0, M.TRUTH[9] + M.TRUTH[10] * tm0.B[0], 6, 'and a filament change');
}
console.log('learning across prints: ok');

// ---- the files of the repository: a slicer-aligned plan is another key, and the model works on it
{
  const txt = fs.readFileSync(__dirname + '/bambu.gcode', 'utf8') + '\n; machine_unload_filament_time = 29\n; machine_load_filament_time = 25\n';
  const job = C.parseGcode(txt); C.planJob(job);
  assert.ok(job.aligned && job.baseDur && job.baseDur !== null);
  assert.strictEqual(C.tmKey(job, { speed_level: 3, speed_pct: 124 }), 'a|3'); assert.strictEqual(C.tmKey(M.plan(text), { speed_pct: 100 }), 'p|2'); assert.strictEqual(C.tmLevel({ speed_pct: 166 }), 4); assert.strictEqual(C.tmLevel({}), 2);
  const th = C.tmPrior(1).slice(); th[0] = 1.1;
  assert.ok(C.applyLearned(job, { theta: th, f: 1, key: 'a|2' }) && job.total > 0, 'a slicer-aligned job takes a model');
  C.applyLearned(job, null); assert.ok(job.dur === job.baseDur);
}
console.log('learned timing: ok');
