"""A printer that is not printing is let go of (Matt, 28 Dec: twice his X2D had to be rebooted before OrcaSlicer could send it a
print, with the plugin's feeds, Live in two windows and the camera holding it day and night). Once the printer has not printed for
REST_AFTER_S the feed closes its connection and says "resting"; it looks again now and then (connect, one report, close: nothing shown
unless the printer prints); a print starting is followed as before; a print sent from OrcaSlicer wakes the feeds to that printer at
once (in the other windows too) and keeps them connected a while; the camera of a printer Live lets go of stops, and comes back when it
prints; an unreachable printer is tried less often after a while. No browser needed. Run after `python3 build.py`."""
import sys, os, types, threading, time, tempfile, shutil, importlib.util
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import Broker, SERIAL, CODE

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_rest_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('t_rest', os.path.join(plugdir, DIST))
P = importlib.util.module_from_spec(spec); spec.loader.exec_module(P)
P.REST_AFTER_S, P.CHECK_WAIT_S, P.REST_WAKE_HOLD_S = 0.8, 1.0, 1.5

b = Broker()
state = {'s': 'RUNNING'}


def pusher():                                   # the printer: a report every 0.1 s to whoever is connected
    while not b.stop:
        if b.client is not None:
            try: b.push({'print': {'gcode_state': state['s'], 'layer_num': 3, 'total_layer_num': 30, 'mc_percent': 10, 'mc_remaining_time': 30}})
            except (OSError, AttributeError): pass
        time.sleep(0.1)
threading.Thread(target=pusher, daemon=True).start()


def wait(pred, timeout=8.0, what=''):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v: return v
        time.sleep(0.03)
    raise AssertionError('timed out: ' + what)


def connected_share(seconds):
    n = k = 0
    end = time.time() + seconds
    while time.time() < end:
        n += 1; k += b.client is not None; time.sleep(0.05)
    return k / n


posts = []
CFG = {'host': '127.0.0.1', 'serial': SERIAL, 'code': CODE, 'name': 'X2D'}
feed = P.LiveFeed(CFG, posts.append, tls=False, port=b.port, rest_check=0.6)
feed.crowd = lambda: ''
feed.start()
links = lambda since=0: [m.get('link') for m in posts[since:] if m.get('cmd') == 'live_status']

# ---- printing: connected, and it stays so
wait(lambda: any(m.get('link') == 'online' and m.get('state') == 'running' for m in posts), what='online, printing')
time.sleep(1.5)
assert b.client is not None and 'resting' not in links() and not feed.resting, links()
print('printing: the connection stays: ok')

# ---- the print finishes: after REST_AFTER_S the connection is closed, and the page is told (with the last report)
n = len(posts); state['s'] = 'FINISH'
t0 = time.time()
rest = wait(lambda: next((m for m in posts[n:] if m.get('link') == 'resting'), None), what='resting')
assert time.time() - t0 >= 0.7, ('the finish is seen first', time.time() - t0)
assert rest['state'] == 'finished' and rest['layer'] == 3 and rest['every'] == int(feed.rest_check), rest
assert feed.resting
wait(lambda: b.client is None, 2.0, 'the connection closed')
print('finished: the connection is closed after a while, and the page is told: ok')

# ---- resting: a look now and then, short, and nothing shown but "resting"
c0, n = b.connects, len(posts)
share = connected_share(2.4)
assert b.connects >= c0 + 2 and feed.looks >= 2, (b.connects, c0, feed.looks)
assert share < 0.5, ('mostly not connected while resting', share)
assert set(links(n)) <= {'resting'}, ('a look shows nothing but resting', links(n))
print(f'resting: {b.connects - c0} looks in 2.4 s, connected {share:.0%} of the time, only "resting" shown: ok')

# ---- a print starts: the next look finds it, and it is followed as before
n = len(posts); state['s'] = 'RUNNING'
wait(lambda: any(m.get('link') == 'online' and m.get('state') == 'running' for m in posts[n:]), 4.0, 'online again when it prints')
time.sleep(1.2)
assert b.client is not None and not feed.resting and 'resting' not in links(n), links(n)
print('a print starts: Live follows it again: ok')

