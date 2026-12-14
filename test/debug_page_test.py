"""The Live debug recording: Options -> Record Live debug data. It writes down the printer's reports (with the moment each arrived and what the
plugin saw in each message), the replay clock, the tracker's state, the error at each layer or percent change and the tab's comings and goings;
saves them as one compressed file through the plugin (and by itself when the print ends); and the offline replay tool reproduces what the tab
believed from that file and the G-code. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import base64, gzip, json, subprocess, tempfile, os, re
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
CFG = '; machine_unload_filament_time = 29\n; machine_load_filament_time = 25\n'
GCODE = open('bambu.gcode').read() + CFG
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = []; window.__names = {};
window.__longTimers = []; window.__t30 = []; window.__cleared = [];
{ const st = window.setTimeout.bind(window), ct = window.clearTimeout.bind(window);
  window.setTimeout = (f, ms, ...a) => { const id = st(f, ms, ...a); if (ms >= 100000) window.__longTimers.push(ms); if (ms === 30000) window.__t30.push(id); return id; };
  window.clearTimeout = (id) => { window.__cleared.push(id); return ct(id); }; }
window.orca = { postMessage: (m) => { window.__got.push(m);
    if (m.cmd === 'save_begin') window.__names[m.id] = m.name;
    if (m.cmd === 'report_get') setTimeout(() => window.__handlers.forEach(h => h({ cmd: 'report', text: 'PLUGIN SIDE OF THE REPORT' })), 10);
    if (m.cmd === 'save_end' && window.__hold) window.__heldId = m.id;
    else if (m.cmd === 'save_end') setTimeout(() => window.__handlers.forEach(h => h({ cmd: 'saved', id: m.id, ok: true, path: '/Users/x/plugin/exports/' + window.__names[m.id], note: window.__note || undefined })), 10); },
  onMessage: (cb) => window.__handlers.push(cb) };
"""
work = tempfile.mkdtemp(prefix='rgpdbg_')
gfile = os.path.join(work, 'print.gcode'); open(gfile, 'w').write(GCODE)

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    # the page's time can be moved on, and held still between two moves: both its clock and the time each frame is given (a browser counts the two from the same moment)
    ev("""()=>{ const pn = performance.now.bind(performance), raf = window.requestAnimationFrame.bind(window), base = () => window.__held === null ? pn() : window.__held;
             window.__off = 0; window.__held = null; performance.now = () => base() + window.__off;
             window.requestAnimationFrame = (f) => raf((t) => f((window.__held === null ? t : window.__held) + window.__off));
             window.__hold_time = (on) => { if (on) window.__held = pn(); else { window.__off += window.__held - pn(); window.__held = null; } }; }""")
    bump = lambda secs: ev("s=>{window.__off += s * 1000}", secs)
    step_on = lambda secs: ev("s=>{window.__off += s * 1000; return new Promise(r=>requestAnimationFrame(()=>r()))}", secs)      # and the page has drawn a frame since
    sent = lambda cmd: ev("c=>window.__got.filter(m=>m.cmd===c)", cmd)
    idle = lambda: pg.wait_for_function("()=>!PlaybackApp.dbg.busy", timeout=15000)      # the save before is over: the page does nothing with a Save while one is running
    def rec(on):                                                # the checkbox, and what it starts is done (switching on first saves what was not saved)
        idle(); ev("()=>document.getElementById('dbgChk').click()"); pg.wait_for_function("on=>PlaybackApp.dbg.on === on && !PlaybackApp.dbg.busy", arg=on, timeout=15000)
    layers = ev("()=>PlaybackApp.job.layers.map(l=>[l.t0,l.t1])"); so = 1 if ev("()=>!!PlaybackApp.job.layers[0].start") else 0
    base = dict(cmd='live_status', link='online', state='running', layer=1, total=len(layers) - so, percent=-1, remaining_min=3, job='Tubs', task='77', stage=0, error=0,
                error_text='', hms=[], fault='', speed_pct=100, speed_name='Standard', speed_level=2, speed_mag=100, nozzle=220, nozzle_target=220, bed=60, bed_target=60, line=-1)
    cmd = lambda c, **kw: ev("s=>PlaybackApp.onHostMessage(s)", dict(base, **kw) if c == 'st' else kw)

    # ---- off by default: Live runs and nothing is written; the plugin is told not to record
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    assert sent('live_start')[-1].get('debug') is False, sent('live_start')
    cmd('st', layer=1); cmd('st', layer=1)
    assert ev("()=>PlaybackApp.dbg.lines.length") == 0 and ev("()=>PlaybackApp.dbg.on") is False, 'nothing is recorded until it is switched on'
    assert 'REC' not in ev("()=>document.getElementById('liveBadge').textContent")
    assert ev("()=>getComputedStyle(document.getElementById('rRec')).visibility") == 'hidden'
    print('off by default: nothing recorded, the plugin is not asked to')

    # ---- switched on while Live is running: the plugin is told, the file's first records are the header and the print
    ev("()=>document.getElementById('dbgChk').click()"); pg.wait_for_timeout(150)
    assert ev("()=>PlaybackApp.dbg.on") is True and sent('live_debug')[-1]['on'] is True, 'the plugin is asked to send what each message held'
    L = lambda: [json.loads(x) for x in ev("()=>PlaybackApp.dbg.lines")]
    recs = L(); hdr, job = recs[0], recs[1]
    assert hdr['k'] == 'hdr' and hdr['format'] == 'rgp-live-debug' and 'build' in hdr and hdr['timing'] in ('aligned', 'planner') and hdr['live']['on'] is True, hdr
    assert job['k'] == 'job' and job['name'] == 'Cyl test.gcode' and job['layers'] == len(layers) - so and len(job['plan']) == job['layers'] and job['lines'] and job['pct'], ('the print, in numbers', {k: v for k, v in job.items() if k not in ('plan', 'lines', 'pct')})
    fp = ev("t=>{const f=PlaybackCore.jobFingerprint(PlaybackApp.job); return {hash:f.hash, text:PlaybackCore.fnvHash(t)}}", GCODE)
    assert job['hash'] == fp['hash'] and job['textHash'] == fp['text'] and job['textLen'] == len(GCODE), ('the fingerprints identify the file', job['hash'], fp)
    assert 'REC' in ev("()=>document.getElementById('liveBadge').textContent") and ev("()=>getComputedStyle(document.getElementById('rRec')).visibility") == 'visible', 'it says it is recording'
    assert 'Recording' in ev("()=>document.getElementById('dbgText').textContent")
    print('on: header and print recorded, the plugin told, REC shown')

    # ---- a stretch of printing: a report every 2 s of the page's time, a layer every 28 s; the plugin's raw notes ride along
    # (the page counts at most 0.25 s for a frame, so its time goes on by 0.2 s for each frame drawn and not by itself: the same on a slow computer)
    n_sent = 0; ev("()=>window.__hold_time(true)")
    for i in range(1, 7):
        for step in range(140):
            if step % 10 == 0:
                raw = [{'t': 1730000000.0 + n_sent * 2, 'k': {'layer_num': i, 'mc_percent': n_sent % 100, 'nozzle_temper': 220.1}}] if step % 20 == 0 else []
                ev("s=>PlaybackApp.onHostMessage(s)", dict(base, layer=i, dbg=raw) if raw else dict(base, layer=i)); n_sent += 1
            step_on(0.2)
    ev("()=>window.__hold_time(false)"); pg.wait_for_timeout(700)
    recs = L(); kinds = {}
    for r in recs: kinds[r['k']] = kinds.get(r['k'], 0) + 1
    assert kinds.get('rep') == n_sent + 1, ('a record for each report', kinds, n_sent)
    assert kinds.get('c', 0) >= 20 and kinds.get('err', 0) >= 4 and kinds.get('ev') == 1, ('the clock, and the error at each crossing', kinds)
    reps = [r for r in recs if r['k'] == 'rep']
    assert all('dbg' not in r['st'] and 'cmd' not in r['st'] and r['obs'] is True and r['e'] > 1e12 for r in reps), 'the status is recorded without the plugin\'s extras'
    assert sum(1 for r in reps if r.get('raw')) == (n_sent + 1) // 2 and reps[1]['raw'][0]['k']['layer_num'] == 1, 'the plugin\'s notes on each message are kept'
    ws = [r['w'] for r in reps]; assert ws == sorted(ws) and ws[-1] - ws[0] > 150, ('arrival times in order', ws[:3], ws[-1])
    last = reps[-1]; live_k = ev("()=>PlaybackApp.live.trk.k")
    assert abs(last['trk']['k'] - live_k) < 1e-5 and last['trk']['n'] >= 2 and last['st']['layer'] == 6 and last['win'] and last['trk']['ev'] >= 4, ('what the tracker believed', last['trk'], live_k)
    errs_rec = [r for r in recs if r['k'] == 'err']; assert all(set(r) >= {'t', 'w', 'p', 'err', 'seq'} for r in errs_rec) and [r['seq'] for r in errs_rec] == sorted({r['seq'] for r in errs_rec}), errs_rec[:2]
    cl = [r for r in recs if r['k'] == 'c']; assert all(r['lo'] <= r['c'] + 1e-6 and r['c'] <= r['hi'] + 1e-6 for r in cl[1:]) and cl[-1]['r'] > 0, ('clock samples stay in their window', cl[-1])
    assert 'reports' in ev("()=>document.getElementById('dbgText').textContent") and 'not saved yet' in ev("()=>document.getElementById('dbgText').textContent")
    print('recorded %d reports, %d clock samples, %d errors, tracker state with each' % (kinds['rep'], kinds['c'], kinds['err']))

    # ---- away and back are written, and nothing is written while away
    ev("()=>PlaybackApp.onLeave('test')"); pg.wait_for_timeout(1200)
    mid = L(); assert mid[-1]['k'] == 'ev' and mid[-1]['what'] == 'away', ('nothing after the away note while the tab is out of view', [x['k'] for x in mid[-3:]])
    ev("()=>PlaybackApp.onReturn('test')"); pg.wait_for_timeout(100)
    back = [x for x in L() if x['k'] == 'ev' and x['what'] == 'back']; assert back and back[-1]['gap'] > 0.5, back
    assert sent('live_start')[-1].get('debug') is True, 'Live restarted on return keeps recording on the plugin side'
    for i in range(3): cmd('st', layer=8); bump(2); pg.wait_for_timeout(30)
    print('away and back recorded; nothing while away')

    # ---- save by hand: through the plugin, compressed, the plugin's side of the problem report included
    ev("()=>document.getElementById('dbgSave').click()"); pg.wait_for_function("()=>PlaybackApp.dbg.saved !== ''", timeout=15000)
    begin = sent('save_begin')[-1]; assert re.fullmatch(r'rgp-debug-Cyl_test-\d{8}-\d{6}\.jsonl\.gz', begin['name']), begin['name']
    def saved_bytes(i):
        ids = [m['id'] for m in sent('save_begin')]; sid = ids[i]
        ch = [m for m in sent('save_chunk') if m['id'] == sid]; assert [m['i'] for m in ch] == list(range(len(ch)))
        return b''.join(base64.b64decode(m['data']) for m in ch)
    raw = saved_bytes(0); assert raw[:2] == b'\x1f\x8b' and len(raw) == begin['size'], 'a gzip file of the size it announced'
    text = gzip.decompress(raw).decode('utf-8'); recs2 = [json.loads(x) for x in text.splitlines()]
    assert recs2[0]['k'] == 'hdr' and recs2[-1]['k'] == 'end' and recs2[:-1] == L()[:len(recs2) - 1], 'every record so far, then the end'
    end = recs2[-1]; assert 'PLUGIN SIDE OF THE REPORT' in end['report'] and 'debug recording: on' in end['report'] and end['reps'] == n_sent + 4, ('the problem report is in the file', end['reps'])
    assert '/Users/x/plugin/exports/rgp-debug-Cyl_test' in ev("()=>document.getElementById('dbgText').textContent"), 'where it went is shown'
    print('saved through the plugin: %d bytes, %d records, with the problem report' % (len(raw), len(recs2)))

    # ---- the offline tool reproduces what the tab believed
    lf = os.path.join(work, 'log.jsonl.gz'); open(lf, 'wb').write(raw)
    out = json.loads(subprocess.run(['node', 'debug_replay_check.js', lf, gfile], capture_output=True, text=True, check=True).stdout)
    assert out['textMatch'] and out['planMatch'], ('the file is the one the log was made with', out)
    assert out['reps'] == n_sent + 4 and out['observed'] == n_sent + 4 and out['kMismatch'] == 0 and out['evMismatch'] == 0 and out['lineMismatch'] == 0 and out['kMaxDiff'] < 1e-6, ('the same pace (to the six decimals it was written with) and crossings come out of the same reports', out)
    assert out['clkN'] >= 20 and out['clkRms'] < 0.6, ('and a clock close to the one that was shown', out['clkRms'], out['clkMax'])
    assert out['events'] >= 4 and out['simErrs'] >= 3 and out['recErrs'] >= 3 and sorted(out['errDiff'])[len(out['errDiff']) // 2] < 1 and max(out['errDiff']) < 2, ('and the same errors at the crossings, but for the steps the page\'s time is moved in here', out['errDiff'])
    shown = subprocess.run(['node', '../tools/replay_debug.js', lf, gfile, '--layers'], capture_output=True, text=True); assert shown.returncode == 0, shown.stderr
    assert 'the file the log was made with' in shown.stdout and 'error at crossings' in shown.stdout and 'by the length of the stretch' in shown.stdout and 'pace' in shown.stdout, shown.stdout
    other = os.path.join(work, 'other.gcode'); open(other, 'w').write(GCODE.replace('G1 X', 'G1 X', 1) + '\nG1 X100 Y100 E1 F1200\n')
    nope = subprocess.run(['node', '../tools/replay_debug.js', lf, other], capture_output=True, text=True); assert 'NOT the file the log was made with' in nope.stdout, nope.stdout
    print('replay tool: same pace/crossings/line trust from the log (clock rms %.2f s, errors within %.1f s); a different file is noticed' % (out['clkRms'], max(out['errDiff'])))

    # ---- the print ends: saved by itself after the last reports, and recording stops
    nb = len(sent('save_begin')); cmd('st', state='finished', layer=len(layers) - so, percent=100, stage=255); pg.wait_for_timeout(300)
    assert len(sent('save_begin')) == nb, 'not at once: the last reports are still coming'
    pg.wait_for_function("()=>!PlaybackApp.dbg.on", timeout=20000)
    assert len(sent('save_begin')) == nb + 1 and ev("()=>PlaybackApp.dbg.on") is False and ev("()=>document.getElementById('dbgChk').checked") is False, 'saved when the print ended, and stopped'
    assert sent('live_debug')[-1]['on'] is False, 'and the plugin is told to stop'
    t2 = [json.loads(x) for x in gzip.decompress(saved_bytes(1)).decode().splitlines()]; assert [r for r in t2 if r['k'] == 'rep'][-1]['st']['state'] == 'finished' and t2[-1]['k'] == 'end', 'the last reports are in it'
    assert 'Stopped' in ev("()=>document.getElementById('dbgText').textContent")
    print('print ended: saved by itself after the last reports, recording stopped')

    # ---- a new recording never throws away one that was not saved
    rec(True)
    cmd('st', layer=3, state='running', stage=0); pg.wait_for_timeout(100)
    rec(False); nb = len(sent('save_begin'))                     # off: kept
    assert ev("()=>PlaybackApp.dbg.lines.length") > 3 and ev("()=>PlaybackApp.dbg.dirty") is True
    rec(True); assert len(sent('save_begin')) == nb + 1, 'the unsaved one is saved'
    recs3 = L(); assert recs3[0]['k'] == 'hdr' and len(recs3) <= 8 and ev("()=>PlaybackApp.dbg.reps") <= 2 and ev("()=>PlaybackApp.dbg.on") is True, ('a fresh recording after the unsaved one was saved', len(recs3))
    print('switching on again saves the unsaved recording first')

    # ---- a print that ends before the recording has seen enough is not saved by itself (nothing worth keeping)
    nb = len(sent('save_begin')); cmd('st', state='finished', layer=3, percent=100, stage=255); pg.wait_for_timeout(4700)
    assert len(sent('save_begin')) == nb and ev("()=>PlaybackApp.dbg.on") is True, 'a few reports are not a recording'

    # ---- a print that ends while the tab is out of view is saved when the tab is back
    rec(False)
    rec(True)                                                   # a new recording (the old one is saved first)
    for i in range(22): cmd('st', layer=3); bump(2); pg.wait_for_timeout(25)
    nb = len(sent('save_begin')); cmd('st', state='finished', layer=3, percent=100, stage=255); ev("()=>PlaybackApp.onLeave('test')"); pg.wait_for_timeout(4800)
    assert len(sent('save_begin')) == nb and ev("()=>PlaybackApp.dbg.pendingFinish") is True and ev("()=>PlaybackApp.dbg.on") is True, 'nothing is done while the tab is away'
    ev("()=>PlaybackApp.onReturn('test')"); pg.wait_for_function("n=>window.__got.filter(m=>m.cmd==='save_begin').length > n", arg=nb, timeout=15000); idle(); pg.wait_for_timeout(300)
    assert ev("()=>PlaybackApp.dbg.on") is False and ev("()=>PlaybackApp.dbg.pendingFinish") is False, 'saved when the tab is back, and stopped'
    print('the print ended while away: saved on return; too few reports: not saved')

    # ---- a size limit stops it, and what was recorded can still be saved
    rec(True)
    ev("()=>{PlaybackApp.dbg.max = 6000}")
    for i in range(12): cmd('st', state='running', stage=0, layer=3); bump(2); pg.wait_for_timeout(30)
    assert ev("()=>PlaybackApp.dbg.on") is False and ev("()=>PlaybackApp.dbg.capped") is True and 'size limit' in ev("()=>document.getElementById('toast').textContent"), 'stops at the limit and says so'
    assert ev("()=>PlaybackApp.dbg.size") <= 6000 and 'size limit' in ev("()=>document.getElementById('dbgText').textContent")
    assert sent('live_debug')[-1]['on'] is False
    idle(); nb = len(sent('save_begin')); ev("()=>document.getElementById('dbgSave').click()"); pg.wait_for_function("n=>window.__got.filter(m=>m.cmd==='save_begin').length > n", arg=nb, timeout=15000)
    print('size limit: stops and says so, still saves')

    # ---- a folder of the user's choosing: Options -> Save debug recordings in
    DIR = '/Users/x/Documents/rgp debug'
    assert ev("()=>document.getElementById('dbgDir').value") == '' and sent('save_begin')[-1].get('dir') is None, 'by default no folder is asked for'
    nsp = len(sent('save_prefs'))                    # (an earlier save, of what Live learned, holds the same prefs object: wait for a new one)
    ev("d=>{ const e = document.getElementById('dbgDir'); e.value = '  \"' + d + '\"  '; e.dispatchEvent(new Event('change')); }", DIR)
    assert ev("()=>document.getElementById('dbgDir').value") == DIR, 'the quotes and spaces around a pasted path are dropped'
    pg.wait_for_function("a=>window.__got.filter(m=>m.cmd==='save_prefs').length > a[0] && window.__got.some(m=>m.cmd==='save_prefs' && m.prefs.dbgDir===a[1])", arg=[nsp, DIR], timeout=5000)
    assert ev("()=>Object.keys(localStorage).filter(k=>k.endsWith('-prefs')).map(k=>JSON.parse(localStorage[k]).dbgDir)") == [DIR], 'remembered (here and in the plugin)'
    assert 'folder set: ' + DIR in ev("()=>PlaybackApp.reportText()"), 'the problem report says a folder is set'
    nb = len(sent('save_begin')); ev("()=>{ window.__note = 'could not use /nope (Permission denied), so it went in the exports folder'; }")
    idle(); ev("()=>document.getElementById('dbgSave').click()"); pg.wait_for_function("n=>window.__got.filter(m=>m.cmd==='save_begin').length > n", arg=nb, timeout=15000)
    assert sent('save_begin')[-1]['dir'] == DIR, 'the plugin is told which folder'
    pg.wait_for_function("()=>document.getElementById('dbgText').textContent.includes('could not use /nope')", timeout=5000)
    assert 'could not use /nope' in ev("()=>document.getElementById('toast').textContent"), 'and when it could not use it, the page says so'
    ev("()=>{ window.__note = ''; const e = document.getElementById('dbgDir'); e.value = ''; e.dispatchEvent(new Event('change')); }")
    idle(); nb = len(sent('save_begin')); ev("()=>document.getElementById('dbgSave').click()"); pg.wait_for_function("n=>window.__got.filter(m=>m.cmd==='save_begin').length > n", arg=nb, timeout=15000)
    assert sent('save_begin')[-1].get('dir') is None and 'folder set' not in ev("()=>PlaybackApp.reportText()"), 'emptied: back to the exports folder'
    # the plugin is waiting for the user's answer to OrcaSlicer's permission prompt: the page waits too, and says so
    ev("d=>{ const e = document.getElementById('dbgDir'); e.value = d; e.dispatchEvent(new Event('change')); window.__hold = true; window.__longTimers.length = 0; }", DIR)
    idle(); nb = len(sent('save_begin')); ev("()=>document.getElementById('dbgSave').click()"); pg.wait_for_function("()=>!!window.__heldId", timeout=15000)
    hid = ev("()=>window.__heldId"); assert ev("()=>window.__longTimers.length") == 0, 'the ordinary wait is the short one'
    ev("m=>PlaybackApp.onHostMessage(m)", dict(cmd='save_wait', id=hid, folder=DIR)); pg.wait_for_timeout(100)
    tt = ev("()=>document.getElementById('toast').textContent"); assert DIR in tt and 'permission prompt' in tt and 'Yes' in tt, ('says what it is waiting for', tt)
    assert ev("()=>window.__longTimers") == [150000], ('and waits longer', ev("()=>window.__longTimers"))
    assert ev("()=>window.__t30.slice(-1)[0]") in ev("()=>window.__cleared"), 'the short wait is cancelled, not left to run out'
    ev("m=>window.__handlers.forEach(h=>h(m))", dict(cmd='saved', id=hid, ok=True, path=DIR + '/rgp-debug-x.jsonl.gz'))
    pg.wait_for_function("()=>document.getElementById('dbgText').textContent.includes('rgp-debug-x')", timeout=5000)
    ev("()=>{ window.__hold = false; window.__heldId = null; const e = document.getElementById('dbgDir'); e.value = ''; e.dispatchEvent(new Event('change')); }")
    print('save folder: asked for when set, remembered, reported, a refusal is shown, waiting for the prompt is shown, emptied it is the default')

    # ---- no timers: the recorder only works when a report arrives or a frame is drawn
    js = open('../src/app.js').read(); part = js[js.index('/* ---- debug recording'):js.index('function liveRecompute()')]
    assert 'setInterval' not in part and part.count('setTimeout') == 2, ('one timer after the print ends, one short wait for the plugin when saving', part.count('setTimeout'))
    assert not errs, errs
    b.close()

# ---- without the plugin (a plain browser) the file is downloaded
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1000, 'height': 700}, accept_downloads=True); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script("for (const k of ['orca-playback-prefs', 'orca-playback-local-prefs']) localStorage.setItem(k, JSON.stringify({ dbgDir: '/Users/x/kept' }))")
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    pg.evaluate("t=>PlaybackApp.loadText(t,{name:'x.gcode'})", GCODE); pg.wait_for_timeout(800)
    assert pg.evaluate("()=>document.getElementById('dbgDir').value") == '/Users/x/kept', 'the folder is back after a reload'
    pg.evaluate("()=>document.getElementById('dbgChk').click()"); pg.wait_for_timeout(100)
    with pg.expect_download(timeout=15000) as d:
        pg.evaluate("()=>document.getElementById('dbgSave').click()")
    path = d.value.path(); data = open(path, 'rb').read()
    assert d.value.suggested_filename.startswith('rgp-debug-x-') and data[:2] == b'\x1f\x8b' and json.loads(gzip.decompress(data).decode().splitlines()[0])['k'] == 'hdr'
    assert not errs, errs
    print('without the plugin: downloaded as', d.value.suggested_filename)
    b.close()
print('debug page: all ok')
