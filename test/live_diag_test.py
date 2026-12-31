"""Diagnostics capability of the local build, against a fake `orca.host` and the stub broker:
what it reports, that secrets and serial numbers never leave it in clear, the live event list and the link test.
Run after `python3 build.py --local` (it loads dist/orca_playback_local.py)."""
import sys, os, json, types, time, queue, importlib.util, tempfile, shutil, threading
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import Broker, wait_for, SERIAL, CODE

DIST = os.path.join(here, '..', 'dist', 'orca_playback_local.py')
if not os.path.isfile(DIST):
    print('skipped: dist/orca_playback_local.py is not built (python3 build.py --local)'); sys.exit(0)

work = tempfile.mkdtemp(prefix='orca_diag_')
plugdir = os.path.join(work, 'orca_plugins', 'playback_local'); os.makedirs(plugdir)       # <data dir>/orca_plugins/<plugin>
shutil.copy(DIST, plugdir)
os.makedirs(os.path.join(work, 'log'))
with open(os.path.join(work, 'log', 'python_Sun_Nov_01_14_00_00_4242.log'), 'w') as f:
    f.write("noise\n[AUDIT] block path=/x is_write=false\n[AUDIT BLOCKED] plugin=local:playback_local event=socket.connect reason=user declined\n"
            "more noise\n[AUDIT BLOCKED] plugin=local:playback_local event=socket.getaddrinfo reason=user declined\n")
with open(os.path.join(work, 'log', 'python_Sat_Oct_31_09_00_00_1111.log'), 'w') as f:                # an older session's log
    f.write("[AUDIT BLOCKED] plugin=local:old event=open reason=old\n")
os.utime(os.path.join(work, 'log', 'python_Sat_Oct_31_09_00_00_1111.log'), (1, 1))
with open(os.path.join(plugdir, '.install_state.json'), 'w') as f:
    json.dump({'permissions': {'network_socket': ["('192.168.1.50', 8883)"], 'threading': ['thread'], 'fs_read': []}}, f)
spec = importlib.util.spec_from_file_location('orca_playback_local', os.path.join(plugdir, 'orca_playback_local.py'))
mod = importlib.util.module_from_spec(spec)

# ---------------------------------------------------------------- a fake OrcaSlicer host
SECRET_KEY, SECRET_PW = 'SECRET-KEY-123', 'hunter2hunter2'
VALUES = {'print_host': '192.168.1.50', 'printhost_apikey': SECRET_KEY, 'printhost_password': SECRET_PW, 'printhost_user': 'bblp',
          'host_type': 'octoprint', 'printer_agent': 'bbl', 'printer_model': 'N2S', 'printer_serial': SERIAL,
          'support_material': '1', 'bed_shape': '0x0,256x0', 'machine_start_gcode': 'G28'}


class FakePreset:
    name = 'Bambu Lab A1 0.4 nozzle'; alias = ''; is_system = False; is_external = False; is_default = False
    file = '/Users/someone/Library/Application Support/OrcaSlicer/user/default/machine/A1.json'; bundle_id = ''
    def is_user(self): return True
    def is_from_bundle(self): return False
    def config_keys(self): return list(VALUES)
    def config_value(self, k): return VALUES.get(k)


class FakeCollection:
    def size(self): return 7
    def selected_preset_name(self): return FakePreset.name


class FakeBundle:
    printers = FakeCollection()
    def current_printer_preset(self): return FakePreset()
    def full_config_keys(self): return list(VALUES) + ['filament_type']
    def full_config_value(self, k): return VALUES.get(k, 'PLA' if k == 'filament_type' else None)


class FakeWin:
    def __init__(self): self.posts = queue.Queue(); self.alive = True
    def post(self, p): self.posts.put(p)
    def is_open(self): return self.alive
    def close(self): self.alive = False


storage = os.path.join(work, 'storage'); os.makedirs(storage)
created = []
def create_window(html, title, on_message, on_close):
    w = FakeWin(); w.html, w.title, w.on_message, w.on_close = html, title, on_message, on_close; created.append(w); return w
