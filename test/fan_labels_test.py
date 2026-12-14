"""The X2D's fans by the names its own screen gives them: Part, Left, Right and Exhaust, and in its heating mode the left one heats the chamber's
air and the right one is the filter fan. Its air duct mode and its right fan's speed come in the "device" block (kept across messages that lack
them). Other printers keep Part / Aux / Chamber. Run after `python3 build.py`; the page part needs playwright and bambu.gcode."""
import sys, os, json, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_fans_')
shutil.copy(os.path.join(here, '..', 'dist', DIST), work)
spec = importlib.util.spec_from_file_location('t_fans', os.path.join(work, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
feed = lambda serial: mod.LiveFeed({'host': '127.0.0.1', 'serial': serial, 'code': '12345678'}, lambda m: None)

x = feed('20P00A000000281')
x.absorb({'gcode_state': 'RUNNING', 'cooling_fan_speed': '5', 'big_fan1_speed': '15', 'big_fan2_speed': '0',
          'device': {'airduct': {'modeCur': 1, 'parts': [{'id': 16, 'state': 30}, {'id': 160, 'state': 100}]}}})
st = x.status()
assert st['airduct'] == 'heating' and st['fan_right'] == 100, st
assert st['fan_labels'] == {'part': 'Part fan', 'aux': 'Left (heating)', 'chamber': 'Exhaust fan', 'right': 'Right (filter)', 'mode': 'heating'}, st['fan_labels']
x.absorb({'device': {'ctc': {'info': {'temp': 40}}}})                      # a delta without the air duct: kept
st = x.status(); assert st['airduct'] == 'heating' and st['fan_right'] == 100, st
x.absorb({'device': {'airduct': {'modeCur': 0, 'parts': [{'id': 160, 'state': 40}]}}})
st = x.status()
assert st['airduct'] == 'cooling' and st['fan_right'] == 40 and st['fan_labels']['aux'] == 'Left aux fan' and st['fan_labels']['right'] == 'Right aux fan', st
x.absorb({'device': {'airduct': {'modeCur': 'x', 'parts': [{'id': 160, 'state': 300}, 'junk']}}})
st = x.status(); assert st['airduct'] == 'cooling' and st['fan_right'] == 40, 'nonsense is ignored'
json.dumps(st)
a1 = feed('03900A000000001'); a1.absorb({'cooling_fan_speed': '15'})
st = a1.status()
assert st['airduct'] is None and st['fan_right'] is None and (st['fan_labels']['aux'], st['fan_labels']['chamber']) == ('Aux fan', 'Chamber fan'), st
print('plugin: the X2D\'s fan names follow its air duct mode; the right fan read; others as before: ok')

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
    card = lambda: ev("""()=>[...document.querySelectorAll('#prn table tr')].filter(r=>!r.hidden).map(r=>r.cells[0].textContent+'='+r.cells[1].textContent)""")
    send = lambda st: (ev("s=>PlaybackApp.onHostMessage(s)", dict(st, cmd='live_status', link='online', state='running', layer=2, total=5, percent=10, remaining_min=3)), pg.wait_for_timeout(200))
    xs = x.status()
    send(dict(xs, **{'fan_labels': mod.fan_labels('20P00A000000281', 'heating'), 'airduct': 'heating', 'fan_part': 33, 'fan_aux': 100, 'fan_chamber': 0, 'fan_right': 100}))
    rows = card()
    assert rows[4:8] == ['Part fan=33%', 'Left (heating)=100%', 'Right (filter)=100%', 'Exhaust fan=0%'], rows
    tip = ev("()=>document.getElementById('pFanRightL').title + ' | ' + document.getElementById('pFanRight').title")
    assert 'heating mode' in tip, tip
    send(dict(xs, **{'fan_labels': mod.fan_labels('20P00A000000281', 'cooling'), 'airduct': 'cooling', 'fan_part': 33, 'fan_aux': 60, 'fan_chamber': 20, 'fan_right': 40}))
    assert card()[4:8] == ['Part fan=33%', 'Left aux fan=60%', 'Right aux fan=40%', 'Exhaust fan=20%'], card()
    fan_tip = lambda: ev("()=>document.getElementById('pFanPart').title")
    send(dict(xs, fan_part=10, fan_part_raw='26', fan_scale=255)); assert card()[4] == 'Part fan=10%' and '(the printer sent 26 of 255)' in fan_tip(), fan_tip()
    send(dict(xs, fan_part=7, fan_part_raw='1', fan_scale=15)); assert '(the printer sent 1 of 15)' in fan_tip(), fan_tip()
    st = a1.status(); n_x2d = len(card())
    send(dict(st, fan_part=100))
    rows = card()
    assert rows[4:8] == ['Part fan=100%', 'Aux fan=\u2013', '2nd aux fan=\u2013', 'Chamber fan=\u2013'] and len(rows) == n_x2d, rows
    tip = ev("()=>document.getElementById('pFanRight').title")
    assert 'no 2nd aux fan' in tip, tip
    assert not errs, errs
    b.close()
print('card: Part / Left / Right / Exhaust for the X2D by its mode; Part / Aux / Chamber for the A1: ok')
print('OK')
