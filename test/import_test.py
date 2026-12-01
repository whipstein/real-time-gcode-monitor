"""A print sent from a plate file (OrcaSlicer opens one without slicing, so the capture step never sees its G-code): the G-code is taken
from OrcaSlicer's temp folder, the send is tied to it, and the printer's own job (its layer count) says which plate it was. No browser
needed. Run after `python3 build.py` (it loads dist/orca_playback.py; PLAYBACK_DIST=orca_playback_local.py tests the local build)."""
import sys, os, json, types, time, queue, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import wait_for

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_import_')
tmp = os.path.join(work, 'tmp'); os.makedirs(tmp)
tempfile.tempdir = tmp                                                   # OrcaSlicer's temp folder, as the plugin finds it
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('v_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page, cap = PageCls(), CapCls()
posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
PID = os.getpid()
count = [0]


def gcode(layers, pad=0):
    out = ['; HEADER_BLOCK_START', 'G28']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'G1 X{10 + i} Y10 E1 F1800']
    return '\n'.join(out + ['; pad'] * pad) + '\n'


def temp_plate(plate, layers, age=60.0, pid=PID, stamp='08_27_12', pad=0):
    """A plate's G-code in OrcaSlicer's temp folder, written `age` seconds ago."""
    d = os.path.join(tmp, f'orcaslicer_{os.getuid()}', 'orcaslicer_model', 'Mon_Nov_02', f'{stamp}#{pid}#7588', 'Metadata')
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f'.{pid}.{plate}.gcode')
    open(path, 'w').write(gcode(layers, pad))
    t = time.time() - age
    os.utime(path, (t, t))
    return path


def sliced(path):
    """OrcaSlicer's slicing hands the capture step this plate's G-code."""
    count[0] += 1
    src = os.path.join(work, f'src_{count[0]}.gcode')
    shutil.copy(path, src)
    r = cap.execute(types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host='File', output_name=path))
    assert r.status == 'Success' and 'captured' in r.message, (r.status, r.message)
    time.sleep(0.003)
    return mod.read_capture_meta()


def drain(q):
    out = []
    while not q.empty(): out.append(q.get())
    return out


def backdate(meta, seconds):
    """The capture was made `seconds` ago."""
    path = os.path.join(mod.CAPTURE_DIR, meta['id'] + '.json')
    data = json.load(open(path)); data['time'] -= seconds
    json.dump(data, open(path, 'w'))
    json.dump(data, open(os.path.join(mod.CAPTURE_DIR, 'latest.json'), 'w'))


def by_layers(n):
    return [m for m in mod.list_captures() if m['layers'] == n]


# ---- nothing in the temp folder
assert mod.temp_plate_files() == [] and mod.pending_temp_plates() == [] and mod.import_temp_plates() == []
assert '(no plate G-code found there' in '\n'.join(mod.temp_plate_report())
print('an empty temp folder: nothing to save: ok')

# ---- a plate file is opened: its plates are extracted, one of another OrcaSlicer session lies there too
p1 = temp_plate(1, 40, age=60)
p4 = temp_plate(4, 80, age=55)
p2 = temp_plate(2, 60, age=50)
temp_plate(1, 33, pid=PID + 1)                                           # another session's: never ours
assert [os.path.basename(r[0]) for r in mod.temp_plate_files()] == [f'.{PID}.2.gcode', f'.{PID}.4.gcode', f'.{PID}.1.gcode'], 'newest first, this session only'
made = mod.import_temp_plates()
assert sorted(m['layers'] for m in made) == [40, 60, 80], made
assert all(m['name'] == p[:-6] and m['host'] == 'File' and m['sent'] == [] for m, p in zip(sorted(made, key=lambda m: m['layers']), (p1, p2, p4))), made
assert abs(by_layers(80)[0]['time'] - os.path.getmtime(p4)) < 1e-3, 'dated when the file was written, not when it was copied'
assert [m['layers'] for m in mod.list_captures()] == [60, 80, 40], 'newest first, by when the G-code was made'
assert open(by_layers(80)[0]['path']).read() == gcode(80), 'a copy of the very file'
assert mod.import_temp_plates() == [] and mod.pending_temp_plates() == [], 'saved once'
assert open(os.path.join(mod.CAPTURE_DIR, 'latest.json')).read() and json.load(open(os.path.join(mod.CAPTURE_DIR, 'latest.json')))['layers'] == 60, 'latest.json stays the newest one'
print('plate G-code in the temp folder is saved as slices, once: ok')

