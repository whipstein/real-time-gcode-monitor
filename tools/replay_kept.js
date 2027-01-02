#!/usr/bin/env node
/* Replays the prints the plugin kept (the last few of each printer, after it learned from them: .recordings_kept/<printer>/) through the
   tracker and the replay clock in src/core.js, offline, timed with the learned timing saved in OrcaSlicer's plugin settings. For each print it
   says how far the replay was from the printer each time the printer crossed a layer or percent boundary (the printer card's "Error"), in
   the first 15 minutes of layer 1 and after.

     node tools/replay_kept.js [--kept DIR] [--config FILE] [--core FILE] [--plan] [--crossings N]

   --kept      the folder of kept prints (default: the installed Local plugin's)
   --config    OrcaSlicer's orca_plugins/config.json, for the learned timing, the timing option and the flags (default: the installed one)
   --core      another core.js to try (a change to the tracker or the timing), to compare with the default src/core.js
   --plan      the slicer's times alone, without the learned timing
   --crossings print the first N crossings of each print

   The learned timing already holds what each kept print taught it, so a print replayed with it is a little closer than a print it has not
   seen. Compare one change against another on the same prints, not against what a new print will show. Reads the settings, never writes them;
   prints no address or access code. */
'use strict';
const fs = require('fs');
const path = require('path');
const zlib = require('zlib');
const os = require('os');

const arg = (name, dflt) => { const i = process.argv.indexOf(name); return i > 0 && process.argv[i + 1] ? process.argv[i + 1] : dflt; };
const ORCA = path.join(os.homedir(), 'Library', 'Application Support', 'OrcaSlicer', 'orca_plugins');
// (since build 130 in OrcaSlicer's storage folder for the plugin, plugin_data/orca_playback_local; before, beside the plugin)
const keptDir = arg('--kept', [path.join(ORCA, 'plugin_data', 'orca_playback_local', '.recordings_kept'), path.join(ORCA, 'orca_playback_local.py', '.recordings_kept')].find((d) => fs.existsSync(d)) || path.join(ORCA, 'plugin_data', 'orca_playback_local', '.recordings_kept'));
const configFile = arg('--config', path.join(ORCA, 'config.json'));
const C = require(path.resolve(arg('--core', path.join(__dirname, '..', 'src', 'core.js'))));
const usePlan = process.argv.includes('--plan'), showN = +arg('--crossings', 0);
const EARLY_S = 900, FRAME = 1 / 20;

/* the plugin's saved preferences: the first capability config that has the learned timing */
function readPrefs(file) {
  const cfg = JSON.parse(fs.readFileSync(file, 'utf8')).config || [];
  for (const item of cfg) {
    const p = item && item.cap_config && item.cap_config.prefs;
    if (p && p.timeModel) return { timeModel: C.tmUpgradeStore ? C.tmUpgradeStore(p.timeModel) : p.timeModel, flags: p.flags || {}, timing: p.timing || 'aligned' };
  }
  throw new Error('no learned timing in ' + file);
}

/* one print: the reports through the tracker and a clock stepped as the page steps it */
function replay(job, reports) {
  const trk = C.liveTracker(), out = [];
  let simT = null, cur = null, win = null, rate = 0, clk = [], evSeen = 0, l1At = null;
  for (const st of reports) {
    if (cur !== null && simT !== null && win) {
      while (cur + FRAME <= st.t) { cur += FRAME; simT = C.liveClock(trk, simT, FRAME, cur, win, rate * trk.k); clk.push([cur, simT]); if (clk.length > 4000) clk.splice(0, 2000); }
    }
    cur = st.t;
    if (st.state === 'unknown') continue;
    const w = C.liveWindow(job, st); win = w.win; rate = w.rate;
    if (simT === null && win && st.state === 'running') { simT = win.lo; clk = [[cur, simT]]; }
    const steady = st.state === 'running' && [-1, 0, 255].includes(st.stage) && w.matches;
    if (l1At === null && steady && st.layer >= 1) l1At = st.t;
    C.liveObserve(trk, job, st, win, st.t, C.liveSpeed(st, job), steady);
    if (trk.event.seq !== evSeen) {
      evSeen = trk.event.seq;
      const e = C.replayError(clk, trk.event.w, trk.event.p, rate * trk.k);
      if (e !== null) out.push({ at: l1At === null ? -1 : st.t - l1At, layer: st.layer, percent: st.percent, k: trk.k, err: e });
    }
  }
  return out;
}
const rms = (a) => (a.length ? Math.sqrt(a.reduce((s, x) => s + x.err * x.err, 0) / a.length) : NaN);
const f1 = (v) => (Number.isFinite(v) ? v.toFixed(1) : '-');

function main() {
  const prefs = readPrefs(configFile);
  let printers;
  try { printers = fs.readdirSync(keptDir).filter((p) => fs.statSync(path.join(keptDir, p)).isDirectory()).sort(); } catch (e) { console.log('no kept prints in ' + keptDir); return; }
  const all = { early: [], later: [] };
  for (const pid of printers) {
    const dir = path.join(keptDir, pid);
    for (const name of fs.readdirSync(dir).filter((n) => n.endsWith('.json')).sort()) {
      const base = path.join(dir, name.slice(0, -5)), facts = JSON.parse(fs.readFileSync(base + '.json', 'utf8'));
      if (!fs.existsSync(base + '.gcode.gz') || !fs.existsSync(base + '.rec')) continue;
      const job = C.parseGcode(zlib.gunzipSync(fs.readFileSync(base + '.gcode.gz')).toString('utf8'), { flags: prefs.flags });
      C.planJob(job, { align: prefs.timing === 'aligned' });
      const reports = C.recReports(fs.readFileSync(base + '.rec', 'utf8'));
      const first = reports.find((s) => s.speed_pct > 0) || {};
      const model = usePlan ? null : C.tmModelFor(prefs.timeModel, pid + ':' + (job.aligned ? 'a' : 'p'), C.tmLevel(first), first.speed_pct > 0 ? first.speed_pct / 100 : 1);
      if (model && !C.applyLearned(job, model)) C.applyLearned(job, null);
      const ev = replay(job, reports), early = ev.filter((x) => x.at >= 0 && x.at < EARLY_S), later = ev.filter((x) => x.at >= EARLY_S);
      all.early.push(...early); all.later.push(...later);
      console.log(pid + '  ' + String(facts.job || facts.id).slice(0, 40).padEnd(40) + '  ' + String(C.layerCount(job)).padStart(4) + ' layers  ' + (model ? 'learned (' + model.key + ')' : 'plan') +
                  '  first 15 min: ' + f1(rms(early)) + ' s rms over ' + early.length + ',  after: ' + f1(rms(later)) + ' s over ' + later.length);
      for (const x of ev.slice(0, showN)) console.log('    ' + f1(x.at) + ' s  layer ' + x.layer + ' ' + x.percent + '%  pace x' + x.k.toFixed(3) + '  error ' + f1(x.err) + ' s');
    }
  }
  console.log('all kept prints: first 15 min ' + f1(rms(all.early)) + ' s rms (' + all.early.length + ' crossings), after ' + f1(rms(all.later)) + ' s (' + all.later.length + ')');
}
main();
