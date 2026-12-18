"""Background learning, the plugin's half: while OrcaSlicer runs, every saved printer is recorded, print by print, with or without the
tab; the printer the tab follows live is recorded from the tab's own feed (one connection to it), and the reports the tab learned from
itself are marked; each recording finds its saved slice; the tab is handed finished recordings and their G-code over the local server,
one at a time; the option switches all of it off. No browser needed. Run after `python3 build.py`."""
import sys, os, json, types, time, queue, importlib.util, tempfile, shutil, threading, urllib.request
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import Broker, SERIAL, CODE

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_bg_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('t_bg_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from hub_reader import free_port
mod._CAMERA_HUB['hub'] = mod.CameraHub(ports=(free_port(),))      # its own local server: OrcaSlicer, if it is running, may hold the plugin's ports
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page, cap = PageCls(), CapCls()
posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))


def wait(pred, timeout=8.0, what=''):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v: return v
        time.sleep(0.05)
    raise AssertionError('timed out: ' + what)


def drain():
    out = []
    while not posts.empty(): out.append(posts.get())
    return out


def next_post(cmd, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        try: m = posts.get(timeout=0.1)
        except queue.Empty: continue
        if m.get('cmd') == cmd: return m
    raise AssertionError('no ' + cmd)


def gtext(layers, minutes, tag):
    out = ['; HEADER_BLOCK_START', f'; total layer number: {layers}', f'; {tag}', '; HEADER_BLOCK_END', 'G28', 'M83', f'M73 P0 R{minutes}']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'M73 L{i + 1}', f'G1 X{10 + i} Y10 E1 F1800']
        p = round(100.0 * (i + 1) / layers)
        if p < 100: out.append(f'M73 P{p} R{max(0, round(minutes * (1 - p / 100.0)))}')
    return '\n'.join(out + ['M73 P100 R0']) + '\n'


def capture(name, text):
    src = os.path.join(work, name + '.src'); open(src, 'w', newline='').write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host='File', output_name=name + '.gcode')
    assert cap.execute(ctx).status == 'Success'
    time.sleep(0.003)
    return mod.read_capture_meta()


def report(st):
    base = {'cmd': 'live_status', 'link': 'online', 'state': 'running', 'layer': 1, 'total': 30, 'percent': 3, 'remaining_min': 40, 'stage': 0,
            'line': -1, 'speed_level': 2, 'speed_pct': 100, 'job': 'cube', 'file': 'cube.gcode', 'task': ''}
    base.update(st); return base


# ---------------------------------------------------------------- 1. a recorder, fed directly, with a clock of its own
cube = capture('cube', gtext(30, 40, 'cube'))
folder = os.path.join(work, 'recs')
clock = [1.8e9]
rec = mod.Recorder({'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': SERIAL, 'code': CODE}, folder=folder, clock=lambda: clock[0])
def feed(st, fg=False, dt=1.5):
    clock[0] += dt; return rec.note(report(st), fg=fg)
assert feed({'state': 'idle', 'layer': -1, 'total': 0}) == 0.0 and not os.path.isdir(os.path.join(folder, 'p2')), 'an idle printer is not recorded'
at = feed({'state': 'prepare', 'layer': -1, 'total': 0, 'percent': -1, 'remaining_min': -1, 'stage': 2})
assert at == clock[0], 'a print is recorded from its start'
for L in range(1, 31):
    for _ in range(3):
        assert feed({'layer': L, 'percent': round(100 * L / 30) - 1, 'remaining_min': 40 - L}) == at, 'the same print'
assert rec.rec['probe'] is not None, 'the printer\'s numbers to find the slice with'
wait(lambda: rec.rec.get('cid'), what='the slice is found while the print runs')
assert rec.rec['cid'] == mod._clean_cid(cube['id']), rec.rec
assert feed({'state': 'finished', 'layer': 30, 'percent': 100, 'remaining_min': 0, 'stage': 255}) == 0.0
assert rec.rec is None
metas = mod.list_recordings(folder)
assert len(metas) == 1, metas
m = metas[0]
assert m['end'] and m['state'] == 'finished' and m['rows'] == 93 and m['fg_rows'] == 0 and m['cid'] == mod._clean_cid(cube['id']) and m['total'] == 30, m
lines = open(m['path']).read().splitlines()
assert len(lines) == 93 and json.loads(lines[0])[1] == 'idle', 'the printer idle just before the print is its first row (the start is timed from leaving it)'
row = json.loads(lines[10])
assert len(row) == len(mod.REC_FIELDS) and row[1] == 'running' and row[3] == 30, row
assert json.loads(lines[-1])[1] == 'finished', 'the end of the print is in the recording'
assert all('code' not in l and CODE not in l for l in lines) and CODE not in open(m['meta_path']).read(), 'no access code on disk'
print('a print recorded from start to end, with its slice: ok')

