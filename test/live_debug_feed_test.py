"""The plugin's part of the Live debug recording: with it on, each status posted to the page carries what the messages from the printer held and
when they arrived (the page keeps it in its recording); off, nothing extra. The page switches it with live_start (debug) and live_debug. Debug files
(.gz, .jsonl, .json) can be saved through the plugin like the exports. No browser needed; run after `python3 build.py`."""
import sys, os, json, time, queue, base64, importlib.util, tempfile, shutil, threading
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mock'))
import orca
here = os.path.dirname(os.path.abspath(__file__))
work = tempfile.mkdtemp(prefix='orca_dbg_'); pdir = os.path.join(work, 'orca_plugins', 'playback'); os.makedirs(pdir)
DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
shutil.copy(os.path.join(here, '..', 'dist', DIST), pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._pkg().register_capabilities(); PageCls = orca._registered[0]
from mqtt_stub import Broker, wait_for, SERIAL, CODE   # noqa: E402
cfg = lambda port: {'host': '127.0.0.1', 'serial': SERIAL, 'code': CODE}

# ---- 1. the feed: off, no extras; on, each post carries the messages since the last one
b = Broker(); q = queue.Queue()
feed = mod.LiveFeed(cfg(b.port), q.put, tls=False, port=b.port); feed.start()
wait_for(q, lambda m: m.get('link') == 'online')
b.push({'print': {'gcode_state': 'RUNNING', 'layer_num': 3, 'total_layer_num': 50, 'mc_percent': 7}})
m = wait_for(q, lambda m: m.get('layer') == 3); assert 'dbg' not in m, ('nothing extra while the page is not recording', m.keys())
feed.debug = True
t0 = time.time()
b.push({'print': {'layer_num': 4, 'mc_percent': 8, 'mc_print_line_number': '5821', 'subtask_name': 'cube', 'gcode_file_prepare_percent': '100'}})
m = wait_for(q, lambda m: m.get('layer') == 4)
assert isinstance(m.get('dbg'), list) and len(m['dbg']) == 1, m.get('dbg')
d = m['dbg'][0]
assert t0 - 0.5 <= d['t'] <= time.time() + 0.5 and abs(d['t'] - round(d['t'], 3)) < 1e-9, ('when it arrived, in epoch seconds', d['t'])
assert d['k'] == {'layer_num': 4, 'mc_percent': 8, 'mc_print_line_number': '5821', 'subtask_name': 'cube', 'gcode_file_prepare_percent': '100'}, ('what it held, as the printer sent it', d['k'])
assert 'x' not in d, d
print('raw notes ride along with the post: ok')
b.push({'print': {'ams': {'ams': [{'id': '0', 'tray': []}]}, 'hms': [{'attr': 1, 'code': 2}], 'wifi_signal': '-45dBm', 'cooling_fan_speed': '15', 'xcam': {'a': 1}, 'sequence_id': '2001', 'long': 'x' * 200, 'lst': [1, 2, 3], 'big': list(range(20))}})
m = wait_for(q, lambda m: m.get('dbg') and any('ams' in e.get('x', []) for e in m['dbg']))
e = [e for e in m['dbg'] if 'ams' in e.get('x', [])][0]
assert set(e['x']) == {'ams', 'hms', 'xcam', 'big', 'sequence_id'} and 'sequence_id' not in e['k'], ('the big ones and the useless ones by name only', e['x'])
assert e['k']['wifi_signal'] == '-45dBm' and e['k']['cooling_fan_speed'] == '15' and e['k']['lst'] == [1, 2, 3] and e['k']['long'] == 'x' * 60, e['k']
print('big values are named, not copied; long strings cut: ok')
# a burst of messages between two posts: all of them, in order, each with its own time
b.push({'print': {'layer_num': 5}}); b.push({'print': {'layer_num': 6}}); b.push({'print': {'layer_num': 7}})
seen = []
t_end = time.time() + 4
while time.time() < t_end and not any(7 in [x['k'].get('layer_num') for x in seen] for _ in [0]):
    try:
        m = q.get(timeout=0.5)
    except queue.Empty:
        continue
    seen += m.get('dbg') or []
layers = [x['k'].get('layer_num') for x in seen if 'layer_num' in x['k']]
assert layers == [5, 6, 7] and [x['t'] for x in seen] == sorted(x['t'] for x in seen), ('every message, in order', layers)
# heartbeats carry nothing new
time.sleep(2.6); hb = []
while not q.empty(): hb.append(q.get())
assert hb and all(not m.get('dbg') for m in hb), ('a heartbeat holds no messages', [m.get('dbg') for m in hb])
# a long silence in the status (many messages that change nothing the page shows): the newest 400 are kept
feed.debug = True
time.sleep(2.5)
while not q.empty(): q.get()
for i in range(450): b.push({'print': {'wifi_signal': str(-30 - i) + 'dBm'}})
many = []
t_end = time.time() + 6
while time.time() < t_end and len(many) < 400:
    try:
        m = q.get(timeout=0.5)
    except queue.Empty:
        continue
    many += m.get('dbg') or []
assert len(many) == 400 and many[0]['k']['wifi_signal'] == '-80dBm' and many[-1]['k']['wifi_signal'] == '-479dBm', ('the newest 400 of 450', len(many), many[0]['k'], many[-1]['k'])
feed.debug = False
b.push({'print': {'layer_num': 8}})
m = wait_for(q, lambda m: m.get('layer') == 8); assert 'dbg' not in m, 'off again: nothing extra'
feed.stop(); feed.join(3); b.close()
print('bursts, heartbeats and switching off: ok')

# ---- 2. the tab switches it: live_start carries it, live_debug changes it while running
page = PageCls(); posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
b = Broker(); Real = mod.LiveFeed
mod.LiveFeed = lambda c, post: Real(c, post, tls=False, port=b.port)
page.save_config_part('live', {'host': '127.0.0.1', 'serial': SERIAL, 'code': CODE})
page.on_message({'cmd': 'live_start'}); wait_for(posts, lambda m: m.get('link') == 'online')
assert page.feed.debug is False, 'not recording unless asked'
page.on_message({'cmd': 'live_debug', 'on': True}); assert page.feed.debug is True
b.push({'print': {'layer_num': 12}})
m = wait_for(posts, lambda m: m.get('layer') == 12); assert m.get('dbg') and m['dbg'][0]['k']['layer_num'] == 12, m
page.on_message({'cmd': 'live_debug', 'on': False}); assert page.feed.debug is False
page.on_message({'cmd': 'live_start', 'debug': True}); wait_for(posts, lambda m: m.get('link') == 'online')
assert page.feed.debug is True, 'a restarted feed (the tab came back) records again when asked to'
page.on_message({'cmd': 'live_start', 'debug': False}); wait_for(posts, lambda m: m.get('link') == 'online'); assert page.feed.debug is False
page.on_message({'cmd': 'live_debug', 'on': True}); page.on_message({'cmd': 'live_stop'}); page.on_message({'cmd': 'live_debug', 'on': True})     # nothing running: nothing to switch, and no error
page.on_unload(); time.sleep(0.5); mod.LiveFeed = Real; b.close()
print('the tab switches it with live_start and live_debug: ok')

# ---- 3. the files: .gz, .jsonl and .json are saved like the exports, other kinds are still refused
out = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = out.put
page = PageCls()
def send_file(sid, name, data, chunk=1000):
    parts = [data[i:i + chunk] for i in range(0, len(data), chunk)] or [b'']
    page.on_message({'cmd': 'save_begin', 'id': sid, 'name': name, 'size': len(data), 'chunks': len(parts)})
    for i, p in enumerate(parts): page.on_message({'cmd': 'save_chunk', 'id': sid, 'i': i, 'data': base64.b64encode(p).decode()})
    page.on_message({'cmd': 'save_end', 'id': sid})
    msgs = []
    while not out.empty(): msgs.append(json.loads(out.get()))
    return [m for m in msgs if m.get('cmd') == 'saved']
data = os.urandom(4000)
for name in ('rgp-debug-Cyl-20261103-101500.jsonl.gz', 'rgp-debug-x.jsonl', 'rgp-debug-x.json'):
    r = send_file('s' + name[-4:], name, data)
    assert r and r[-1]['ok'] and open(r[-1]['path'], 'rb').read() == data and os.path.basename(r[-1]['path']) == name and os.path.dirname(r[-1]['path']).endswith('exports'), (name, r)
r = send_file('z', 'evil.sh', b'x'); assert not r[-1]['ok'], 'other kinds are still refused'
print('debug files are saved through the plugin like the exports: ok')
shutil.rmtree(work, ignore_errors=True)
print('live debug feed: all ok')
