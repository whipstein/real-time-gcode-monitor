// Live: the replay's speed follows the printer's speed mode and is corrected from the layers and percents it reports (the rest of the tracker is
// in live_track_test.js); the changing-filament
// stage holds the clock to the change; and when a printer status is an error worth a big overlay. Needs bambu.gcode.
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');
const job = C.parseGcode(fs.readFileSync(__dirname + '/bambu.gcode', 'utf8') + '; machine_unload_filament_time = 29\n; machine_load_filament_time = 25\n');
C.planJob(job);
const N = C.layerCount(job);

// ---- the nominal speed: the printer's percentage, or its mode's usual one, or 1
assert.strictEqual(C.liveSpeed({ speed_pct: 124 }), 1.24); assert.strictEqual(C.liveSpeed({ speed_pct: 50 }), 0.5);
assert.strictEqual(C.liveSpeed({ speed_pct: 166 }), 1.66); assert.strictEqual(C.liveSpeed({ speed_pct: 0 }), 1, 'not reported: real time');
assert.strictEqual(C.liveSpeed({}), 1); assert.strictEqual(C.liveSpeed(null), 1); assert.strictEqual(C.liveSpeed({ speed_pct: 99999 }), 4, 'clamped'); assert.strictEqual(C.liveSpeed({ speed_pct: 1 }), 0.25);
const mid = job.total / 2, k = C.moveAt(job, mid), so = job.layers[0].start ? 1 : 0;
const base = { state: 'running', layer: Math.max(0, job.layer[k] + 1 - so), total: N, percent: 40 };
assert.strictEqual(C.liveWindow(job, base).rate, 1, 'no speed reported: rate 1 (as before)');
assert.strictEqual(C.liveWindow(job, Object.assign({}, base, { speed_pct: 124 })).rate, 1.24, 'Sport runs the clock at 1.24');
assert.strictEqual(C.liveWindow(job, Object.assign({}, base, { speed_pct: 124, state: 'paused' })).rate, 0, 'paused is still stopped, at any speed');
console.log('speed from the printer: ok');

// ---- the pace, learned from a printer that is really at `real` times the nominal speed (it reports a layer or percent change as it passes it)
function simulate(real, nominal, opts) {
  opts = opts || {};
  const trk = C.liveTracker();
  let wall = 100, T = 5;                                   // T: the printer's true position in the file
  for (let step = 0; step < 900 && T < job.total - 20; step++) {
    wall += 1; T += real * nominal;                         // one second of printing: a speed-mode-nominal x real seconds of the plan
    const st = { state: 'running', layer: 0, total: N, percent: 0, stage: 0, speed_pct: nominal * 100 };
    const k2 = C.moveAt(job, T); st.layer = Math.max(0, job.layer[k2] + 1 - so);
    for (const mk of job.m73) { if (mk.move < job.moves && job.t0[mk.move] <= T) st.percent = mk.p; else break; }
    const win = C.liveWindow(job, st).win;
    C.liveObserve(trk, job, st, win, wall, C.liveSpeed(st), opts.steady === undefined ? true : opts.steady);
  }
  return { trk, T };
}
for (const [real, nominal] of [[1.0, 1.0], [0.85, 1.24], [1.2, 1.0], [0.7, 1.66], [1.1, 0.5]]) {
  const r = simulate(real, nominal);
  assert.ok(Math.abs(r.trk.k - real) < 0.1, `printer at ${real}x its speed mode ${nominal}: k should settle near ${real}, got ${r.trk.k.toFixed(3)}`);
  assert.ok(r.trk.k >= 0.5 && r.trk.k <= 2, 'k stays within bounds');
  assert.ok(r.trk.anchors.length >= 2, 'the layers and percents it passed are the anchors');
}
{ const r = simulate(1.0, 1.0); assert.ok(Math.abs(r.trk.k - 1) < 0.05, 'a printer that runs exactly at its nominal speed leaves k at 1'); }
{ const r = simulate(1.3, 1.0, { steady: false }); assert.strictEqual(r.trk.k, 1, 'nothing is learned from stretches in which the printer was not printing normally'); }
console.log('the pace converges to the printer\'s real pace: ok');