orca.host = types.SimpleNamespace(
    model=lambda: types.SimpleNamespace(objects=lambda: [1, 2]), plater=lambda: object(), preset_bundle=lambda: FakeBundle(),
    app_language=lambda: 'en_US', plugin=types.SimpleNamespace(storage=lambda: storage),
    ui=types.SimpleNamespace(create_window=create_window))
orca.printer_agent = types.SimpleNamespace(PrinterAgentBase=object)

spec.loader.exec_module(mod)
orca._registered[:] = []
orca._pkg().register_capabilities()
names = [c().get_name() for c in orca._registered]
assert names == ['G-code Monitor Local', 'Playback Local capture', 'Playback Local diagnostics'], names
print('registered:', names)

diag = next(c for c in orca._registered if c.__name__ == 'PlaybackDiagnostics')()
diag.on_load()
page = next(c for c in orca._registered if c.__name__ == 'PlaybackPage')()       # sets the live page the diagnostics read settings from
orca.pages.PagesPluginCapabilityBase.sender = lambda s: None


def drain(q):
    out = []
    while not q.empty(): out.append(q.get())
    return out


# ---------------------------------------------------------------- run it: window, report, redaction
r = diag.execute()
assert r.status == 'Success' and len(created) == 1, (r.status, r.message)
w = created[0]
assert 'Test the link' in w.html and w.title == 'Playback Local diagnostics'
assert diag.execute().status == 'Success' and len(created) == 1, 'running it again must not open a second window'
drain(w.posts)
w.on_message({'cmd': 'ready'})
posts = drain(w.posts); kinds = [p['type'] for p in posts]
assert kinds == ['init', 'snapshot', 'events', 'probe', 'camera'], kinds
snap = next(p for p in posts if p['type'] == 'snapshot')
text, keys = snap['text'], snap['keys']
print(text)
for must in ('app_language', 'preset_bundle(): ok', "name: 'Bambu Lab A1 0.4 nozzle'", 'print_host', "'192.168.1.50'", 'printhost_user',
             'printer_agent', "'bbl'", f'<set, {len(SECRET_PW)} chars>', f'<set, {len(SECRET_KEY)} chars>', 'printer_serial',
             'physical printers: no such attribute', '2 object(s) on the plate', 'UI language: en_US'):
    assert must in text, f'missing in the report: {must!r}'
conn = text.split('== Connection-looking keys')[1].split('== Probes')[0]
assert 'support_material' not in conn and 'bed_shape' not in conn and 'machine_start_gcode' not in conn, 'a key was taken for a connection setting'
assert 'print_host' in conn and 'printer_agent' in conn and 'printhost_apikey' in conn
assert snap['keycount'] == len(VALUES) and 'support_material' in keys and 'filament_type' not in keys, 'all preset keys, names only'
blob = json.dumps(posts) + open(diag.path, encoding='utf-8').read()
assert SECRET_KEY not in blob and SECRET_PW not in blob, 'a secret leaked into the report'
assert os.path.basename(FakePreset.file) not in text and '/Users/someone' not in blob, 'no file paths from the user\'s machine'
assert "grants network_socket: [\"('192.168.1.50', 8883)\"]" in text.replace("'", "'") or "192.168.1.50', 8883" in text, text
assert 'grants threading' in text and 'grants fs_read: (none)' in text, text
assert '== Saved slices' in text and 'saved slices: 0' in text, text
assert 'refusals logged in python_Sun_Nov_01_14_00_00_4242.log: 2' in text and 'event=socket.connect' in text and 'event=socket.getaddrinfo' in text, text
assert 'event=open' not in text and 'is_write=false' not in text, 'only the newest log, and only the actual refusals'
print('\nreport content and redaction: ok')

# a missing host API is reported, not fatal
saved_host = orca.host
orca.host = types.SimpleNamespace()
t2, _, _ = mod.diag_snapshot()
assert 'preset_bundle(): unavailable' in t2 and 'model(): unavailable' in t2, t2
orca.host = saved_host
print('missing host API is reported without raising: ok')

