"""Capture history, which slice was sent, and picking the slice that is printing (what Live loads).
No browser needed. Run after `python3 build.py` (it loads dist/orca_playback.py; PLAYBACK_DIST=orca_playback_local.py
tests the local build)."""
import sys, os, json, types, time, queue, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import wait_for

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_cap_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('v_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from hub_reader import free_port
mod._CAMERA_HUB['hub'] = mod.CameraHub(ports=(free_port(),))      # its own local server: OrcaSlicer, if it is running, may hold the plugin's ports
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page, cap = PageCls(), CapCls()
posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
count = [0]


def gcode(layers, pad_lines=0, eol='\n', declared=True):
    out = ['; HEADER_BLOCK_START', '; Bambu Studio', 'G28', 'M190 S60']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}']
        if declared: out.append(f'; layer num/total_layer_count: {i + 1}/{layers}')
        out += [f'M73 L{i + 1}', f'G1 X{10 + i} Y10 E1 F1800']
        out += [f'; padding {j:06d} ' + 'x' * 40 for j in range(pad_lines)]
    return eol.join(out) + eol


def capture(name, text, host='File'):
    count[0] += 1
    src = os.path.join(work, f'src_{count[0]}.gcode')
    with open(src, 'w', newline='') as f: f.write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host=host, output_name=name + '.gcode')
    r = cap.execute(ctx)
    assert r.status == 'Success' and 'captured' in r.message, (r.status, r.message)
    return mod.read_capture_meta()


def drain(q):
    out = []
    while not q.empty(): out.append(q.get())
    return out


def fetch(url):
    import urllib.request
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.read()


def received(begin):
    """The G-code a gcode_begin brings: read once from the plugin's local server (its address), or in chunks over messages."""
    if begin.get('url'):
        assert begin['chunks'] == 0 and begin['reload'] in (True, False), begin
        data = fetch(begin['url'])
        assert len(data) == begin['size'], (len(data), begin['size'])
        return data.decode('utf-8', errors='replace')
    parts = {}
    while len(parts) < begin['chunks']:
        m = wait_for(posts, lambda m: m.get('cmd') == 'gcode_chunk'); parts[m['i']] = m['data']
    assert wait_for(posts, lambda m: m.get('cmd') == 'gcode_end')['id'] == begin['id']
    return ''.join(parts[i] for i in range(len(parts)))


# ---------------------------------------------------------------- 1. layers are counted while copying, whatever the block boundaries
big = capture('big', gcode(7, pad_lines=20000))                          # ~7 MB: layer markers fall on and between 1 MB blocks
assert os.path.getsize(big['path']) > 6_000_000
assert big['layers'] == 7 and big['layers_declared'] == 7, big
crlf = capture('crlf', gcode(9, pad_lines=9000, eol='\r\n'))
assert crlf['layers'] == 9 and crlf['layers_declared'] == 9, crlf
undeclared = capture('plain', gcode(5, declared=False).replace('; CHANGE_LAYER', ';LAYER_CHANGE'))
assert undeclared['layers'] == 5 and undeclared['layers_declared'] is None, undeclared
nonl = capture('nonl', gcode(3).rstrip('\n'))                           # the last line has no newline
assert nonl['layers'] == 3
assert open(big['path'], 'rb').read() == gcode(7, pad_lines=20000).encode(), 'the capture must be a byte-for-byte copy'
print('layers counted across block boundaries, CRLF, both marker styles, no final newline: ok')
shutil.rmtree(mod.CAPTURE_DIR)

# ---------------------------------------------------------------- 2. every slice is kept, latest.json points at the newest
A = capture('Cube_PLA', gcode(50)); B = capture('Vase_PLA', gcode(80)); C = capture('Bracket', gcode(50))
assert len({A['id'], B['id'], C['id']}) == 3 and all(os.path.isfile(m['path']) for m in (A, B, C))
assert [m['id'] for m in mod.list_captures()] == [C['id'], B['id'], A['id']], 'newest first'
assert mod.read_capture_meta()['id'] == C['id']
fast = [capture(f'q{i}', gcode(2))['id'] for i in range(5)]
assert len(set(fast)) == 5, 'captures in the same millisecond still get their own id'
shutil.rmtree(mod.CAPTURE_DIR)
A = capture('Cube_PLA', gcode(50)); B = capture('Vase_PLA', gcode(80)); C = capture('Bracket', gcode(50))
print('history kept, newest first, unique ids: ok')

