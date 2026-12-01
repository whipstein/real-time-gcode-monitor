"""The camera box with a printer that sends H.264 video (X1/H2/P2/X2): the page decodes it (WebCodecs) and draws the pictures; it starts
at a key picture; the box takes the video's shape; pictures (A1/P1) after it are shown as before; a web view without WebCodecs says so.
Browser test (real decoding: the page is served over https, as WebCodecs needs a secure context, which OrcaSlicer's file:// page is);
run after `python3 build.py`. Needs ffmpeg."""
import base64, sys, os
from playwright.sync_api import sync_playwright
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import h264_stub as H
import importlib.util, tempfile, shutil, time, json
from hub_reader import free_port
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mock'))
import orca
_w = tempfile.mkdtemp(prefix='orca_cvp_'); _pd = os.path.join(_w, 'orca_plugins', 'p'); os.makedirs(_pd)
shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'dist', 'orca_playback.py'), _pd)
_spec = importlib.util.spec_from_file_location('cvp_mod', os.path.join(_pd, 'orca_playback.py')); mod = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(mod)

html = open('../dist/playback.html').read()
A1 = open('bambu.gcode').read()
AUS = H.clip(30, 10)
SPS = AUS[0][1][0]
CODEC = 'avc1.%02X%02X%02X' % (SPS[1], SPS[2], SPS[3])
FR = [{'k': k, 't': 1000 + i * 3000, 'd': base64.b64encode(b''.join(b'\x00\x00\x00\x01' + n for n in au)).decode()} for i, (k, au) in enumerate(AUS)]
JPEG = open('../test/fixtures/cam.jpg', 'rb').read() if os.path.exists('../test/fixtures/cam.jpg') else None
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(typeof m === 'string' ? JSON.parse(m) : m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""
SETTINGS = {'cmd': 'live_settings', 'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': '0X2D', 'has_code': True, 'running': False,
            'printers': [{'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': '0X2D', 'has_code': True}]}

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist",       # (Chrome's own local-network permission off: OrcaSlicer's WebKit view has none)
                                    "--disable-features=LocalNetworkAccessChecks,PrivateNetworkAccessSendPreflights,PrivateNetworkAccessRespectPreflightResults,BlockInsecurePrivateNetworkRequests"]); errs = []
    def page(extra=''):
        pg = b.new_page(viewport={'width': 1300, 'height': 800}, ignore_https_errors=True); pg.on('pageerror', lambda e: errs.append(str(e)))
        pg.add_init_script(INIT + extra)
        pg.route('http://localhost:8123/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://localhost:8123/'); pg.wait_for_timeout(300)
        pg.evaluate("t=>PlaybackApp.loadText(t,{name:'x.gcode'})", A1); pg.wait_for_timeout(500)
        pg.evaluate("m=>PlaybackApp.onHostMessage(m)", SETTINGS)
        pg.evaluate("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(200)
        return pg
    pg = page()
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    vid = lambda: ev("()=>PlaybackApp._vid()")
    send = lambda frames, codec=CODEC: ev("m=>PlaybackApp.onHostMessage(m)", {'cmd': 'camera_video', 'codec': codec, 'frames': frames})
    assert ev("()=>window.isSecureContext && typeof VideoDecoder !== 'undefined'")
    assert any(m.get('cmd') == 'camera_start' for m in ev("()=>window.__got"))
    # pictures that come before a key picture cannot be decoded: dropped
    send(FR[3:6]); pg.wait_for_timeout(300)
    v = vid(); assert v['fed'] == 0 and v['dropped'] == 3 and v['drawn'] == 0, v
    for i in range(0, 30, 5):
        send(FR[i:i + 5]); pg.wait_for_timeout(60)
    pg.wait_for_timeout(800)
    v = vid()
    assert v['fed'] == 30 and v['drawn'] >= 28 and v['errors'] == 0 and v['codec'] == CODEC, v
    assert v['w'] == H.W and v['h'] == H.H and v['shown'], v
    px = ev("()=>{ const c = document.getElementById('pipVid'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let s = 0; for (let i = 0; i < d.length; i += 4) s += d[i] + d[i+1] + d[i+2]; return s / (d.length / 4); }")
    assert px > 60, ('the picture is drawn (the test pattern is bright)', px)
    ratio = ev("()=>getComputedStyle(document.getElementById('pipView')).aspectRatio")
    assert ratio.replace(' ', '') in ('1.3333333333333333', '4/3', '1.33333') or abs(eval(ratio.split('/')[0]) - 4 / 3) < 1e-3, ratio
    assert ev("()=>document.getElementById('pipMsg').textContent") == '', 'no message over the picture'
    rep = ev("()=>PlaybackApp.reportText()"); assert 'camera: video ' + CODEC in rep and 'WebCodecs yes' in rep and '30 fed' in rep, [l for l in rep.split('\n') if 'camera' in l]
    print('H.264 from the camera is decoded and drawn; it starts at a key picture; the box takes its shape: ok')

    # closing the box stops the decoder; opening it again starts at a key picture
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(100)
    assert vid()['on'] is False and ev("()=>document.getElementById('pip').hidden")
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(100)
    before = vid()['dropped']; send(FR[12:14]); pg.wait_for_timeout(200)
    assert vid()['dropped'] == before + 2, vid()
    send(FR[20:25]); pg.wait_for_timeout(400); assert vid()['drawn'] >= 32, vid()
    # a broken picture: the decoder fails or skips it, and the next key picture starts it again
    send([{'k': False, 't': 999999, 'd': base64.b64encode(b'\x00\x00\x00\x01\x41' + b'\xff' * 40).decode()}]); pg.wait_for_timeout(300)
    n = vid()['drawn']; send(FR[10:15]); pg.wait_for_timeout(500); assert vid()['drawn'] >= n + 4, vid()
    # A1/P1 pictures after video: the picture shows, the video canvas goes
    ev("m=>PlaybackApp.onHostMessage(m)", {'cmd': 'camera_frame', 'data': base64.b64encode(b'\xff\xd8\xff\xd9').decode()}); pg.wait_for_timeout(200)
    assert vid()['shown'] is False and vid()['on'] is False and ev("()=>document.getElementById('pipImg').getAttribute('src')").startswith('data:image/jpeg'), vid()
    print('closed and opened again, a broken picture, and pictures after video: ok')
    pg.close()

    # a web view without WebCodecs says why there is no picture
    pg = page("delete window.VideoDecoder; delete window.EncodedVideoChunk;")
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("m=>PlaybackApp.onHostMessage(m)", {'cmd': 'camera_video', 'codec': CODEC, 'frames': FR[:3]}); pg.wait_for_timeout(200)
    assert 'cannot decode video' in ev("()=>document.getElementById('pipMsg').textContent"), ev("()=>document.getElementById('pipMsg').textContent")
    rep = ev("()=>PlaybackApp.reportText()"); assert 'WebCodecs NO' in rep, [l for l in rep.split('\n') if 'camera' in l]
    print('without WebCodecs it says so: ok')
    pg.close()

    # ---- the stream: the plugin's local server, read by the page; H.264 and JPEG over it, decoded and drawn; no picture as a message
    hub = mod.CameraHub(ports=(free_port(),)); url = hub.url()
    pg = page()
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("m=>PlaybackApp.onHostMessage(m)", {'cmd': 'camera_stream', 'url': url})
    for _ in range(100):
        if hub.readers(): break
        time.sleep(0.03)
    assert hub.readers() == 1 and ev("()=>PlaybackApp._cs().reading"), ev("()=>PlaybackApp._cs()")
    for i, (k, au) in enumerate(AUS[3:6]):                       # before a key picture: dropped by the hub itself
        hub.publish(b'V', {'t': 1000 + (i + 3) * 3000, 'k': k, 'c': CODEC}, b''.join(b'\x00\x00\x00\x01' + n for n in au), key=k)
    for i, (k, au) in enumerate(AUS):
        hub.publish(b'V', {'t': 1000 + i * 3000, 'k': k, 'c': CODEC}, b''.join(b'\x00\x00\x00\x01' + n for n in au), key=k); time.sleep(0.01)
    pg.wait_for_timeout(1200)
    v = ev("()=>PlaybackApp._vid()"); c = ev("()=>PlaybackApp._cs()")
    assert c['records'] == 30 and v['fed'] == 30 and v['drawn'] >= 28 and v['w'] == H.W and v['shown'], (c, v)
    px = ev("()=>{ const c = document.getElementById('pipVid'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let s = 0; for (let i = 0; i < d.length; i += 4) s += d[i] + d[i+1] + d[i+2]; return s / (d.length / 4); }")
    assert px > 60, px
    rep = ev("()=>PlaybackApp.reportText()"); assert 'camera stream: reading, 30 pictures' in rep, [l for l in rep.split('\n') if 'camera' in l]
    jpg = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stream.jpg'), 'rb').read() if os.path.exists('stream.jpg') else None
    import subprocess
    jp = os.path.join(_w, 'p.jpg'); subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=size=64x48', '-frames:v', '1', jp], check=True)
    hub.publish(b'J', {}, open(jp, 'rb').read()); pg.wait_for_timeout(500)
    src = ev("()=>document.getElementById('pipImg').getAttribute('src') || ''")
    assert src.startswith('blob:') and ev("()=>PlaybackApp._vid().shown") is False, src
    assert ev("()=>{const i=document.getElementById('pipImg'); return i.naturalWidth}") == 64, 'the picture is shown'
    # closing the camera box stops reading; the tab hidden too
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(400)
    assert not ev("()=>PlaybackApp._cs().reading")
    for _ in range(50):
        if not hub.readers(): break
        time.sleep(0.05)
    assert hub.readers() == 0, 'the connection is closed'
    ev("()=>document.getElementById('camBtn').click()"); ev("m=>PlaybackApp.onHostMessage(m)", {'cmd': 'camera_stream', 'url': url}); pg.wait_for_timeout(300)
    assert ev("()=>PlaybackApp._cs().reading")
    ev("()=>PlaybackApp.onLeave('test')"); pg.wait_for_timeout(300); assert not ev("()=>PlaybackApp._cs().reading"), 'away: not reading'
    ev("()=>PlaybackApp.onReturn('test')")
    print('the stream: read by the page, video and pictures shown, closed with the box and when away: ok')

    # ---- a stream that cannot be read: the plugin is told (and sends a few pictures the old way)
    hub.stop()
    n0 = len([m for m in ev("()=>window.__got") if m.get('cmd') == 'camera_stream_failed'])
    ev("m=>PlaybackApp.onHostMessage(m)", {'cmd': 'camera_stream', 'url': 'http://127.0.0.1:%d/cam/x' % free_port()}); pg.wait_for_timeout(800)
    fails = [m for m in ev("()=>window.__got") if m.get('cmd') == 'camera_stream_failed']
    assert len(fails) == n0 + 1 and fails[-1]['why'], fails
    assert 'a picture now and then' in ev("()=>document.getElementById('pipMsg').textContent") or ev("()=>PlaybackApp._vid().drawn") > 0
    ev("m=>PlaybackApp.onHostMessage(m)", {'cmd': 'camera_stream', 'url': '', 'why': 'PermissionError'}); assert ev("()=>PlaybackApp._cs().failed") == 'PermissionError'
    print('a stream that cannot be read: the plugin is told: ok')
    assert errs == [], errs
    b.close()
print('camera video page: all ok')
