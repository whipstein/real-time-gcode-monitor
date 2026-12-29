"""Limits on the camera, for the printer's network (Matt, 28 Dec: twice in two days the X2D's network locked up for OrcaSlicer, Home
Assistant and the plugin alike, while a window streamed its video camera all print long).
1. The plugin: a camera stream that keeps dropping is tried less and less often, and after RETRY_SLOW_AFTER drops in a row every
   RETRY_SLOW_S; one that ran steadily for CAMERA_STEADY_S and then broke is reconnected quickly.
2. The page: a video camera (rtsp) stops a few seconds after the window stops being the one in use, and comes back with the focus; it
   stops after a while unless the camera box is used, with a button to keep watching; a camera that sends pictures (jpeg) is not limited;
   nor is one the plugin stopped because the printer is not printing.
Browser test for part 2; run after `python3 build.py`."""
import sys, os, json, types, time, tempfile, shutil, importlib.util
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca  # noqa: F401  (the stand-in for OrcaSlicer's module, which the plugin imports)

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_camlim_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('t_camlim', os.path.join(plugdir, DIST))
P = importlib.util.module_from_spec(spec); spec.loader.exec_module(P)

# ---- 1. the plugin's reconnects
clock = {'t': 1000.0}
P.time = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith('_')})
P.time.time = lambda: clock['t']


class Ev:
    def __init__(self, n): self.delays, self.n = [], n
    def is_set(self): return len(self.delays) >= self.n
    def wait(self, d): self.delays.append(round(d, 2)); clock['t'] += d
    def set(self): pass


plan = ['short'] * 13 + ['steady', 'short']
def session():
    kind = plan.pop(0)
    clock['t'] += P.CAMERA_STEADY_S + 1 if kind == 'steady' else 3.0
    raise OSError('the camera closed the connection')

posts = []
cam = P.CameraFeed({'host': 'h', 'code': 'c', 'serial': '20PTEST'}, posts.append, hub=None)
cam.stop_event = Ev(15); cam.session = session
cam.run()
d = cam.stop_event.delays
assert d[0] == cam.RETRY_START and d[6:10] == [30.0] * 4, d
assert max(d[10:13]) == P.RETRY_SLOW_S and d[12] == P.RETRY_SLOW_S, ('after %d drops in a row: every %d s' % (P.RETRY_SLOW_AFTER, P.RETRY_SLOW_S), d)
assert d[13] == cam.RETRY_START, ('a stream that ran steadily, then broke: reconnected quickly', d)
assert d[14] > cam.RETRY_START and d[14] < 30, d
print('camera reconnects: slower and slower, every %d s after %d drops, quick again after a steady stream: ok' % (P.RETRY_SLOW_S, P.RETRY_SLOW_AFTER))

# ---- 2. the page
from playwright.sync_api import sync_playwright