# ---------------------------------------------------------------- 3. which slice was sent to a printer
assert mod.tag_sent('anything') is not None
sent = mod.list_captures()
assert [bool(m.get('sent')) for m in sent] == [True, False, False], 'with no name match the newest one is tagged'
shutil.rmtree(mod.CAPTURE_DIR)
A = capture('Cube_PLA', gcode(50)); B = capture('Vase_PLA', gcode(80)); C = capture('Bracket', gcode(50))
ctx = types.SimpleNamespace(name='Cube', source='print_job', code=None, device_id='X', job_id='1', msg='')
page.on_lifecycle_event(orca.LifecycleEvent.PrintJobStarted, ctx)       # the user sent the Cube, then sliced other things
metas = {m['id']: m for m in mod.list_captures()}
assert metas[A['id']].get('sent') and not metas[B['id']].get('sent') and not metas[C['id']].get('sent'), 'the Cube is the one that was sent'
assert metas[A['id']]['sent'][0]['source'] == 'print_job'
page.on_lifecycle_event(types.SimpleNamespace(name='SendJobStarted'), types.SimpleNamespace(name='Vase PLA', source='send_job'))
metas = {m['id']: m for m in mod.list_captures()}
assert metas[B['id']].get('sent'), 'a send job is recognised by name too'
page.on_lifecycle_event(orca.LifecycleEvent.ObjectAdded, ctx)           # other events change nothing
page.on_lifecycle_event(None, None)                                     # and a malformed one never raises
print('print and send jobs tag the slice that was sent: ok')

# ---------------------------------------------------------------- 3b. a print is sent: the tab is told which slice, and can ask for exactly that one
drain(posts)
C_json = os.path.join(mod.CAPTURE_DIR, C['id'] + '.json')
old = capture('Hex_PLA_4m10s', gcode(50))                              # the same model, sliced with other settings, same layer count
new = capture('Hex_PLA_5m02s', gcode(50) + '; infill 25%\n')
assert old['layers'] == new['layers'] == 50 and old['id'] != new['id']
page.on_lifecycle_event(types.SimpleNamespace(name='SendJobStarted'), types.SimpleNamespace(name='Hex', source='send_job', code=None, device_id='X', job_id='7', msg=''))
note = wait_for(posts, lambda m: m.get('cmd') == 'print_sent')
assert note['id'] == new['id'] and note['name'] == 'Hex_PLA_5m02s' and note['layers'] == 50 and note['when'], note
page.on_lifecycle_event(orca.LifecycleEvent.PrintJobStarted, types.SimpleNamespace(name='Hex', source='print_job', code=None, device_id='X', job_id='8', msg=''))
assert wait_for(posts, lambda m: m.get('cmd') == 'print_sent')['id'] == new['id'], 'a print job names the slice too'
time.sleep(0.2); drain(posts)
page.on_message({'cmd': 'load_capture', 'id': note['id'], 'quiet': True})       # the tab asks for it by id
begin = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
assert begin['stamp'] == 'k' + new['id'] and begin['cid'] == new['id'] and begin['name'] == 'Hex_PLA_5m02s', begin
text_new = open(new['path'], encoding='utf-8').read()
assert begin['url'].startswith('http://127.0.0.1:') and begin['reload'] is True, ('read from the local server, not sent as messages', begin)
assert received(begin) == text_new and text_new.endswith('; infill 25%\n'), 'the slice that was sent, not the earlier one'
time.sleep(0.2); assert not [m for m in drain(posts) if m.get('cmd') in ('gcode_chunk', 'gcode_end')], 'nothing of it over messages'
import urllib.error


def gone(url):
    try:
        fetch(url)
    except urllib.error.HTTPError as e:
        return e.code == 404
    return False


assert gone(begin['url']), 'the address is read once: the plugin lets go of the G-code'
assert gone(begin['url'].rsplit('/', 1)[0] + '/' + 'x' * 32), 'an address it never gave is not served'
print('the G-code is read once from the local server, none of it over messages: ok')