# ---- a print sent from OrcaSlicer wakes a resting feed at once, and it stays connected a while
state['s'] = 'IDLE'
wait(lambda: feed.resting and b.client is None, 6.0, 'resting again')
feed.rest_check = 30.0                           # (no look would come for a long time)
n = len(posts); wait(lambda: 'resting' in links(n), 3.0, 'resting with the long wait')
time.sleep(0.3); assert b.client is None
t0 = time.time(); feed.wake(hold=1.5)
wait(lambda: b.client is not None, 1.5, 'connected at once when woken')
assert time.time() - t0 < 1.3, time.time() - t0
assert 'connecting' in links(n) and not feed.resting, links(n)
time.sleep(1.2); assert b.client is not None, 'held while the print is on its way'
wait(lambda: feed.resting and b.client is None, 4.0, 'resting again after the hold')
print('woken by a send: connects at once, stays a while, then lets go: ok')
feed.stop(); feed.join(3); assert not feed.is_alive(), 'a resting feed stops at once'

# ---- an unreachable printer: every 30 s at most for a while, then every RETRY_SLOW_S
class Ev:
    def __init__(self): self.delays = []
    def is_set(self): return len(self.delays) >= 16
    def wait(self, d): self.delays.append(d)
    def set(self): pass
f2 = P.LiveFeed(CFG, lambda m: None, tls=False, port=1)
f2.stop_event = Ev(); f2.crowd = lambda: ''
def fail(look=False): raise P.MqttError('the printer did not answer')
f2.session = fail
f2.run()
d = f2.stop_event.delays
assert d[6:P.RETRY_SLOW_AFTER] == [30.0] * (P.RETRY_SLOW_AFTER - 6) and d[-1] == P.RETRY_SLOW_S and max(d) == P.RETRY_SLOW_S, d
print('unreachable: tried every 30 s, then every %d s: ok' % P.RETRY_SLOW_S)

# ---- the tab: the camera of a printer Live lets go of stops, and comes back when it prints; a send wakes the feeds, in every window
orca._registered[:] = []; orca._pkg().register_capabilities()
page = orca._registered[0]()
got = []; page.post = got.append


class Cam:
    def __init__(self): self.stopped = False
    def stop(self): self.stopped = True
class Feed:
    def __init__(self, serial): self.cfg, self.resting, self.woken = {'serial': serial}, False, []
    def is_alive(self): return True
    def wake(self, hold=P.REST_WAKE_HOLD_S): self.woken.append(hold)


cam = Cam(); page.camera, page.camera_at = cam, time.time()
page.feed = Feed(SERIAL); page.feed.resting = True
page.camera_rest()
assert page.camera is cam and not page.cam_rested, 'a camera just turned on to look at an idle printer runs a while'
page.camera_at = time.time() - P.CAMERA_IDLE_S - 1
page.feeds_tick()
assert page.camera is None and cam.stopped and page.cam_rested, 'then it stops'
assert {'cmd': 'camera_status', 'link': 'resting'} in got, got
started = []; page.camera_start = lambda: started.append(1)
page._live_post({'cmd': 'live_status', 'link': 'resting', 'state': 'idle'}); assert started == []
page._live_post({'cmd': 'live_status', 'link': 'online', 'state': 'running'})
assert started == [1], 'the printer prints again: the camera comes back'
print('the camera: stopped while the printer is not printing, back when it prints: ok')

# a send from this window wakes its feeds to that printer, and the other window's at its next look (not the feeds to another printer)
other = orca._registered[0](); other.post = lambda m: None
other.feed = Feed(SERIAL); other.woke_seen = {}
elsewhere = Feed('20P000000000009'); page.feed = Feed(SERIAL)
page.recorders = {'p9': types.SimpleNamespace(fkey=P.feed_key({'serial': '20P000000000009'}), feed=elsewhere)}
with other.bg_lock: other._wakes()
assert other.feed.woken == [], 'nothing sent yet'
ctx = types.SimpleNamespace(name='cube', source='print_job', device_id=SERIAL, code=orca.LifecycleEvtCode.Ok)
page.on_lifecycle_event(types.SimpleNamespace(name='PrintJobStarted'), ctx)
assert page.feed.woken == [P.REST_WAKE_HOLD_S] and elsewhere.woken == [], (page.feed.woken, elsewhere.woken)
with other.bg_lock: other._wakes()
assert len(other.feed.woken) == 1 and 0 < other.feed.woken[0] <= P.REST_WAKE_HOLD_S, other.feed.woken
with other.bg_lock: other._wakes()
assert len(other.feed.woken) == 1, 'one send, one wake'
print('a print sent: the feeds to that printer wake, in this window and the other: ok')

b.close()
shutil.rmtree(work, ignore_errors=True)
print('rest_feed_test: all ok')
