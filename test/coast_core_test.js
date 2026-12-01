// Live: what the tracker does with a silence in the reports (the tab was away, the link dropped), and how the clock moves on across the time away.
// Found in a recording of a real print (Options -> Record Live debug data): after the tab came back, the first change of layer or percent was taken
// for a crossing seen just now, though the printer had crossed it long ago. That made a wrong anchor (a pace of 1.3 for a minute, the replay
// 10 s ahead) and an error reading of -1000 s, and the clock restarted at the start of the printer's window instead of where the printer was
// (45 s behind in a percent step of 66 s). The pace over the last minutes (trk.slow) is what the clock moves on at.
const assert = require('assert');
const C = require('../src/core.js');
const L = require('./live_track_lib.js');
const job = L.makeJob(120, 5);
const ST = { state: 'running', layer: -1, total: 0, percent: 0, line: -1, stage: 0 };
const W = (lo) => ({ lo: lo, hi: lo + 10 });

// a printer at `pace` times the plan, a report every `every` s, the window moving on every 15 plan seconds; returns the tracker and the next wall time and place
function run(t, wall0, lo0, pace, secs, every) {
  let wall = wall0, lo = lo0, acc = 0; const end = wall0 + secs;
  while (wall < end) {
    C.liveObserve(t, job, ST, W(Math.floor(lo / 15) * 15), wall, 1, true);
    wall += every; lo += pace * every;
  }
  return { wall: wall, lo: lo };
}

// ---- a window that moved while nothing was heard is not a crossing that was seen
{
  const t = C.liveTracker();
  let s = run(t, 0, 0, 1, 120, 1.5);
  assert.ok(t.anchors.length >= 5 && t.event.seq >= 5, 'anchors from a normal stretch: ' + t.anchors.length + ' / ' + t.event.seq);
  const seq = t.event.seq, k = t.k;
  // 100 s of silence; the printer went on, and the window is 100 s further on
  const wall = s.wall + 100, lo = Math.floor((s.lo + 100) / 15) * 15;
  C.liveObserve(t, job, ST, W(lo), wall, 1, true);
  assert.strictEqual(t.event.seq, seq, 'no crossing is claimed for the first window after a silence');
  assert.strictEqual(t.anchors.length, 0, 'the anchors from before do not belong with what comes after');
  assert.strictEqual(t.lastLo, lo, 'but the window is known now'); assert.strictEqual(t.winWall, wall, 'and it is taken to have opened now (the clock can not be sure of more)');
  assert.ok(Math.abs(t.k - k) < 1e-9, 'the pace is not touched: ' + t.k + ' against ' + k);
  // and it learns again from the next change
  const s2 = run(t, wall + 1.5, lo + 1.5, 1, 60, 1.5);
  assert.ok(t.event.seq > seq && t.anchors.length >= 2, 'crossings seen after it count again: ' + t.event.seq);
  assert.ok(Math.abs(t.k - 1) < 0.05, 'and the pace is still the printer\'s: ' + t.k);
}
// ---- how long a silence: 6 s and under is a slow report, more is a gap
{
  const a = C.liveTracker(), b = C.liveTracker();
  run(a, 0, 0, 1, 60, 5.9); run(b, 0, 0, 1, 60, 6.1);
  assert.ok(a.anchors.length >= 3 && a.event.seq >= 3, 'a report every 5.9 s still makes anchors: ' + a.anchors.length);
  assert.strictEqual(b.anchors.length, 0, 'every 6.1 s: each one follows a gap'); assert.strictEqual(b.event.seq, 0);
}
// ---- the pace over the last minutes: it follows k, slowly
{
  const t = C.liveTracker(); assert.strictEqual(t.slow, 1);
  let s = run(t, 0, 0, 1, 400, 1.5);
  assert.ok(Math.abs(t.slow - 1) < 0.02, 'at the plan\'s pace: ' + t.slow);
  s = run(t, s.wall, s.lo, 1.3, 200, 1.5);                             // the printer speeds up
  assert.ok(t.k > 1.1 && t.slow > 1 && t.slow < t.k - 0.05, 'k moves with it, the slow average has hardly started: k ' + t.k + ', slow ' + t.slow);
  s = run(t, s.wall, s.lo, 1.3, 1500, 1.5);
  assert.ok(Math.abs(t.slow - 1.3) < 0.02 && Math.abs(t.k - 1.3) < 0.03, 'and in the end is there: slow ' + t.slow + ', k ' + t.k);
  // a pause or a wait is not printing: nothing is learned from it
  const before = t.slow; for (let i = 0; i < 200; i++) C.liveObserve(t, job, ST, null, s.wall + i * 1.5, 1, false);
  assert.strictEqual(t.slow, before, 'not moved by reports that are not printing');
  assert.ok(/over minutes x1\.\d{3}\)/.test(C.trackInfo(t)), C.trackInfo(t));
}
// ---- the clock across the time away
{
  const t = C.liveTracker(); t.slow = 1.02;
  assert.ok(Math.abs(C.liveCoast(t, 100, 80, 1, 1000) - (100 + 80 * 1.02)) < 1e-9, 'the time away at the pace of the last minutes');
  assert.ok(Math.abs(C.liveCoast(t, 100, 80, 1.24, 1000) - (100 + 80 * 1.24 * 1.02)) < 1e-9, 'times the speed mode (1.24 for Sport)');
  assert.strictEqual(C.liveCoast(t, 100, 80, 0, 1000), 100, 'a printer that was not printing (rate 0) did not go on');
  assert.strictEqual(C.liveCoast(t, 100, 80, NaN, 1000), 100, 'no rate to go on at'); assert.strictEqual(C.liveCoast(t, 100, 80, -1, 1000), 100, 'nor a negative one');
  assert.strictEqual(C.liveCoast(t, 100, 0, 1, 1000), 100); assert.strictEqual(C.liveCoast(t, 100, -5, 1, 1000), 100); assert.strictEqual(C.liveCoast(t, 100, NaN, 1, 1000), 100);
  assert.strictEqual(C.liveCoast(t, 990, 80, 1, 1000), 1000, 'not past the end of the print');
  assert.strictEqual(C.liveCoast(null, 100, 80, 1, 1000), 180, 'no tracker: the plan\'s pace');
  assert.strictEqual(C.liveCoast(C.liveTracker(), 100, 80, 1, 1000), 180, 'a new tracker: the plan\'s pace');
  assert.strictEqual(C.liveCoast(t, 100, 80, 1, 0), 100 + 80 * 1.02, 'no length given: no limit');
}
console.log('coast core: ok');
