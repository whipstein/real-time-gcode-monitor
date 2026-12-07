"""Background learning in the tab: the plugin hands over a finished recording (a print the tab did not show) and its slice, at addresses on its
local server; the tab replays it in a worker, folds what it timed into that printer's learned timing, saves it, and says it is done; a
recording the tab learned live is not learned twice; failures are said, not thrown; the option stops the asking; while Live is on the tab says
whether it learns from what it follows. Browser test; run after `python3 build.py`. Needs node (gen_recording.js) and bambu.gcode."""
import json, os, subprocess, tempfile
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
tmp = tempfile.mkdtemp(prefix='bgl_')
subprocess.run(['node', 'gen_recording.js', tmp], check=True)
want = json.load(open(os.path.join(tmp, 'rich.json')))
files = {'g1': open(os.path.join(tmp, 'rich.gcode')).read(), 'r1': open(os.path.join(tmp, 'rich.rec')).read(), 'rfg': open(os.path.join(tmp, 'rich_fg.rec')).read()}
BAMBU = open('bambu.gcode').read()
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""
FIELDS = ['t', 'state', 'layer', 'total', 'percent', 'remaining_min', 'stage', 'line', 'speed_level', 'speed_pct', 'fg']
BASE = 'http://127.0.0.1:47861/file/tok/'
served = []


def serve(route):
    key = route.request.url.rsplit('/', 1)[-1]
    served.append(key)
    if key in files: route.fulfill(body=files[key], content_type='text/plain', headers={'Access-Control-Allow-Origin': '*'})
    else: route.fulfill(status=404, body='', headers={'Access-Control-Allow-Origin': '*'})


