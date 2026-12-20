#!/usr/bin/env node
/* Replays a Live debug recording (Options -> Record Live debug data) through the tracker in src/core.js, offline.

     node tools/replay_debug.js LOG [GCODE] [--layers] [--csv FILE] [--resync] [--as-recorded] [--core FILE]

   LOG is the .jsonl or .jsonl.gz the tab saved; GCODE is the file that was printing (without it the plan stored in the log is used: the layers and
   the percent markers, which is all the tracker needs unless the printer reports G-code line numbers). It says whether the G-code is the one the log was made
   with, whether running the reports through the code reproduces what the tab believed at the time (the pace, the number of crossings), how close the
   simulated clock stays to the one the tab showed, and how far the replay was from the printer each time the printer crossed a layer or percent
   boundary: the same figure the printer card shows as "Error". --layers prints one line for each crossing (when, how long the stretch was in the plan
   and in real time, the pace the printer showed, the error), and the errors grouped by the length of the stretch.

   --core FILE runs the log through another core.js (a tracker to try, or the one of the build that made the log: a copy of its src/core.js).
   --as-recorded leaves out what was added to the tab after the log was made (the clock moving on across the time the tab was away), so that the
   tracker of that build can be checked against its own log.

   Change src/core.js (the tracker) and run it again on the same log to see what the change would have done to that print. */
'use strict';
const fs = require('fs');
const zlib = require('zlib');
const path = require('path');
const C = require('../src/core.js');

function readLog(file) {
  let buf = fs.readFileSync(file);
  if (buf[0] === 0x1f && buf[1] === 0x8b) buf = zlib.gunzipSync(buf);
  const recs = [];
  for (const line of buf.toString('utf8').split('\n')) { if (line.trim()) recs.push(JSON.parse(line)); }
  return recs;
}

/* the job as the tab had it: parsed and planned with the options in the log. Returns { job, matches: { text, plan } } */
function buildJob(text, recs) {
  const hdr = recs.find((r) => r.k === 'hdr') || {}, jr = recs.find((r) => r.k === 'job') || {};
  const job = C.parseGcode(text, { flags: hdr.flags || {} });
  C.planJob(job, { align: (jr.timing || hdr.timing) === 'aligned' });
  const fp = C.jobFingerprint(job);
  return { job, hdr, jobRec: jr, matches: { text: !jr.textHash || C.fnvHash(text) === jr.textHash, plan: !jr.hash || fp.hash === jr.hash, textHash: C.fnvHash(text), planHash: fp.hash } };
}

/* the job as far as the tracker needs it, from the plan the log stores: the layers (start and end in the plan), the percent markers. Not the moves
   and not the line numbers, so it cannot follow a printer that reports a G-code line. */
function jobFromFingerprint(jr) {
  const layers = [{ t0: 0, t1: jr.plan[0][0], start: true }].concat(jr.plan.map((x) => ({ t0: x[0], t1: x[1] })));
  return { layers, m73: jr.pct.map((x, i) => ({ p: x[0], move: i })), t0: Float64Array.from(jr.pct.map((x) => x[1])), moves: jr.pct.length, total: jr.total, changes: [], fromLog: true };
}

const FRAME_S = 1 / 60;                                       // the page draws about this often; the clock is stepped the same way

/* Runs the records through the tracker and the clock. opts.resync: put the simulated clock back on the recorded one at each sample, so that
   a change of the tracker can be judged one stretch at a time instead of from the start. opts.core: another core.js (the tracker to try). */