# the tab could not read the address (OrcaSlicer's web view refused it): the same G-code comes in chunks over messages
ways0 = dict(page.gcode_ways)
page.on_message({'cmd': 'load_capture', 'id': new['id'], 'quiet': True})
b1 = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin'); assert b1['url'], b1
page.on_message({'cmd': 'gcode_fallback', 'id': b1['id'], 'why': 'Load failed'})
b2 = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
assert not b2.get('url') and b2['id'] > b1['id'] and (b2['stamp'], b2['cid'], b2['name']) == (b1['stamp'], b1['cid'], b1['name']), (b1, b2)
assert received(b2) == text_new, 'the same G-code, over messages'
assert gone(b1['url']), 'the address it could not read is let go'
page.on_message({'cmd': 'gcode_fallback', 'id': b1['id'], 'why': 'again'})       # an answer about an older one: nothing is sent again
time.sleep(0.4); assert not [m for m in drain(posts) if m.get('cmd') == 'gcode_begin'], 'an older transfer is not sent again'
assert page.gcode_ways['server'] == ways0['server'] + 1 and page.gcode_ways['messages'] == ways0['messages'] + 1, page.gcode_ways
act = '\n'.join(page.activity())
assert 'over messages (last time over messages: the tab could not read it from the local server (Load failed))' in act, act
# a newer G-code supersedes one the tab has not read yet: its address is let go
page.transfer(new['path'], 1.0, 'one', 'capture', 'k1', True); s1 = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
page.transfer(old['path'], 1.0, 'two', 'capture', 'k2', True); s2 = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
assert gone(s1['url']) and received(s2) == open(old['path'], encoding='utf-8').read(), 'only the newest is served'
# no local server (OrcaSlicer refused it): over messages from the start, and the report says why
hub = mod.camera_hub(); hub.share_data = lambda *a, **k: ''; err0, hub.error = hub.error, 'PermissionError: refused'
try:
    page.transfer(new['path'], 1.0, 'three', 'capture', 'k3', True); s3 = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
    assert not s3.get('url') and received(s3) == text_new, s3
    assert 'last time over messages: no local server (PermissionError: refused)' in '\n'.join(page.activity())
finally:
    del hub.share_data; hub.error = err0
print('the tab cannot read the local server, or there is none: the G-code comes over messages: ok')
page.on_message({'cmd': 'load_capture', 'id': old['id'], 'quiet': True})        # any saved slice can be asked for
assert wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')['cid'] == old['id']
drain(posts)
for bad in ('', '../../etc/passwd', 'nope', None):
    page.on_message({'cmd': 'load_capture', 'id': bad})
    err = wait_for(posts, lambda m: m.get('cmd') == 'error')
    assert err['quiet'] is True and 'no longer saved' in err['message'], (bad, err)
# nothing saved, nothing to show
real = (mod.CAPTURE_DIR, mod.CAPTURE_META)
mod.CAPTURE_DIR = os.path.join(work, 'empty'); mod.CAPTURE_META = os.path.join(mod.CAPTURE_DIR, 'latest.json'); os.makedirs(mod.CAPTURE_DIR)
drain(posts)
page.on_lifecycle_event(types.SimpleNamespace(name='SendJobStarted'), types.SimpleNamespace(name='Hex', source='send_job'))
time.sleep(0.3); assert not [m for m in drain(posts) if m.get('cmd') == 'print_sent'], 'nothing saved, nothing to show'
mod.CAPTURE_DIR, mod.CAPTURE_META = real
for m in (old, new):                                                    # and the section leaves the history as it found it
    for path in (m['path'], os.path.join(mod.CAPTURE_DIR, m['id'] + '.json')): os.remove(path)
mod.write_json(mod.CAPTURE_META, json.load(open(C_json)))
print('a sent print tells the tab its own slice, which can be loaded by id: ok')

# ---------------------------------------------------------------- 4. picking the print on the printer
metas = mod.list_captures()
pick = lambda job, total: mod.pick_capture(metas, job, total)
assert pick('Cube', 50)[0]['id'] == A['id'], 'the layer count and the name'
assert pick('Bracket', 50)[0]['id'] == C['id'], 'a name beats "was sent" among the same layer count'
assert pick('mystery job', 50)[0]['id'] == A['id'], 'same layer count, no name: the one that was sent, not the newest'
assert pick('Vase', 80)[0]['id'] == B['id']
assert pick('', 80)[0]['id'] == B['id']
assert pick('cube', 0)[0]['id'] == A['id'], 'no layer count yet: name decides'
none, why = pick('Cube', 99)
assert none is None and 'none of the 3 saved slice' in why and '99 layers' in why, why
assert mod.pick_capture([], 'x', 10) == (None, 'no sliced G-code has been saved yet')
assert pick('ab', 50)[0]['id'] == A['id'], 'a very short name never matches by containment'
# the layer count the printer reports may be the declared one
odd = dict(C, id='odd', layers=51, layers_declared=50, time=C['time'] + 1, sent=[])
assert mod.pick_capture([odd], 'x', 50)[0]['id'] == 'odd'
print('picking by layer count, name, sent and recency: ok')

