"""Not learning from one print (Matt, 15 Dec: an object failed). The printer card's "Don't learn from this print" takes back what the print
taught the learned timing so far (exactly: the model entries as they were before it), drops what was still to be learned, learns nothing more
from it, and tells the plugin (which then skips its recording in the background). Pressed again, the rest of the print is learned from. The next
print is learned from as usual. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import json, random
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
GCODE = open('bambu.gcode').read()
INIT = """
delete window.showSaveFilePicker;
window.__got = [];
window.orca = { postMessage: (m) => { window.__got.push(typeof m === 'string' ? JSON.parse(m) : m); }, onMessage: () => {} };
"""
random.seed(7)


def rows(key, n, fac=1.0):
    out = []
    for _ in range(n):
        x = [0.0] * 15
        for k in range(6): x[k] = random.uniform(1, 20)
        x[8] = 1.0
        y = 1.2 * sum(x[:6]) / fac + 0.6
        out.append({'x': x, 'y': y, 's2': 0.72 + 0.0009 * y * y, 'key': key, 'f': fac})
    return out


def same_entry(a, b_):
    if (a is None) != (b_ is None): return False
    if a is None: return True
    return a['prints'] == b_['prints'] and a['rows'] == b_['rows'] and all(abs(x - y) < 1e-9 for x, y in zip(a['A'] + a['b'], b_['A'] + b_['b']))


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    sent = lambda cmd: [m for m in ev("()=>window.__got") if m.get('cmd') == cmd]
    saved = lambda: [m['prefs'] for m in ev("()=>window.__got") if m.get('cmd') == 'save_prefs']
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    layers = ev("()=>PlaybackApp.job.layers.length"); so = 1 if ev("()=>!!PlaybackApp.job.layers[0].start") else 0
    base = dict(cmd='live_status', link='online', state='running', layer=2, total=layers - so, percent=-1, remaining_min=3, job='Tubs', task='77', stage=0, error=0,
                error_text='', hms=[], fault='', speed_pct=100, speed_name='Standard', speed_level=2, speed_mag=100, nozzle=220, nozzle_target=220, bed=60, bed_target=60, line=-1)
    st = lambda **kw: (ev("s=>PlaybackApp.onHostMessage(s)", dict(base, **kw)), pg.wait_for_timeout(250))
    key = 'p1:' + ev("()=>PlaybackCore.tmKey(PlaybackApp.job, {speed_level:2, speed_pct:100})")
    model = lambda: ((saved() or [{}])[-1].get('timeModel') or {}).get('models', {}).get(key)      # (as kept with the preferences)
    pending = lambda: ev("()=>PlaybackApp.live.trk.tm.rows.length + PlaybackApp.live.trk.tm.eps.length")
    btn = lambda: ev("()=>{ const b = document.getElementById('learnSkip'); return { text: b.textContent, on: b.classList.contains('on'), pressed: b.getAttribute('aria-pressed'), disabled: b.disabled, shown: !document.getElementById('prn').hidden }; }")
    feed = lambda n: ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, n))
    def begin(task):                                     # a new print on the printer: Live asks which G-code it is, the plugin says the one on screen
        st(task=task, layer=2)
        ev("s=>PlaybackApp.onHostMessage({cmd: 'live_pick_result', found: true, same: true, stamp: s, name: 'b', layers: 0})", ev("()=>PlaybackApp._loadedStamp() || ''"))
        pg.wait_for_timeout(150); st(task=task, layer=2)
        assert not ev("()=>!!PlaybackApp.live.blank"), 'the print is shown'
    ev("()=>PlaybackApp._loadedStamp('kT')")

    # ---- nothing followed: the button is there (the card keeps its shape) but greyed out
    assert ev("()=>!!document.getElementById('learnSkip')") and btn()['disabled'], btn()

    # ---- a first print teaches as usual
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    begin('77')
    assert btn()['shown'] and not btn()['disabled'] and not btn()['on'] and btn()['pressed'] == 'false', ('following a print: it can be pressed', btn())
    feed(60); st(state='finished', layer=0, total=0)
    first = model(); assert first and first['prints'] == 1, first
    print('a print followed: the button can be pressed; a first print teaches: ok')

    # ---- the next print: some of it learned already (a long print folds every 150 stretches), more waiting; then an object fails
    begin('78'); st(task='78', layer=3)
    feed(160); st(task='78', layer=4)                     # (150 or more waiting: folded in)
    mid = model(); assert mid['prints'] == 2 and mid['rows'] > first['rows'], ('it has taught something already', mid['prints'], mid['rows'])
    feed(25); assert pending() == 25
    n_ign = len(sent('learn_ignore'))
    pg.click('#learnSkip'); pg.wait_for_timeout(250)
    assert same_entry(model(), first), ('what it taught is taken back exactly', model()['prints'], model()['rows'], first['prints'], first['rows'])
    assert pending() == 0, 'what was still to be learned is dropped'
    assert len(sent('learn_ignore')) == n_ign + 1 and sent('learn_ignore')[-1] == {'cmd': 'learn_ignore', 'printer': 'p1'}, sent('learn_ignore')[-1:]
    bt = btn(); assert bt['on'] and bt['pressed'] == 'true' and bt['text'] == 'Not learning from this print' and not bt['disabled'], bt
    pr = saved()[-1]; assert pr['learnSkip'].get('p1') and same_entry(pr['timeModel']['models'][key], first), 'kept with the preferences'
    assert not (pr['timeModel'].get('undo') or {}).get('p1'), 'nothing left to take back'
    assert sent('live_learning')[-1]['on'] is False, 'the plugin is told the tab does not learn from it live'
    print('an object failed: what the print taught is taken back exactly, what waited is dropped, the plugin is told: ok')

    # ---- the rest of that print teaches nothing, through a periodic fold and its end; leaving the tab keeps it
    feed(160); st(task='78', layer=5)
    assert same_entry(model(), first) and pending() == 0, 'nothing more from it'
    ev("()=>PlaybackApp.onLeave('test')"); ev("()=>PlaybackApp.onReturn('test')"); pg.wait_for_timeout(200); st(task='78', layer=6)
    assert btn()['on'], ('still not learned from after leaving the tab', btn())
    feed(30); st(task='78', state='finished', layer=0, total=0)
    assert same_entry(model(), first), 'its end teaches nothing either'
    assert 'you chose not to learn from this print' in ev("()=>PlaybackApp.reportText()"), 'the log says why'
    print('the rest of that print teaches nothing, the tab left and back included: ok')

    # ---- the print after it is learned from as usual
    begin('79')
    assert not btn()['on'] and btn()['pressed'] == 'false', ('another print: learned from', btn())
    feed(40); st(task='79', state='finished', layer=0, total=0)
    assert model()['prints'] == first['prints'] + 1, ('the next print teaches', model()['prints'])
    after = model()
    print('the next print is learned from: ok')

    # ---- pressed twice: the rest of the print is learned from, what was taken back stays out
    begin('80')
    feed(160); st(task='80', layer=3); assert model()['prints'] == after['prints'] + 1
    pg.click('#learnSkip'); pg.wait_for_timeout(200); assert same_entry(model(), after)
    pg.click('#learnSkip'); pg.wait_for_timeout(200)
    bt = btn(); assert not bt['on'] and bt['pressed'] == 'false' and not saved()[-1]['learnSkip'].get('p1'), bt
    assert sent('live_learning')[-1]['on'] is True, 'learning live again'
    feed(40); st(task='80', state='finished', layer=0, total=0)
    m = model(); assert m['prints'] == after['prints'] + 1 and m['rows'] == after['rows'] + 40, ('only the rest of it', m['prints'], m['rows'], after['rows'])
    print('pressed again: the rest of the print is learned from, what was taken back stays out: ok')

    # ---- learned timing off: greyed out
    ev("()=>{ const c = document.getElementById('learnChk'); c.checked = false; c.dispatchEvent(new Event('change')); }")
    begin('81')
    assert btn()['disabled'] and 'off' in ev("()=>document.getElementById('learnSkip').title"), btn()
    ev("()=>{ const c = document.getElementById('learnChk'); c.checked = true; c.dispatchEvent(new Event('change')); }")
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(200)
    print('learned timing off: greyed out: ok')
    b.close()
assert errs == [], errs
print('learn skip page: all ok')
