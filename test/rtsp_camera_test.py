"""The camera of X1/H2/P2/X2 printers sends H.264 video over RTSP (in TLS, port 322), not the A1/P1 pictures on port 6000: the plugin signs in
(basic or digest, bblp and the access code), sets the video up, plays it, takes the RTP packets apart into pictures (FU-A, STAP-A, a key
picture carrying its parameter sets) and posts them to the page a few at a time; a lost packet costs the pictures up to the next key picture;
nothing goes out while the page is hidden; the kind of camera follows the serial number, and the other kind is tried when the port refuses.
No browser needed. Run after `python3 build.py`. Needs ffmpeg (and openssl for the TLS part)."""
import sys, os, json, time, base64, shutil, socket, struct, importlib.util, tempfile, threading
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
import h264_stub as H
from hub_reader import StreamReader, free_port

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_rtsp_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('r_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

CODE = 'x2dcode9'
AUS = H.clip(30, 10)
SPS, PPS = AUS[0][1][0], AUS[0][1][1]
assert SPS[0] & 0x1F == 7 and PPS[0] & 0x1F == 8
STRIPPED = [(k, [n for n in au if n[0] & 0x1F not in (7, 8)]) for k, au in AUS]          # a stream that carries its parameter sets only in the SDP


def unb(d):
    data = base64.b64decode(d)
    return [n for n in data.split(b'\x00\x00\x00\x01') if n]


def run_feed(cam, cfg=None, seconds=3.0, pause=None, hub=True, **kw):
    """Run a feed against the camera; with a hub the pictures are read from the stream (as the tab does), each record kept as a post
    {'cmd': 'camera_video', 'frames': [...], '_at': seconds} so the checks below read them the same way either way. The camera sends its first
    picture once the reader is there: one that comes later starts at the next key picture, and the first ones are not for it."""
    posts, t_start = [], time.time()
    def keep(m): m['_at'] = time.time() - t_start; posts.append(m)
    h = mod.CameraHub(ports=(free_port(),)) if hub else None
    feed = mod.CameraFeed(dict({'host': '127.0.0.1', 'code': CODE, 'serial': '0X2D00A0000000Q7'}, **(cfg or {})), keep, tls=kw.pop('tls', False),
                          rtsp_port=cam.port if cam else 1, video_fps=50, hub=h, **kw)
    if cam and hub: cam.go.clear()
    feed.start()
    reader = None
    t0 = time.time()
    while time.time() - t0 < seconds:
        if hub and reader is None:
            m = next((p for p in posts if p.get('cmd') == 'camera_stream'), None)
            if m: assert m['url'].startswith('http://127.0.0.1:'), m; reader = StreamReader(m['url'])
        if cam and hub and h.readers(): cam.go.set()
        if reader:
            for kind, head, data in reader.drain():
                assert kind == 'V'
                keep({'cmd': 'camera_video', 'codec': head['c'], 'frames': [{'k': head['k'], 't': head['t'], 'd': base64.b64encode(data).decode()}]})
        if pause and pause[0] <= time.time() - t0 < pause[1]: feed.paused = True
        elif pause: feed.paused = False
        if any(p.get('cmd') == 'camera_error' for p in posts): break
        time.sleep(0.02)
    feed.stop(); feed.join(3)
    if reader: reader.close()
    if h: h.stop()
    return posts, feed


def frames(posts):
    out = []
    for p in posts:
        if p.get('cmd') == 'camera_video':
            out += [(f['k'], f['t'], unb(f['d']), p['codec']) for f in p['frames']]
    return out


# ---- the parts
assert mod.camera_kind('03919A000000000') == 'jpeg' and mod.camera_kind('01P00A0') == 'jpeg' and mod.camera_kind('01S00') == 'jpeg' and mod.camera_kind('0309') == 'jpeg'
assert mod.camera_kind('0X2D00A') == 'rtsp' and mod.camera_kind('00M09A') == 'rtsp' and mod.camera_kind('094') == 'rtsp' and mod.camera_kind('') == 'rtsp'
assert mod.h264_codec(SPS) == 'avc1.%02X%02X%02X' % (SPS[1], SPS[2], SPS[3]) and mod.h264_codec(b'') == 'avc1.42E01E'
dep = mod.H264Depacketizer()
got = []
for p in H.packets(AUS, ext_every=3):                    # with header extensions now and then
    got += dep.push(p)
assert [k for _, k, _ in got] == [k for k, _ in AUS] and [n for _, _, n in got] == [au for _, au in AUS], 'every picture, as it was'
assert dep.lost == 0 and got[1][0] - got[0][0] == 3000
dep = mod.H264Depacketizer(SPS, PPS)
got = []
for p in H.packets(STRIPPED, stap=False): got += dep.push(p)
assert got[0][2][:2] == [SPS, PPS] and got[10][2][:2] == [SPS, PPS] and got[1][2] == STRIPPED[1][1], 'a key picture carries its parameter sets'
pk = H.packets(AUS)
padded = [p[:1] + p[1:] for p in pk]
padded[5] = bytes([pk[5][0] | 0x20]) + pk[5][1:] + b'\x00\x00\x03'                       # padding
dep = mod.H264Depacketizer(); got = []
for p in padded: got += dep.push(p)
assert [n for _, _, n in got] == [au for _, au in AUS], 'padding is not part of the picture'
dep = mod.H264Depacketizer(); got = []
for i, p in enumerate(pk):
    if i != 20: got += dep.push(p)
lost_pic = next(j for j in range(len(AUS)) if sum(1 for q in pk[:21] if q[1] & 0x80) == j)      # the picture packet 20 belongs to
keys = [i for i, (k, _) in enumerate(AUS) if k]
nxt = min(k for k in keys if k > lost_pic)
assert dep.lost == 1 and len(got) == len(AUS) - (nxt - lost_pic), (len(got), lost_pic, nxt)
assert got[lost_pic][1] is True, 'after the loss it goes on at the next key picture'
assert mod.H264Depacketizer().push(b'\x00' * 5) == [] and mod.H264Depacketizer().push(b'\x40' + b'\x00' * 20) == []
print('camera kinds, codec, RTP into pictures (FU-A, STAP-A, extensions, padding, a lost packet): ok')

# ---- a session: digest sign-in, SETUP of the video track, PLAY, every picture to the page, a keep-alive answered in between
cam = H.Camera(CODE, H.packets(STRIPPED), SPS, PPS, gap=0.02); cam.start()
posts, feed = run_feed(cam, seconds=2.5)
fr = frames(posts)
assert [m for m, _, _ in cam.log[:5]] == ['DESCRIBE', 'DESCRIBE', 'SETUP', 'PLAY'][:len(cam.log[:4])] and cam.log[0][0] == 'DESCRIBE', cam.log
assert any(p.get('cmd') == 'camera_status' and p.get('link') == 'online' and p.get('kind') == 'rtsp' for p in posts)      # (the page limits video cameras)
assert len(fr) == 30 and [k for k, _, _, _ in fr] == [k for k, _ in AUS], (len(fr), [k for k, *_ in fr][:12])
assert fr[0][2][:2] == [SPS, PPS] and fr[3][2] == STRIPPED[3][1] and fr[0][3] == mod.h264_codec(SPS)
assert abs((fr[1][1] - fr[0][1]) - 3000) < 1e-9
assert max(len(p['frames']) for p in posts if p.get('cmd') == 'camera_video') >= 1 and not any(p.get('cmd') == 'camera_error' for p in posts)
assert feed.kind == 'rtsp'
cam.stop()
print('an X2D-like camera: signed in (digest), set up, played, every picture to the page: ok')

# keep-alive: sent while playing (a short timeout here), and the reply in between the packets does no harm
cam = H.Camera(CODE, H.packets(STRIPPED), SPS, PPS, gap=0.05, loops=4); cam.start()
real = mod.RtspCamera.keep_alive
mod.RtspCamera.keep_alive = lambda self: (self.send('GET_PARAMETER', self.url) if time.time() - self.last_tx > 0.3 else None)
posts, _ = run_feed(cam, seconds=3.5)
mod.RtspCamera.keep_alive = real
assert cam.keepalives >= 3 and all(s == 'S77' for m, _, s in cam.log if m == 'GET_PARAMETER'), (cam.keepalives, cam.log[-3:])
assert len(frames(posts)) >= 50, len(frames(posts))
cam.stop()
# the keep-alive's own timing: within half the session's timeout, and never more than 25 s apart
class Sock:
    def __init__(self): self.out = []
    def sendall(self, b): self.out.append(b)
k = object.__new__(mod.RtspCamera); k.sock, k.cseq, k.session, k.auth, k.code, k.url = Sock(), 3, 'S77', None, CODE, 'rtsps://h:322/streaming/live/1'
k.timeout_s, k.last_tx = 60, time.time() - 10; k.keep_alive(); assert not k.sock.out, 'not yet'
k.last_tx = time.time() - 26; k.keep_alive(); assert k.sock.out and k.sock.out[0].startswith(b'GET_PARAMETER rtsps://h:322/streaming/live/1') and b'Session: S77' in k.sock.out[0]
k.sock.out.clear(); k.timeout_s, k.last_tx = 20, time.time() - 11; k.keep_alive(); assert k.sock.out, 'half of a 20 s timeout'
print('keep-alive sent and its reply read between the packets: ok')

# basic sign-in
cam = H.Camera(CODE, H.packets(AUS), SPS, PPS, digest=False); cam.start()
posts, _ = run_feed(cam, seconds=1.5)
assert len(frames(posts)) == 30 and cam.log[0][0] == 'DESCRIBE' and cam.log[1][0] == 'SETUP', cam.log
cam.stop()
# a wrong access code: said once, not tried forever
cam = H.Camera('another1', H.packets(AUS), SPS, PPS); cam.start()
posts, _ = run_feed(cam, seconds=3)
err = [p for p in posts if p.get('cmd') == 'camera_error']
assert err and err[0]['fatal'] and 'access code' in err[0]['message'], posts[-3:]
cam.stop()
print('basic sign-in; a wrong access code is said: ok')

# a lost packet: the pictures up to the next key picture are not sent (the page could not decode them)
cam = H.Camera(CODE, H.packets(AUS), SPS, PPS, drop=[20]); cam.start()
posts, _ = run_feed(cam, seconds=1.5)
fr = frames(posts)
assert len(fr) == len(AUS) - (nxt - lost_pic) and fr[lost_pic][0] is True, (len(fr), lost_pic, nxt)
cam.stop()
# hidden page: nothing goes out, and when it is back the pictures start at a key picture
cam = H.Camera(CODE, H.packets(AUS), SPS, PPS, gap=0.05, loops=3); cam.start()
posts, _ = run_feed(cam, seconds=4.0, pause=(0.6, 1.3))     # (back in the middle of the clip: where it starts again it reads as lost packets)
fr = frames(posts)
# Where the hidden time falls is found by when the pictures came out, not by a jump in their times: the clip plays over and over with the
# same times, so a skip of exactly one round of it leaves no jump at all.
gap_idx = sum(len(p['frames']) for p in posts if p.get('cmd') == 'camera_video' and p['_at'] < 0.75)
assert 0 < gap_idx < len(fr) and fr[gap_idx][0] is True, ('after the hidden time it starts at a key picture', gap_idx, [k for k, *_ in fr])
pics_sent = cam.sent * len(AUS) // len(H.packets(AUS))
assert pics_sent >= len(fr) + 10, ('the pictures sent while it was hidden were not passed on later', pics_sent, len(fr))
assert not [p for p in posts if p.get('cmd') == 'camera_video' and 0.75 < p['_at'] < 1.25], 'nothing is sent while the page is hidden'
cam.stop()
print('a lost packet costs the pictures to the next key one; hidden, nothing is sent, and it starts again at a key picture: ok')

# the kind of camera: an A1-like serial whose picture port refuses is tried as video (and a refused video port as pictures)
closed = socket.socket(); closed.bind(('127.0.0.1', 0)); cport = closed.getsockname()[1]; closed.close()
cam = H.Camera(CODE, H.packets(AUS), SPS, PPS); cam.start()
posts, feed = run_feed(cam, cfg={'serial': '01P00A000000001'}, seconds=1.5, port=cport)
assert feed.kind == 'rtsp' and feed.switched and len(frames(posts)) == 30, (feed.kind, posts[-2:])
cam.stop()
print('the kind follows the serial number, and the other kind is tried when the port refuses: ok')

# RTSP in TLS, as the printer has it
if shutil.which('openssl'):
    cam = H.Camera(CODE, H.packets(AUS), SPS, PPS, tls=True); cam.start()
    posts, _ = run_feed(cam, seconds=2.0, tls=True)
    assert len(frames(posts)) == 30, (len(frames(posts)), posts[-2:])
    cam.stop()
    print('over TLS (the printer\'s self-signed certificate): ok')
# the diagnostics window's camera test, for a video camera
cam = H.Camera(CODE, H.packets(AUS), SPS, PPS, gap=0.02, loops=3); cam.start()
out = mod.probe_video_camera('127.0.0.1', CODE, tls=False, port=cam.port, wait=3)
assert 'verdict: the camera works' in out and 'first picture' in out and mod.h264_codec(SPS) in out, out
cam.stop()
cam = H.Camera('nope0000', H.packets(AUS), SPS, PPS); cam.start()
out = mod.probe_video_camera('127.0.0.1', CODE, tls=False, port=cam.port, wait=2)
assert 'access code' in out and 'LAN only liveview' in out, out
cam.stop()
print('the diagnostics camera test for a video camera: ok')
# no stream (the plugin could not start it, or the tab could not read it): a key picture now and then over messages, nothing more
cam = H.Camera(CODE, H.packets(AUS), SPS, PPS, gap=0.033, loops=6); cam.start()
posts, feed = run_feed(cam, seconds=5.0, hub=False)
vids = [p for p in posts if p.get('cmd') == 'camera_video']
assert feed.fallback and vids and all(len(p['frames']) == 1 and p['frames'][0]['k'] and p['frames'][0]['only'] for p in vids), vids[:2]
at = [p['_at'] for p in vids]; assert len(vids) <= 3 and all(b - a >= 2.9 for a, b in zip(at, at[1:])), at
cam.stop()
print('without the stream: a key picture every few seconds over messages: ok')
print('rtsp camera: all ok')