const COAST_CHAIN_S = 1800;                                  // as in the tab (src/app.js)
function replay(recs, job, opts) {
  opts = opts || {};
  const K = opts.core || C;
  const out = { reps: 0, observed: 0, kMismatch: 0, evMismatch: 0, kMaxDiff: 0, lineMismatch: 0, clkDiff: [], simErrs: [], recErrs: [], events: [], away: 0, coasts: [], coastDiff: [] };
  let awayState = null, coasted = false, coastRate = 0, coastedS = 0, runState = '', trk = K.liveTracker(), simT = null, cur = 0, win = null, rate = 0, link = 'off', lastAt = -1e9, evSeen = 0, clk = [], clkAt = -1, paused = false, matches = true;
  const rateNow = () => (win && link === 'online' && cur - lastAt < 9 ? rate * trk.k : 0);
  function advance(to) {
    if (paused || simT === null) { cur = Math.max(cur, to); return; }
    while (cur + FRAME_S <= to) {
      cur += FRAME_S;
      if (win) { simT = K.liveClock(trk, simT, FRAME_S, cur, win, rateNow()); if (cur - clkAt >= 0.1) { clkAt = cur; clk.push([cur, simT]); } }
    }
  }
  const recErrs = recs.filter((r) => r.k === 'err');                    // the tab's own readings; matched by place and time, since a changed tracker numbers its crossings differently
  const recErrAt = (w, p) => recErrs.find((x) => Math.abs(x.p - p) < 0.01 && Math.abs(x.w - w) < 2);
  let prev = null;
  for (const r of recs) {
    if (r.k === 'live') { if (r.on) { trk = K.liveTracker(); clk = []; evSeen = 0; win = null; rate = 0; link = 'connecting'; coasted = false; coastRate = 0; coastedS = 0; } else { link = 'off'; win = null; rate = 0; } }
    else if (r.k === 'ev' && r.what === 'tracker reset') { trk = K.liveTracker(); clk = []; evSeen = 0; }
    else if (r.k === 'ev' && r.what === 'tracker back') { trk.k = r.pace; trk.slow = r.slow; }      // a printer picked again: its pace goes on from where it was
    else if (r.k === 'ev' && r.what === 'away') {
      advance(r.t); paused = true; out.away++;
      // as the tab does: printing normally and heard from, the printer will go on
      const running = runState === 'running' && simT !== null;
      if (running && win && rate > 0 && link === 'online' && r.t - lastAt < 9) awayState = { t: simT, rate: rate, at: r.t };
      else if (running && coasted && coastRate > 0 && coastedS < COAST_CHAIN_S) awayState = { t: simT, rate: coastRate, at: r.t };     // away again before any report since the return
      else awayState = null;
    }
    else if (r.k === 'ev' && r.what === 'back') {
      paused = false; cur = Math.max(cur, r.t); lastAt = r.t; clkAt = -1;
      if (awayState && !opts.asRecorded && K.liveCoast) {
        simT = K.liveCoast(trk, awayState.t, Number.isFinite(r.gap) ? r.gap : r.t - awayState.at, awayState.rate, job.total); win = null; rate = 0;
        out.coasts.push({ at: r.t, to: simT, from: awayState.t, gap: Number.isFinite(r.gap) ? r.gap : r.t - awayState.at }); coasted = true; coastRate = awayState.rate; coastedS += Number.isFinite(r.gap) ? r.gap : r.t - awayState.at;
        if (Number.isFinite(r.coast)) out.coastDiff.push(simT - r.coast);
      }
      awayState = null;
    }
    else if (r.k === 'link') { link = r.link; }
    else if (r.k === 'c') {
      if (simT === null) { simT = r.c; cur = r.t; clk = [[cur, simT]]; }
      advance(r.t);
      out.clkDiff.push(simT - r.c);
      if (opts.resync) { simT = r.c; }
    } else if (r.k === 'rep') {
      out.reps++;
      advance(r.t);
      link = 'online'; lastAt = r.w;
      const st = r.st; runState = st.state;
      if (r.obs && st.state !== 'unknown') {
        const w = K.liveWindow(job, st); win = w.win; rate = w.rate; matches = w.matches;
        if (coasted && win) { coasted = false; coastRate = 0; coastedS = 0; simT = Math.min(win.hi, Math.max(win.lo, simT)); }
        const steady = st.state === 'running' && [-1, 0, 255].includes(st.stage) && matches;
        K.liveObserve(trk, job, st, win, r.w, K.liveSpeed(st), steady);
        out.observed++;
        if (trk.event.seq !== evSeen) {
          evSeen = trk.event.seq;
          const e = K.replayError(clk, trk.event.w, trk.event.p, rate * trk.k);
          const rec = recErrAt(trk.event.w - (opts.base || 0), trk.event.p);
          const row = { seq: trk.event.seq, w: trk.event.w, p: trk.event.p, k: trk.k, err: e, recErr: rec ? rec.err : null, layer: st.layer, percent: st.percent, speed: st.speed_pct,
                        dPlan: prev ? trk.event.p - prev.p : null, dWall: prev ? trk.event.w - prev.w : null };
          out.events.push(row); prev = row;
          if (e !== null) out.simErrs.push(e);
        }
      } else if (r.obs) { win = null; rate = 0; }
      if (r.trk) {
        const d = Math.abs(trk.k - r.trk.k); out.kMaxDiff = Math.max(out.kMaxDiff, d);
        if (d > 1e-5) out.kMismatch++;
        if (trk.event.seq !== r.trk.ev) out.evMismatch++;
        if (!!trk.line.trusted !== !!r.trk.ln.trusted) out.lineMismatch++;
      }
    }
  }
  out.recErrs = recErrs.map((x) => x.err);                              // everything the tab showed, whether or not the tracker being tried makes the same crossings
  out.trk = trk;
  return out;
}

