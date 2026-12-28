"""The page while the printer is not printing and Live has let go of it (see rest_feed_test.py): the badge says so and why, the printer
card keeps its last report (no "no data from the printer" after the 9 s a silent feed is given), the camera box says the camera is off
and offers to look now, and a print starting brings Live back as before. Browser test; run after `python3 build.py`."""
from playwright.sync_api import sync_playwright
import json

html = open('../dist/playback.html').read()
INIT = "window.orca = {postMessage: d => window.__toPy(JSON.stringify(d)), onMessage: () => {}}; window.__focus = true; document.hasFocus = () => window.__focus;"
GCODE = open('bambu.gcode').read()
ST = {'cmd': 'live_status', 'state': 'finished', 'layer': 30, 'total': 30, 'percent': 100, 'remaining_min': 0, 'job': 'cube', 'stage': -1,
      'nozzle': 31.0, 'nozzle_target': 0, 'bed': 30.0, 'bed_target': 0}

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1200, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    sent = []; pg.expose_function('__toPy', lambda s: sent.append(json.loads(s)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    post = lambda m: (pg.evaluate("m=>PlaybackApp.onHostMessage(m)", m), pg.wait_for_timeout(80))
    ev("t=>PlaybackApp.loadText(t,{name:'b'})", GCODE); pg.wait_for_timeout(400)
    post({'cmd': 'live_settings', 'host': '1.2.3.4', 'serial': 'ABC123', 'has_code': True})
    pg.click('#camBtn'); pg.mouse.move(5, 790); pg.wait_for_timeout(150)
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(150)
    badge = lambda: ev("()=>({text: document.getElementById('liveBadge').textContent, title: document.getElementById('liveBadge').title || document.getElementById('liveBadge').dataset.tipTitle || ''})")
    card = lambda: ev("()=>!document.getElementById('prn').hidden")

    post(dict(ST, link='online'))
    assert 'print finished' in badge()['text'] and card(), (badge(), card())

    # ---- Live lets go of the printer: the badge says so, and why; the card stays with the last report, past the stale time
    post(dict(ST, link='resting', every=120))
    bd = badge()
    assert bd['text'].startswith('Live · print finished') and 'not connected, looked at every 2 min' in bd['text'], bd
    assert 'not printing, so Live has let go of it' in bd['title'] and 'every 2 min' in bd['title'] and 'sent from OrcaSlicer' in bd['title'], bd
    pg.wait_for_timeout(9600)                       # (longer than the 9 s after which a silent feed is "no data from the printer")
    assert card() and 'no data' not in badge()['text'], ('the last report stands while resting', badge(), card())
    assert 'Live on (resting)' in ev("()=>PlaybackApp.reportText()")
    print('resting: the badge says so and why, the card keeps the last report: ok')

    # ---- the camera: the plugin stopped it; the box says so and offers to look now
    post({'cmd': 'camera_status', 'link': 'resting'})
    msg = ev("()=>document.getElementById('pipMsg').textContent")
    assert 'not printing: the camera is off' in msg and ev("()=>!document.getElementById('pip').hidden"), msg
    assert not ev("()=>PlaybackApp._cs().reading"), 'the stream is not read again'
    n = len(sent); pg.click('#pipWake'); pg.wait_for_timeout(150)
    assert [m['cmd'] for m in sent[n:]] == ['camera_start'], sent[n:]
    assert 'Connecting to the camera' in ev("()=>document.getElementById('pipMsg').textContent")
    print('the camera box: off while resting, "Look now" starts it: ok')

    # ---- a print starts: Live as before
    post(dict(ST, link='online', state='running', layer=1, percent=1, remaining_min=40))
    bd = badge()
    assert 'not connected' not in bd['text'] and 'let go of it' not in bd['title'] and card(), bd
    print('a print starts: Live as before: ok')
    assert not errs, errs
    b.close()
print('rest_page_test: all ok')
