"""Switching to the other printer and back: the replay speed card (what was learned of the printer's pace, how far off the replay was, the trace) goes on from
where it was, as after leaving the tab; it used to start from nothing at every switch. The clock moves on by the time the other printer was shown, so the
switch itself is not taken for an error of the replay. Another print starts anew. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
GCODE = open('bambu.gcode').read()
A1 = GCODE.replace('0x0,180x0,180x180,0x180', '0x0,256x0,256x256,0x256')
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.orca = { postMessage: (m) => { window.__got.push(typeof m === 'string' ? JSON.parse(m) : m); }, onMessage: () => {} };
window.__t = null;                                             // the page's time, once set, stands still and is moved on by hand (a busy computer changes nothing);
{ const raf = window.requestAnimationFrame.bind(window), now = performance.now.bind(performance);              // its frames see the same time as performance.now()
  performance.now = () => (window.__t === null ? now() : window.__t); window.requestAnimationFrame = (cb) => raf((t) => cb(window.__t === null ? t : window.__t));
  window.__run = async (s) => { for (let i = 0; i < Math.round(s * 4); i++) { window.__t += 250; await new Promise((r) => raf(() => raf(r))); } }; }
"""
PRINTERS = [{'id': 'p1', 'name': 'A1', 'host': '10.0.0.5'}, {'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6'}]
PACE = 1.2                                                     # the printer really prints this much faster than the plan