# anything the API offers about OrcaSlicer's own settings is listed by name (nothing is read or called)
sect = text.split("== OrcaSlicer's own settings")[1].split('== Host entry points')[0]
assert 'orca.host.plater(): nothing about settings, preferences or the camera' in sect and 'orca.host: ' in sect and 'orca: ' in sect, sect
orca.host = types.SimpleNamespace(plater=lambda: types.SimpleNamespace(app_config=lambda: 'SECRET-NOT-CALLED', get_camera=1, mouse_style=2, unrelated=3), model=saved_host.model)
t3, _, _ = mod.diag_snapshot()
line = next(l for l in t3.splitlines() if l.startswith('orca.host.plater():'))
assert 'app_config' in line and 'get_camera' in line and 'mouse_style' in line and 'unrelated' not in line and 'SECRET-NOT-CALLED' not in t3, line
orca.host = types.SimpleNamespace(plater=lambda: (_ for _ in ()).throw(RuntimeError('no plater')))
t4, _, _ = mod.diag_snapshot()
assert 'orca.host.plater(): unavailable (RuntimeError' in t4, t4
orca.host = saved_host
print('the settings the API offers are listed by name only: ok')

# ---------------------------------------------------------------- events
assert mod._mask(SERIAL) == '01P…0001' and mod._mask('cube') == 'cube' and mod._mask('Bambu Lab A1') == 'Bambu Lab A1'
ctx = types.SimpleNamespace(name=SERIAL, code=orca.LifecycleEvtCode.Ok, msg='', device_id='', job_id='', source='')
diag.on_lifecycle_event(orca.LifecycleEvent.ObjectAdded, ctx)              # counted, not listed
assert not [p for p in drain(w.posts) if 'ObjectAdded' in p.get('text', '') and 'DeviceSelected' in p.get('text', '')]
diag.on_lifecycle_event(orca.LifecycleEvent.DeviceSelected, ctx)
ev = next(p for p in drain(w.posts) if p['type'] == 'events')['text']
assert 'DeviceSelected' in ev and '01P…0001' in ev and SERIAL not in ev, ev
diag.on_lifecycle_event(orca.LifecycleEvent.PrintStateChanged, types.SimpleNamespace(name=SERIAL, code=orca.LifecycleEvtCode.Ok, msg='RUNNING', device_id=SERIAL, job_id='42', source='task_manager'))
ev = next(p for p in drain(w.posts) if p['type'] == 'events')['text']
assert 'PrintStateChanged' in ev and 'msg=RUNNING' in ev and 'job_id=42' in ev and 'device_id=01P…0001' in ev and 'ObjectAdded x1' in ev, ev
for i in range(260):
    diag.on_lifecycle_event(orca.LifecycleEvent.DeviceOnline, ctx)
assert len(mod._EVENTS) <= 200, 'the event buffer is bounded'
diag.on_lifecycle_event(None, None)                                          # a malformed event never raises
print('events recorded, masked and bounded: ok')

# ---------------------------------------------------------------- the link test
b = Broker()
Real = mod.probe_printer
out = Real('127.0.0.1', SERIAL, CODE, tls=False, port=b.port, wait=4)        # nothing pushed yet: connects, no report
assert 'access code was accepted' in out and 'no status report arrived' in out, out

import threading as _t
def push_later():
    while b.client is None or not b.subscribed: time.sleep(0.05)
    time.sleep(0.3)
    b.push({'print': {'gcode_state': 'RUNNING', 'layer_num': 12, 'total_layer_num': 180, 'mc_percent': 6, 'mc_remaining_time': 95, 'mc_print_line_number': '4711', 'subtask_name': 'cube', 'nozzle_temper': 220.1, 'fan_gear': 5944063}})
b.subscribed.clear(); b.client = None
th = _t.Thread(target=push_later, daemon=True); th.start()
out = Real('127.0.0.1', SERIAL, CODE, tls=False, port=b.port, wait=6)
print('\n' + out + '\n')
assert 'first status report' in out and 'layer_num' in out and "12" in out and "'RUNNING'" in out and 'verdict: everything Live reads is there' in out, out
assert CODE not in out
assert "mc_print_line_number '4711'" in out, 'the test link shows whether the printer sends the G-code line it is on'
assert 'fan_gear           5944063 = part 255, aux 178, chamber 90' in out, 'the packed fan number is decoded into its three fans'
bad = Broker(code='99999999')
out = Real('127.0.0.1', SERIAL, CODE, tls=False, port=bad.port, wait=3)
assert 'refused the access code' in out and 'first status report' not in out, out
s = __import__('socket').socket(); s.bind(('127.0.0.1', 0)); dead = s.getsockname()[1]; s.close()
out = Real('127.0.0.1', SERIAL, CODE, tls=False, port=dead, wait=3)
assert 'failed:' in out, out
print('link test: success, wrong code, nothing listening: ok')
b.close(); bad.close()