const stats = (xs) => {
  const v = xs.filter(Number.isFinite);
  if (!v.length) return { n: 0, mean: NaN, rms: NaN, abs: NaN, max: NaN };
  return { n: v.length, mean: v.reduce((a, b) => a + b, 0) / v.length, rms: Math.sqrt(v.reduce((a, b) => a + b * b, 0) / v.length),
           abs: v.reduce((a, b) => a + Math.abs(b), 0) / v.length, max: Math.max(...v.map(Math.abs)) };
};
const f1 = (v) => (Number.isFinite(v) ? v.toFixed(1) : '-');
const sg = (v) => (Number.isFinite(v) ? (v > 0 ? '+' : '') + v.toFixed(1) : '-');

function layerOf(fp, p) {
  for (let i = 0; i < fp.plan.length; i++) if (p < fp.plan[i][1] + 1e-6) return i + 1;
  return fp.plan.length;
}

function report(recs, job, rp, opts) {
  const hdr = recs.find((r) => r.k === 'hdr') || {}, jr = recs.find((r) => r.k === 'job') || {}, end = recs.find((r) => r.k === 'end') || {};
  const reps = recs.filter((r) => r.k === 'rep'), last = reps[reps.length - 1];
  const lines = [];
  lines.push((hdr.build || '?') + '  ' + (hdr.at || ''));
  lines.push('print: ' + (jr.name || '?') + ', ' + (jr.layers || '?') + ' layers, plan ' + f1(jr.total) + ' s; recording ' + f1(last ? last.t : 0) + ' s, ' + rp.reps + ' reports, ' + recs.filter((r) => r.k === 'c').length + ' clock samples, ' + rp.away + ' times away' + (end.capped ? ', hit the size limit' : ''));
  return lines;
}