# another print after it: a recording of its own; the printer seen idle in between makes it another print, even of the same name
feed({'state': 'idle', 'layer': -1, 'total': 0})
at2 = feed({'layer': 2}); assert at2 and at2 != at
feed({'layer': 3})
# a long silence: the print ended unseen (the next report is another print)
clock[0] += mod.REC_LOST_S + 10
at3 = feed({'layer': 1, 'task': '777'})
assert at3 != at2 and len(mod.list_recordings(folder)) == 3
assert [x['state'] for x in mod.list_recordings(folder)][:2] == ['finished', 'unseen']
# another task is another print; the same task with the layer count now known is the same
at4 = feed({'layer': 2, 'task': '778'}); assert at4 != at3
assert feed({'layer': 3, 'task': '778', 'total': 0}) == at4
print('one recording per print: ok')

# reports the tab learned from live are marked
feed({'layer': 4, 'task': '778'}, fg=True); feed({'layer': 5, 'task': '778'}, fg=True)
assert rec.rec['fg_rows'] == 2
# OrcaSlicer closed mid-print, opened again: the same print goes on in the same file; another print ends it
rec.close()
rec = mod.Recorder({'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': SERIAL, 'code': CODE}, folder=folder, clock=lambda: clock[0])
assert rec.rec and rec.rec['id'] == str(int(at4 * 1000)), 'resumed'
assert feed({'layer': 6, 'task': '778'}) == at4
n_before = rec.rec['rows']
assert n_before == 5, n_before
rec.close()
rec = mod.Recorder({'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': SERIAL, 'code': CODE}, folder=folder, clock=lambda: clock[0])
assert feed({'layer': 1, 'task': '900'}) != at4
assert any(x['id'] == str(int(at4 * 1000)) and x['end'] for x in mod.list_recordings(folder))
rec.close()
print('marked reports, resumed after a restart: ok')
# too many waiting: the oldest go
for x in mod.list_recordings(folder): mod.rec_remove(x)
for i in range(5):
    os.makedirs(os.path.join(folder, 'p9'), exist_ok=True)
    mod.write_json(os.path.join(folder, 'p9', f'{i}.json'), {'id': str(i), 'printer': 'p9', 'start': i, 'end': i + 1})
mod.prune_recordings(folder, keep=3)
assert [x['id'] for x in mod.list_recordings(folder)] == ['2', '3', '4']
print('pruned: ok')

# ---------------------------------------------------------------- 2. the plugin: a recorder for each saved printer, from OrcaSlicer's start
b1, b2 = Broker(), Broker()
ports = {'10.0.0.5': b1.port, '10.0.0.6': b2.port}
Real = mod.LiveFeed
made = []
class Feed(Real):
    def __init__(self, cfg, post, **kw):
        super().__init__(dict(cfg, host='127.0.0.1'), post, tls=False, port=ports[cfg['host']])
        self.RETRY_START = 0.3; made.append(self)
mod.LiveFeed = Feed
mod.BG_FIRST_S, mod.BG_EVERY_S = 0.2, 0.5
page.save_config_part('live', {'printers': [{'id': 'p1', 'name': 'A1', 'host': '10.0.0.5', 'serial': SERIAL, 'code': CODE},
                                            {'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': SERIAL, 'code': CODE}], 'active': 'p1'})
page.on_load()
wait(lambda: b1.client and b2.client, what='both printers connected without the tab')
assert sorted(page.recorders) == ['p1', 'p2']
assert drain() == [] or True
names = {t.name for t in threading.enumerate()}
assert 'playback-rec-p1' in names and 'playback-rec-p2' in names, names
print('both printers recorded from the start, no tab: ok')

