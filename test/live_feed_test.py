"""Live feed: the minimal MQTT client and the status feed, against a stub broker that speaks plain MQTT 3.1.1.
No browser needed. Run after `python3 build.py` (it loads dist/orca_playback.py)."""
import sys, os, json, socket, struct, threading, time, queue, importlib.util, tempfile, shutil
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mock'))
import orca

here = os.path.dirname(os.path.abspath(__file__))
work = tempfile.mkdtemp(prefix='orca_live_')
pdir = os.path.join(work, 'plugin'); os.makedirs(pdir)
DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')      # PLAYBACK_DIST=orca_playback_local.py tests the local build
shutil.copy(os.path.join(here, '..', 'dist', DIST), pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]          # the local build registers a third (diagnostics)

from mqtt_stub import Broker, wait_for, SERIAL, CODE, mqtt_len   # noqa: E402  (shared with live_diag_test.py)

cfg = lambda port: {'host': '127.0.0.1', 'serial': SERIAL, 'code': CODE}

# ---------------------------------------------------------------- 1. status feed
b = Broker(); q = queue.Queue()
feed = mod.LiveFeed(cfg(b.port), q.put, tls=False, port=b.port); feed.RETRY_START = 0.3; feed.start()
m = wait_for(q, lambda m: m.get('link') == 'online')
assert m['state'] == 'unknown' and m['layer'] == -1, m                     # connected, nothing reported yet
time.sleep(0.3)
assert b.subscribed == [f'device/{SERIAL}/report'], b.subscribed
assert b.published and b.published[0] == (f'device/{SERIAL}/request', {'pushing': {'sequence_id': '0', 'command': 'pushall'}}), b.published
print('connect, subscribe, status request: ok')

b.push({'print': {'gcode_state': 'RUNNING', 'layer_num': 3, 'total_layer_num': 50, 'mc_percent': 7,
                  'mc_remaining_time': 12, 'subtask_name': 'cube'}})
m = wait_for(q, lambda m: m.get('state') == 'running')
assert (m['layer'], m['total'], m['percent'], m['remaining_min'], m['job']) == (3, 50, 7, 12, 'cube'), m
assert m['line'] == -1, ('the printer has not said which G-code line it is on', m)
b.push({'print': {'mc_print_line_number': '5821'}})                         # the printer sends it as text
m = wait_for(q, lambda m: m.get('line') == 5821); assert m['layer'] == 3 and m['state'] == 'running', m
b.push({'print': {'mc_print_line_number': 'x'}})
m = wait_for(q, lambda m: m.get('line') == -1); assert m['layer'] == 3, 'an unreadable line number is not a line number'
b.push({'print': {'mc_print_line_number': 5900}})
m = wait_for(q, lambda m: m.get('line') == 5900)
b.push({'print': {'layer_num': 4, 'nozzle_temper': 220.5}})                # a delta keeps the rest
m = wait_for(q, lambda m: m.get('layer') == 4)
assert m['state'] == 'running' and m['total'] == 50 and m['percent'] == 7, m
print('full report and delta merge: ok')

# temperatures, fans and what the printer is doing (nozzle, bed, fans in 16 steps, stage code)
b.push({'print': {'nozzle_temper': 215.37, 'nozzle_target_temper': 220, 'bed_temper': '59.8', 'bed_target_temper': 60.0,
                  'cooling_fan_speed': '15', 'big_fan1_speed': '6', 'big_fan2_speed': '0', 'stg_cur': 7, 'print_error': 0}})