function main(argv) {
  const csvAt = argv.indexOf('--csv'), coreAt0 = argv.indexOf('--core');
  const args = argv.filter((a, i) => !a.startsWith('--') && !(csvAt >= 0 && i === csvAt + 1) && !(coreAt0 >= 0 && i === coreAt0 + 1)), flag = (n) => argv.includes('--' + n);
  if (args.length < 1) { console.error('usage: node tools/replay_debug.js LOG [GCODE] [--layers] [--csv FILE] [--resync] [--as-recorded]'); return 2; }
  const recs = readLog(args[0]);
  if (!recs.some((r) => r.k === 'rep')) { console.error('the log has no printer reports (was Live on while it recorded?)'); return 1; }
  let job, b = null;
  if (args[1]) { b = buildJob(fs.readFileSync(args[1], 'utf8'), recs); job = b.job; }
  else {
    const jr = recs.find((r) => r.k === 'job');
    if (!jr || !jr.plan) { console.error('the log has no plan of the print: give the G-code'); return 1; }
    job = jobFromFingerprint(jr);
  }
  const lineNumbers = recs.some((r) => r.k === 'rep' && r.st && r.st.line > 0);
  if (!b && lineNumbers) console.error('note: the printer reported G-code line numbers, which need the G-code; without it the replay differs from what the tab did');
  const coreAt = argv.indexOf('--core'), core = coreAt >= 0 ? require(path.resolve(argv[coreAt + 1])) : null;
  const rp = replay(recs, job, { resync: flag('resync'), asRecorded: flag('as-recorded'), core: core });
  const fp = b ? C.jobFingerprint(job) : { plan: recs.find((r) => r.k === 'job').plan };
  for (const l of report(recs, job, rp)) console.log(l);
  if (!b) console.log('G-code: not given; the plan stored in the log is used');
  else console.log('G-code: ' + (b.matches.text && b.matches.plan ? 'the file the log was made with' : 'NOT the file the log was made with' + (b.matches.text ? '' : ' (text hash ' + b.matches.textHash + ' against ' + b.jobRec.textHash + ')') + (b.matches.plan ? '' : ' (plan hash ' + b.matches.planHash + ' against ' + b.jobRec.hash + ')')));
  console.log('against what the tab recorded' + (core || rp.coasts.length ? ' (differences are expected: the tracker or the clock is not the one that made the log)' : '') + ': pace differs from the recorded one in ' + rp.kMismatch + ' of ' + rp.observed + ' reports (largest ' + rp.kMaxDiff.toExponential(1) + '), crossings in ' + rp.evMismatch + ', line trust in ' + rp.lineMismatch);
  if (rp.coasts.length) console.log('the tab was away ' + rp.away + ' times; the clock moved on across ' + rp.coasts.length + ' of them' + (rp.coastDiff.length ? ' (' + rp.coastDiff.length + ' were recorded: the largest difference from the recorded clock ' + f1(Math.max(...rp.coastDiff.map(Math.abs))) + ' s)' : ''));
  const cd = stats(rp.clkDiff);
  console.log('clock: simulated against recorded, rms ' + f1(cd.rms) + ' s, mean ' + sg(cd.mean) + ', worst ' + f1(cd.max) + ' s over ' + cd.n + ' samples' + (flag('resync') ? ' (resynced at each sample)' : ''));
  const se = stats(rp.simErrs), re = stats(rp.recErrs);
  console.log('error at crossings (s; - the replay was behind, + ahead): recorded rms ' + f1(re.rms) + ', mean ' + sg(re.mean) + ', worst ' + f1(re.max) + ' (' + re.n + '); simulated now rms ' + f1(se.rms) + ', mean ' + sg(se.mean) + ', worst ' + f1(se.max) + ' (' + se.n + ')');
  const buckets = [['under 5 s', 0, 5], ['5 to 20 s', 5, 20], ['20 to 60 s', 20, 60], ['over 60 s', 60, 1e9]];
  console.log('by the length of the stretch since the last crossing (plan seconds):');
  for (const [name, lo, hi] of buckets) {
    const ev = rp.events.filter((e) => e.dPlan !== null && e.dPlan >= lo && e.dPlan < hi), s = stats(ev.map((e) => e.err));
    if (ev.length) console.log('  ' + name.padEnd(11) + String(ev.length).padStart(5) + ' crossings, error mean ' + sg(s.mean) + ', rms ' + f1(s.rms) + ', worst ' + f1(s.max));
  }
  if (flag('layers') || csvAt >= 0) {
    const rows = rp.events.map((e) => ({ t: e.w, layer: layerOf(fp, e.p), plan: e.p, dPlan: e.dPlan, dWall: e.dWall, pace: e.dPlan !== null && e.dWall > 0 ? e.dPlan / e.dWall : null, k: e.k, err: e.err, recErr: e.recErr, speed: e.speed }));
    if (flag('layers')) {
      console.log('   time    layer   plan t   d.plan   d.wall   pace     k    error  (recorded)');
      for (const r of rows) console.log([f1(r.t).padStart(7), String(r.layer).padStart(8), f1(r.plan).padStart(8), f1(r.dPlan).padStart(8), f1(r.dWall).padStart(8), (r.pace === null ? '-' : r.pace.toFixed(2)).padStart(7), r.k.toFixed(3).padStart(6), sg(r.err).padStart(8), sg(r.recErr).padStart(8)].join(' '));
    }
    if (csvAt >= 0) {
      fs.writeFileSync(argv[csvAt + 1], 'time,layer,plan_t,d_plan,d_wall,pace,k,error,recorded_error,speed_pct\n' +
        rows.map((r) => [r.t, r.layer, r.plan, r.dPlan, r.dWall, r.pace, r.k, r.err, r.recErr, r.speed].map((v) => (v === null || v === undefined || (typeof v === 'number' && !Number.isFinite(v)) ? '' : v)).join(',')).join('\n') + '\n');
      console.log('wrote ' + argv[csvAt + 1]);
    }
  }
  return 0;
}

module.exports = { readLog, buildJob, jobFromFingerprint, replay, stats, layerOf };
if (require.main === module) process.exit(main(process.argv.slice(2)));
