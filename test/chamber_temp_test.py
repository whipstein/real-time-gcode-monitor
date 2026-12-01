"""The chamber's temperature on the printer card. The X2D (and the H2 series) send it in a "device" block, packed in one number (the low 16 bits
the reading, the high 16 its target), and only when it changes: a later message whose "device" block lacks it must not lose it. The X1 sends
chamber_temper; the A1 and P1 have no sensor (a number they send is not shown). The card has the row for every printer. Run after `python3 build.py`;
the page part needs playwright and bambu.gcode."""
import sys, os, json, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_chamber_')
shutil.copy(os.path.join(here, '..', 'dist', DIST), work)
spec = importlib.util.spec_from_file_location('t_chamber', os.path.join(work, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

def feed(serial):
    return mod.LiveFeed({'host': '127.0.0.1', 'serial': serial, 'code': '12345678'}, lambda m: None)

# the X2D: the device block, packed
x = feed('20P00A000000281')
x.absorb({'gcode_state': 'RUNNING', 'bed_temper': 85, 'device': {'ctc': {'info': {'temp': (55 << 16) | 38}, 'state': 1}, 'bed': {'info': {'temp': 85}}}})
st = x.status()
assert (st['chamber'], st['chamber_target']) == (38.0, 55.0), st
x.absorb({'device': {'bed': {'info': {'temp': 86}}}})                 # a delta without the chamber: it is kept
x.absorb({'device': 'garbage'}); x.absorb({'device': {'ctc': {'info': {'temp': 'x'}}}})
st = x.status(); assert (st['chamber'], st['chamber_target']) == (38.0, 55.0), st
x.absorb({'device': {'ctc': {'info': {'temp': 41}}}})                  # no target (the heater off)
st = x.status(); assert (st['chamber'], st['chamber_target']) == (41.0, 0.0), st
json.dumps(st)
print('X2D: the chamber from its device block, kept across deltas: ok')
# the X1: chamber_temper
x1 = feed('00M00A000000001'); x1.absorb({'chamber_temper': 33.46})
st = x1.status(); assert st['chamber'] == 33.5 and st['chamber_target'] is None, st
# the A1 and P1: no sensor, whatever they send
for serial in ('03900A000000001', '01S00A000000001'):
    a = feed(serial); a.absorb({'chamber_temper': 5, 'bed_temper': 60})
    st = a.status(); assert st['chamber'] is None and st['chamber_target'] is None, (serial, st)
print('X1 from chamber_temper; A1 / P1: none: ok')

# over the wire: the feed reads the device block from the printer's messages
import queue
sys.path.insert(0, here)
from mqtt_stub import Broker, wait_for, SERIAL, CODE
br = Broker(); q = queue.Queue()
f = mod.LiveFeed({'host': '127.0.0.1', 'serial': SERIAL, 'code': CODE}, q.put, tls=False, port=br.port); f.start()
wait_for(q, lambda m: m.get('link') == 'online')
import time; time.sleep(0.2)
br.push({'print': {'gcode_state': 'RUNNING', 'device': {'ctc': {'info': {'temp': (60 << 16) | 45}}}}})
wait_for(q, lambda m: m.get('chamber') == 45.0 and m.get('chamber_target') == 60.0)
br.push({'print': {'device': {'bed': {'info': {'temp': 90}}}, 'bed_temper': 90}})
m = wait_for(q, lambda m: m.get('bed') == 90.0)
assert m['chamber'] == 45.0, m
f.stop(); br.close()
print('from the printer\'s messages, kept when a later one lacks it: ok')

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
    base = dict(x.status(), cmd='live_status', link='online', state='running', layer=2, total=5, percent=10, remaining_min=3, chamber=38.0, chamber_target=55.0)
    cell = lambda: ev("()=>{const c=document.getElementById('pChamber'); return [document.getElementById('prn').hidden, c.textContent, c.title, c.classList.contains('heat')]}")
    rows = lambda: ev("()=>document.querySelectorAll('#prn table tr').length")
    ev("s=>PlaybackApp.onHostMessage(s)", base); pg.wait_for_timeout(200)
    hidden, text, title, heat = cell(); n_rows = rows()
    assert not hidden and text == '38 / 55 °C' and 'heating to 55' in title and heat, (hidden, text, title, heat)
    ev("s=>PlaybackApp.onHostMessage(s)", dict(base, chamber=54.0)); pg.wait_for_timeout(200)
    assert cell()[1] == '54 / 55 °C' and not cell()[3], cell()
    ev("s=>PlaybackApp.onHostMessage(s)", dict(base, chamber=None, chamber_target=None)); pg.wait_for_timeout(200)
    hidden, text, title, heat = cell()
    assert text == '–' and 'no chamber temperature' in title and rows() == n_rows, (text, title, 'the card keeps its rows')
    assert not errs, errs
    b.close()
print('the card: chamber row with its target, a dash without a sensor, the same rows: ok')
print('OK')