# through the window: blank fields use the saved Live settings, bad input is explained, the code never appears
b = Broker()
mod.probe_printer = lambda host, serial, code: Real(host, serial, code, tls=False, port=b.port, wait=6)
drain(w.posts)
w.on_message({'cmd': 'probe', 'host': '', 'serial': '', 'code': ''})
assert 'Cannot test yet' in next(p for p in drain(w.posts) if p['type'] == 'probe')['text']
w.on_message({'cmd': 'probe', 'host': 'not a host!', 'serial': 'x', 'code': ''})
assert 'valid printer address' in next(p for p in drain(w.posts) if p['type'] == 'probe')['text']
page.save_config_part('live', {'host': '127.0.0.1', 'serial': SERIAL, 'code': CODE})
w.on_message({'cmd': 'ready'})
init = next(p for p in drain(w.posts) if p['type'] == 'init')
assert init['host'] == '127.0.0.1' and init['serial'] == '01P…0001' and init['has_code'] is True and CODE not in json.dumps(init)
def push2():
    while b.client is None or not b.subscribed: time.sleep(0.05)
    time.sleep(0.3); b.push({'print': {'gcode_state': 'PAUSE', 'layer_num': 3, 'total_layer_num': 50, 'mc_percent': 2}})
_t.Thread(target=push2, daemon=True).start()
w.on_message({'cmd': 'probe', 'host': '', 'serial': '', 'code': ''})
first = w.posts.get(timeout=3); assert first['type'] == 'probe' and first['busy'] is True
done = wait_for(w.posts, lambda m: m.get('type') == 'probe' and not m.get('busy'), timeout=12)
assert "'PAUSE'" in done['text'] and 'layer_num' in done['text'] and CODE not in done['text'], done['text']
assert 'layer_num' in open(diag.path, encoding='utf-8').read(), 'the saved report includes the link test'
print('link test through the window, with saved settings: ok')
b.close()

# the camera test through the window
from camera_stub import CameraStub, jpeg
camstub = CameraStub(); RealCam = mod.probe_camera
mod.probe_camera = lambda host, code: RealCam(host, code, tls=False, port=camstub.port, wait=5)
def pump_cam():
    camstub.wait_client(); camstub.send(jpeg(1280, 720, filler=3000)); time.sleep(0.3); camstub.send(jpeg(1280, 720, filler=3000))
threading.Thread(target=pump_cam, daemon=True).start()
drain(w.posts)
w.on_message({'cmd': 'probe_camera', 'host': 'not a host!', 'serial': '', 'code': 'x'})
assert 'Cannot test yet' in next(p for p in drain(w.posts) if p['type'] == 'camera')['text']
w.on_message({'cmd': 'probe_camera', 'host': '', 'serial': '', 'code': ''})              # the saved Live settings (address and code)
first = w.posts.get(timeout=3); assert first['type'] == 'camera' and first['busy'] is True
done = wait_for(w.posts, lambda m: m.get('type') == 'camera' and not m.get('busy'), timeout=12)
assert 'verdict: the camera works' in done['text'] and '1280x720' in done['text'] and CODE not in done['text'], done['text']
saved_report = open(diag.path, encoding='utf-8').read()
assert '== Camera test' in saved_report and 'verdict: the camera works' in saved_report and CODE not in saved_report
assert 'id="camTest"' in w.html and 'Camera test' in w.html
mod.probe_camera = RealCam; camstub.close()
print('camera test through the window: ok')

# closing the window, and unloading
w.on_close(); assert diag.win is None
diag.on_unload(); assert mod._DIAG['cap'] is None
print('live diagnostics: all ok')