m = wait_for(q, lambda m: m.get('nozzle') == 215.4)
assert (m['nozzle_target'], m['bed'], m['bed_target']) == (220.0, 59.8, 60.0), m
assert (m['fan_part'], m['fan_aux'], m['fan_chamber']) == (100, 40, 0), 'fans are reported in 16 steps: 15 is 100%, 6 is 40%'
assert (m['fan_part_raw'], m['fan_aux_raw'], m['fan_chamber_raw']) == ('15', '6', '0'), 'and the numbers as the printer sent them are kept for the tooltips'
assert m['fan_part'] != m['fan_aux'], 'the part and aux fans come from different fields and are never mixed up'
assert (m['stage'], m['stage_text'], m['error']) == (7, 'Heating the nozzle', 0), m
assert m['state'] == 'running' and m['layer'] == 4, 'the rest of the report is kept'
for code, text in ((0, ''), (255, ''), (-1, ''), (4, 'Changing filament'), (16, 'Paused by the user'), (99, 'stage 99'),
                   (73, 'Build plate alignment detection'), (74, 'Heated bed foreign object detection'), (24, 'Loading filament'),
                   (54, 'Waiting for the heatbed temperature'), (51, 'Printing calibration lines'),
                   (49, 'Heating the chamber'), (39, 'Nozzle offset calibration'), (29, 'Cooling the chamber')):
    b.push({'print': {'stg_cur': code}}); m = wait_for(q, lambda m, c=code: m.get('stage') == c); assert m['stage_text'] == text, (code, m['stage_text'])
b.push({'print': {'print_error': 83886080}}); assert wait_for(q, lambda m: m.get('error') == 83886080)['error'] == 83886080
b.push({'print': {'cooling_fan_speed': '99', 'bed_temper': 'warm'}})
m = wait_for(q, lambda m: m.get('fan_part') == 100 and m.get('bed') is None); assert m['fan_part'] == 100, 'a fan value is kept within 0..100, an unreadable temperature is None'
print('temperatures, fans, stage and error: ok')

# a model's missing fans: the printer still reports them (an A1 copies its part fan into the chamber slot), the status leaves them out
def status_for(serial, report):
    f = mod.LiveFeed({'host': 'x', 'serial': serial, 'code': 'x'}, lambda m: None); f.report = dict(report); return f.status()
assert status_for('039X', {'gcode_state': 'RUNNING', 'task_id': '123', 'subtask_id': '456'})['task'] == '123456', 'the printer\'s own job ids tell one print from another'
assert status_for('039X', {'gcode_state': 'RUNNING', 'task_id': '0', 'subtask_id': ''})['task'] == '' and status_for('039X', {})['task'] == '', 'a LAN print has none'
same = {'gcode_state': 'RUNNING', 'cooling_fan_speed': '15', 'big_fan1_speed': '15', 'big_fan2_speed': '15'}      # all three slots the same
a1, mini, p1s = status_for('039' + '00A000000001', same), status_for('030' + '00A000000001', same), status_for('01P' + '00A000000001', same)
assert (a1['fan_part'], a1['fan_aux'], a1['fan_chamber'], a1['fan_chamber_raw'], a1['fans_absent']) == (100, 100, None, None, ['chamber']), a1
assert (mini['fan_part'], mini['fan_aux'], mini['fan_chamber'], mini['fan_aux_raw'], mini['fans_absent']) == (100, None, None, None, ['aux', 'chamber']), mini
assert (p1s['fan_part'], p1s['fan_aux'], p1s['fan_chamber'], p1s['fans_absent']) == (100, 100, 100, []), 'a printer with all three shows all three'
for odd in ('999' + '00A000000001', '', 'x'):
    s_ = status_for(odd, same); assert (s_['fan_aux'], s_['fan_chamber'], s_['fans_absent']) == (100, 100, []), 'an unknown model shows what it reports: ' + repr(odd)
assert a1['fan_part_raw'] == '15', 'the part fan always shows'
assert mod.NO_FANS == {'030': ('aux', 'chamber'), '039': ('chamber',)}, 'only what is known to be missing is listed'
print('fans a model does not have are left out: ok')

# the exact fan speeds ("fan_gear": a byte each, part, aux and chamber from the lowest up) are used instead of the 16 steps, which round down
fans = lambda s: (s['fan_part'], s['fan_aux'], s['fan_chamber'], s['fan_part_raw'], s['fan_aux_raw'], s['fan_chamber_raw'], s['fan_scale'])
steps = {'cooling_fan_speed': '1', 'big_fan1_speed': '5', 'big_fan2_speed': '10'}
X2D = '20P00A000000001'
assert fans(status_for(X2D, steps)) == (7, 33, 67, '1', '5', '10', 15), 'no exact number: the 16 steps'
assert fans(status_for(X2D, dict(steps, fan_gear=26 | 102 << 8 | 182 << 16))) == (10, 40, 71, '26', '102', '182', 255), 'each fan from its own byte'
for s_byte, step, pct in ((26, '1', 10), (51, '2', 20), (51, '3', 20), (77, '4', 30), (255, '14', 100), (0, '14', 0)):     # as an X2D sent them
    s_ = status_for(X2D, {'cooling_fan_speed': step, 'big_fan1_speed': '0', 'big_fan2_speed': '0', 'fan_gear': s_byte})
    assert s_['fan_part'] == pct, (s_byte, step, s_['fan_part'])
