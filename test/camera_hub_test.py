"""The local stream the camera's pictures go to the tab by (CameraHub), instead of OrcaSlicer's message channel (each message is a script
OrcaSlicer compiles and the web view keeps: a camera's worth filled memory). Only 127.0.0.1, only the path with its key; a slow reader never
makes it hold more than a few MB (pictures are dropped, video starts again at a key picture); a stream that cannot start leaves the feed
sending a few pictures the old way. No browser needed. Run after `python3 build.py`."""
import sys, os, json, time, socket, queue, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from hub_reader import StreamReader, free_port

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_hub_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('h_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)


def raw(port, req):
    s = socket.create_connection(('127.0.0.1', port), timeout=3); s.sendall(req.encode()); out = b''
    try:
        while True:
            d = s.recv(4096)
            if not d: break
            out += d
    except socket.timeout:
        pass
    s.close(); return out.decode('latin-1')


def wait_readers(hub, n):
    for _ in range(100):
        if hub.readers() >= n: return
        time.sleep(0.02)
    raise AssertionError('readers: %d' % hub.readers())


# ---- the server: 127.0.0.1, a fixed port (the next when it is taken), the key in the path
busy = socket.socket(); busy.bind(('127.0.0.1', 0)); busy.listen(1); p0 = busy.getsockname()[1]; p1 = free_port()
hub = mod.CameraHub(ports=(p0, p1))
url = hub.url(); assert url == f'http://127.0.0.1:{p1}/cam/{hub.token}' and hub.url() == url and len(hub.token) == 32, url
assert hub.srv.getsockname()[0] == '127.0.0.1', 'this computer only'
assert raw(p1, f'GET /cam/wrong HTTP/1.1\r\nHost: x\r\n\r\n').startswith('HTTP/1.1 404'), 'another key: nothing'
assert raw(p1, 'POST /cam/%s HTTP/1.1\r\nHost: x\r\n\r\n' % hub.token).startswith('HTTP/1.1 404')
pre = raw(p1, f'OPTIONS /cam/{hub.token} HTTP/1.1\r\nHost: x\r\nOrigin: null\r\n\r\n')
assert pre.startswith('HTTP/1.1 204') and 'Access-Control-Allow-Origin: *' in pre and 'Access-Control-Allow-Private-Network: true' in pre, pre
busy.close()
print('the server: this computer only, its own key, the next port when one is taken, CORS: ok')

# ---- records to every reader; video waits for a key picture; nothing before a reader is kept
assert hub.publish(b'J', {}, b'early') == 0
a, b = StreamReader(url), StreamReader(url); wait_readers(hub, 2)
assert hub.publish(b'J', {}, b'\xff\xd8pic\xff\xd9') == 2
assert a.next() == ('J', {}, b'\xff\xd8pic\xff\xd9') and b.next()[2] == b'\xff\xd8pic\xff\xd9'
hub.publish(b'V', {'t': 1, 'k': False, 'c': 'avc1.42E01E'}, b'delta-before-key')
hub.publish(b'V', {'t': 2, 'k': True, 'c': 'avc1.42E01E'}, b'KEY', key=True)
hub.publish(b'V', {'t': 3, 'k': False, 'c': 'avc1.42E01E'}, b'delta')
got = [a.next() for _ in range(2)]
assert got == [('V', {'t': 2, 'k': True, 'c': 'avc1.42E01E'}, b'KEY'), ('V', {'t': 3, 'k': False, 'c': 'avc1.42E01E'}, b'delta')], got
assert a.q.empty() and a.status == 200
print('every reader gets each picture; video starts at a key picture: ok')

# ---- a reader that does not keep up: the hub never holds more than its limit, and video starts again at a key picture
slow = StreamReader(url, delay=0.2); wait_readers(hub, 3)
big = b'x' * 400_000
client = [c for c in hub.clients if c.alive][-1]
hub.publish(b'V', {'t': 10, 'k': True}, big, key=True)
peak = 0
for i in range(60):
    hub.publish(b'V', {'t': 11 + i, 'k': False}, big)
    peak = max(peak, client.size)
assert peak <= mod.CAMERA_HUB_QUEUE, peak
assert client.dropped > 0 and client.need_key, (client.dropped, client.need_key)
hub.publish(b'V', {'t': 99, 'k': True}, b'KEY2', key=True); assert not client.need_key
print(f'a slow reader: at most {mod.CAMERA_HUB_QUEUE / 1e6:.0f} MB held, {client.dropped} pictures dropped, then a key picture again: ok')

# ---- stopping drops the readers
hub.drop_readers(); time.sleep(0.3)
for r in (a, b, slow): r.next if False else None
assert hub.readers() == 0
assert all(r.closed or (time.sleep(0.5) or r.closed) for r in (a, b)), 'the connections are closed'
hub.stop()
print('stopping closes the readers: ok')

# ---- no server (OrcaSlicer's gate refused it): the feed says so, and sends a few pictures the old way
class Refusing(mod.CameraHub):
    def _start(self): self.error = 'PermissionError: refused'
posts = []
feed = mod.CameraFeed({'host': '127.0.0.1', 'code': '12345678', 'serial': '01P00A000000001'}, posts.append, tls=False, port=1, hub=Refusing())
feed.RETRY_START = 5; feed.start(); time.sleep(0.4); feed.stop(); feed.join(3)
m = next(p for p in posts if p.get('cmd') == 'camera_stream'); assert m['url'] == '' and 'refused' in m['why'] and feed.fallback, (m, feed.fallback)
print('no server: the tab is told, and the feed falls back: ok')
assert Refusing().share_data(b'G1 X1\n') == '', 'no server: no address (the G-code then goes over messages)'

# ---- the G-code the tab shows: served from memory, once, with its exact length; forgotten when read, unshared or expired
hub = mod.CameraHub(ports=(free_port(),))
blob = ('; °C café\n' + 'G1 X1 Y2 E0.1\n' * 300000).encode()          # ~4 MB, some of it not ASCII
url = hub.share_data(blob)
assert url.startswith(f'http://127.0.0.1:{hub.port}/file/{hub.token}/'), url
path = url.split(str(hub.port), 1)[1]
r = raw(hub.port, f'GET {path} HTTP/1.1\r\nHost: x\r\n\r\n')
head, body = r.split('\r\n\r\n', 1)
assert ' 200 ' in head.split('\r\n')[0] and f'Content-Length: {len(blob)}' in head and 'Access-Control-Allow-Origin: *' in head, head
assert body.encode('latin-1') == blob, 'every byte, as read'
assert ' 404 ' in raw(hub.port, f'GET {path} HTTP/1.1\r\n\r\n').split('\r\n')[0], 'read once: then it is gone'
assert not any(isinstance(v[0], bytes) for v in hub.files.values()), 'and the plugin holds none of it any more'
u2 = hub.share_data(b'x'); hub.unshare(u2)
assert ' 404 ' in raw(hub.port, 'GET ' + u2.split(str(hub.port), 1)[1] + ' HTTP/1.1\r\n\r\n').split('\r\n')[0], 'unshared: gone'
u3 = hub.share_data(b'x', ttl=-1)
assert ' 404 ' in raw(hub.port, 'GET ' + u3.split(str(hub.port), 1)[1] + ' HTTP/1.1\r\n\r\n').split('\r\n')[0], 'expired: gone'
hub.share_data(b'y'); assert len(hub.files) == 1, ('an expired one is let go at the next share', hub.files.keys())
assert hub.files_served == 1
hub.stop()
print('G-code from memory: read once, every byte, forgotten when read, unshared or expired: ok')

# ---- the plugin reloaded (OrcaSlicer's Plugins > Reload loads a fresh copy into the same process) and unloaded: the port is let go.
# Before build 105 each copy's server kept its port: after ten reloads none was left, and the tab had no local server.
import orca as orca_mod
ports = (free_port(), free_port())


def load_copy(tag):
    sp = importlib.util.spec_from_file_location(tag + DIST[:-3], os.path.join(plugdir, DIST))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
    m.CameraHub.__init__.__defaults__ = (ports,)          # (the test's free ports in place of the plugin's own)
    return m


def can_bind(port):
    s = socket.socket()
    try:
        s.bind(('127.0.0.1', port)); return True
    except OSError:
        return False
    finally:
        s.close()


first = load_copy('r1_'); h1 = first.camera_hub(); assert h1.url() and h1.port == ports[0], (h1.port, h1.error)
again = load_copy('r2_'); h2 = again.camera_hub(); assert h2.url(), h2.error
assert h2.port == ports[0], ('a reload takes the same port: the copy before it let it go', h2.port, ports)
assert h1.srv is None, 'the old copy\'s server is closed'
assert first.camera_hub() is h1, '(each copy keeps its own)'
orca_mod._registered[:] = []; orca_mod._pkg().register_capabilities()
page = orca_mod._registered[0](); page.post_message = lambda *a: None
page.on_unload()
assert h2.srv is None and again._CAMERA_HUB['hub'] is None and can_bind(ports[0]), 'unloaded: the server is closed and its port free'
h3 = again.camera_hub(); assert h3 is not h2 and h3.url() and h3.port == ports[0], 'used again after: a new server, on the same port'
h3.stop()
print('a reload or an unload lets the port go: ok')
print('camera hub: all ok')