// ---- changing filament (stage 4) holds the clock to the change
{
  const c = job.changes[0];
  const kk = C.moveAt(job, (c.t0 + c.t1) / 2);
  const st = { state: 'running', layer: Math.max(0, job.layer[kk] + 1 - so), total: N, percent: 0 };
  for (const mk of job.m73) { if (mk.move < job.moves && job.t0[mk.move] <= (c.t0 + c.t1) / 2) st.percent = mk.p; else break; }
  const plain = C.liveWindow(job, st).win;
  const held = C.liveWindow(job, Object.assign({}, st, { stage: 4 })).win;
  assert.ok(held.lo >= c.t0 - 1e-9 && held.hi <= c.t1 + 1e-9, 'stage 4: the window lies inside the change: ' + JSON.stringify(held) + ' vs ' + c.t0 + '..' + c.t1);
  assert.ok(held.hi - held.lo <= plain.hi - plain.lo + 1e-9, 'and is no wider than the layer/percent window');
  assert.deepStrictEqual(C.liveWindow(job, Object.assign({}, st, { stage: 0 })).win, plain, 'any other stage leaves the window as it was');
  const far = { state: 'running', layer: 2, total: N, percent: 1, stage: 4 };
  assert.deepStrictEqual(C.liveWindow(job, far).win, C.liveWindow(job, Object.assign({}, far, { stage: 0 })).win, 'stage 4 far from any change: no hold');
}
console.log('changing filament holds the clock to the change: ok');