for bad in (None, True, -1, 'x', 12.5):
    assert fans(status_for(X2D, dict(steps, fan_gear=bad))) == (7, 33, 67, '1', '5', '10', 15), 'an unreadable exact number is left alone: ' + repr(bad)
g1 = status_for('03900A000000001', dict(same, fan_gear=0xFFFFFF)); assert (g1['fan_aux'], g1['fan_chamber'], g1['fan_chamber_raw']) == (100, None, None), 'a missing fan stays missing'
f = mod.LiveFeed({'host': 'x', 'serial': '03900A000000001', 'code': 'x'}, lambda m: None)       # an A1 sends only what changed
f.absorb({'cooling_fan_speed': '15', 'fan_gear': 255}); f.absorb({'cooling_fan_speed': '14'}); assert f.status()['fan_part'] == 100, 'the exact speed has not changed'
f.absorb({'fan_gear': 60}); assert f.status()['fan_part'] == 24, 'the exact speed changed, the step not yet'
print('exact fan speeds are used when the printer reports them: ok')

# speed mode, HMS messages and the faults the printer stops at: what the replay's speed and the big error overlay are made from
SER = '01P' + '00A000000001'
for lvl, pct, name in ((1, 50, 'Silent'), (2, 100, 'Standard'), (3, 124, 'Sport'), (4, 166, 'Ludicrous')):
    r_ = status_for(SER, {'spd_lvl': lvl}); assert (r_['speed_level'], r_['speed_mag'], r_['speed_pct'], r_['speed_name']) == (lvl, 0, pct, name), r_
assert status_for(SER, {'spd_lvl': 3, 'spd_mag': 131})['speed_pct'] == 131, 'the printer\'s own percentage wins over the level\'s usual one'
r_ = status_for(SER, {}); assert (r_['speed_pct'], r_['speed_name'], r_['hms'], r_['fault'], r_['error_text']) == (0, '', [], '', ''), 'nothing reported, nothing claimed'
assert status_for(SER, {'spd_lvl': 'junk', 'spd_mag': None})['speed_pct'] == 0, 'an unreadable speed is not a speed'
for stg, text in ((6, 'Filament ran out'), (17, 'The front cover fell'), (20, 'Nozzle temperature fault'), (21, 'Bed temperature fault'), (4, ''), (0, ''), (-1, '')):
    assert status_for(SER, {'stg_cur': stg})['fault'] == text, (stg, text)
assert status_for(SER, {'print_error': 83886080})['error_text'] == '0500-0000', 'the error number in the two groups of four hex digits the printer shows'
assert status_for(SER, {'print_error': 0x0300400C})['error_text'] == '0300-400C'
hms = status_for(SER, {'hms': [{'attr': 0x07002000, 'code': 0x00020001}, {'attr': 0x0C000300, 'code': 0x00010007}, {'attr': 'x'}, 5]})['hms']
assert hms == [{'code': '0700-2000-0002-0001', 'level': 2}, {'code': '0C00-0300-0001-0007', 'level': 1}], hms
assert status_for(SER, {'hms': 'nope'})['hms'] == [] and status_for(SER, {'hms': [{'attr': 1, 'code': 1}] * 20})['hms'].__len__() == 8, 'at most eight, and only a list'
b.push({'print': {'spd_lvl': 4, 'spd_mag': 166, 'hms': [{'attr': 0x07002000, 'code': 0x00020001}], 'print_error': 0x0700200A}})
m = wait_for(q, lambda m: m.get('speed_pct') == 166 and m.get('hms'))
assert (m['speed_name'], m['hms'][0]['code'], m['error_text']) == ('Ludicrous', '0700-2000-0002-0001', '0700-200A'), m
b.push({'print': {'hms': [], 'print_error': 0, 'spd_lvl': 2, 'spd_mag': 100}})
m = wait_for(q, lambda m: m.get('speed_pct') == 100 and not m.get('hms')); assert m['error_text'] == '' and m['hms'] == [], 'an error that clears is gone from the status'
print('speed mode, HMS list, faults and error text: ok')

