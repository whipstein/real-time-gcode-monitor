"""Learned timing in the tab: what Live collects during a print is folded into the model when the print ends (and when the tab leaves, and every so
often during a long print), kept with the preferences, used to time the next print, and can be switched off or forgotten. Browser test; run after
`python3 build.py`. Needs bambu.gcode."""
import json, random
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
GCODE = open('bambu.gcode').read() + '; machine_unload_filament_time = 29\n; machine_load_filament_time = 25\n'
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""
random.seed(5)

def rows(key, n, fac=1.0, kind=None):
    out = []
    for _ in range(n):
        x = [0.0] * 15                       # (the learned timing's terms since build 89: 13 before)
        for k in range(6): x[k] = random.uniform(1, 20)
        x[8] = 1.0
        y = 1.2 * sum(x[:6]) / fac + 0.6
        out.append({'x': x, 'y': y, 's2': 0.72 + 0.0009 * y * y, 'key': key, 'f': fac})
    return out

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    saved = lambda: [m['prefs'] for m in ev("()=>window.__got") if m.get('cmd') == 'save_prefs']
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    layers = ev("()=>PlaybackApp.job.layers.length"); so = 1 if ev("()=>!!PlaybackApp.job.layers[0].start") else 0
    base = dict(cmd='live_status', link='online', state='running', layer=2, total=layers - so, percent=-1, remaining_min=3, job='Tubs', task='77', stage=0, error=0,
                error_text='', hms=[], fault='', speed_pct=100, speed_name='Standard', speed_level=2, speed_mag=100, nozzle=220, nozzle_target=220, bed=60, bed_target=60, line=-1)
    st = lambda **kw: ev("s=>PlaybackApp.onHostMessage(s)", dict(base, **kw))
    fingers = lambda: ev("()=>[!!document.getElementById('learnChk'), document.getElementById('learnChk').checked, document.getElementById('learnNote').textContent, document.getElementById('learnReset').disabled]")

    # ---- nothing learned: on by default, the plan's own times, nothing to forget
    on, chk, note, dis = fingers()
    assert on and chk and 'Nothing learned yet' in note and dis, ('the options before any print', on, chk, note, dis)
    assert ev("()=>PlaybackApp.job.learned") is None, 'the plan times the print'
    plan_total = ev("()=>PlaybackApp.job.total")
    key = ev("()=>PlaybackCore.tmKey(PlaybackApp.job, {speed_level:2, speed_pct:100})")
    assert key in ('a|2', 'p|2'), key
    key = 'p1:' + key                       # (learned timing is kept for each printer: the first one when none is saved)
    print('before any learning: on, nothing to forget, timed by the plan', key, round(plan_total, 1), 's')

    # ---- a print teaches: its stretches go in when it ends
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    st(layer=2); pg.wait_for_timeout(300); st(layer=2)
    ev("r=>{ const tm = PlaybackApp.live.trk.tm; tm.rows.push(...r); }", rows(key, 60))
    assert ev("()=>PlaybackApp.live.trk.tm.rows.length") >= 60
    n_saves = len(saved())
    st(state='finished', layer=0, total=0); pg.wait_for_timeout(300)
    assert ev("()=>PlaybackApp.live.trk.tm.rows.length") == 0, 'the collected stretches were taken'
    s = saved(); assert len(s) > n_saves, ('saved with the preferences', len(s), n_saves)
    tm = s[-1]['timeModel']; e = tm['models'][key]
    assert e['prints'] == 1 and e['rows'] >= 60 and e['n'] >= 40 and len(e['A']) == 225 and len(e['b']) == 15, ('what was kept', {k: e[k] for k in ('prints', 'rows', 'n')})
    on, chk, note, dis = fingers()
    assert 'Nothing learned' not in note and '1 print' in note and not dis, ('the options show it', note, dis)
    print('a print ended: ', e['rows'], 'stretches folded in, saved;', note.split('\n')[0][:110])

    # ---- the next print is timed with it
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    L = ev("()=>PlaybackApp.job.learned"); tot = ev("()=>PlaybackApp.job.total")
    assert L and L['key'] == key and L['prints'] == 1, ('timed with the model', L)
    assert abs(L['baseTotal'] - plan_total) < 1e-6 and tot > plan_total * 1.1, ('the model says the printer is slower than the plan', tot, plan_total)
    badge = ev("()=>document.getElementById('timingBadge').textContent")
    assert 'Learned' in badge, badge
    print('the next print is timed with the model:', round(tot, 1), 's against the plan', round(plan_total, 1), '|', badge)
    # the report says so
    rep = ev("()=>PlaybackApp.reportText()")
    assert 'learned timing: on' in rep and key in rep and '1 prints' in rep, rep[-900:]

    # ---- the printer card has what was learned from the first report (build 128: it said x1 until the print had crossed a few layers),
    # and where a print's pace settled is where the next one starts
    pace = L['pace']
    assert 0.4 < pace < 0.86, ('the model has the printing slower than the plan (lines at 1.2 times, and 0.6 s a layer on a print of short layers)', pace)
    card = lambda: ev("""()=>({learn: document.getElementById('rLearn').textContent, tip: document.getElementById('rLearn').title, eff: document.getElementById('rEff').textContent,
                              k: PlaybackApp.live.trk.k, seed: PlaybackApp.live.trk.seed, key: PlaybackApp.live.trk.paceKey, badge: document.getElementById('liveBadge').textContent})""")
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100); st(layer=2); pg.wait_for_timeout(200)
    c = card()
    assert c['k'] == 1 and c['seed'] == 1 and c['key'] == key, ('nothing kept of earlier prints\' pace yet: this print\'s starts at x1', c)
    assert c['learn'] == '\u00d7%.3f' % pace and c['eff'] == '\u00d7%.3f' % pace, ('the card has the learned timing\'s pace at once', pace, c)
    assert 'from 1 earlier print' in c['tip'] and '\u00d7%.3f for the printing' % pace in c['tip'], c['tip']
    assert 'Standard \u00d7%.2f' % pace in c['badge'], ('the badge runs at the same', c['badge'])
    ev("()=>{ const t = PlaybackApp.live.trk; t.paced = 900; t.slow = 0.9; t.k = 0.9; }")         # (a print followed for a quarter of an hour, that settled at x0.9)
    st(state='finished', layer=0, total=0); pg.wait_for_timeout(300)
    kept = saved()[-1]['timeModel'].get('pace', {})
    assert key in kept and abs(kept[key]['k'] - 0.9) < 1e-9 and kept[key]['n'] == 1, ('where it settled is kept with the preferences', kept)
    pid0 = kept[key]['pid']
    ev("()=>{ PlaybackApp.live.printId = { base: 'next job', at: 1 }; PlaybackApp.live.trk.slow = 0.92; PlaybackApp._learnFlush('test'); }")   # (the printer is on its next print, and this tracker is kept once more)
    kept = saved()[-1]['timeModel']['pace']
    assert kept[key]['pid'] == pid0 and kept[key]['n'] == 1 and abs(kept[key]['k'] - 0.92) < 1e-9, ('still the print it was measured on, counted once', pid0, kept)
    ev("()=>{ PlaybackApp.live.trk.slow = 0.9; PlaybackApp._learnFlush('test'); }")
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    st(task='80', layer=2); pg.wait_for_timeout(200)
    c = card()
    assert abs(c['k'] - 0.9) < 1e-9 and abs(c['seed'] - 0.9) < 1e-9, ('the next print starts there, from its first report', c)
    assert c['learn'] == '\u00d7%.3f' % (pace * 0.9) and c['eff'] == '\u00d7%.3f' % (pace * 0.9), ('and the card has both at once', pace, c)
    assert 'where this printer\u2019s earlier prints settled' in c['tip'], c['tip']
    rep = ev("()=>PlaybackApp.reportText()")
    assert 'started at x0.900' in rep, [x for x in rep.split('\n') if x.startswith('replay speed') or x.startswith('live clock')]
    ev("()=>PlaybackApp.liveSet(false)")
    print('printer card from the first report: learned x%.3f, then a print that settled at x0.9 makes the next start at x%.3f' % (pace, pace * 0.9))

    # ---- switched off: the plan's times again, in the same place; the model stays
    ev("()=>PlaybackApp.seek(PlaybackApp.job.total * 0.5)"); frac = ev("()=>PlaybackApp.time / PlaybackApp.job.total")
    pg.evaluate("()=>{ const c = document.getElementById('learnChk'); c.checked = false; c.dispatchEvent(new Event('change')); }"); pg.wait_for_timeout(200)
    assert ev("()=>PlaybackApp.job.learned") is None and abs(ev("()=>PlaybackApp.job.total") - plan_total) < 1e-6, 'off: the plan again'
    assert abs(ev("()=>PlaybackApp.time / PlaybackApp.job.total") - frac) < 0.01, ('and the same place in the print', frac)
    assert saved()[-1]['learn'] is False and key in saved()[-1]['timeModel']['models'], 'kept, not forgotten'
    # off: nothing more is learned
    ev("()=>PlaybackApp.liveSet(true)"); st(layer=2); pg.wait_for_timeout(200); st(layer=2)
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 50)); st(state='finished', layer=0, total=0); pg.wait_for_timeout(300)
    assert saved()[-1]['timeModel']['models'][key]['prints'] == 1, 'nothing folded in while off'
    pg.evaluate("()=>{ const c = document.getElementById('learnChk'); c.checked = true; c.dispatchEvent(new Event('change')); }"); pg.wait_for_timeout(200)
    assert ev("()=>PlaybackApp.job.learned") and ev("()=>PlaybackApp.job.learned.key") == key, 'on again: the model times it'
    print('off and on: the plan\'s times and the model\'s, at the same place; nothing learned while off')

    # ---- the tab leaving takes what it has
    st(layer=2); pg.wait_for_timeout(200); st(layer=2)
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 20))
    ev("()=>PlaybackApp.onLeave('test')")
    e = saved()[-1]['timeModel']['models'][key]
    assert e['prints'] == 2 and e['rows'] >= 80, ('leaving folded the stretches in: a second print had begun (the printer was seen finished in between)', e['prints'], e['rows'])
    n_leave = e['n']
    ev("()=>PlaybackApp.onReturn('test')")
    # and the same print's later stretches do not count as another print
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 10))
    ev("()=>PlaybackApp.onLeave('test')"); ev("()=>PlaybackApp.onReturn('test')")
    e = saved()[-1]['timeModel']['models'][key]
    assert e['prints'] == 2, 'a visit to the tab is not a print, however often the tab is left'
    assert e['n'] > n_leave + 5, ('the visits added to the model', e['n'], n_leave)
    # the print ending is not another one, and nothing fades
    st(layer=2); pg.wait_for_timeout(200); st(layer=2)
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 12))
    n_before = e['n']; st(state='finished', layer=0, total=0); pg.wait_for_timeout(300)
    e = saved()[-1]['timeModel']['models'][key]
    assert e['prints'] == 2 and e['n'] >= n_before + 11, ('the end of the print is the same print, and the old does not fade', e['prints'], e['n'], n_before)
    # another job on the printer is another print
    st(task='78', layer=2); pg.wait_for_timeout(200); st(task='78', layer=2)
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 12))
    st(task='78', state='finished', layer=0, total=0); pg.wait_for_timeout(300)
    e = saved()[-1]['timeModel']['models'][key]
    assert e['prints'] == 3, ('the next job is the third print', e['prints'])
    # the same job seen again (the tab was away while it ran, nothing in between) is the same print
    st(task='78', layer=2); pg.wait_for_timeout(100)      # (the printer was seen finished: this is another run of it)
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 12))
    ev("()=>PlaybackApp.onLeave('test')"); ev("()=>PlaybackApp.onReturn('test')"); st(task='78', layer=2); pg.wait_for_timeout(100)
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 12)); ev("()=>PlaybackApp.onLeave('test')"); ev("()=>PlaybackApp.onReturn('test')")
    assert saved()[-1]['timeModel']['models'][key]['prints'] == 4, 'a run of the same job after it finished is a print, counted once'
    # another job straight after, the printer not seen idle in between, is another print too
    ev("()=>PlaybackApp.onReturn('test')") if ev("()=>PlaybackApp.away") else None
    st(task='79', layer=2); pg.wait_for_timeout(100)
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 12)); ev("()=>PlaybackApp.onLeave('test')"); ev("()=>PlaybackApp.onReturn('test')")
    assert saved()[-1]['timeModel']['models'][key]['prints'] == 5, 'a different job is a different print, finished or not'
    # a slice that does not fit what the printer reports teaches nothing
    rows_now = saved()[-1]['timeModel']['models'][key]['rows']
    ev("()=>{ PlaybackApp.live.misfit = { stamp: null }; }")
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 12)); ev("()=>PlaybackApp.onLeave('test')")
    assert ev("()=>PlaybackApp.live.trk.tm.rows.length") == 0, 'the rows were taken'
    assert saved()[-1]['timeModel']['models'][key]['rows'] == rows_now, 'but not learned: the slice does not fit the printer'
    ev("()=>{ PlaybackApp.live.misfit = null; }"); ev("()=>PlaybackApp.onReturn('test')")
    # the error is over the recent prints (the options and the report say so), not the last fold alone
    e = saved()[-1]['timeModel']['models'][key]
    assert e['sy'] > 0 and e['e0'] is not None, 'the running error sums are kept'
    assert 'over the recent prints' in fingers()[2], fingers()[2]
    # what the watch saw of the filament changes outlives a new tracker, and the report has it
    ev("()=>{ PlaybackApp.live.trk.tm.diag.begun = 7; PlaybackApp.live.trk.tm.diag.stages['4'] = 31; }")
    ev("()=>PlaybackApp.liveSet(false)"); ev("()=>PlaybackApp.liveSet(true)")
    assert ev("()=>PlaybackApp.live.trk.tm.diag.begun") == 7, 'the counts survive the tracker starting again'
    rep = ev("()=>PlaybackApp.reportText()")
    assert 'filament changes since the tab was opened: 7 begun' in rep and 'stage 4 \u00d731' in rep, rep[-1200:]
    print('leaving the tab folds in what was collected; a print counts once, by the printer\'s job; nothing fades; a misfit slice teaches nothing; the error is a running one; the change counts are reported')

    # ---- a long print: folded in now and then
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 160)); n = len(saved())
    st(layer=2); pg.wait_for_timeout(200)
    assert len(saved()) > n and ev("()=>PlaybackApp.live.trk.tm.rows.length") < 160, 'a long print is folded in as it goes'

    # ---- another speed mode has its own model; without one, the Standard model times it
    st(speed_pct=124, speed_name='Sport', speed_level=3); pg.wait_for_timeout(300); st(speed_pct=124, speed_name='Sport', speed_level=3)
    L3 = ev("()=>PlaybackApp.job.learned")
    k3 = key.split('|')[0] + '|3'
    assert L3 and L3['key'] == k3 and L3['from'] == key and abs(L3['f'] - 1.24) < 1e-9, ('Sport has no model: what Standard taught times it, its lines at Sport speed', L3)
    assert abs(ev("()=>PlaybackApp.job.speedBase") - 1.24) < 1e-9, 'the job is timed for Sport: the clock is not sped up a second time'
    t3 = ev("()=>document.getElementById('timingBadge').title"); assert 'Not enough learned in Sport yet' in t3 and 'what Standard taught' in t3, t3
    std_total = L3['total']
    st(speed_pct=100, speed_name='Standard', speed_level=2); pg.wait_for_timeout(200)
    L2 = ev("()=>PlaybackApp.job.learned"); assert L2['key'] == key and L2['from'] == '' and L2['total'] > std_total, ('back in Standard: its own model, slower than Sport', L2, std_total)
    assert L2['total'] < std_total * 1.24 - 1e-6, ('but Sport did not shorten the waits and changes too', L2['total'], std_total)

    # ---- forget: asks twice, then the plan's times
    pg.evaluate("()=>document.getElementById('learnReset').click()")
    assert ev("()=>document.getElementById('learnReset').textContent") == 'Click again to forget' and ev("()=>!!PlaybackApp.job.learned"), 'the first click only asks'
    pg.evaluate("()=>document.getElementById('learnReset').click()"); pg.wait_for_timeout(200)
    assert ev("()=>PlaybackApp.job.learned") is None and abs(ev("()=>PlaybackApp.job.total") - plan_total) < 1e-6, 'forgotten: the plan again'
    assert saved()[-1]['timeModel']['models'] == {}, saved()[-1]['timeModel']
    assert not saved()[-1]['timeModel'].get('pace'), ('where prints start is forgotten too', saved()[-1]['timeModel'].get('pace'))
    on, chk, note, dis = fingers(); assert dis and 'Nothing learned' in note, (note, dis)
    print('forget: asked twice, then the plan\'s times and an empty model')

    # ---- end to end: reports of a printer that takes 1.3 times the plan make rows of about that ratio (page, tracker and speed factor together)
    ev("()=>PlaybackApp.liveSet(false)"); ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    ev("""()=>{ window.__vt = performance.now(); performance.now = () => window.__vt; }""")          # the page's time is ours: only what we say passes
    lay = ev("()=>PlaybackApp.job.layers.map(l=>[l.t0,l.t1])"); so = 1 if ev("()=>!!PlaybackApp.job.layers[0].start") else 0
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    TRUTH, wall = 1.3, 0.0
    bump = lambda secs: ev("s=>{window.__vt += s * 1000}", secs)
    nl = len(lay) - so
    st(layer=2); wall0 = lay[1 + so][0]
    for n in range(3, nl + 1):
        W = TRUTH * (lay[n - 1 + so][0] - lay[1 + so][0])
        while wall < W - 1e-9:
            step = min(4.0, W - wall); bump(step); wall += step
            st(layer=n - 1 if wall < W - 1e-9 else n)
    rws = ev("()=>PlaybackApp.live.trk.tm.rows.map(r=>[r.y, r.x.slice(0,8).reduce((a,b)=>a+b,0), r.key])")
    assert len(rws) >= 3, ('the page makes rows from the reports', len(rws))
    ratios = sorted(y / x for y, x, k in rws if x > 1)
    mid = ratios[len(ratios) // 2]
    assert 1.2 < mid < 1.4, ('rows of about the printer\'s ratio', TRUTH, ratios)
    print('end to end:', len(rws), 'rows from', nl, 'layers, median real/plan', round(mid, 2), 'for a printer at', TRUTH)

    # a model timing the print again (here: switched off and on) starts the tracker's anchors afresh: they were of the other time base
    assert ev("()=>PlaybackApp.live.trk.anchors.length") > 0
    pg.evaluate("()=>{ const c = document.getElementById('learnChk'); c.checked = false; c.dispatchEvent(new Event('change')); }")
    assert ev("()=>PlaybackApp.live.trk.anchors.length") == 0 and ev("()=>PlaybackApp.live.trk.tm.prevA") is None, 'the anchors of the old time base are dropped'
    pg.evaluate("()=>{ const c = document.getElementById('learnChk'); c.checked = true; c.dispatchEvent(new Event('change')); }")

    # ---- a speed mode with a model of its own: the print is timed for that mode, and the printer in it is at the pace of the clock, not faster
    key3 = key.split('|')[0] + '|3'
    ev("r=>{ const s = PlaybackCore.tmStore(); PlaybackCore.tmFold(s, r, Date.now()); PlaybackApp.setPrefs({timeModel: s}); }", rows(key3, 80, 1.24))
    ev("()=>PlaybackApp.liveSet(false)"); ev("()=>PlaybackApp.liveSet(true)")
    sport = dict(speed_pct=124, speed_name='Sport', speed_level=3)
    st(layer=2, **sport); pg.wait_for_timeout(100)
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    L3 = ev("()=>PlaybackApp.job.learned"); sb = ev("()=>PlaybackApp.job.speedBase")
    assert L3 and L3['key'] == key3 and abs(sb - 1.24) < 1e-9, ('timed for Sport', L3, sb)
    lay = ev("()=>PlaybackApp.job.layers.map(l=>[l.t0,l.t1])"); nl = len(lay) - so
    ev("()=>{ window.__vt = performance.now(); }")
    wall = 0.0; st(layer=2, **sport)
    for n in range(3, nl + 1):
        W = (lay[n - 1 + so][0] - lay[1 + so][0])                      # the printer takes exactly the times of the model
        while wall < W - 1e-9:
            step = min(1.0, W - wall); bump(step); wall += step
            st(layer=n - 1 if wall < W - 1e-9 else n, **sport)
    slow = ev("()=>PlaybackApp.live.trk.slow")
    assert slow is None or 0.9 < slow < 1.1, ('the pace of a printer that does what the model says', slow)
    assert abs(ev("()=>PlaybackApp.live.rate") - 1.0) < 0.02, ('the clock runs at the model\'s pace in the mode the model is for', ev("()=>PlaybackApp.live.rate"))
    print('Sport model: timed for Sport (x%.2f), printer at the model\'s pace: slow %s, rate %.2f' % (sb, slow, ev("()=>PlaybackApp.live.rate")))
    ev("()=>PlaybackApp.liveSet(false)")

    # ---- bad stored values do not break the tab
    ev("()=>PlaybackApp.setPrefs({timeModel: {models: 5}})"); ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(600)
    assert ev("()=>PlaybackApp.job.learned") is None
    ev("()=>PlaybackApp.setPrefs({timeModel: {v:1, models:{'%s': {f:1, n:100, A:[1,2], b:[1], prints:1, rows:5, eps:{}}}}})" % key); ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(600)
    assert ev("()=>PlaybackApp.job.learned") is None and ev("()=>PlaybackApp.job.total") > 0, 'a damaged model is not used'
    print('a damaged model is ignored')
    assert not errs, errs
    print('learned timing page: all ok')
    b.close()
