"""A two-nozzle printer's nozzles on the printer card: left and right, each with its temperature and target (the H2 / X2D send them in the
"device" block, packed: low 16 bits the reading, high 16 its target; id 0 is the right nozzle, 1 the left), the one printing in bold (the
block's state: bits 4-7, 15 while it switches). One nozzle: its temperature, and a dash on the second row. And the change card says a nozzle
switch is one. Run after `python3 build.py`; the page part needs playwright."""
import sys, os, json, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_noz_')
shutil.copy(os.path.join(here, '..', 'dist', DIST), work)
spec = importlib.util.spec_from_file_location('t_noz', os.path.join(work, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
feed = lambda serial: mod.LiveFeed({'host': '127.0.0.1', 'serial': serial, 'code': '12345678'}, lambda m: None)

x = feed('20P00A000000281')
x.absorb({'nozzle_temper': 250, 'nozzle_target_temper': 250, 'device': {'extruder': {'info': [{'id': 0, 'temp': (220 << 16) | 183}, {'id': 1, 'temp': (250 << 16) | 249}], 'state': (1 << 4) | 2}}})
st = x.status()
assert st['nozzles'] == {'left': [249.0, 250.0], 'right': [183.0, 220.0]} and st['nozzle_active'] == 'left', st
x.absorb({'device': {'extruder': {'state': (15 << 4) | 2}}})                 # switching: the last one stands
assert x.status()['nozzle_active'] == 'left'
x.absorb({'device': {'extruder': {'state': (0 << 4) | 2, 'info': [{'id': 0, 'temp': (220 << 16) | 219}]}}})
st = x.status(); assert st['nozzle_active'] == 'right' and st['nozzles']['right'] == [219.0, 220.0] and st['nozzles']['left'] == [249.0, 250.0], st
x.absorb({'device': {'extruder': {'info': ['junk', {'id': 5, 'temp': 1}, {'id': 1, 'temp': 'x'}], 'state': 'x'}}})
assert x.status()['nozzles']['left'] == [249.0, 250.0]
json.dumps(x.status())
a1 = feed('03900A000000001'); a1.absorb({'nozzle_temper': 220, 'nozzle_target_temper': 220})
st = a1.status(); assert st['nozzles'] is None and st['nozzle_active'] is None and st['nozzle'] == 220.0, st
print('plugin: both nozzles and the one printing; one nozzle as before: ok')

from playwright.sync_api import sync_playwright
html = open(os.path.join(here, '..', 'dist', 'playback.html')).read()
G = open(os.path.join(here, 'bambu.gcode')).read()
INIT = "window.__got=[];window.orca={postMessage:(m)=>window.__got.push(m),onMessage:()=>{}};"
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT); pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("t=>PlaybackApp.loadText(t,{name:'a.gcode'})", G); pg.wait_for_timeout(800)
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    rows = lambda: ev("""()=>[0,1].map(i=>{const r=document.querySelectorAll('#prn table tr')[i]; return [r.cells[0].textContent, r.cells[1].textContent, r.cells[0].classList.contains('act'), r.cells[1].classList.contains('heat'), r.cells[1].title]})""")
    n = lambda: ev("()=>document.querySelectorAll('#prn table tr').length")
    send = lambda st: (ev("s=>PlaybackApp.onHostMessage(s)", dict(st, cmd='live_status', link='online', state='running', layer=2, total=5, percent=10, remaining_min=3)), pg.wait_for_timeout(200))
    x.absorb({'device': {'extruder': {'state': (1 << 4) | 2, 'info': [{'id': 0, 'temp': (220 << 16) | 183}]}}})
    send(x.status()); r = rows(); count = n()
    assert r[0][:4] == ['Left nozzle', '249 / 250 °C', True, False] and 'printing' in r[0][4], r
    assert r[1][:4] == ['Right nozzle', '183 / 220 °C', False, True] and 'idle' in r[1][4], r
    send(a1.status()); r = rows()
    assert r[0][:3] == ['Nozzle', '220 / 220 °C', False] and r[1][1] == '–' and 'one nozzle' in r[1][4] and n() == count, (r, 'the same rows')
    assert not errs, errs
    b.close()
print('card: left and right nozzles, the printing one in bold; one nozzle: a dash on the second row: ok')
print('OK')