# ---- the same file touched again is the same slice; another one at the same path is a new slice
t = time.time()
os.utime(p4, (t, t))
assert mod.pending_temp_plates() == [], 'touched, not changed: same size'
temp_plate(4, 90, age=1)
assert [r[0] for r in mod.pending_temp_plates()] == [p4], 'another G-code at the same path'
made = mod.import_temp_plates()
assert [m['layers'] for m in made] == [90] and len(by_layers(80)) == 0 and len(by_layers(90)) == 1, 'the earlier slicing of it, never sent, is replaced'
print('a changed file is a new slice (in place of the earlier one, not sent): ok')

# ---- what the slicing step saw is not saved again
p7 = temp_plate(7, 25, age=1)
assert [r[0] for r in mod.pending_temp_plates()] == [p7]
sliced(p7)
assert mod.pending_temp_plates() == [] and len(by_layers(25)) == 1
assert by_layers(25)[0]['name'] == p7[:-6]
print('a slice made by OrcaSlicer is not saved a second time: ok')

# ---- limits
big = temp_plate(8, 30, age=100, pad=200)
size = os.path.getsize(big)
keep_limit = mod.IMPORT_MAX_BYTES
mod.IMPORT_MAX_BYTES = size - 1
assert mod.import_temp_plates() == [] and not by_layers(30)
assert any('too big' in text for _, text in mod._IMPORT_LOG), mod._IMPORT_LOG
assert 'NOT SAVED AS A SLICE' in '\n'.join(mod.temp_plate_report()), mod.temp_plate_report()
mod.IMPORT_MAX_BYTES = keep_limit
assert [m['layers'] for m in mod.import_temp_plates()] == [30]
assert 'NOT SAVED AS A SLICE' not in '\n'.join(mod.temp_plate_report())
print('too big a file is left, and said so: ok')

# ---- two imports at once (the send's and the tab's look for the printer's job) save a plate once
import threading
real_store = mod.store_capture
mod.store_capture = lambda *a, **k: (time.sleep(0.4), real_store(*a, **k))[1]
temp_plate(9, 17, age=100)
results = []
workers = [threading.Thread(target=lambda: results.append(mod.import_temp_plates())) for _ in range(2)]
[w.start() for w in workers]; [w.join() for w in workers]
mod.store_capture = real_store
assert len(by_layers(17)) == 1 and sorted(len(r) for r in results) == [0, 1], (results, len(by_layers(17)))
print('two imports at once save a plate once: ok')

# ---- Matt's case: slices of another project were made, then a plate file is opened and a plate of it is sent
shutil.rmtree(mod.CAPTURE_DIR); os.makedirs(mod.CAPTURE_DIR)
for f in os.listdir(os.path.dirname(p1)): os.remove(os.path.join(os.path.dirname(p1), f))
newest_slice = sliced(temp_plate(5, 124, age=600))
backdate(newest_slice, 600)
assert mod.list_captures()[0]['layers'] == 124
a80 = temp_plate(1, 80, age=20)
b52 = temp_plate(2, 52, age=21)
drain(posts)
page.on_lifecycle_event(orca.LifecycleEvent.PrintJobStarted, types.SimpleNamespace(name=' B - PLA Pro Blue', source='print_job', code=None, device_id='X', job_id='8', msg=''))
sent = wait_for(posts, lambda m: m.get('cmd') == 'print_sent')
assert sent['layers'] == 80 and sent['id'] == by_layers(80)[0]['id'], ('the plate file\'s G-code, not the slice made before', sent)
assert mod.current_capture()['layers'] == 80
assert not by_layers(124)[0].get('sent'), 'the earlier slice was not what was sent'
why = mod._SENT_EVENTS[-1][4]
assert 'temp folder' in why and '2 plate G-code' in why, why
print('the send of a plate file is tied to the plate file\'s G-code: ok')