html = open(os.path.join(here, '..', 'dist', 'playback.html')).read()
INIT = "window.orca = {postMessage: d => window.__toPy(JSON.stringify(d)), onMessage: () => {}}; window.__focus = true; document.hasFocus = () => window.__focus;"
GCODE = open(os.path.join(here, 'bambu.gcode')).read()

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1200, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    sent = []; pg.expose_function('__toPy', lambda s: sent.append(json.loads(s)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    post = lambda m: (pg.evaluate("m=>PlaybackApp.onHostMessage(m)", m), pg.wait_for_timeout(80))
    cmds = lambda n: [m['cmd'] for m in sent[n:] if m['cmd'].startswith('camera_')]
    msg = lambda: ev("()=>document.getElementById('pipMsg').textContent")
    focus = lambda on: ev("on=>{window.__focus=on; window.dispatchEvent(new Event(on ? 'focus' : 'blur'));}", on)
    ev("t=>PlaybackApp.loadText(t,{name:'b'})", GCODE); pg.wait_for_timeout(400)
    post({'cmd': 'live_settings', 'host': '1.2.3.4', 'serial': '20PTEST', 'has_code': True})
    n = len(sent); pg.click('#camBtn'); pg.mouse.move(5, 790); pg.wait_for_timeout(150)
    assert cmds(n) == ['camera_start'], cmds(n)

    # ---- a video camera: stops when another window is in use, back with the focus
    post({'cmd': 'camera_status', 'link': 'online', 'kind': 'rtsp'})
    assert ev("()=>PlaybackApp._pip().kind") == 'rtsp'
    n = len(sent); focus(False); pg.wait_for_timeout(2500)
    assert cmds(n) == [], ('a moment away is not leaving', cmds(n))
    pg.wait_for_timeout(2600)
    assert cmds(n) == ['camera_stop'], cmds(n)
    assert 'paused while you use another window' in msg() and ev("()=>PlaybackApp._pip().held") == 'focus', msg()
    assert not ev("()=>PlaybackApp._cs().reading")
    assert 'camera on (stopped: another window in use), rtsp' in ev("()=>PlaybackApp.reportText()")
    assert not ev("()=>PlaybackApp.away"), 'the window is not away: Live goes on'
    post({'cmd': 'camera_status', 'link': 'online', 'kind': 'rtsp'})          # (one still on its way)
    assert 'paused while' in msg(), msg()
    n = len(sent); focus(True); pg.wait_for_timeout(150)
    assert cmds(n) == ['camera_start'] and ev("()=>PlaybackApp._pip().held") is None, cmds(n)
    assert 'Connecting to the camera' in msg(), msg()
    print('a video camera: paused while another window is in use, back with the focus: ok')

    # ---- not watched: stops after a while; the button starts it again; the pointer over the box keeps it going
    post({'cmd': 'camera_status', 'link': 'online', 'kind': 'rtsp'})
    ev("()=>PlaybackApp._camWatch(2500)")
    n = len(sent); pg.wait_for_timeout(3600)
    assert cmds(n) == ['camera_stop'] and ev("()=>PlaybackApp._pip().held") == 'watch', cmds(n)
    assert 'The camera stopped after' in msg() and ev("()=>document.getElementById('pipWake').textContent") == 'Keep watching', msg()
    n = len(sent); pg.click('#pipWake'); pg.wait_for_timeout(150)
    assert cmds(n) == ['camera_start'] and ev("()=>PlaybackApp._pip().held") is None, cmds(n)
    post({'cmd': 'camera_status', 'link': 'online', 'kind': 'rtsp'})
    box = ev("()=>{const r=document.getElementById('pip').getBoundingClientRect(); return [r.x + r.width/2, r.y + r.height/2];}")
    n = len(sent)
    for i in range(9):
        pg.mouse.move(box[0] + (i % 3) * 5, box[1]); pg.wait_for_timeout(500)
    assert cmds(n) == [], ('the pointer over the camera box: watched', cmds(n))
    pg.mouse.move(5, 790)
    print('not watched: stops after a while, "Keep watching" starts it, the pointer over it keeps it: ok')

    # ---- a camera that sends pictures (A1, P1): not limited
    ev("()=>PlaybackApp._camWatch(300000)")
    post({'cmd': 'camera_status', 'link': 'online', 'kind': 'jpeg'})
    n = len(sent); focus(False); pg.wait_for_timeout(5500)
    assert cmds(n) == [], ('a picture camera goes on', cmds(n))
    focus(True)
    print('a picture camera: not limited: ok')

    # ---- the plugin stopped the camera (the printer is not printing): left as it is, not held on top
    post({'cmd': 'camera_status', 'link': 'online', 'kind': 'rtsp'})
    post({'cmd': 'camera_status', 'link': 'resting'})
    n = len(sent); focus(False); pg.wait_for_timeout(5500)
    assert cmds(n) == [] and 'not printing: the camera is off' in msg(), (cmds(n), msg())
    focus(True); pg.wait_for_timeout(1200)
    assert cmds(n) == [], cmds(n)
    print('resting: left to the plugin: ok')
    assert not errs, errs
    b.close()
shutil.rmtree(work, ignore_errors=True)
print('camera_limits_test: all ok')
