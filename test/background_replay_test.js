// Background learning, the tab's half: a recording of a print (what the plugin wrote while the tab was closed) replayed through the
// tracker gives the same stretches the tab would have learned watching it live; reports the tab learned from live are not learned twice;
// a recording of another file is told apart; a recording cut short mid-line still reads.
const assert = require('assert');
const C = require('../src/core.js');
const T = require('./time_model_lib.js');

const text = T.makeRich(60, 11, { changeEvery: 20 });
const truth = T.truthJob(text), job = T.plan(text, false), N = C.layerCount(job);
// the printer's reports, as the plugin sends them to the tab (and records them)
function reports(seed, extra) {
  const rnd = T.lcg(seed), out = [];
  let w = 1.7e9, T0 = -12;
  for (; T0 < truth.total + 30; ) {
    const dt = 1 + rnd() * 0.7; w += dt; T0 += dt;
    const st = T0 < 0 ? { state: 'prepare', layer: -1, total: 0, percent: -1, stage: 2, speed_pct: 100, speed_level: 2, line: -1 } : T.stateAt(truth, T0, extra);
    if (st.state === 'running' || st.state === 'finished') st.total = N;
    out.push(Object.assign({ t: Math.round(w * 100) / 100, remaining_min: -1 }, st));
  }
  return out;
}
const reps = reports(5);
// what the tab learns watching live (the loop the tab runs, without its clock)
function live(job, reps) {
  const trk = C.liveTracker();
  for (const st of reps) {
    const r = C.liveWindow(job, st), steady = st.state === 'running' && [-1, 0, 255].includes(st.stage);
    C.liveObserve(trk, job, st, r.win, st.t, C.liveSpeed(st, job), steady);
  }
  return trk.tm.rows.concat(trk.tm.eps);
}
const want = live(job, reps);
assert(want.length > 40, 'the live tracker times the print (' + want.length + ')');
const toRec = (reps, fgFrom, fgTo) => reps.map((st, i) => JSON.stringify(C.REC_FIELDS.map((f) => (f === 'fg' ? (i >= fgFrom && i < fgTo ? 1 : 0) : st[f] === undefined ? -1 : st[f])))).join('\n') + '\n';

// 1. the replay is the live tracker: the same stretches, in the printer's key
let out = C.learnFromRecording(text, toRec(reps, -1, -1), { align: false, prefix: 'p2' });
assert.strictEqual(out.layers, N);
assert.strictEqual(out.rows.length, want.length, 'as many stretches as live');
assert(out.rows.every((r) => r.key.startsWith('p2:')), 'keyed to the printer');
const ys = (a) => a.map((r) => (r.kind || 'row') + ':' + r.y.toFixed(6)).sort();
assert.deepStrictEqual(ys(out.rows), ys(want), 'the same times');
assert(out.rows.some((r) => r.kind === 'start') && out.rows.some((r) => r.kind === 'change'), 'the start and the filament changes too');
assert(out.fit > 100 && out.unfit === 0 && out.skipped === 0, out);
console.log('replay = live: ' + out.rows.length + ' stretches: ok');

// 2. what the tab learned live is not learned again: the rows of the reports it saw are skipped, the rest kept
const half = reps.length >> 1;
const part = C.learnFromRecording(text, toRec(reps, 0, half), { prefix: 'p1' });
assert(part.skipped > 10 && part.rows.length > 10, part.skipped + ' / ' + part.rows.length);
assert.strictEqual(part.skipped + part.rows.length, want.length, 'nothing lost, nothing twice');
const all = C.learnFromRecording(text, toRec(reps, 0, reps.length), { prefix: 'p1' });
assert.strictEqual(all.rows.length, 0); assert.strictEqual(all.skipped, want.length);
console.log('reports learned live are skipped: ok');

// 3. folded, the rows teach the printer's timing: the model comes closer to the truth than the plan
const store = { v: 1, models: {} };
for (let i = 0; i < 4; i++) {
  const o = C.learnFromRecording(text, toRec(reports(20 + i), -1, -1), { prefix: 'p2' });
  C.tmFold(store, o.rows, Date.now(), true, 'job|' + N + '@' + i);
}
const key = Object.keys(store.models)[0];
assert(key.startsWith('p2:p|'), key);
const m = C.tmTheta(store, key); assert(m, 'enough to time with');
assert.strictEqual(store.models[key].prints, 4);
const timed = T.plan(text, false); assert(C.applyLearned(timed, m));
const errPlan = Math.abs(job.total - truth.total) / truth.total, errModel = Math.abs(timed.total - truth.total) / truth.total;
assert(errModel < errPlan / 2, 'plan ' + (errPlan * 100).toFixed(1) + '% off, the learned model ' + (errModel * 100).toFixed(1) + '%');
console.log('folded: plan ' + (errPlan * 100).toFixed(1) + '% off, learned ' + (errModel * 100).toFixed(1) + '%: ok');

// 4. a recording of another print (another layer count) is told apart: the tab does not learn from it
const other = reps.map((st) => Object.assign({}, st, { total: st.total > 0 ? st.total + 7 : st.total }));
const o4 = C.learnFromRecording(text, toRec(other, -1, -1), {});
assert(o4.unfit > o4.fit, o4);
console.log('another file is told apart: ok');

// 5. the recording as the plugin writes it: its own field list, a last line cut short when OrcaSlicer quit
const cut = toRec(reps.slice(0, 50), -1, -1) + '[1700000123.5,"runn';
const parsed = C.recReports(cut, C.REC_FIELDS);
assert.strictEqual(parsed.length, 50);
assert.strictEqual(parsed[20].state, reps[20].state); assert.strictEqual(parsed[20].layer, reps[20].layer);
assert.strictEqual(C.recReports('garbage\n{"a":1}\n[5]\n', null).length, 1, 'only rows with a time');
console.log('recordings read: ok');
console.log('OK');