# ---- the job names no plate: the printer's layer count says which one it was
live = lambda total, state='running', job=' B - PLA Pro Blue', have='': (drain(posts), page.on_message({'cmd': 'live_pick', 'job': job, 'file': 'x.gcode.3mf', 'state': state, 'total': total, 'have': have}),
                                                                      wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and 'looking for this print' not in m.get('reason', '')))[2]
res = live(52, state='finished')
assert res['found'] and res['layers'] == 52 and mod.current_capture()['layers'] == 80, 'a job that is over proves nothing about the send'
res = live(52)
assert res['found'] and res['layers'] == 52 and res['sent'] is True and res['stamp'] == 'k' + by_layers(52)[0]['id'], res
assert mod.current_capture()['layers'] == 52, 'the send is the plate the printer is printing'
assert not by_layers(80)[0].get('sent'), 'and not the one it was first tied to'
row = mod._SENT_EVENTS[-1]
assert row[1] == 'printer' and row[3] == by_layers(52)[0]['id'] and '52 layers' in row[4], row
n = len(mod._SENT_EVENTS)
res = live(52, job='again')
assert len(mod._SENT_EVENTS) == n and mod.current_capture()['layers'] == 52, 'nothing moves when it already fits'
res = live(80)
assert res['found'] and mod.current_capture()['layers'] == 80, 'the printer\'s job follows to the other plate'
res = live(999)
assert not res['found'] and mod.current_capture()['layers'] == 80, 'no slice has it: nothing moves'
keep = mod.RETIE_WINDOW; mod.RETIE_WINDOW = 0.0
live(52)
assert mod.current_capture()['layers'] == 80, 'long after the send, a job on the printer is not the send'
mod.RETIE_WINDOW = keep
print('the printer\'s layer count ties the send to its plate: ok')

# ---- a job whose G-code was written after the last look is found when the tab asks for it
c33 = temp_plate(3, 33, age=2)
assert not by_layers(33)
res = live(33, job='another', state='prepare')
assert res['found'] and res['layers'] == 33 and by_layers(33), res
res = live(77)
assert not res['found'] and 'none of the' in res['reason'], res
print('the tab\'s look for the printer\'s job saves plate G-code it has not seen: ok')

# ---- the problem report
text = mod.report_text(page)
assert "-- plate G-code in OrcaSlicer's temp folder" in text and 'saved as a slice' in text, text
assert 'was saved as slice' in text and '-- prints sent' in text and "the printer's layer count" not in text
assert any(l.strip().startswith(time.strftime('%H')) and 'printer' in l and ' 52 layers' in l for l in text.splitlines()), text
temp_plate(6, 11, age=1)
tp = mod.pending_temp_plates()
assert len(tp) == 1 and 'NOT SAVED AS A SLICE' in '\n'.join(mod.temp_plate_report())
print('the report shows the temp folder and what became of it: ok')

# ---- a send with nothing in the temp folder is as before
for f in os.listdir(os.path.dirname(p1)): os.remove(os.path.join(os.path.dirname(p1), f))
before = mod.list_captures()[0]['id']
meta = mod.tag_sent('Part', 'send_job')
assert meta['id'] == before and 'the job\'s name does not say which plate' in mod._SENT_EVENTS[-1][4] and 'temp folder' not in mod._SENT_EVENTS[-1][4]
print('a send of a slice just made: tied to the newest, as before: ok')
shutil.rmtree(work, ignore_errors=True)
print('import: all ok')