# ---------------------------------------------------------------- 5. the tab answers a pick and sends that G-code
text_a = open(A['path'], encoding='utf-8').read()
drain(posts)
page.on_message({'cmd': 'live_pick', 'job': 'Cube', 'total': 50, 'have': ''})
res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert res['found'] and not res['same'] and res['stamp'] == 'k' + A['id'] and res['sent'] is True and res['name'] == 'Cube_PLA', res
begin = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
assert begin['stamp'] == 'k' + A['id'] and begin['name'] == 'Cube_PLA' and begin['size'] == len(text_a), begin
assert received(begin) == text_a, 'the picked G-code arrives intact'
page.on_message({'cmd': 'live_pick', 'job': 'Cube', 'total': 50, 'have': res['stamp']})     # already showing it
res2 = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert res2['found'] and res2['same'], res2
time.sleep(0.5); assert not [m for m in drain(posts) if m.get('cmd') == 'gcode_begin'], 'nothing is sent again'
page.on_message({'cmd': 'live_pick', 'job': 'Unknown', 'total': 123, 'have': 'k' + A['id']})
res3 = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert res3['found'] is False and '123 layers' in res3['reason'] and res3['total'] == 123, res3
page.on_message({'cmd': 'live_pick', 'job': 'x', 'total': 'not a number', 'have': ''})
assert wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')['found'] in (True, False), 'a bad total is tolerated'
print('the tab sends the picked G-code, only when it is not already shown, and reports no match: ok')

# ---------------------------------------------------------------- 6. old slices go, the last sent one stays
shutil.rmtree(mod.CAPTURE_DIR)
old = capture('Old_print', gcode(30))
mod.tag_sent('Old_print', 'print_job')                                  # still printing, a day later
for i in range(14):
    capture(f'later_{i}', gcode(4))
kept = mod.list_captures()
assert len(kept) == mod.HISTORY_MAX + 1 and old['id'] in {m['id'] for m in kept}, [m['name'] for m in kept]
gone = sorted(set(os.listdir(mod.CAPTURE_DIR)) - {m['id'] + e for m in kept for e in ('.gcode', '.json')} - {'latest.json'})
assert not gone, f'files of pruned captures were left behind: {gone}'
assert mod.read_capture_meta()['name'] == 'later_13'
assert mod.pick_capture(kept, 'Old_print', 30)[0]['id'] == old['id'], 'the print that is running can still be found'
print('pruning keeps the newest 12 and the one last sent, and cleans up its files: ok')
saved = mod.HISTORY_BYTES; mod.HISTORY_BYTES = 120_000                  # a byte budget as well
for i in range(4): capture(f'fat_{i}', gcode(3, pad_lines=900))
kept = mod.list_captures()
assert sum(m['size'] for m in kept if m['id'] != old['id'] and m['name'] != 'fat_3') <= 120_000 + 1 and kept[0]['name'] == 'fat_3', [(m['name'], m['size']) for m in kept]
assert old['id'] in {m['id'] for m in kept}
mod.HISTORY_BYTES = saved
print('the byte budget is respected: ok')

# ---------------------------------------------------------------- 7. a capture made by an older version still works
shutil.rmtree(mod.CAPTURE_DIR); os.makedirs(mod.CAPTURE_DIR)
with open(os.path.join(mod.CAPTURE_DIR, 'latest.gcode'), 'w') as f: f.write(gcode(6))
with open(mod.CAPTURE_META, 'w') as f: json.dump({'name': 'legacy_print', 'host': 'File', 'time': time.time()}, f)
meta = mod.read_capture_meta()
assert meta['path'].endswith('latest.gcode') and meta['name'] == 'legacy_print'
assert [m['id'] for m in mod.list_captures()] == ['legacy']
src = page.pick_source(allow_temp=False); assert src[0].endswith('latest.gcode') and src[3] == 'capture'
assert mod.tag_sent('legacy_print') is not None and mod.read_capture_meta()['sent'], 'tagging works on it too'
new = capture('fresh', gcode(2))
assert not os.path.exists(os.path.join(mod.CAPTURE_DIR, 'latest.gcode')), 'the old single file is cleaned up'
assert mod.read_capture_meta()['id'] == new['id']
print('captures from before the history still work and are cleaned up: ok')