def push(b, **kw):
    body = {'gcode_state': 'RUNNING', 'layer_num': 1, 'total_layer_num': 30, 'mc_percent': 3, 'mc_remaining_time': 40, 'subtask_name': 'cube', 'stg_cur': 0}
    body.update(kw); b.push({'print': body})

push(b2)
r2 = page.recorders['p2']
wait(lambda: r2.rec and r2.rec['rows'] >= 1, what='the X2D print is recorded')
for L in range(2, 31):
    push(b2, layer_num=L, mc_percent=round(100 * L / 30) - 1, mc_remaining_time=40 - L); time.sleep(0.03)
wait(lambda: r2.rec.get('cid'), what='its slice')
assert drain() == [], 'nothing of it goes to the tab while it records'
push(b2, gcode_state='FINISH', layer_num=30, mc_percent=100, mc_remaining_time=0, stg_cur=255)
wait(lambda: r2.rec is None, what='ended')
ended = [x for x in mod.list_recordings() if x['printer'] == 'p2']
assert len(ended) == 1 and ended[0]['state'] == 'finished' and ended[0]['rows'] >= 30, ended
print('a print recorded in the background: ok')

# the tab follows the A1 live: one connection to it, the tab's; what the tab sees is recorded, marked when the tab learns from it
r1 = page.recorders['p1']
page.dispatch({'cmd': 'live_start'})
wait(lambda: r1.feed is None, what='the A1\'s own feed stops')
wait(lambda: page.feed and b1.client and b1.connects >= 2, what='the tab\'s feed connects')
page.dispatch({'cmd': 'live_learning', 'on': True})
push(b1, subtask_name='bracket', total_layer_num=12)
m = next_post('live_status', 4)
while m.get('link') != 'online' or m.get('state') != 'running': m = next_post('live_status', 4)
assert r1.rec and m.get('rec_at') == int(r1.rec['start'] * 1000), (m.get('rec_at'), r1.rec)
assert r1.rec['fg_rows'] >= 1 and r1.link == 'tab'
page.dispatch({'cmd': 'live_learning', 'on': False})
push(b1, subtask_name='bracket', total_layer_num=12, layer_num=2)
wait(lambda: r1.rec['rows'] > r1.rec['fg_rows'], what='not marked once the tab says it does not learn')
assert 'via the tab' in r1.describe()
page.dispatch({'cmd': 'live_stop'})
wait(lambda: r1.feed is not None and r1.feed.is_alive(), what='its own feed again')
print('the followed printer recorded from the tab\'s feed: ok')

