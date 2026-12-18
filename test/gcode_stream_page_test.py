"""The G-code the tab shows is read from the plugin's local server (CameraHub), not sent as messages: every message is a script
OrcaSlicer's web view compiles and keeps, and a large print sent that way stayed in its memory. When the tab cannot read the address
(the web view refused it, the server cut it short) the plugin sends it the old way, in chunks over messages, and the problem report
says so. Real page, real plugin file. Needs playwright + chromium; run after `python3 build.py` and `python3 gen_gcode.py bambu bambu.gcode`."""
import sys, os, json, shutil, time, queue, importlib.util, types, tempfile, threading
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from hub_reader import free_port
from playwright.sync_api import sync_playwright

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_gstream_')
pdir = os.path.join(work, 'orca_plugins', 'playback'); os.makedirs(pdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
mod._CAMERA_HUB['hub'] = mod.CameraHub(ports=(free_port(),))      # its own local server: OrcaSlicer, if it is running, may hold the plugin's ports
orca._registered[:] = []
orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page_cap, capture = PageCls(), CapCls()
CAP = os.path.join(pdir, '.captures')

outq = queue.Queue()
orca.pages.PagesPluginCapabilityBase.sender = outq.put
BRIDGE = r"""
(function () {
  var handlers = [];
  window.orca = { postMessage: function (d) { window.__toPy(JSON.stringify({channel:'orca',kind:'message',data:d===undefined?null:d})); },
                  onMessage: function (cb) { if (typeof cb === 'function') handlers.push(cb); } };
  window.__orcaDispatch = function (p) { var d = p ? p.data : null; for (var i = 0; i < handlers.length; i++) { try { handlers[i](d); } catch (e) { console.error(e); } } };
})();"""
errs, to_page, from_page, sizes = [], [], [], []


def pump(pg, ms=300):
    end = time.time() + ms / 1000
    while time.time() < end:
        try:
            m = outq.get(timeout=0.05)
            to_page.append(json.loads(m)); sizes.append(len(m))
            pg.evaluate("m => window.__orcaDispatch({data: JSON.parse(m)})", m)
        except queue.Empty:
            pg.wait_for_timeout(30)


def until(pg, test, ms=30000):
    end = time.time() + ms / 1000
    while time.time() < end:
        pump(pg, 150)
        if test():
            return True
    return False


def slice_it(text, name):
    src = os.path.join(work, 'tmpgcode'); os.makedirs(src, exist_ok=True)
    path = os.path.join(src, 'plate_1.gcode'); open(path, 'w').write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=path, host='File', output_name=name)
    assert capture.execute(ctx).status, 'capture ran'
    page_cap.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, types.SimpleNamespace(code=orca.LifecycleEvtCode.Ok))
    return sorted(f[:-5] for f in os.listdir(CAP) if f.endswith('.json') and f != 'latest.json')[-1]


def load(cid):
    threading.Thread(target=page_cap.send_capture, args=(cid, True), daemon=True).start()


def shown(pg): return pg.evaluate("()=>document.getElementById('fileName').textContent")
def gx(pg): return pg.evaluate("()=>PlaybackApp._gx()")
def since(n, cmd): return [m for m in to_page[n:] if m.get('cmd') == cmd]