big = {'print': {'layer_num': 5, 'junk': 'x' * 300000}}                    # a report much bigger than one read
b.push(big, slow=True)
m = wait_for(q, lambda m: m.get('layer') == 5)
print('large report in pieces: ok')

for state, want in (('PAUSE', 'paused'), ('FINISH', 'finished'), ('FAILED', 'failed'), ('IDLE', 'idle'), ('PREPARE', 'prepare')):
    b.push({'print': {'gcode_state': state}}); wait_for(q, lambda m, w=want: m.get('state') == w)
b.push({'print': {'gcode_state': 'SOMETHING_NEW'}}); wait_for(q, lambda m: m.get('state') == 'unknown')
print('state mapping: ok')

t0 = time.time(); got = 0
while time.time() - t0 < 4.6:                                               # nothing changes: heartbeat keeps coming
    try: q.get(timeout=0.2); got += 1
    except queue.Empty: pass
assert got >= 2, f'expected a heartbeat about every 2 s, got {got} messages in 4.6 s'
print('heartbeat: ok')

b.drop()
wait_for(q, lambda m: m.get('link') == 'offline')
m = wait_for(q, lambda m: m.get('link') == 'online')                        # reconnects by itself
assert b.connects >= 2
print('reconnect after a dropped connection: ok')

t0 = time.time(); feed.stop(); feed.join(4)
assert not feed.is_alive() and time.time() - t0 < 3.5, 'stop() must end the thread promptly'
print('stop: ok'); b.close()

# ---------------------------------------------------------------- 2. wrong access code
b = Broker(code='99999999'); q = queue.Queue()
feed = mod.LiveFeed(cfg(b.port), q.put, tls=False, port=b.port); feed.start()
m = wait_for(q, lambda m: m.get('cmd') == 'live_error')
assert m['fatal'] and 'access code' in m['message'], m
feed.join(3); assert not feed.is_alive(), 'a refused access code must not be retried forever'
print('wrong access code is reported once and not retried: ok'); b.close()

# ---------------------------------------------------------------- 3. nothing listening
s = socket.socket(); s.bind(('127.0.0.1', 0)); dead = s.getsockname()[1]; s.close()
q = queue.Queue(); feed = mod.LiveFeed(cfg(dead), q.put, tls=False, port=dead); feed.RETRY_START = 0.3; feed.start()
m = wait_for(q, lambda m: m.get('link') == 'offline'); assert m.get('detail')
feed.stop(); feed.join(3); assert not feed.is_alive()
print('unreachable printer shows as offline: ok')

# ---------------------------------------------------------------- 4. the tab: settings, config, start/stop
page = PageCls(); posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
page.on_message({'cmd': 'live_start'})                                  # nothing saved yet: asks for the settings
m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings')
assert m.get('need') is True and page.feed is None, m
page.on_message({'cmd': 'save_prefs', 'prefs': {'speed': 25}})
page.on_message({'cmd': 'live_settings_save', 'host': 'not a host!', 'serial': SERIAL, 'code': CODE})
assert wait_for(posts, lambda m: m.get('cmd') == 'live_error')
page.on_message({'cmd': 'live_settings_save', 'host': '192.168.1.50', 'serial': 'bad serial', 'code': CODE})
assert wait_for(posts, lambda m: m.get('cmd') == 'live_error')
page.on_message({'cmd': 'live_settings_save', 'host': '192.168.1.50', 'serial': SERIAL, 'code': CODE})
m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings')
assert m['host'] == '192.168.1.50' and m['serial'] == SERIAL and m['has_code'] is True and 'code' not in m, m
page.on_message({'cmd': 'save_prefs', 'prefs': {'speed': 50}})            # saving prefs must keep the printer settings
cfgd = json.loads(page.get_config())
P = lambda: json.loads(page.get_config())['live']['printers']
assert cfgd['prefs']['speed'] == 50 and P()[0]['serial'] == SERIAL and P()[0]['code'] == CODE and cfgd['live']['active'] == 'p1', cfgd
page.on_message({'cmd': 'live_settings_save', 'host': '192.168.1.51', 'serial': SERIAL, 'code': ''})   # blank code keeps the old one
assert P()[0]['code'] == CODE and P()[0]['host'] == '192.168.1.51' and len(P()) == 1
print('settings validation, no access code echoed back, prefs and printer settings coexist: ok')

