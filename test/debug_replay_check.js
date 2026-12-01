// Used by debug_page_test.py: runs a recorded log through tools/replay_debug.js and prints what it found as one line of JSON.
const fs = require('fs');
const R = require('../tools/replay_debug.js');
const [, , logFile, gcodeFile, mode] = process.argv;
const recs = R.readLog(logFile), text = fs.readFileSync(gcodeFile, 'utf8');
const b = R.buildJob(text, recs), rp = R.replay(recs, b.job, { resync: mode === 'resync' });
const cd = R.stats(rp.clkDiff);
console.log(JSON.stringify({ textMatch: b.matches.text, planMatch: b.matches.plan, reps: rp.reps, observed: rp.observed, kMismatch: rp.kMismatch, kMaxDiff: rp.kMaxDiff, evMismatch: rp.evMismatch,
  lineMismatch: rp.lineMismatch, clkRms: cd.rms, clkMax: cd.max, clkN: cd.n, events: rp.events.length, simErrs: rp.simErrs.length, recErrs: rp.recErrs.length,
  errDiff: rp.events.filter((e) => e.recErr !== null && e.err !== null).map((e) => Math.abs(e.err - e.recErr)) }));