def item(rid, g, r, **kw):
    m = dict(cmd='rec_item', id='p2/' + rid, printer='p2', pname='X2D', job='rich test', name='rich', cid='1', start=1.7e9, end=1.7e9 + 5000, task='',
             total=want['layers'], rows=10, fields=FIELDS, gcode=BASE + g, reports=BASE + r)
    m.update(kw); return m


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist",
                                "--disable-features=LocalNetworkAccessChecks,PrivateNetworkAccessSendPreflights,PrivateNetworkAccessRespectPreflightResults,BlockInsecurePrivateNetworkRequests"])
    errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html'))
    pg.route('http://127.0.0.1:47861/**', serve)
    pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    got = lambda cmd: [m for m in ev("()=>window.__got") if m.get('cmd') == cmd]
    host = lambda m: ev("m=>PlaybackApp.onHostMessage(m)", m)
    def done(n, timeout=20000):
        for _ in range(timeout // 100):
            d = got('rec_done')
            if len(d) >= n: return d[n - 1]
            pg.wait_for_timeout(100)
        raise AssertionError('no rec_done ' + str(n) + '; ' + json.dumps(ev("()=>PlaybackApp._bgl()")))

    # ---- the option is there, on by default; the tab asks the plugin a while after it opens
    chk = ev("()=>[document.getElementById('bgLearnChk').checked, document.getElementById('bgLearnChk').disabled]")
    assert chk == [True, False], chk
    host({'cmd': 'status', 'prefs': {}, 'latest': None})
    assert ev("()=>PlaybackApp._bgl().timer"), 'a look is due'
    ev("()=>PlaybackApp._bgKick(50)"); pg.wait_for_timeout(300)
    assert len(got('rec_next')) == 1, 'it asks for a recording'
    host({'cmd': 'rec_none', 'why': '', 'open': 1})
    assert ev("()=>PlaybackApp._bgl().timer") and '1 print(s) being recorded' in ev("()=>PlaybackApp._bgl().last")
    print('asks once it is open, and again later: ok')

    # ---- a recording: replayed in a worker, folded into that printer's timing, saved, done
    n_saves = len(got('save_prefs'))
    host(item('1', 'g1', 'r1'))
    d = done(1)
    assert d['ok'] is True and d['rows'] == want['rows'] and d['id'] == 'p2/1' and d['gcode'] == BASE + 'g1', d
    assert {'g1', 'r1'} <= set(served)
    bg = ev("()=>PlaybackApp._bgl()")
    assert bg['mode'] == 'worker' and not bg['busy'], bg
    pg.wait_for_timeout(300)
    s = got('save_prefs'); assert len(s) > n_saves, 'saved'
    models = s[-1]['prefs']['timeModel']['models']
    e = models.get(want['key'])
    assert e and e['prints'] == 1 and e['rows'] == want['rows'], (list(models), e and {k: e[k] for k in ('prints', 'rows')})
    assert not any(k.startswith('p1:') for k in models), 'only the printer it printed on'
    assert 'X2D “rich test”: ' + str(want['rows']) + ' stretches learned' in bg['log'][-1], bg
    rep = ev("()=>PlaybackApp.reportText()")
    assert 'background learning: on, replays run in a worker' in rep and 'stretches learned' in rep, rep[-1500:]
    assert ev("()=>PlaybackApp._bgl().timer"), 'and asks for the next'
    print('a recording learned in a worker:', d['rows'], 'stretches into', want['key'], ': ok')

    # ---- the same print learned live already: nothing twice; a print counted once
    host(item('2', 'g1', 'rfg'))
    d = done(2)
    assert d['ok'] is False and d['why'] == 'learned live in the tab', d
    # another file's recording: its layer count is not the slice's
    other = '\n'.join(json.dumps([r[0], r[1], r[2], r[3] + 5 if r[3] > 0 else r[3]] + r[4:]) for r in (json.loads(x) for x in files['r1'].splitlines())) + '\n'
    files['r2'] = other
    host(item('3', 'g1', 'r2'))
    d = done(3); assert d['ok'] is False and 'layers' in d['why'], d
    # the server lost the file: said, not thrown
    host(item('4', 'gone', 'r1'))
    d = done(4); assert d['ok'] is False and '404' in d['why'], d
    assert not errs, errs
    print('learned live, another file, a missing file: not learned, said why: ok')

    # ---- a web view that runs no worker: on the page
    ev("()=>{ window.Worker = undefined; }")
    host(item('5', 'g1', 'r1', printer='p3', pname='P3', start=1.8e9))
    d = done(5); assert d['ok'] is True and d['rows'] == want['rows'], d
    assert ev("()=>PlaybackApp._bgl().mode") == 'page'
    pg.wait_for_timeout(300)
    models = got('save_prefs')[-1]['prefs']['timeModel']['models']
    assert models[want['key'].replace('p2:', 'p3:')]['rows'] == want['rows']
    print('no worker: on the page: ok')

    # ---- the option off: no more asking; learning off: the option with it
    n_next = len(got('rec_next'))
    pg.evaluate("()=>{ const c = document.getElementById('bgLearnChk'); c.checked = false; c.dispatchEvent(new Event('change')); }"); pg.wait_for_timeout(400)
    assert got('save_prefs')[-1]['prefs']['learnBackground'] is False
    assert not ev("()=>PlaybackApp._bgl().timer")
    ev("()=>PlaybackApp._bgKick(20)"); pg.wait_for_timeout(200)
    host({'cmd': 'status', 'prefs': {}, 'latest': None}); host({'cmd': 'rec_none', 'why': 'off'})
    pg.wait_for_timeout(200)
    assert len(got('rec_next')) == n_next, 'off: the tab does not ask'
    assert 'background learning: off' in ev("()=>PlaybackApp.reportText()")
    pg.evaluate("()=>{ const c = document.getElementById('bgLearnChk'); c.checked = true; c.dispatchEvent(new Event('change')); }")
    pg.evaluate("()=>{ const c = document.getElementById('learnChk'); c.checked = false; c.dispatchEvent(new Event('change')); }"); pg.wait_for_timeout(300)
    assert ev("()=>document.getElementById('bgLearnChk').disabled") and not ev("()=>PlaybackApp._bgl().timer")
    pg.evaluate("()=>{ const c = document.getElementById('learnChk'); c.checked = true; c.dispatchEvent(new Event('change')); }"); pg.wait_for_timeout(200)
    assert ev("()=>PlaybackApp._bgl().timer"), 'on again: it asks'
    print('the option stops the asking: ok')

    # ---- out of view: no asking; back in view: a look is due
    ev("()=>PlaybackApp.onLeave('test')"); n_next = len(got('rec_next'))
    ev("()=>PlaybackApp._bgKick(20)"); pg.wait_for_timeout(300)
    assert len(got('rec_next')) == n_next and ev("()=>PlaybackApp._bgl().timer"), 'away: later'
    ev("()=>PlaybackApp.onReturn('test')"); assert ev("()=>PlaybackApp._bgl().timer")
    ev("()=>PlaybackApp._bgKick(20)"); pg.wait_for_timeout(300)
    assert len(got('rec_next')) == n_next + 1, 'back: it asks'
    print('not while away: ok')

    # ---- Live: the tab tells the plugin whether it learns from the print it follows
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", BAMBU); pg.wait_for_timeout(800)
    layers = ev("()=>PlaybackApp.job.layers.length"); so = 1 if ev("()=>!!PlaybackApp.job.layers[0].start") else 0
    base = dict(cmd='live_status', link='online', state='running', layer=2, total=layers - so, percent=-1, remaining_min=3, job='Tubs', task='77', stage=0, error=0,
                error_text='', hms=[], fault='', speed_pct=100, speed_name='Standard', speed_level=2, speed_mag=100, nozzle=220, nozzle_target=220, bed=60, bed_target=60, line=-1)
    ev("()=>PlaybackApp.liveSet(true)"); ev("()=>PlaybackApp._loadedStamp('kT')"); pg.wait_for_timeout(100)      # (as the plugin's G-code would have it)
    host(dict(base, rec_at=1234567)); pg.wait_for_timeout(100)
    host(dict(cmd='live_pick_result', found=True, same=True, stamp='kT', name='Cyl test', layers=layers - so)); pg.wait_for_timeout(100)   # the plugin: this is the print
    say = got('live_learning'); assert say and say[-1]['on'] is True, say
    assert ev("()=>PlaybackApp.live.printId.at") == 1234567, 'the print counted as the plugin\'s recording of it'
    host(dict(base, layer=3, total=layers + 9)); pg.wait_for_timeout(100)
    assert got('live_learning')[-1]['on'] is False, 'another file: the tab does not learn from it'
    n = len(got('live_learning'))
    host(dict(base, layer=3, total=layers + 9)); pg.wait_for_timeout(100)
    assert len(got('live_learning')) == n, 'said once'
    host(dict(base, layer=4)); pg.wait_for_timeout(100)
    assert got('live_learning')[-1]['on'] is True
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100)
    assert got('live_learning')[-1]['on'] is False
    print('Live says when the tab learns itself: ok')
    assert not errs, errs
    b.close()
print('OK')
