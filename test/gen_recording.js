// A print and its recording for background_learn_page_test.py: a G-code with the kinds of line the learned timing tells apart, the reports a
// printer sends printing it (in the plugin's recording format), and what replaying the recording gives (to check the tab against).
const fs = require('fs'), path = require('path');
const C = require('../src/core.js'), T = require('./time_model_lib.js');
const out = process.argv[2] || '.';
const text = T.makeRich(40, 7, { changeEvery: 15 }), truth = T.truthJob(text), job = T.plan(text, true), N = C.layerCount(job);
const rnd = T.lcg(9), reps = [];
let w = 1.7e9, t = -10;
while (t < truth.total + 20) {
  const dt = 1 + rnd() * 0.7; w += dt; t += dt;
  const st = t < 0 ? { state: 'prepare', layer: -1, total: 0, percent: -1, stage: 2, speed_pct: 100, speed_level: 2, line: -1 } : T.stateAt(truth, t);
  if (st.state === 'running' || st.state === 'finished') st.total = N;
  reps.push(Object.assign({ t: Math.round(w * 100) / 100, remaining_min: -1 }, st));
}
const rec = (fg) => reps.map((st) => JSON.stringify(C.REC_FIELDS.map((f) => (f === 'fg' ? (fg ? 1 : 0) : st[f] === undefined ? -1 : st[f])))).join('\n') + '\n';
fs.writeFileSync(path.join(out, 'rich.gcode'), text);
fs.writeFileSync(path.join(out, 'rich.rec'), rec(false));
fs.writeFileSync(path.join(out, 'rich_fg.rec'), rec(true));
const r = C.learnFromRecording(text, rec(false), { align: true, prefix: 'p2' });
fs.writeFileSync(path.join(out, 'rich.json'), JSON.stringify({ rows: r.rows.length, key: r.rows[0].key, layers: N }));