# ---- several printers: added, named, picked, removed; the one picked is what Live and the camera use; codes stay here
SER2, CODE2 = '0X2D00A0000000Q7', '87654321'
while not posts.empty(): posts.get()
page.on_message({'cmd': 'live_settings_save', 'id': 'new', 'name': 'X2D', 'host': '192.168.1.60', 'serial': SER2, 'code': ''})
assert wait_for(posts, lambda m: m.get('cmd') == 'live_error'), 'a new printer needs its own access code'
page.on_message({'cmd': 'live_settings_save', 'id': 'new', 'name': 'X2D', 'host': '192.168.1.60', 'serial': SER2, 'code': CODE2})
m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings')
assert m['id'] == 'p2' and m['name'] == 'X2D' and m['host'] == '192.168.1.60' and [p['id'] for p in m['printers']] == ['p1', 'p2'], m
assert CODE2 not in json.dumps(m) and CODE not in json.dumps(m) and all('code' not in p for p in m['printers']), 'no access code goes to the tab'
assert mod.active_printer(json.loads(page.get_config())['live'])['code'] == CODE2
page.on_message({'cmd': 'live_settings_save', 'id': 'p1', 'name': 'A1', 'host': '192.168.1.51', 'serial': SERIAL, 'code': ''})      # renaming the first: it is picked
m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings')
assert m['id'] == 'p1' and m['name'] == 'A1' and P()[0]['code'] == CODE and P()[1]['code'] == CODE2, (m, P())
page.on_message({'cmd': 'live_select', 'id': 'p2'}); m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings')
assert m['id'] == 'p2' and m['serial'] == SER2 and mod.active_printer(json.loads(page.get_config())['live'])['host'] == '192.168.1.60'
page.on_message({'cmd': 'live_select', 'id': 'p9'}); m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings'); assert m['id'] == 'p2', 'no such printer: nothing changes'
page.on_message({'cmd': 'live_settings_save', 'host': '192.168.1.61', 'serial': SER2, 'code': ''})          # no id: the one picked
m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings'); assert m['id'] == 'p2' and P()[1]['host'] == '192.168.1.61' and P()[0]['host'] == '192.168.1.51'
page.on_message({'cmd': 'live_settings_save', 'id': 'p2', 'name': 'x' * 41, 'host': '192.168.1.61', 'serial': SER2, 'code': ''})
assert wait_for(posts, lambda m: m.get('cmd') == 'live_error'), 'a name too long'
page.on_message({'cmd': 'live_remove', 'id': 'p2'}); m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings')
assert m['id'] == 'p1' and [p['id'] for p in m['printers']] == ['p1'], 'the picked one removed: the first is picked'
page.on_message({'cmd': 'live_settings_save', 'id': 'new', 'name': 'X2D', 'host': '192.168.1.60', 'serial': SER2, 'code': CODE2})
m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings'); assert m['id'] == 'p2', 'a free number is used again'
# the settings of the one printer kept before there could be several are the first printer
assert mod.printers_of({'host': 'h', 'serial': 's', 'code': 'c'}) == ([{'id': 'p1', 'name': 'Printer 1', 'host': 'h', 'serial': 's', 'code': 'c'}], 'p1')
assert mod.printers_of(None) == ([], '') and mod.printers_of({}) == ([], '') and mod.active_printer({}) == {}
assert mod.printers_of({'printers': [{'id': 'p3', 'host': 'a'}, {'id': 'zz'}, {'id': 'p3'}, 'x'], 'active': 'p7'})[1] == 'p3', 'bad entries dropped, a lost active one is the first'
page.on_message({'cmd': 'live_select', 'id': 'p1'}); wait_for(posts, lambda m: m.get('cmd') == 'live_settings' and m.get('id') == 'p1')
print('several printers: added, named, picked, removed; no access code to the tab: ok')

