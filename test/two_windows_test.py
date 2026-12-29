"""Two OrcaSlicer windows, each with its own copy of the plugin and one plugin folder between them (on the Mac a second project is a
second OrcaSlicer). Each copy recorded every printer with a connection of its own, and an A1 or P1 answers only a few connections: the
window that followed the A1 live waited for it for ever (Matt, 26 Dec). Now the copies agree through files in FEED_DIR: a printer is
recorded by one copy only; a window that follows it live has it (the other copy lets go within a few seconds); the print being recorded
stays one recording across the handover; letting go of it gives it back. The test printer answers one connection at a time, as an A1
with its few places taken would. No browser needed. Run after `python3 build.py`."""
import sys, os, json, queue, importlib.util, tempfile, shutil, threading, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import Broker, SERIAL, CODE

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_two_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
from hub_reader import free_port

b1 = Broker()                                   # "the A1": one connection at a time; another waits unanswered
SERIAL2 = '20P00A000000002'


def load(tag):
    spec = importlib.util.spec_from_file_location('t_two_' + tag, os.path.join(plugdir, DIST))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    mod._CAMERA_HUB['hub'] = mod.CameraHub(ports=(free_port(),))
    orca._registered[:] = []; orca._pkg().register_capabilities()
    page = orca._registered[0]()
    q = queue.Queue(); page.post = lambda m, q=q: q.put(m)        # each window its own messages
    Real, RealMqtt = mod.LiveFeed, mod.MiniMqtt
    class Mqtt(RealMqtt):
        def connect(self, timeout=10.0):
            return RealMqtt.connect(self, 1.0)                    # (an unanswered connection gives up after 1 s here, not 10)
    class Feed(Real):
        def __init__(self, cfg, post, **kw):
            port = b1.port if cfg['host'] == '10.0.0.5' else 1    # (the X2D is not there: its feed retries, harmlessly)
            super().__init__(dict(cfg, host='127.0.0.1'), post, tls=False, port=port)
            self.RETRY_START = 0.3
    mod.LiveFeed, mod.MiniMqtt = Feed, Mqtt
    mod.BG_FIRST_S, mod.BG_EVERY_S, mod.FEED_CHECK_S, mod.FEED_RENEW_S, mod.FEED_STALE_S = 0.1, 0.6, 0.15, 0.5, 2.0
    return mod, page, q


A, pa, qa = load('a')
B, pb, qb = load('b')
assert A.INSTANCE != B.INSTANCE and A.FEED_DIR == B.FEED_DIR, (A.INSTANCE, B.INSTANCE)
pa.save_config_part('live', {'printers': [{'id': 'p1', 'name': 'A1', 'host': '10.0.0.5', 'serial': SERIAL, 'code': CODE},
                                          {'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': SERIAL2, 'code': CODE}], 'active': 'p1'})


def wait(pred, timeout=10.0, what=''):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v: return v
        time.sleep(0.05)
    raise AssertionError('timed out: ' + what)


def owning(page, pid):
    r = page.recorders.get(pid); return bool(r and r.feed is not None and r.feed.is_alive())


def push(**kw):
    body = {'gcode_state': 'RUNNING', 'layer_num': 1, 'total_layer_num': 30, 'mc_percent': 3, 'mc_remaining_time': 40, 'subtask_name': 'cube', 'task_id': '77', 'stg_cur': 0}
    body.update(kw)
    try: b1.push({'print': body})
    except (OSError, AttributeError): pass                       # (between two connections: nobody to send it to)