// ---- the big error overlay: when, and what it says
{
  const run = { state: 'running', layer: 12, total: 105, percent: 34, job: 'Tubs', error: 0, hms: [], fault: '', stage: 0, task: '77' };
  assert.strictEqual(C.liveAlarm(run), null, 'a healthy print: no alarm');
  assert.strictEqual(C.liveAlarm(null), null); assert.strictEqual(C.liveAlarm({ state: 'unknown' }), null);
  const e = C.liveAlarm(Object.assign({}, run, { error: 0x0300400C, error_text: '0300-400C' }));
  assert.ok(e && e.title === 'The print was cancelled' && e.codes[0] === '0300-400C' && !e.stopped, JSON.stringify(e));
  assert.ok(e.lines.join(' ').includes('Tubs') && e.lines.join(' ').includes('layer 12 of 105') && e.lines.join(' ').includes('34%'), 'it says which print and where');
  const p = C.liveAlarm(Object.assign({}, run, { state: 'paused', error: 5, error_text: '0000-0005' }));
  assert.ok(p.stopped && p.lines.join(' ').includes('paused'), 'a paused print with an error says the printer is waiting');
  const f = C.liveAlarm(Object.assign({}, run, { state: 'failed' }));
  assert.strictEqual(f.title, 'The print failed'); assert.ok(f.stopped);
  const fa = C.liveAlarm(Object.assign({}, run, { state: 'paused', fault: 'Filament ran out', stage: 6 }));
  assert.strictEqual(fa.title, 'Filament ran out', 'a fault stage names the problem in the title');
  const h2 = C.liveAlarm(Object.assign({}, run, { state: 'paused', hms: [{ code: '0700-2000-0002-0001', level: 2 }] })), h1 = C.liveAlarm(Object.assign({}, run, { hms: [{ code: '0C00-0300-0001-0007', level: 1 }] }));
  assert.ok(h2 && h2.codes.includes('HMS 0700-2000-0002-0001') && h1 && h1.codes.includes('HMS 0C00-0300-0001-0007'), 'a fatal HMS message is an alarm; a warning when the printer stopped for it');
  // what it says: Bambu's words for each code, said once; a code without them is still told apart by the part of the printer it is about
  const words = { '0300-800B': 'The cutter is stuck. Please make sure the cutter handle is out.', '0700-2000-0002-0001': 'AMS A Slot 1 filament has run out. Please insert a new filament.' };
  const w = C.liveAlarm(Object.assign({}, run, { state: 'paused', error: 0x0300800B, error_text: '0300-800B', hms: [{ code: '0700-2000-0002-0001', level: 2 }], explain: words }));
  assert.deepStrictEqual(w.why, [words['0300-800B'], words['0700-2000-0002-0001']]); assert.strictEqual(w.title, 'Printer error');
  assert.strictEqual(w.brief, 'The cutter is stuck', 'the badge gets the first sentence'); assert.deepStrictEqual(w.codes, ['0300-800B', 'HMS 0700-2000-0002-0001'], 'the codes are still there');
  const twice = C.liveAlarm(Object.assign({}, run, { state: 'paused', error: 1, error_text: '0700-8011', hms: [{ code: '0700-2000-0002-0001', level: 2 }], explain: { '0700-8011': 'Same words.', '0700-2000-0002-0001': 'Same words.' } }));
  assert.deepStrictEqual(twice.why, ['Same words.'], 'the same words once');
  const un = C.liveAlarm(Object.assign({}, run, { error: 1, error_text: '0700-FFFE', explain: {} }));
  assert.ok(un.why.length === 1 && /No explanation found.*the AMS/.test(un.why[0]) && un.brief === '', JSON.stringify(un));
  assert.deepStrictEqual(f.why, ['The printer did not say why.'], 'a failed print without a code says so'); assert.deepStrictEqual(fa.why, [], 'a fault stage is its own explanation');
  const long = C.liveAlarm(Object.assign({}, run, { error: 1, error_text: '0300-0001', explain: { '0300-0001': 'The heatbed leveling data is abnormal and this sentence goes on for much longer than a badge has room for.' } }));
  assert.ok(long.brief.length <= 60 && /\w\u2026$/.test(long.brief) && long.why[0].endsWith('room for.'), long.brief);
  assert.strictEqual(C.liveAlarm(Object.assign({}, run, { error: 1, error_text: '0300-0001', explain: { '0300-0001': 'No full stop' } })).brief, 'No full stop');
  assert.deepStrictEqual(C.liveNotices(Object.assign({}, run, { hms: [{ code: '0500-0100-0002-000B', level: 2 }], explain: { '0500-0100-0002-000B': 'Why.' } })), ['HMS 0500-0100-0002-000B (warning): Why.']);
  // the printer card's line: never the bare number when there are words for it
  assert.deepStrictEqual(C.errorWords(run, 'Printing'), { text: 'Printing', tip: 'Printing' });
  const cut = C.errorWords(Object.assign({}, run, { error: 0x0300800B, error_text: '0300-800B', explain: words }), 'Paused');
  assert.strictEqual(cut.text, 'Paused \u00b7 The cutter is stuck'); assert.ok(cut.tip.includes(words['0300-800B']) && cut.tip.includes('Code 0300-800B'), cut.tip);
  for (const state of ['failed', 'idle', 'finished']) assert.strictEqual(C.errorWords(Object.assign({}, run, { state, error: 0x0300400C, error_text: '0300-400C' }), 'Idle').text, 'Print cancelled', state);
  assert.strictEqual(C.errorWords(Object.assign({}, run, { error: 0x0300FFFF, error_text: '0300-FFFF' }), 'Printing').text, 'Printing \u00b7 error 0300-FFFF');
  // Matt's X2D: a warning kept up while it prints on, which its own screen does not raise, is no alarm, but a notice
  const x2d = Object.assign({}, run, { hms: [{ code: '0500-0100-0002-000B', level: 2 }] });
  assert.strictEqual(C.liveAlarm(x2d), null, 'a warning while the print goes on is not an alarm');
  assert.deepStrictEqual(C.liveNotices(x2d), ['HMS 0500-0100-0002-000B (warning)']);
  for (const why of [{ state: 'failed' }, { fault: 'Filament ran out', stage: 6 }]) {
    const a = C.liveAlarm(Object.assign({}, x2d, why)); assert.ok(a && a.codes.includes('HMS 0500-0100-0002-000B'), 'but it is when the printer has stopped: ' + JSON.stringify(why));
    assert.deepStrictEqual(C.liveNotices(Object.assign({}, x2d, why)), [], 'and then it is not a notice too');
  }
  const mixed = Object.assign({}, x2d, { hms: [{ code: '0500-0100-0002-000B', level: 2 }, { code: '0C00-0300-0001-0007', level: 1 }, { code: '0700-2000-0004-0001', level: 4 }] });
  assert.deepStrictEqual(C.liveAlarm(mixed).codes, ['HMS 0C00-0300-0001-0007'], 'with a fatal one: that one is the alarm');
  assert.deepStrictEqual(C.liveNotices(mixed), ['HMS 0500-0100-0002-000B (warning)', 'HMS 0700-2000-0004-0001 (info)']);
  assert.deepStrictEqual(C.liveNotices(run), []); assert.deepStrictEqual(C.liveNotices(null), []);
  assert.strictEqual(C.liveAlarm(Object.assign({}, run, { hms: [{ code: '0700-2000-0003-0001', level: 3 }, { code: '0700-2000-0004-0001', level: 4 }] })), null, 'common and info messages are not');
  for (const state of ['idle', 'finished']) assert.strictEqual(C.liveAlarm(Object.assign({}, run, { state, error: 5 })), null, 'an old error in a printer that is not printing is not news (' + state + ')');
  const keys = new Set([e.key, p.key, f.key, fa.key, h2.key, h1.key]); assert.strictEqual(keys.size, 6, 'different problems have different keys (so a dismissed one does not hide another)');
  assert.strictEqual(C.liveAlarm(Object.assign({}, run, { error: 0x0300400C })).key, C.liveAlarm(Object.assign({}, run, { error: 0x0300400C, layer: 13, percent: 35 })).key, 'the key does not change as the print moves on');
  assert.notStrictEqual(C.liveAlarm(Object.assign({}, run, { error: 5, task: '77' })).key, C.liveAlarm(Object.assign({}, run, { error: 5, task: '78' })).key, 'the same error in another print is a new alarm');
}
console.log('error alarm rules: ok');
console.log('live speed: ok');