# ---------------------------------------------------------------- 8. the tab's own "latest slice" is the newest capture
st = page.status()['latest']
assert st and st['stamp'].startswith('c') and st['name'] == 'fresh', st
shutil.rmtree(mod.CAPTURE_DIR); os.makedirs(mod.CAPTURE_DIR)
assert mod.tag_sent('nothing') is None and mod.list_captures() == [] and mod.read_capture_meta() is None
# ---------------------------------------------------------------- 9. the print last sent is the tab's current print, whatever is sliced after
shutil.rmtree(mod.CAPTURE_DIR); os.makedirs(mod.CAPTURE_DIR); drain(posts)
assert mod.current_capture() is None
S1 = capture('Cube_PLA_4m10s', gcode(40))
st = page.latest(); assert st and st['stamp'] == 'c%.3f' % S1['mtime'] and st['name'] == 'Cube_PLA_4m10s', ('nothing sent yet: the newest slice', st)
S2 = capture('Cube_PLA_5m02s', gcode(40) + '; infill 25%\n')
page.on_lifecycle_event(orca.LifecycleEvent.SendJobStarted, types.SimpleNamespace(name='Cube', source='send_job', code=None, device_id='X', job_id='1', msg=''))
assert mod.current_capture()['id'] == S2['id'], 'the slice that was sent'
for i in range(3):                                                      # slicing and opening other projects, any number of times
    capture('Other_%d' % i, gcode(10 + i))
cur = mod.current_capture(); assert cur['id'] == S2['id'], 'slicing does not change the current print'
want = {'stamp': 'k' + S2['id'], 'name': 'Cube_PLA_5m02s'}
for got in (page.latest(), page.status()['latest']):
    assert got['stamp'] == want['stamp'] and got['name'] == want['name'] and got['when'], got
src = page.pick_source(allow_temp=False, current=True)
assert src[0] == cur['path'] and src[3] == 'capture' and src[4] == want['stamp'] and src[2] == 'Cube_PLA_5m02s', src
assert page.pick_source(allow_temp=False)[0] != cur['path'], 'without `current`, the newest slice'


def loaded(**kw):
    drain(posts); page.on_message(dict({'cmd': 'load_latest'}, **kw))
    b = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
    received(b)
    return b


b = loaded(quiet=True, auto=True)
assert b['cid'] == S2['id'] and b['stamp'] == want['stamp'] and b['name'] == 'Cube_PLA_5m02s', ('the tab on its own gets the sent print', b)
b = loaded(quiet=False)
assert b['cid'] == mod.read_capture_meta()['id'] and b['cid'] != S2['id'], ('the button gets the newest slice', b)
b = loaded(quiet=True)
assert b['cid'] != S2['id'], 'quiet alone is not the tab asking for itself'
# a second print is sent: it takes over
page.on_lifecycle_event(orca.LifecycleEvent.PrintJobStarted, types.SimpleNamespace(name='Other 2', source='print_job', code=None, device_id='X', job_id='2', msg=''))
cur = mod.current_capture(); assert cur['name'] == 'Other_2', cur
assert loaded(quiet=True, auto=True)['cid'] == cur['id']
# kept through pruning, however many slices follow
for i in range(mod.HISTORY_MAX + 3): capture('Later_%d' % i, gcode(5))
assert mod.current_capture()['id'] == cur['id'], 'the current print survives pruning'
# if its files are gone, the tab falls back to the newest slice
for f in os.listdir(mod.CAPTURE_DIR):
    if f.startswith(cur['id']): os.remove(os.path.join(mod.CAPTURE_DIR, f))
assert mod.current_capture() is None, 'the earlier sent slice was pruned long ago, so nothing is current'
st = page.latest(); assert st and st['stamp'].startswith('c') and st['name'].startswith('Later_'), ('the newest slice', st)
print('the print last sent is the current print until another is sent: ok')


print('live capture: all ok')
