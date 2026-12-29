"""Camera picture-in-picture: sign-in packet, picture framing, the feed (throttling, pausing, reconnecting, refusals),
the tab's commands and the camera test. Against a stub camera on plain TCP. Run after `python3 build.py`
(PLAYBACK_DIST=orca_playback_local.py tests the local build)."""
import sys, os, json, struct, time, queue, base64, socket, importlib.util, tempfile, shutil, threading
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import wait_for, SERIAL
from hub_reader import StreamReader, free_port
from camera_stub import CameraStub, jpeg, framed, CODE

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_cam_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('v_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls = orca._registered[0]
cfg = {'host': '127.0.0.1', 'code': CODE, 'serial': SERIAL}        # (an A1/P1 serial: the picture camera; see rtsp_camera_test.py for the video one)
frame_of = lambda m: base64.b64decode(m['data'])
GATE = lambda: PermissionError('Plugin attempted a blocked network operation')
OS = lambda: PermissionError(1, 'Operation not permitted')

# ---------------------------------------------------------------- 1. the sign-in packet
pk = mod.camera_auth_packet('bblp', CODE)
assert len(pk) == 80 and pk[:16] == struct.pack('<IIII', 0x40, 0x3000, 0, 0), pk[:16]
assert pk[16:48] == b'bblp' + b'\0' * 28 and pk[48:80] == CODE.encode() + b'\0' * (32 - len(CODE))
assert len(mod.camera_auth_packet('bblp', 'x' * 99)) == 80, 'a long code is cut to 32 bytes'
print('sign-in packet: ok')

# ---------------------------------------------------------------- 2. picture framing, however the bytes arrive
class Pipe:                                            # a socket whose reads we control
    def __init__(self): self.chunks = []
    def recv(self, n): return self.chunks.pop(0) if self.chunks else (_ for _ in ()).throw(socket.timeout())
    def close(self): pass
pipe = Pipe(); st = mod.CameraStream(pipe)
a, b = jpeg(filler=50), jpeg(filler=70)
data = framed(a) + framed(b)
pipe.chunks = [data[i:i + 1] for i in range(len(data))]       # one byte at a time
got = []
while pipe.chunks:
    st.read_some()
    while (f := st.take()) is not None: got.append(f)
assert got == [a, b], 'pictures reassembled from single bytes'
assert st.take() is None and st.read_some() is False
bad = bytearray(a); bad[0] = 0
pipe.chunks = [framed(bytes(bad)) + framed(a)]
st.read_some(); assert st.take() == b'' and st.take() == a, 'a damaged picture is skipped, the next one is fine'
for header in ((0).to_bytes(3, 'little') + b'\0' * 13, (mod.CAMERA_MAX_FRAME + 1).to_bytes(3, 'little') + b'\0' * 13):
    pipe = Pipe(); st = mod.CameraStream(pipe); pipe.chunks = [header]; st.read_some()           # a fresh stream for each case
    try: st.take(); raise SystemExit('expected a CameraError')
    except mod.CameraError as e: assert 'unexpected picture size' in str(e)
pipe = Pipe(); st = mod.CameraStream(pipe); pipe.chunks = [framed(a)[:-1]]; st.read_some(); assert st.take() is None, 'an unfinished picture waits'
assert mod.jpeg_size(jpeg(640, 360)) == (640, 360) and mod.jpeg_size(jpeg(1280, 720)) == (1280, 720) and mod.jpeg_size(b'\xff\xd8garbage') is None
print('framing, damaged and absurd pictures, JPEG size: ok')

# ---------------------------------------------------------------- 3. the feed
stub = CameraStub(); q = queue.Queue(); hub = mod.CameraHub(ports=(free_port(),))
feed = mod.CameraFeed(cfg, q.put, tls=False, port=stub.port, max_fps=2.0, hub=hub); feed.RETRY_START = 0.2; feed.start()
url = wait_for(q, lambda m: m.get('cmd') == 'camera_stream')['url']; assert url.startswith('http://127.0.0.1:') and '/cam/' in url, url
rd = StreamReader(url)
pic = lambda: rd.next()
for _ in range(50):
    if hub.readers(): break
    time.sleep(0.05)
_on = wait_for(q, lambda m: m.get('link') == 'online')
assert _on['cmd'] == 'camera_status' and _on.get('kind') == 'jpeg', _on      # (the page limits video cameras only)
stub.wait_client(); assert stub.auth[0] == mod.camera_auth_packet('bblp', CODE), 'the stub got the real sign-in'
first = jpeg(filler=300); stub.send(first, pieces=7)             # in pieces
k, h, d = pic(); assert k == 'J' and d == first, 'a picture arrives intact, over the stream'
assert not [m for m in iter(lambda: q.get_nowait() if not q.empty() else None, None) if m.get('cmd') == 'camera_frame'], 'not as a message'
assert rd.status == 200 and 'Access-Control-Allow-Origin: *' in rd.headers and 'no-store' in rd.headers
burst = [jpeg(filler=100 + i) for i in range(10)]
for f in burst: stub.send(f); time.sleep(0.02)
time.sleep(1.4)
frames = [d for _, _, d in rd.drain()]
assert frames == [burst[-1]], f'{len(frames)} picture(s) sent for a burst; the newest should be the only one'
print('pictures arrive intact over the stream, a burst is throttled and the newest wins: ok')

feed.paused = True
stub.send(jpeg(filler=11)); time.sleep(1.2)
assert not rd.drain(), 'nothing is sent while paused'
feed.paused = False; fresh = jpeg(filler=12); stub.send(fresh)
assert pic()[2] == fresh, 'and it resumes with a new picture, not the one from before'
print('pausing sends nothing and resuming shows a fresh picture: ok')

stub.drop()
wait_for(q, lambda m: m.get('link') == 'offline'); wait_for(q, lambda m: m.get('link') == 'online')
stub.wait_client(); again = jpeg(filler=13); stub.send(again)
assert pic()[2] == again, 'the same stream goes on after the camera reconnects'
rd.close(); hub.stop()
t0 = time.time(); feed.stop(); feed.join(3)
assert not feed.is_alive() and time.time() - t0 < 2.5
print('reconnects after the camera drops, and stops promptly: ok'); stub.close()

# ---------------------------------------------------------------- 4. the camera that will not talk
stub = CameraStub(code='99999999'); q = queue.Queue()
feed = mod.CameraFeed(cfg, q.put, tls=False, port=stub.port); feed.RETRY_START = 0.1; feed.start()
err = wait_for(q, lambda m: m.get('cmd') == 'camera_error')
assert err['fatal'] and 'right after signing in' in err['message'] and 'LAN live view' in err['message'] and 'Device tab' in err['message'], err
feed.join(3); assert not feed.is_alive() and stub.connects == 3, stub.connects
stub.close()
s = socket.socket(); s.bind(('127.0.0.1', 0)); dead = s.getsockname()[1]; s.close()
q = queue.Queue(); feed = mod.CameraFeed(cfg, q.put, tls=False, port=dead); feed.RETRY_START = 0.1; feed.start()
assert wait_for(q, lambda m: m.get('link') == 'offline')['detail']
feed.stop(); feed.join(3); assert not feed.is_alive()
stub = CameraStub(); q = queue.Queue()                              # not a camera: a picture size that makes no sense
feed = mod.CameraFeed(cfg, q.put, tls=False, port=stub.port); feed.start(); stub.wait_client()
stub.send((9_999_999).to_bytes(3, 'little') + b'\0' * 13, raw=True)
err = wait_for(q, lambda m: m.get('cmd') == 'camera_error'); assert 'unexpected picture size' in err['message'] and err['fatal'], err
feed.join(3); assert not feed.is_alive(); stub.close()
print('wrong code, nothing listening, not a camera: each explained: ok')

# ---------------------------------------------------------------- 5. refusals: OrcaSlicer's gate retries, the system's does not
def flaky(fails, make):
    orig, state = mod.open_socket, {'n': 0}
    def patched(host, port, timeout):
        state['n'] += 1
        if state['n'] <= fails: raise mod.MqttPermissionError('connecting to the printer', make())
        return orig(host, port, timeout)
    mod.open_socket = patched
    return state, lambda: setattr(mod, 'open_socket', orig)
stub = CameraStub(); q = queue.Queue(); state, undo = flaky(2, GATE)
feed = mod.CameraFeed(cfg, q.put, tls=False, port=stub.port); feed.PERMISSION_RETRY = 0.1; feed.start()
wait_for(q, lambda m: m.get('link') == 'permission'); wait_for(q, lambda m: m.get('link') == 'online')
assert state['n'] == 3, state; feed.stop(); feed.join(3); undo(); stub.close()
q = queue.Queue(); state, undo = flaky(99, GATE)
feed = mod.CameraFeed(cfg, q.put, tls=False, port=1); feed.PERMISSION_RETRY = 0.05; feed.PERMISSION_TRIES = 3; feed.start()
err = wait_for(q, lambda m: m.get('cmd') == 'camera_error'); assert 'permission system' in err['message'] and '3 attempts' in err['message'], err
feed.join(3); undo()
q = queue.Queue(); state, undo = flaky(99, OS)
feed = mod.CameraFeed(cfg, q.put, tls=False, port=1); feed.start()
err = wait_for(q, lambda m: m.get('cmd') == 'camera_error'); assert 'Local Network' in err['message'] and state['n'] == 1, err
feed.join(3); undo()
print('permission refusals: the gate is retried, the operating system is explained: ok')

# ---------------------------------------------------------------- 6. the tab's commands
page = PageCls(); posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
page.on_message({'cmd': 'camera_start'})
m = wait_for(posts, lambda m: m.get('cmd') == 'live_settings'); assert m['need'] is True and page.camera is None, m
stub = CameraStub(); Real = mod.CameraFeed
mod.CameraFeed = lambda c, post, **kw: Real(c, post, tls=False, port=stub.port, max_fps=20, **kw)
mod._CAMERA_HUB['hub'] = mod.CameraHub(ports=(free_port(),))
page.save_config_part('live', {'host': '127.0.0.1', 'serial': '01P00A000000001', 'code': CODE})
page.on_message({'cmd': 'camera_start'})
url = wait_for(posts, lambda m: m.get('cmd') == 'camera_stream')['url']; rd = StreamReader(url)
wait_for(posts, lambda m: m.get('link') == 'online'); stub.wait_client()
for _ in range(50):
    if mod._CAMERA_HUB['hub'].readers(): break
    time.sleep(0.05)
pic = jpeg(filler=21); stub.send(pic)
assert rd.next()[2] == pic, 'the tab\'s camera goes over the stream'
page.on_message({'cmd': 'camera_stream_failed', 'why': 'test'}); assert page.camera.fallback is True
pic2 = jpeg(filler=22); stub.send(pic2)
assert frame_of(wait_for(posts, lambda m: m.get('cmd') == 'camera_frame')) == pic2, 'the tab could not read it: a picture over messages'
assert 'pictures over messages (test)' in '\n'.join(page.activity()), page.activity()
t0 = time.time()
while time.time() - t0 < 2.6: stub.send(jpeg(filler=int((time.time() - t0) * 100) + 30)); time.sleep(0.1)       # 10 pictures a second from the camera
time.sleep(0.3)
sent_n = len([m for m in iter(lambda: posts.get_nowait() if not posts.empty() else None, None) if m.get('cmd') == 'camera_frame'])
assert 1 <= sent_n <= 4, ('over messages, about one picture a second', sent_n)
page.camera.fallback = False
page.on_message({'cmd': 'camera_pause'}); assert page.camera.paused is True
page.on_message({'cmd': 'camera_resume'}); assert page.camera.paused is False
cam = page.camera
page.on_message({'cmd': 'camera_start'}); assert page.camera is not cam, 'starting again replaces the feed'
time.sleep(0.8); assert not cam.is_alive(), 'and the old one stops'
page.on_message({'cmd': 'camera_stop'}); assert wait_for(posts, lambda m: m.get('link') == 'off') and page.camera is None
page.on_message({'cmd': 'camera_pause'}); page.on_message({'cmd': 'camera_resume'})           # with no camera running: harmless
page.on_message({'cmd': 'camera_start'}); wait_for(posts, lambda m: m.get('link') == 'online')
assert rd.closed or (time.sleep(0.5) or rd.closed), 'stopping the camera closes the stream for the tab'
last = page.camera; page.on_unload(); time.sleep(0.8)
assert not last.is_alive(), 'unloading the plugin stops the camera'
mod.CameraFeed = Real; stub.close()
print('start, stop, pause, resume, restart and unload through the tab: ok')

# ---------------------------------------------------------------- 7. the camera test
stub = CameraStub()
def pump():
    stub.wait_client(); stub.send(jpeg(1280, 720, filler=40000)); time.sleep(0.4)
    for i in range(3): stub.send(jpeg(1280, 720, filler=500 + i)); time.sleep(0.5)
threading.Thread(target=pump, daemon=True).start()
out = mod.probe_camera('127.0.0.1', CODE, tls=False, port=stub.port, wait=5)
print(out)
assert 'first picture after' in out and '1280x720' in out and 'KB' in out and 'verdict: the camera works' in out and CODE not in out, out
stub.close()
stub = CameraStub(code='00000000')
out = mod.probe_camera('127.0.0.1', CODE, tls=False, port=stub.port, wait=3)
assert 'closed the connection before sending any picture' in out and 'LAN live view' in out and 'verdict' not in out, out
stub.close()
out = mod.probe_camera('127.0.0.1', CODE, tls=False, port=dead, wait=2); assert 'failed:' in out, out
state, undo = flaky(2, GATE); stub = CameraStub()
threading.Thread(target=pump, daemon=True).start()
out = mod.probe_camera('127.0.0.1', CODE, tls=False, port=stub.port, wait=5, permission_retry=0.1)
assert "OrcaSlicer's permission gate" in out and 'attempt 1 of 6' in out and 'verdict: the camera works' in out, out
undo(); stub.close()
state, undo = flaky(99, OS)
out = mod.probe_camera('127.0.0.1', CODE, tls=False, port=1, wait=1)
assert 'refused by the operating system' in out and 'Local Network' in out, out
undo()
print('camera test: working, refused sign-in, nothing listening, gate retry, system refusal: ok')
print('live camera: all ok')
