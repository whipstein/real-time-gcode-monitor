"""Following a print live while the printer gets ready (heating, cleaning the nozzle, loading filament, levelling): the clock waits, and the time left is
the printing itself, held still, until layer 1 begins. It starts at the beginning of the setup even when the clock was still at the end of the print
before. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import re
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
G = open('bambu.gcode').read()
INIT = "window.orca = {postMessage: () => {}, onMessage: () => {}};"

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("t=>PlaybackApp.loadText(t,{name:'x'})", G); pg.wait_for_timeout(900)
    n, total, l1 = ev("()=>{ const j = PlaybackApp.job, s = j.layers[0].start ? 1 : 0; return [j.layers.length - s, j.total, j.layers[s].t0]; }")
    assert l1 > 3, ('the file has a start', l1)
    ev("t=>PlaybackApp.seek(t)", total); ev("()=>PlaybackApp.liveSet(true)")
    def say(secs, **kw):                                    # the printer reports once a second or so
        m = dict(dict(cmd='live_status', link='online', state='running', layer=0, total=n, percent=0, remaining_min=9, job='x', task='5', stage=0, stage_text='', speed_pct=100,
                      speed_level=2, speed_name='Standard', line=-1, error=0, hms=[]), **kw)
        for _ in range(secs):
            ev("s=>PlaybackApp.onHostMessage(s)", m); pg.wait_for_timeout(1000)
        return ev("()=>({ t: PlaybackApp.time, big: document.getElementById('hTime').textContent, rem: document.getElementById('hRemain').textContent, tip: document.getElementById('hTimer').title, badge: document.getElementById('liveBadge') ? document.getElementById('liveBadge').textContent : document.body.textContent })")
    def secs(t):
        return sum(int(v) * {'h': 3600, 'm': 60, 's': 1}[u] for v, u in re.findall(r'(\d+)([hms])', t))

    say(1, state='prepare', layer=n, percent=100)
    ev("s=>PlaybackApp.onHostMessage(s)", dict(cmd='live_pick_result', found=True, same=True, stamp='kT', name='x', layers=n))
    a = say(1, state='prepare', layer=n, percent=100)
    assert a['t'] == 0, ('preparing: at the beginning, though the printer still says the last print\'s layer and percent', a['t'])
    b1 = say(2, stage=13, stage_text='Homing the toolhead'); c = say(3, stage=49, stage_text='Heating the chamber'); d = say(2, stage=24, stage_text='Loading filament')
    assert b1['t'] == c['t'] == d['t'] == 0, ('the clock waits through the setup', b1['t'], c['t'], d['t'])
    assert b1['rem'] == c['rem'] == d['rem'] and 'after setup' in c['rem'], ('the time left is held, and says what it is', b1['rem'], c['rem'], d['rem'])
    assert abs(secs(c['rem']) - (total - l1)) <= 1.5, ('it is the printing: from layer 1 to the end', c['rem'], total - l1)
    assert 'getting ready' in c['tip'] and 'Heating the chamber' in c['badge'], (c['tip'], 'the badge names what the printer is doing')
    # the big timer showing the time left is held as well
    ev("()=>document.getElementById('hTimer').click()"); pg.wait_for_timeout(200)
    e = say(2, stage=14, stage_text='Cleaning the nozzle tip'); f = say(2, stage=14, stage_text='Cleaning the nozzle tip')
    assert e['big'] == f['big'] and 'after setup' not in f['rem'], ('the big timer waits too', e['big'], f['big'])
    ev("()=>document.getElementById('hTimer').click()"); pg.wait_for_timeout(200)
    print('while the printer gets ready the clock waits and the time left is held: ok')

    g = say(1, layer=1, percent=-1, stage=0)
    assert l1 <= g['t'] <= l1 + 3 and 'after setup' not in g['rem'] and abs(secs(g['rem']) - secs(c['rem'])) <= 3, ('layer 1: the time left goes on from where it was held', g, c['rem'])
    h = say(3, layer=1, percent=-1, stage=0)
    assert h['t'] > g['t'] + 1.5 and secs(h['rem']) < secs(g['rem']) and 'Click to switch' in h['tip'], ('and counts down', g, h)
    i = say(1, layer=1, percent=-1, stage=14, stage_text='Cleaning the nozzle tip'); j = say(3, layer=1, percent=-1, stage=14, stage_text='Cleaning the nozzle tip')
    assert abs(j['t'] - i['t']) < 0.05, ('in the print, a stage that is not printing holds the clock', i['t'], j['t'])
    k = say(3, layer=1, percent=-1, stage=0); assert k['t'] > j['t'] + 1, ('and it goes on after it', j['t'], k['t'])
    print('layer 1 starts the clock, and a stop for something else in the print holds it: ok')
    assert errs == [], errs
    b.close()
print('setup page: all ok')