# ---------------------------------------------------------------- 3. the tab learns: one recording at a time, over the local server
nomatch = mod.Recorder({'id': 'p3', 'name': 'P3', 'host': '10.0.0.9', 'serial': 'X', 'code': 'abcd'}, matcher=lambda *a: (None, 'no saved slice has 99 layers'))
for i in range(40):
    nomatch.note(report({'job': 'other', 'total': 99, 'layer': 1 + i // 4}))
nomatch.note(report({'state': 'finished', 'job': 'other', 'total': 99}))
nomatch.close()
short = mod.Recorder({'id': 'p4', 'name': 'P4', 'host': '10.0.0.9', 'serial': 'Y', 'code': 'abcd'})
short.note(report({'job': 'cube'})); short.note(report({'state': 'failed'})); short.close()
drain()
page.dispatch({'cmd': 'rec_next'})
item = next_post('rec_item')
assert item['printer'] == 'p2' and item['cid'] == mod._clean_cid(cube['id']) and item['fields'] == list(mod.REC_FIELDS), item
assert item['gcode'].startswith('http://127.0.0.1:') and CODE not in json.dumps(item)
g = urllib.request.urlopen(item['gcode'], timeout=5).read().decode()
assert g == open(cube['path']).read(), 'the slice\'s G-code'
r = urllib.request.urlopen(item['reports'], timeout=5)
assert r.headers['Access-Control-Allow-Origin'] == '*'
assert len(r.read().decode().splitlines()) == ended[0]['rows']
try:
    urllib.request.urlopen(item['gcode'].rsplit('/', 1)[0] + '/nope', timeout=5); raise SystemExit('an unknown file must not be served')
except urllib.error.HTTPError as e:
    assert e.code == 404
hub = mod.camera_hub()
stale = hub.share(cube['path'], ttl=-1)
try:
    urllib.request.urlopen(stale, timeout=5); raise SystemExit('an expired file must not be served')
except urllib.error.HTTPError as e:
    assert e.code == 404
real_share = hub.share; hub.share = lambda *a, **k: ''
drain(); page.dispatch({'cmd': 'rec_next'})
nos = next_post('rec_none'); hub.share = real_share
assert nos['why'].startswith('no local server') and any(x['printer'] == 'p2' and x['end'] for x in mod.list_recordings()), 'kept for later'
page.dispatch({'cmd': 'rec_done', 'id': item['id'], 'ok': True, 'rows': 17, 'gcode': item['gcode'], 'reports': item['reports']})
wait(lambda: not any(x['printer'] == 'p2' for x in mod.list_recordings()), what='learned: removed')
try:
    urllib.request.urlopen(item['gcode'], timeout=5); raise SystemExit('a file is not served after the tab is done with it')
except urllib.error.HTTPError as e:
    assert e.code == 404
page.dispatch({'cmd': 'rec_next'})
none = next_post('rec_none')
assert none['why'] == '', none
log = mod.rec_log_read()
whats = [(e['printer'], e['what']) for e in log]
assert ('p2', 'learned') in whats and ('p3', 'skipped') in whats and ('p4', 'skipped') in whats, log
assert any(e['printer'] == 'p3' and '99 layers' in e['why'] for e in log) and any(e['printer'] == 'p4' and 'too short' in e['why'] for e in log), log
assert mod.list_recordings() == [] or all(not x.get('end') for x in mod.list_recordings())
act = '\n'.join(page.activity())
assert 'background learning: on, 2 printer(s)' in act and 'A1 (p1)' in act and 'X2D (p2)' in act and 'learned, 17 stretches' in act, act
assert CODE not in act and '10.0.0.' not in act
print('handed to the tab one at a time, over the local server; skipped ones said why: ok')

# ---------------------------------------------------------------- 3b. a print learned from is kept, with its G-code, to check the timing against
import gzip, glob as _glob
kdir = os.path.join(mod.REC_KEPT_DIR, 'p2')
kept = sorted(_glob.glob(os.path.join(kdir, '*.json')))
assert len(kept) == 1, kept
base = kept[0][:-5]
assert gzip.open(base + '.gcode.gz').read().decode() == open(cube['path']).read(), 'its G-code, as it printed'
assert len(open(base + '.rec').read().splitlines()) == ended[0]['rows'], 'its reports'
facts = json.load(open(base + '.json'))
assert facts['printer'] == 'p2' and facts['cid'] == mod._clean_cid(cube['id']) and facts['layers'] == cube['layers'], facts
blob = open(base + '.json').read()
assert CODE not in blob and '10.0.0.' not in blob and SERIAL not in blob, 'no access code, address or serial'
assert not os.path.isdir(os.path.join(mod.REC_DIR, 'kept')) and not any(x['printer'] == 'p2' for x in mod.list_recordings()), 'not taken for a recording waiting'
assert 'prints kept to check the timing against: p2 1' in '\n'.join(page.activity())
# skipped for having nothing to learn: not kept; learned live in the tab: kept (the tab learned from it)
def fake(i, **kw):
    rp = os.path.join(work, 'fake%d.rec' % i); open(rp, 'w').write('[1, "running"]\n')
    return dict({'id': 'f%d' % i, 'printer': 'p5', 'cid': cube['id'], 'start': 1000.0 + i, 'end': 2000.0 + i, 'path': rp, 'meta_path': rp + '.json'}, **kw)
page.rec_finish(fake(1), 'skipped', 'too short to learn from')
assert mod.rec_kept().get('p5', 0) == 0, mod.rec_kept()
page.rec_finish(fake(2), 'skipped', 'learned live in the tab')
assert mod.rec_kept().get('p5') == 1
# the newest few of each printer
for i in range(3, 3 + mod.REC_KEPT_N + 2):
    page.rec_finish(fake(i), 'learned')
ids = sorted(json.load(open(f))['id'] for f in _glob.glob(os.path.join(mod.REC_KEPT_DIR, 'p5', '*.json')))
assert len(ids) == mod.REC_KEPT_N and 'f2' not in ids and 'f3' not in ids and ('f%d' % (2 + mod.REC_KEPT_N + 2)) in ids, ids
assert len(_glob.glob(os.path.join(mod.REC_KEPT_DIR, 'p5', '*'))) == 3 * mod.REC_KEPT_N, 'the files of the dropped ones go too'
# a slice that is gone: nothing kept, nothing broken
assert mod.rec_keep(fake(99, cid='123')) is False
print('kept to check the timing against: ok')

# ---------------------------------------------------------------- 3c. a print the tab was told not to learn from (Matt, 15 Dec: an object failed)
failed = mod.Recorder({'id': 'p6', 'name': 'P6', 'host': '10.0.0.9', 'serial': 'Z', 'code': 'abcd'}, matcher=lambda *a: (mod._clean_cid(cube['id']), ''))
for i in range(30):
    failed.note(report({'job': 'cube', 'total': cube['layers'], 'layer': 1 + i // 6}))
page.recorders['p6'] = failed
drain(); page.dispatch({'cmd': 'learn_ignore', 'printer': 'p6'})
got = next_post('learn_ignored'); assert got == {'cmd': 'learn_ignored', 'printer': 'p6', 'recording': True}, got
assert 'not to be learned from (chosen in the tab)' in failed.describe(), failed.describe()
for i in range(10):
    failed.note(report({'job': 'cube', 'total': cube['layers'], 'layer': 6 + i}))      # (the rest of the print: recorded, still not to be learned from)
failed.note(report({'state': 'finished', 'job': 'cube', 'total': cube['layers']}))
page.recorders.pop('p6'); failed.close()
meta = next(x for x in mod.list_recordings() if x['printer'] == 'p6')
assert meta['ignore'] is True and meta['end'] and meta['rows'] >= 40, meta
drain(); page.dispatch({'cmd': 'rec_next'})
assert next_post('rec_none')['why'] == '', 'not handed to the tab'
assert not any(x['printer'] == 'p6' for x in mod.list_recordings()), 'its recording is gone'
assert mod.rec_kept().get('p6', 0) == 0, ('nor kept to check the timing against', mod.rec_kept())
e = [x for x in mod.rec_log_read() if x['printer'] == 'p6'][-1]
assert e['what'] == 'skipped' and e['why'] == mod.REC_IGNORED, e
drain(); page.dispatch({'cmd': 'learn_ignore', 'printer': 'p9'})
assert next_post('learn_ignored') == {'cmd': 'learn_ignored', 'printer': 'p9', 'recording': False}, 'a printer not recorded: nothing to mark'
print('a print not to be learned from: skipped, not kept, the log says why: ok')

# ---------------------------------------------------------------- 4. the option off: nothing records, nothing is connected for it
prefs = page.prefs(); assert prefs['learnBackground'] is True
page.dispatch({'cmd': 'save_prefs', 'prefs': dict(prefs, learnBackground=False)})
wait(lambda: not page.recorders, what='recorders closed')
wait(lambda: not any(t.name.startswith('playback-rec-p') for t in threading.enumerate()), what='their feeds stopped')
wait(lambda: b1.client is None and b2.client is None, what='disconnected')
time.sleep(1.2)
assert not page.recorders, 'and the periodic check keeps it off'
drain(); page.dispatch({'cmd': 'rec_next'}); assert next_post('rec_none')['why'] == 'off'
page.dispatch({'cmd': 'live_start'})                                   # the tab's own Live still works, unrecorded
wait(lambda: b1.client is not None, what='Live without background learning')
page.dispatch({'cmd': 'live_stop'})
assert 'background learning: off' in '\n'.join(page.activity())
# learning itself off: the same
page.dispatch({'cmd': 'save_prefs', 'prefs': dict(prefs, learnBackground=True, learn=False)})
time.sleep(1.0); assert not page.recorders
page.dispatch({'cmd': 'save_prefs', 'prefs': dict(prefs, learnBackground=True, learn=True)})
wait(lambda: sorted(page.recorders) == ['p1', 'p2'], what='on again')
print('switched off and on: ok')

# a printer removed: its recorder goes; the plugin unloaded: all of it stops
page.dispatch({'cmd': 'live_remove', 'id': 'p2'})
wait(lambda: sorted(page.recorders) == ['p1'], what='p2 gone')
page.on_unload()
assert not page.recorders
wait(lambda: not any(t.name.startswith('playback-rec') for t in threading.enumerate()), what='nothing left running')
b1.close(); b2.close()
print('OK')
