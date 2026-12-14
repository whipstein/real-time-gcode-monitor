"""Every print that is sent shows its own slice. The same model sliced twice with other settings (same name, same layer count) is two
different G-codes: when a print is sent, or a new print starts on the printer, the tab switches to the right one instead of assuming
the one on screen. Real page, real plugin file. Needs playwright + chromium."""
import sys, os, json, shutil, time, queue, importlib.util, types, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mock'))
import orca
from playwright.sync_api import sync_playwright

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_sentpage_')
pdir = os.path.join(work, 'orca_plugins', 'playback'); os.makedirs(pdir)
shutil.copy(os.path.join('..', 'dist', DIST), pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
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
  window.__looks = 0;
  window.orca = { postMessage: function (d) { if (d && d.cmd === 'live_pick') window.__looks++; window.__toPy(JSON.stringify({channel:'orca',kind:'message',data:d===undefined?null:d})); },
                  onMessage: function (cb) { if (typeof cb === 'function') handlers.push(cb); } };
  window.__orcaDispatch = function (p) { var d = p ? p.data : null; for (var i = 0; i < handlers.length; i++) { try { handlers[i](d); } catch (e) { console.error(e); } } };
})();"""
errs, to_page, from_page = [], [], []


def pump(pg, ms=300):
    end = time.time() + ms / 1000
    while time.time() < end:
        try:
            m = outq.get(timeout=0.05)
            to_page.append(json.loads(m))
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


def settle(pg, ms):
    """pump, and then until the plugin has given its own last answer to every look (live_pick) the page asked for, and the G-code it chose is on
    screen. It answers from a thread, in its own time: an answer still on its way would land after the ones the test gives in its place."""
    pump(pg, ms)

    def done():
        asked = [m for m in from_page if m.get('cmd') == 'live_pick']
        answers = [m for m in to_page if m.get('cmd') == 'live_pick_result' and not m.get('searching')]
        if not len(asked) == len(answers) == pg.evaluate("()=>window.__looks"):
            return False
        last = answers[-1] if answers else {}
        return not last.get('found') or last.get('same') or pg.evaluate("()=>PlaybackApp._loadedStamp()") == last['stamp']
    assert done() or until(pg, done), ('every look is answered', [m for m in to_page if m.get('cmd') == 'live_pick_result'][-3:])


def slice_it(text, name):
    src = os.path.join(work, 'tmpgcode'); os.makedirs(src, exist_ok=True)
    path = os.path.join(src, 'plate_1.gcode'); open(path, 'w').write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=path, host='File', output_name=name)
    assert capture.execute(ctx).status, 'capture ran'
    page_cap.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, types.SimpleNamespace(code=orca.LifecycleEvtCode.Ok))
    return sorted(f[:-5] for f in os.listdir(CAP) if f.endswith('.json') and f != 'latest.json')[-1]


def shown(pg): return pg.evaluate("()=>document.getElementById('fileName').textContent")


def sent_event(kind='SendJobStarted'):
    page_cap.on_lifecycle_event(types.SimpleNamespace(name=kind), types.SimpleNamespace(name='Cylinder', source='send_job', code=None, device_id='X', job_id='1', msg=''))


def live_status(pg, state, total, job='Cylinder', task='', file=''):
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", {'cmd': 'live_status', 'link': 'online', 'state': state, 'layer': 5 if state == 'running' else -1,
                'total': total, 'percent': 10 if state == 'running' else -1, 'remaining_min': 3, 'job': job, 'file': file, 'task': task, 'stage': -1,
                'stage_text': '', 'error': 0, 'fans_absent': []})


first_text = open('bambu.gcode').read()
second_text = first_text + '; infill 25%\n'                      # the same model with other settings: same layers, other G-code

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist",       # (the tab reads the G-code from the plugin's local server: Chrome's own local-network permission off, OrcaSlicer's WebKit view has none)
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

    # 1) the first run is sliced and shown
    id1 = slice_it(first_text, 'Cylinder_PLA_4m43s.gcode')
    assert until(pg, lambda: shown(pg) == 'Cylinder_PLA_4m43s'), ('first slice shown', shown(pg))
    layers = json.load(open(os.path.join(CAP, id1 + '.json')))['layers']

    # 2) the same model is sliced again with other settings: nothing is offered and the screen keeps the first one
    id2 = slice_it(second_text, 'Cylinder_PLA_5m10s.gcode')
    assert id2 != id1 and json.load(open(os.path.join(CAP, id2 + '.json')))['layers'] == layers, 'same layer count'
    pump(pg, 1500)
    assert shown(pg) == 'Cylinder_PLA_4m43s', 'slicing alone does not replace what is on screen'
    print('re-sliced with other settings, same layer count: the screen waits: ok')

    # 3) the print is sent: the preview is the slice that was sent
    n = len(from_page)
    sent_event()
    assert until(pg, lambda: shown(pg) == 'Cylinder_PLA_5m10s'), ('the sent slice replaced the old one', shown(pg), [m for m in to_page if m.get('cmd') in ('print_sent', 'error')])
    assert any(m.get('cmd') == 'load_capture' and m['id'] == id2 for m in from_page[n:]), 'the tab asked for exactly that slice'
    note = [m for m in to_page if m.get('cmd') == 'print_sent'][-1]
    assert note['id'] == id2 and note['name'] == 'Cylinder_PLA_5m10s', note
    assert pg.evaluate("()=>document.getElementById('newSlice')") is None, 'there is no "newer slice" prompt at all'
    print('a sent print shows its own slice: ok')

    # 4) sent again (a print job after the send job): already on screen, nothing is loaded again
    n = len(from_page)
    sent_event('PrintJobStarted'); pump(pg, 1500)
    assert not [m for m in from_page[n:] if m.get('cmd') == 'load_capture'], 'not loaded twice'
    assert 'this is the slice on screen' in pg.evaluate("()=>document.getElementById('toast').textContent")

    # 5) the earlier slice is sent again later (printed from the history): it comes back
    # (OrcaSlicer sends the plate's current slice, so an earlier setting is sent by slicing it again)
    id3 = slice_it(first_text, 'Cylinder_PLA_4m43s.gcode')
    sent_event()
    assert until(pg, lambda: shown(pg) == 'Cylinder_PLA_4m43s' and any(m.get('cmd') == 'load_capture' and m['id'] == id3 for m in from_page)), shown(pg)
    print('and the one sent last is the one shown: ok')

    # 5b) more slicing changes nothing; a tab that starts empty shows the print that was sent, not the newest slice; the button still gives the newest
    id4 = slice_it(first_text + '; slicer test 9m59s\n', 'Cylinder_PLA_9m59s.gcode')
    pump(pg, 1500)
    assert shown(pg) == 'Cylinder_PLA_4m43s', ('slicing again keeps what was sent', shown(pg))
    assert pg.evaluate("()=>document.getElementById('newSlice')") is None
    seen = len(to_page)
    pg.reload(); pump(pg, 800)
    began = lambda cid: [m for m in to_page[seen:] if m.get('cmd') == 'gcode_begin' and m.get('cid') == cid]
    assert until(pg, lambda: began(id3)), ('a fresh tab loads the print that was sent', [m.get('cid') for m in to_page[seen:] if m.get('cmd') == 'gcode_begin'])
    pump(pg, 1500)
    assert not began(id4) and shown(pg) == 'Cylinder_PLA_4m43s', ('and not the newest slice', shown(pg))
    pg.click('#btnLatest')
    assert until(pg, lambda: shown(pg) == 'Cylinder_PLA_9m59s'), ('the button loads the newest slice', shown(pg))
    sent_event()                                                      # the next print sent is the newest slice: that is now the current one
    assert until(pg, lambda: shown(pg) == 'Cylinder_PLA_9m59s'), shown(pg)
    print('slicing changes nothing; a fresh tab shows the sent print; the button gives the newest slice: ok')

    # 6) Live: a print that starts after one that ended is looked at again, even with the same name and layer count
    pg.evaluate("()=>{PlaybackApp.live.on = true; PlaybackApp.live.link = 'online';}")
    live_status(pg, 'running', layers); settle(pg, 600)
    picks = lambda: [m for m in from_page if m.get('cmd') == 'live_pick']
    assert len(picks()) == 1, picks()
    live_status(pg, 'running', layers); settle(pg, 400)
    assert len(picks()) == 1, 'the same print is not looked at again and again'
    live_status(pg, 'finished', layers); settle(pg, 300)
    assert len(picks()) == 1
    live_status(pg, 'prepare', layers); settle(pg, 600)
    assert len(picks()) == 2, ('a new print starts: look again', picks())
    live_status(pg, 'running', layers, task='88'); settle(pg, 600)
    assert len(picks()) == 3, 'a job id the printer reports that is new is a new job as well'
    live_status(pg, 'running', layers, task='88', file='/data/Metadata/plate_3.gcode'); settle(pg, 600)
    assert len(picks()) == 4 and picks()[-1].get('file') == '/data/Metadata/plate_3.gcode' and picks()[-1].get('state') == 'running', ('the printer\'s file and state go to the plugin, and a new file is a new look', picks()[-1])
    print('Live looks again when a new print starts: ok')

    # 7) while the plugin looks for the printer's G-code (a plate file), the badge says so; only when it found none does it say there is none
    badge = lambda: pg.evaluate("()=>document.getElementById('liveBadge').textContent")
    live_status(pg, 'running', layers + 7, task='99'); settle(pg, 600)
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", {'cmd': 'live_pick_result', 'found': False, 'searching': True, 'reason': 'looking', 'job': 'Cylinder', 'total': layers + 7})
    settle(pg, 300)
    assert 'looking for the printer' in badge() and 'no saved slice' not in badge() and f'{layers + 7} layers' in badge(), badge()
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", {'cmd': 'live_pick_result', 'found': False, 'reason': 'none of the 3 saved slice(s) has 40 layers', 'job': 'Cylinder', 'total': layers + 7})
    settle(pg, 300)
    assert 'this print’s G-code is not here' in badge() and 'looking for' not in badge(), badge()
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", {'cmd': 'live_pick_result', 'found': False, 'searching': True, 'reason': 'looking', 'job': 'Cylinder', 'total': layers + 7})
    settle(pg, 200)
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", {'cmd': 'live_pick_result', 'found': True, 'same': True, 'stamp': 'k1', 'name': 'x', 'layers': layers + 7, 'sent': True, 'when': 'now'})
    settle(pg, 300)
    assert 'looking for' not in badge() and 'no saved slice' not in badge(), ('found: neither', badge())
    print('the badge says it is looking, not that there is no slice, while the plugin looks: ok')

    # 8) the plates of one project share a layer count: the printer's percent and minutes left tell them apart. The tab sends them, and when the
    #    first look came before the printer had reported them, looks once more when it has (3 times at most, only while it still shows what the look chose)
    def st8(state, percent, remain, task):
        pg.evaluate("m => PlaybackApp.onHostMessage(m)", {'cmd': 'live_status', 'link': 'online', 'state': state, 'layer': 5 if state == 'running' else -1, 'total': layers,
                    'percent': percent, 'remaining_min': remain, 'job': 'Plates', 'file': '', 'task': task, 'stage': -1, 'stage_text': '', 'error': 0, 'fans_absent': []})
    shown_stamp = [m for m in to_page if m.get('cmd') == 'gcode_begin'][-1]['stamp']
    pg.evaluate("()=>{PlaybackApp.live.pickStamp = ''}")
    n0 = len(picks())
    st8('prepare', -1, -1, '801'); settle(pg, 600)
    assert len(picks()) == n0 + 1 and picks()[-1]['pct'] == -1 and picks()[-1]['remain'] == -1, ('nothing known yet: -1 for both', picks()[-1])
    reply = {'cmd': 'live_pick_result', 'found': True, 'same': True, 'stamp': shown_stamp, 'name': 'x', 'layers': layers, 'sent': True, 'when': 'now', 'alike': 3, 'timed': False}
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", reply); settle(pg, 200)
    st8('running', 5, 30, '801'); settle(pg, 400)
    assert len(picks()) == n0 + 1, 'not at once: the plugin was only just asked'
    pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9}")
    st8('running', 5, 30, '801'); settle(pg, 600)
    assert len(picks()) == n0 + 2 and picks()[-1]['pct'] == 5 and picks()[-1]['remain'] == 30 and picks()[-1]['state'] == 'running', ('the printer\'s numbers go along', picks()[-1])
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", reply); settle(pg, 200)
    for k in (3, 4):                                                     # still no evidence (the plugin said timed: false): two more looks, then it stops
        pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9}")
        st8('running', 6, 29, '801'); settle(pg, 500)
        assert len(picks()) == n0 + k, (k, len(picks()) - n0)
        pg.evaluate("m => PlaybackApp.onHostMessage(m)", reply); settle(pg, 200)
    pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9}")
    st8('running', 7, 28, '801'); settle(pg, 500)
    assert len(picks()) == n0 + 4, ('after three more looks it stops asking', len(picks()) - n0)
    st8('prepare', -1, -1, '802'); settle(pg, 500)                         # a new job starts over
    assert len(picks()) == n0 + 5
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", dict(reply, timed=True)); settle(pg, 200)
    pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9}")
    st8('running', 8, 27, '802'); settle(pg, 500)
    assert len(picks()) == n0 + 5, 'the minutes decided it: no more looks'
    st8('prepare', -1, -1, '803'); settle(pg, 500)
    assert len(picks()) == n0 + 6
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", reply); settle(pg, 200)
    pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9; PlaybackApp.live.pickStamp = 'k-other'}")
    st8('running', 9, 26, '803'); settle(pg, 500)
    assert len(picks()) == n0 + 6, 'the tab shows something else now (the user loaded it): it is left alone'
    print('the tab sends the printer\'s percent and minutes left, and looks again once when the first look had none: ok')

    # 9) a slice that has the printer's layer count but not its time (another plate of the project): the tab sends the printer's speed, looks
    #    again when the plugin says to (even with only one slice that has the count), and says in the badge that what it shows may not be the print
    def st9(percent, remain, task, speed=100, name='Standard', state='running'):
        pg.evaluate("m => PlaybackApp.onHostMessage(m)", {'cmd': 'live_status', 'link': 'online', 'state': state, 'layer': 5 if state == 'running' else -1, 'total': layers,
                    'percent': percent, 'remaining_min': remain, 'job': 'Plate_three', 'file': 'Plate_three.gcode.3mf', 'task': task, 'stage': -1, 'stage_text': '',
                    'error': 0, 'fans_absent': [], 'speed_pct': speed, 'speed_name': name})
    stamp9 = [m for m in to_page if m.get('cmd') == 'gcode_begin'][-1]['stamp']
    pg.evaluate("()=>{PlaybackApp.live.pickStamp = ''}")
    n9 = len(picks())
    st9(-1, -1, '901', speed=166, name='Ludicrous', state='prepare'); settle(pg, 600)
    assert len(picks()) == n9 + 1 and picks()[-1]['speed'] == 1.66, ('the printer\'s speed mode goes along, as a share of Standard', picks()[-1])
    st9(-1, -1, '902', speed=0, name='', state='prepare'); settle(pg, 600)
    assert picks()[-1]['speed'] == 0, 'not reported: 0'
    one = {'cmd': 'live_pick_result', 'found': True, 'same': True, 'stamp': stamp9, 'name': 'x', 'layers': layers, 'sent': False, 'when': 'now', 'alike': 1, 'timed': False,
           'misfit': False, 'recheck': True}
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", one); settle(pg, 200)
    n9 = len(picks())
    pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9}")
    st9(12, 150, '902'); settle(pg, 600)
    assert len(picks()) == n9 + 1 and picks()[-1]['pct'] == 12 and picks()[-1]['remain'] == 150, ('one slice has the count, and the plugin could not check it yet: look again with the numbers', picks()[-1])
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", dict(one, recheck=False)); settle(pg, 200)
    pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9}")
    st9(13, 148, '902'); settle(pg, 500)
    assert len(picks()) == n9 + 1, 'checked and fits: no more looks'
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", dict(one, misfit=True, recheck=True)); settle(pg, 300)
    assert 'does not fit the printer' in badge() and 'may not be the print that is running' in badge(), badge()
    assert pg.evaluate("()=>document.getElementById('liveBadge').className").count('warn') == 1, 'a warning'
    st9(14, 146, '902'); settle(pg, 500)
    assert len(picks()) == n9 + 2, 'it does not fit and nothing better was found: look again (the plugin does the searching, at its own pace)'
    assert 'this print’s G-code is not here: looking again shortly' in badge(), ('the plugin\'s answer to that look: no slice is the print, so nothing is shown (build 84)', badge())
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", dict(one, misfit=True, recheck=True)); settle(pg, 200)
    pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9}")
    st9(15, 144, '902'); settle(pg, 500)
    assert len(picks()) == n9 + 3, 'a third look'
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", dict(one, misfit=True, recheck=True)); settle(pg, 200)
    pg.evaluate("()=>{PlaybackApp.live.pickAt = -1e9}")
    st9(15, 143, '902'); settle(pg, 500)
    assert len(picks()) == n9 + 3, 'three looks at most'
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", dict(one, misfit=True, recheck=True, stamp='k-not-on-screen')); settle(pg, 300)
    st9(16, 142, '902'); settle(pg, 300)
    assert 'does not fit the printer' not in badge(), ('only for the slice that is on screen', badge())
    pg.evaluate("m => PlaybackApp.onHostMessage(m)", dict(one, misfit=False, recheck=False)); settle(pg, 300)
    st9(17, 140, '902'); settle(pg, 300)
    assert 'does not fit the printer' not in badge(), badge()
    print('the tab sends the printer\'s speed, looks again when the plugin could not check or found a misfit, and warns while what it shows does not fit: ok')

    b.close()
print('\n'.join(errs) or 'no page errors')
assert not errs, errs
print('sent page: all ok')