def settings(active):
    q = next(x for x in PRINTERS if x['id'] == active)
    return {'cmd': 'live_settings', 'id': active, 'name': q['name'], 'host': q['host'], 'serial': 'S' + active, 'has_code': True, 'running': False,
            'printers': [dict(x, serial='S' + x['id'], has_code=True) for x in PRINTERS]}


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1400, 'height': 850}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    host = lambda m: ev("m=>PlaybackApp.onHostMessage(m)", m)
    ev("()=>{ window.__t = performance.now(); PlaybackApp.setPrefs({learn: false}); }")      # (learning between prints would time the plan again)

    def gcode(text, nm, stamp, pid):
        host({'cmd': 'gcode_begin', 'id': 'g' + stamp, 'name': nm, 'size': len(text), 'when': 'now', 'stamp': stamp, 'chunks': 1, 'pid': pid})
        host({'cmd': 'gcode_chunk', 'id': 'g' + stamp, 'i': 0, 'data': text}); host({'cmd': 'gcode_end', 'id': 'g' + stamp}); pg.wait_for_timeout(1200)

    def pick(pid):
        ev("v=>{const s=document.getElementById('prnSel'); s.value=v; s.dispatchEvent(new Event('change'))}", pid); host(settings(pid)); pg.wait_for_timeout(900)

    host(settings('p1')); pg.wait_for_timeout(200); gcode(A1, 'A1 print', 'k111', 'p1')
    lay = ev("()=>PlaybackApp.job.layers.map(l=>[l.t0,l.t1])"); so = 1 if ev("()=>!!PlaybackApp.job.layers[0].start") else 0; nl = len(lay) - so

    def status(pid, t, task=None):                       # printer `pid` is at plan time t of its print
        layer = max([1] + [n for n in range(1, nl + 1) if lay[n - 1 + so][0] <= t])
        host(dict(cmd='live_status', link='online', state='running', layer=layer, total=nl, percent=-1, remaining_min=3, job='print ' + pid, task=task or '7' + pid[1], stage=0, error=0,
                  error_text='', hms=[], fault='', speed_pct=100, speed_name='Standard', speed_level=2, speed_mag=100, nozzle=220, nozzle_target=220, bed=60, bed_target=60, line=-1))

    def prints(pid, t, secs, step=1.5):                  # it prints for `secs`, saying so every `step` seconds; returns where it is then
        for _ in range(int(secs / step)):
            ev("s=>window.__run(s)", step); t += step * PACE; status(pid, t)
        return t

    def found(pid):                                      # the plugin's answer: the print on screen is the printer's
        host({'cmd': 'live_pick_result', 'found': True, 'same': True, 'stamp': ev("()=>PlaybackApp._loadedStamp()"), 'name': 'x', 'layers': nl}); pg.wait_for_timeout(100)

    card = lambda: ev("()=>({learn: document.getElementById('rLearn').textContent, err: document.getElementById('rErr').textContent, trace: document.getElementById('rPoly').getAttribute('points').split(' ').length,"
                      " k: PlaybackApp.live.trk.k, made: PlaybackApp.live.trk.anchorsMade, errs: PlaybackApp.live.errs.map(e=>e.err), mult: PlaybackApp.live.mult.length})")

    ev("()=>PlaybackApp.liveSet(true)"); T0 = lay[so + 1][0]
    status('p1', T0); found('p1')
    assert lay[-1][1] > T0 + 250, ('a print long enough for all this', lay[-1], T0)
    t1 = prints('p1', T0, 90); a = card()
    assert a['k'] > 1.04 and a['made'] >= 4 and len(a['errs']) >= 3 and a['trace'] > 10 and a['learn'] == '\u00d7' + format(a['k'], '.3f') and a['err'] != '\u2013', ('the A1\'s pace was learned', a)

    # ---- to the X2D: its own card, from nothing, and it does not touch the A1's
    t_left = ev("()=>PlaybackApp.time")
    pick('p2'); gcode(GCODE, 'X2D print', 'k222', 'p2'); status('p2', T0); found('p2'); x = card()
    assert x['k'] == 1 and x['errs'] == [] and x['mult'] <= 2, ('the X2D starts from nothing: what the A1 does says nothing about it', x)
    t2 = prints('p2', T0, 30); x = card()
    ev("()=>{window.__t += 20000}"); away = 50                     # (30 s of reports and 20 s more)

    # ---- back to the A1: its card as it was left, at once; the clock is where the printer probably is by now
    pick('p1'); at0, slow = ev("()=>[PlaybackApp.time, PlaybackApp.live.trk.slow]")
    assert abs(at0 - (t_left + away * slow)) < 0.5, ('before the printer has said anything: on by the time away, at its pace of the last minutes', t_left, at0, slow)
    status('p1', t1 + away * PACE); found('p1'); c = card(); at = ev("()=>PlaybackApp.time")
    assert abs(c['k'] - a['k']) < 1e-9 and c['made'] == a['made'] and c['learn'] == a['learn'], ('the pace learned is still there', a, c)
    assert c['errs'] == a['errs'] and c['err'] == a['err'] and c['mult'] >= a['mult'] and c['trace'] > 10, ('so are the error and the trace', a, c)
    assert at > t_left + 40, ('the clock moved on with the printer', t_left, at)
    t1 = prints('p1', t1 + away * PACE, 45); d = card()
    new = d['errs'][len(a['errs']):]
    assert len(new) >= 2 and max(abs(e) for e in new) < 8, ('it goes on from there, and the switch is not an error of the replay', new)
    assert d['made'] > c['made'] and 1.04 < d['k'] < PACE + 0.05, ('and goes on learning (leaning on the average of the last minutes until it has seen more)', a['k'], d['k'])
    print('to the other printer and back: pace x%.3f, %d error readings and the trace kept (they started from nothing): ok' % (c['k'], len(c['errs'])))

    # ---- the X2D has kept its own as well
    pick('p2'); status('p2', t2 + 100); found('p2'); y = card()
    assert abs(y['k'] - x['k']) < 1e-9 and y['errs'] == x['errs'], ('each printer its own', x, y)
    print('each printer keeps its own: ok')

    # ---- the A1 was sent another print meanwhile: nothing measured on the old one is used for it
    pick('p1'); gcode(A1 + '\n; again', 'New A1 print', 'k333', 'p1'); status('p1', T0, task='99'); found('p1'); z = card()
    assert z['k'] == 1 and z['errs'] == [] and z['mult'] <= 2, ('another print starts anew', z)
    # ---- Live switched off and on by hand starts anew too, and a printer left with Live off keeps nothing
    prints('p1', T0, 30); ev("()=>PlaybackApp.liveSet(false)"); pick('p2'); pick('p1'); ev("()=>PlaybackApp.liveSet(true)"); status('p1', T0, task='99')
    assert card()['errs'] == [], card()
    print('another print, or Live switched on anew, starts from nothing: ok')
    assert not errs, errs
    b.close()
print('switch speed page: all ok')