base = open(os.path.join(here, 'bambu.gcode')).read()
big = base + ''.join(f'; padding {i:07d} ' + 'x' * 60 + '\n' for i in range(120000))      # ~9 MB: the kind of print that filled the web view's memory

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist",       # (Chrome's own local-network permission off: OrcaSlicer's WebKit view has none)
                                "--disable-features=LocalNetworkAccessChecks,PrivateNetworkAccessSendPreflights,PrivateNetworkAccessRespectPreflightResults,BlockInsecurePrivateNetworkRequests"])
    pg = b.new_page(viewport={'width': 1400, 'height': 860})
    pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
    pg.on('pageerror', lambda e: errs.append('pageerror: ' + str(e)))

    def _toPy(s):
        d = json.loads(s)['data']; from_page.append(d); page_cap.on_message(d)
    pg.expose_function('__toPy', _toPy)
    pg.add_init_script(BRIDGE)
    pg.route('http://orca.local/', lambda r: r.fulfill(body=page_cap.get_ui(), content_type='text/html'))
    pg.goto('http://orca.local/'); pump(pg, 600)

    # 1) a large slice: the tab reads it from the local server; what crosses OrcaSlicer's message channel is a few hundred bytes
    n = len(to_page); s0 = len(sizes)
    cid1 = slice_it(big, 'Big_PLA_2h10m.gcode')
    assert until(pg, lambda: shown(pg) == 'Big_PLA_2h10m' and pg.evaluate("()=>!!PlaybackApp.job")), ('the large slice is shown', shown(pg), errs)
    begin = since(n, 'gcode_begin')[-1]
    assert begin['url'].startswith('http://127.0.0.1:') and begin['size'] == len(big.encode()) and begin['cid'] == cid1, begin
    assert not since(n, 'gcode_chunk') and not since(n, 'gcode_end'), 'none of it over messages'
    assert sum(sizes[s0:]) < 64 * 1024, ('the messages carry no G-code', sum(sizes[s0:]), len(big))
    assert gx(pg) == {'server': 1, 'messages': 0, 'fell': 0, 'why': '', 'other': 0}, gx(pg)
    full = pg.evaluate("()=>[PlaybackApp.job.moves, PlaybackApp.job.layers.length]")
    assert page_cap.gcode_ways['server'] == 1 and mod.camera_hub().files_served >= 1
    assert not any(isinstance(v[0], bytes) for v in mod.camera_hub().files.values()), 'the plugin let go of it once read'
    print(f'a {len(big) / 1e6:.1f} MB slice is read from the local server, {sum(sizes[s0:])} bytes of messages: ok')

    # 2) the tab cannot read the address (here: nothing listens there): it asks, and the same slice comes over messages
    hub = mod.camera_hub()
    dead = f'http://127.0.0.1:{free_port()}/file/{hub.token}/' + 'a' * 32
    hub.share_data = lambda *a, **k: dead
    cid2 = slice_it(base + '; second\n', 'Second_PLA.gcode')
    n = len(to_page); nf = len(from_page)
    load(cid2)
    assert until(pg, lambda: shown(pg) == 'Second_PLA'), ('shown after falling back', shown(pg), errs)
    fb = [m for m in from_page[nf:] if m.get('cmd') == 'gcode_fallback']
    assert len(fb) == 1 and fb[0]['why'] and fb[0]['id'] == since(n, 'gcode_begin')[0]['id'], fb
    began = since(n, 'gcode_begin')
    assert len(began) == 2 and began[0]['url'] == dead and not began[1].get('url') and began[1]['cid'] == cid2, began
    assert since(n, 'gcode_chunk') and since(n, 'gcode_end'), 'over messages'
    g = gx(pg); assert (g['server'], g['messages'], g['fell']) == (1, 1, 1) and g['why'] == fb[0]['why'], g
    rep = pg.evaluate("()=>PlaybackApp.reportText()")
    assert 'G-code from the plugin: 1 over the local server, 1 over messages; the local server could not be read 1 time, last: ' in rep, rep[:3000]
    act = '\n'.join(page_cap.activity())
    assert 'G-code to the tab: 1 over the local server, 1 over messages (last time over messages: the tab could not read it from the local server (' in act, act
    errs[:] = [e for e in errs if 'ERR_CONNECTION_REFUSED' not in e and 'Failed to fetch' not in e]     # (the refused read is expected)
    del hub.share_data
    print('the tab cannot read the address: it says so, and the same slice comes over messages: ok')

    # 3) the server cuts it short (fewer bytes than the file has): not shown half; it comes over messages
    real = hub.share_data
    hub.share_data = lambda data, *a, **k: real(bytes(data)[:len(data) // 2], *a, **k)
    cid3 = slice_it(base + '; third\n', 'Third_PLA.gcode')
    n = len(to_page); nf = len(from_page)
    load(cid3)
    assert until(pg, lambda: shown(pg) == 'Third_PLA'), ('shown after a short read', shown(pg), errs)
    fb = [m for m in from_page[nf:] if m.get('cmd') == 'gcode_fallback']
    assert len(fb) == 1 and 'bytes arrived' in fb[0]['why'], fb
    assert pg.evaluate("()=>[PlaybackApp.job.moves, PlaybackApp.job.layers.length]") == full, 'the whole file, not the half that arrived'
    del hub.share_data
    print('a short read is not shown: the slice comes over messages: ok')

    # 4) a newer slice while one is still being read: the newest is the one shown, and nothing is left waiting
    cid4 = slice_it(base + '; fourth\n', 'Fourth_PLA.gcode')
    cid5 = slice_it(base + '; fifth\n', 'Fifth_PLA.gcode')
    n = len(to_page); nf = len(from_page); g0 = gx(pg)
    page_cap.send_capture(cid4, True); page_cap.send_capture(cid5, True)
    assert until(pg, lambda: shown(pg) == 'Fifth_PLA'), shown(pg)
    pump(pg, 800)
    assert shown(pg) == 'Fifth_PLA' and not since(n, 'gcode_chunk'), ('the newest stays', shown(pg))
    assert pg.evaluate("()=>document.getElementById('busy').style.display") != 'grid', 'nothing left waiting'
    assert not [m for m in from_page[nf:] if m.get('cmd') == 'gcode_fallback'], 'the one superseded is not asked for again'
    assert gx(pg)['fell'] == g0['fell'] and gx(pg)['server'] == g0['server'] + 1, (g0, gx(pg))
    print('a newer slice supersedes one being read: ok')

    b.close()
print('\n'.join(errs) or 'no page errors')
assert not errs, errs
print('G-code over the local server: all ok')