b = Broker(); Real = mod.LiveFeed
mod.LiveFeed = lambda c, post: Real(c, post, tls=False, port=b.port)
page.save_config_part('live', {'printers': [{'id': 'p1', 'name': 'A1', 'host': '127.0.0.1', 'serial': SERIAL, 'code': CODE}], 'active': 'p1'})
while not posts.empty(): posts.get()
page.on_message({'cmd': 'live_start'})
wait_for(posts, lambda m: m.get('cmd') == 'live_status' and m.get('link') == 'online')
b.push({'print': {'gcode_state': 'RUNNING', 'layer_num': 9, 'total_layer_num': 50, 'mc_percent': 18}})
wait_for(posts, lambda m: m.get('layer') == 9)
page.on_message({'cmd': 'live_stop'}); assert wait_for(posts, lambda m: m.get('link') == 'off')
time.sleep(2.6)                                                              # a stopped feed posts nothing more (its heartbeat would have by now)
late = []
while not posts.empty(): late.append(posts.get())
assert not [m for m in late if m.get('cmd') == 'live_status' and m.get('link') != 'off'], late
t0 = time.time()
while page.feed is not None or any(t.name == 'playback-live' and t.is_alive() for t in threading.enumerate()):
    assert time.time() - t0 < 4, 'feed thread still running after live_stop'; time.sleep(0.1)
page.on_message({'cmd': 'live_start'}); wait_for(posts, lambda m: m.get('link') == 'online')
page.on_unload(); time.sleep(1.6)
assert not any(t.name == 'playback-live' and t.is_alive() for t in threading.enumerate()), 'unloading the plugin must stop the feed'
mod.LiveFeed = Real; b.close()
print('start, stop, unload through the tab: ok')

# ---------------------------------------------------------------- 5. refusals: which kind, and what the feed does about it
# (section 5) A bare PermissionError is how OrcaSlicer's permission gate refuses; one with an errno comes from the OS.
GATE = lambda: PermissionError('Plugin attempted a blocked network operation')
OS = lambda: PermissionError(1, 'Operation not permitted')


def flaky(fails, make):
    """The first `fails` connection attempts are refused with make(); later ones really connect."""
    orig, state = mod.MiniMqtt._open_socket, {'n': 0}
    def patched(self, timeout):
        state['n'] += 1
        if state['n'] <= fails:
            raise mod.MqttPermissionError('connecting to the printer', make())
        return orig(self, timeout)
    mod.MiniMqtt._open_socket = patched
    return state, lambda: setattr(mod.MiniMqtt, '_open_socket', orig)


# the connect steps say which one was refused
real_socket = mod.socket
class FakeSock:
    def __init__(self, *a): self.closed = False
    def settimeout(self, t): pass
    def connect(self, addr): raise self.connect_exc
    def close(self): self.closed = True
def fake_module(**kw):
    ns = types_ns(getaddrinfo=lambda *a: [(2, 1, 6, '', ('192.168.1.50', 8883))], SOCK_STREAM=1, timeout=real_socket.timeout, socket=FakeSock, **kw)
    return ns
import types as _types
types_ns = _types.SimpleNamespace
m = mod.MiniMqtt('192.168.1.50', 8883, 'bblp', 'x', 'c', tls=False)
try:
    mod.socket = fake_module(); mod.socket.getaddrinfo = lambda *a: (_ for _ in ()).throw(GATE())
    try: m._open_socket(1); raise SystemExit('expected a refusal')
    except mod.MqttPermissionError as e: assert 'looking up' in e.stage and not e.os_level, (e.stage, e.os_level)
    mod.socket = fake_module(); mod.socket.socket = lambda *a: (_ for _ in ()).throw(OS())
    try: m._open_socket(1); raise SystemExit('expected a refusal')
    except mod.MqttPermissionError as e: assert 'creating' in e.stage and e.os_level and e.errno == 1, (e.stage, e.errno)
    mod.socket = fake_module(); FakeSock.connect_exc = GATE()
    try: m._open_socket(1); raise SystemExit('expected a refusal')
    except mod.MqttPermissionError as e: assert 'connecting' in e.stage and not e.os_level
    FakeSock.connect_exc = ConnectionRefusedError(61, 'Connection refused')       # an ordinary failure is not a permission error
    try: m._open_socket(1); raise SystemExit('expected a failure')
    except mod.MqttPermissionError: raise SystemExit('a refused connection is not a permission refusal')
    except ConnectionRefusedError: pass