def online(q, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        try: m = q.get(timeout=0.1)
        except queue.Empty: continue
        if m.get('cmd') == 'live_status' and m.get('link') == 'online': return m
    return None


def recs(): return [m for m in A.list_recordings() if m['printer'] == 'p1']


# ---------------------------------------------------------------- 1. two copies, no window following: each printer recorded by one
pa.on_load(); pb.on_load()
wait(lambda: sorted(pa.recorders) == ['p1', 'p2'] and sorted(pb.recorders) == ['p1', 'p2'], what='both copies have their recorders')
wait(lambda: owning(pa, 'p1') != owning(pb, 'p1') and b1.client, what='the A1 recorded by one copy only')
time.sleep(1.0)
assert owning(pa, 'p1') != owning(pb, 'p1'), 'and it stays so'
first, other = (pa, pb) if owning(pa, 'p1') else (pb, pa)
assert {first.recorders['p1'].role, other.recorders['p1'].role} == {'rec', 'yield'}
assert 'another OrcaSlicer window records it' in other.recorders['p1'].describe(), other.recorders['p1'].describe()
print('two copies: each printer has one recorder with a connection: ok')

# a print starts: recorded once
# (reported again until it is recorded: reports pushed once, before the recorder's connection had subscribed, were lost: 1 run in 6)
sent = {'L': 0}
def recorded():
    sent['L'] = sent['L'] % 5 + 1; push(layer_num=sent['L']); time.sleep(0.05)
    return first.recorders['p1'].rec and first.recorders['p1'].rec['rows'] >= 3
wait(recorded, what='the print is recorded')
rid = first.recorders['p1'].rec['id']
assert other.recorders['p1'].rec is None and len(recs()) == 1, recs()
print('a print recorded by that copy alone: ok')

# ---------------------------------------------------------------- 2. the other window follows the A1 live: it gets it
other.save_config_part('live', dict(other.config_dict()['live'], active='p1'))
while not (q := (qa if other is pa else qb)).empty(): q.get()
other.dispatch({'cmd': 'live_start'})
assert other.recorders['p1'].role == 'live'
# (its connection closes a moment before its role and recording are updated: under load the check came in between)
wait(lambda: not owning(first, 'p1') and first.recorders['p1'].role == 'yield' and first.recorders['p1'].rec is None, timeout=5,
     what='the first copy lets go of the A1')
assert 'another OrcaSlicer window follows it live' in first.recorders['p1'].describe(), first.recorders['p1'].describe()
seen = None; end = time.time() + 10
while seen is None and time.time() < end:
    push(layer_num=6); seen = online(q, 0.5)
assert seen, 'the window that follows the A1 live hears from it'
print('a window follows the A1 live: the other copy lets go, its Live comes on: ok')

# the print goes on in the same recording
wait(lambda: not other.recorders['p1'].passive, what='no longer waiting for the other copy')
for L in range(6, 12):
    push(layer_num=L); time.sleep(0.05)
wait(lambda: other.recorders['p1'].rec and other.recorders['p1'].rec['id'] == rid and other.recorders['p1'].rec['rows'] >= 6, what='the same recording carried on')
assert len(recs()) == 1 and recs()[0]['holder'] == other.recorders['p1'].me, recs()
print('the print handed over is still one recording: ok')

# ---------------------------------------------------------------- 3. Live off in that window: the A1 goes back to one recorder
other.dispatch({'cmd': 'live_stop'})
wait(lambda: owning(pa, 'p1') != owning(pb, 'p1'), timeout=6, what='one copy records the A1 again')
for L in range(12, 15):
    push(layer_num=L); time.sleep(0.1)
holder = pa if owning(pa, 'p1') else pb
wait(lambda: holder.recorders['p1'].rec and holder.recorders['p1'].rec['id'] == rid, what='and goes on in the same recording')
push(gcode_state='FINISH', layer_num=30, mc_percent=100, mc_remaining_time=0, stg_cur=255)
wait(lambda: recs() and recs()[0].get('end'), what='ended')
assert len(recs()) == 1 and recs()[0]['state'] == 'finished', recs()
print('Live off: the other copy records it again, still one recording, ended once: ok')

# ---------------------------------------------------------------- 4. a copy that has gone (OrcaSlicer quit or crashed) holds nothing
key = A.feed_key({'serial': SERIAL})
A.feed_claim(key, 'live', me='0-gone', now=time.time() - 10)
assert all(o['me'] != '0-gone' for o in A.feed_others(key)), 'a claim not renewed is ignored'
assert A.feed_role(False, True, [], 'b') == 'rec' and A.feed_role(True, False, [{'kind': 'live', 'me': 'a'}], 'b') == 'live'
assert A.feed_role(False, True, [{'kind': 'rec', 'me': 'a'}], 'b') == 'yield' and A.feed_role(False, True, [{'kind': 'rec', 'me': 'c'}], 'b') == 'rec'
assert A.feed_role(False, False, [{'kind': 'rec', 'me': 'c'}], 'b') == 'yield'
print('claims of a copy that has gone are ignored; who keeps a printer: ok')

# ---------------------------------------------------------------- 5. a copy unloads: its claims go, the other takes the printers
gone = holder; stay = pb if gone is pa else pa
gone.on_unload()
assert not [n for n in os.listdir(A.FEED_DIR) if gone is pa and A.INSTANCE in n or gone is pb and B.INSTANCE in n], os.listdir(A.FEED_DIR)
wait(lambda: owning(stay, 'p1'), timeout=6, what='the copy left records the A1')
stay.on_unload()
wait(lambda: not any(t.name.startswith('playback-rec') or t.name == 'playback-live' for t in threading.enumerate()), what='nothing left running')
b1.close()
print('a copy unloads: its claims go, the other copy takes the printer: ok')

# ---------------------------------------------------------------- 6. a printer that answers both (the X2D): the window taking it over
# waits for the other copy to let go before it writes, so the two never write one print at once, and then goes on in the same file
folder, feeds = os.path.join(work, 'recs'), os.path.join(work, 'feeds')
cfg = {'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': SERIAL2, 'code': CODE}
r1 = A.Recorder(cfg, folder=folder, feeds=feeds, me='a-1', matcher=lambda *a: (None, 'none'))
r2 = A.Recorder(cfg, folder=folder, feeds=feeds, me='b-2', matcher=lambda *a: (None, 'none'))
st = lambda L: {'cmd': 'live_status', 'link': 'online', 'state': 'running', 'layer': L, 'total': 30, 'percent': L, 'remaining_min': 40 - L, 'job': 'lid', 'task': '9'}

A.feed_claim(r1.fkey, 'rec', feeds, 'a-1'); r1.role = 'rec'
for L in (1, 2, 3): r1.note(st(L))
rid2 = r1.rec['id']
others = A.feed_others(r2.fkey, feeds, 'b-2')
assert [o['kind'] for o in others] == ['rec']
r2.take_role('live', others)
assert r2.passive and r2.note(st(4)) == 0.0 and r2.rec is None, 'while the other copy records it, nothing is written here'
r1.note(st(4))
r1.take_role('yield', A.feed_others(r1.fkey, feeds, 'a-1'))
assert r1.rec is None and r1.passive
r2.take_role('live', A.feed_others(r2.fkey, feeds, 'b-2'))
assert not r2.passive
r2.note(st(5)); r2.note(st(6))
assert r2.rec['id'] == rid2 and r2.rec['rows'] == 6, r2.rec
rows = open(os.path.join(folder, 'p2', rid2 + '.rec')).read().splitlines()
assert len(rows) == 6 and [json.loads(x)[2] for x in rows] == [1, 2, 3, 4, 5, 6], rows
print('a printer both windows reach: one writer at a time, one file, every layer once: ok')
print('OK')