finally:
    mod.socket = real_socket
assert 'Local Network' in mod.permission_message(mod.MqttPermissionError('connecting', OS())) and 'error 1' in mod.permission_message(mod.MqttPermissionError('connecting', OS()))
assert 'permission system' in mod.permission_message(mod.MqttPermissionError('connecting', GATE())) and 'Yes' in mod.permission_message(mod.MqttPermissionError('connecting', GATE()))
print('the connect steps tell the two refusals apart: ok')

# OrcaSlicer's gate refuses twice (its prompt is open), then the user says Yes: the feed gets through by itself
b = Broker(); q = queue.Queue(); state, undo = flaky(2, GATE)
feed = mod.LiveFeed(cfg(b.port), q.put, tls=False, port=b.port); feed.PERMISSION_RETRY = 0.2; feed.start()
waiting = wait_for(q, lambda m: m.get('link') == 'permission'); assert 'connecting' in waiting['detail']
wait_for(q, lambda m: m.get('link') == 'online')
assert state['n'] == 3, state
feed.stop(); feed.join(4); undo(); b.close()
print('gate refuses twice, then Yes: the feed retries and connects: ok')

# the gate keeps refusing: stop with a message that says what to do, after the allowed number of attempts
q = queue.Queue(); state, undo = flaky(99, GATE)
feed = mod.LiveFeed(cfg(1), q.put, tls=False, port=1); feed.PERMISSION_RETRY = 0.1; feed.PERMISSION_TRIES = 3; feed.start()
err = wait_for(q, lambda m: m.get('cmd') == 'live_error')
assert err['fatal'] and 'permission system' in err['message'] and '3 attempts' in err['message'], err
feed.join(3); assert not feed.is_alive() and state['n'] == 3, state
undo()
print('persistent refusal by the gate ends with instructions: ok')

# the operating system says no: no retries, and the message names the error and where to fix it
q = queue.Queue(); state, undo = flaky(99, OS)
feed = mod.LiveFeed(cfg(1), q.put, tls=False, port=1); feed.PERMISSION_RETRY = 0.1; feed.start()
err = wait_for(q, lambda m: m.get('cmd') == 'live_error')
assert err['fatal'] and 'Local Network' in err['message'] and 'error 1' in err['message'] and 'Operation not permitted' in err['message'], err
feed.join(3); assert not feed.is_alive() and state['n'] == 1, state
undo()
print('refusal by the operating system is explained and not retried: ok')

# the link test says the same things
state, undo = flaky(2, GATE); b = Broker()
out = mod.probe_printer('127.0.0.1', SERIAL, CODE, tls=False, port=b.port, wait=1, permission_retry=0.1, permission_tries=6)
assert "OrcaSlicer's permission gate" in out and 'attempt 1 of 6' in out and 'access code was accepted' in out, out
undo(); b.close()
state, undo = flaky(99, GATE)
out = mod.probe_printer('127.0.0.1', SERIAL, CODE, tls=False, port=1, wait=1, permission_retry=0.05, permission_tries=3)
assert "refused by OrcaSlicer's permission gate while connecting" in out and 'permission system refused' in out and state['n'] == 3, out
undo()
state, undo = flaky(99, OS)
out = mod.probe_printer('127.0.0.1', SERIAL, CODE, tls=False, port=1, wait=1, permission_retry=0.05)
assert 'refused by the operating system while connecting' in out and 'Local Network' in out and state['n'] == 1, out
print(out)
undo()
print('link test classifies refusals too: ok')

print('live feed: all ok')
