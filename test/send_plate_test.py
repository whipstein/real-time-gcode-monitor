"""The plate that was sent is the print: when a plate is sent, OrcaSlicer packs it into a plate file in its temp folder, and the G-code in it
is the print's own. The plugin finds that folder from the paths OrcaSlicer names (inside OrcaSlicer, this Python's own temp folder is another
one), saves the plate as a slice unless a saved slice already holds the same G-code, ties the send to it, and shows it for the printer's job
instead of another plate of the project that has the same layer count and the same minutes left (Matt's report: plate 2 of a project was
printing, plate 1's slice from the day before has 207 layers too, and was shown). No browser needed. Run after `python3 build.py`
(it loads dist/orca_playback.py; PLAYBACK_DIST=orca_playback_local.py tests the local build)."""
import sys, os, json, types, time, queue, hashlib, zipfile, importlib.util, tempfile, shutil, threading
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_sendplate_')
wrong = os.path.join(work, 'log'); os.makedirs(wrong)                    # what this Python takes for the temp folder: not where OrcaSlicer's files are
tempfile.tempdir = wrong
real_parent = os.path.join(work, 'var_T'); os.makedirs(real_parent)
REAL = os.path.join(real_parent, f'orcaslicer_{os.getuid()}')            # where they are (macOS: /var/folders/../T/orcaslicer_501)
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
FOLDER = os.path.join(REAL, 'orcaslicer_model', 'Sun_Nov_15', f'00_35_52#{PID}#3488', 'Metadata')
NAMES = {1: 'H3R6 Lid 1 | female V groove | variable layers', 2: 'H3R6 Lid 2 | male V | variable layers', 3: 'H3R6 Lid 3 | female V groove | variable layers'}


def gtext(layers, minutes, tag, steps=20):
    """A Bambu-style slice: `layers` layers, an M73 timeline running `minutes` down to 0; `tag` makes its content its own."""
    out = ['; HEADER_BLOCK_START', f'; total layer number: {layers}', f'; {tag}', '; HEADER_BLOCK_END', 'G28', 'M83', f'M73 P0 R{minutes}']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'M73 L{i + 1}', f'G1 X{10 + i} Y10 E1 F1800']
        p = round(100.0 * (i + 1) / layers)
        if p < 100: out.append(f'M73 P{p} R{max(0, round(minutes * (1 - p / 100.0)))}')
    return '\n'.join(out + ['M73 P100 R0']) + '\n'


def capture(name, text):
    """OrcaSlicer's slicing hands the capture step a plate's G-code."""
    count[0] += 1
    src = os.path.join(work, f'src_{count[0]}.gcode')
    open(src, 'w', newline='').write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host='File', output_name=name + '.gcode')
    assert cap.execute(ctx).status == 'Success'
    time.sleep(0.003)
    return mod.read_capture_meta()


def send_file(text, plate=2, age=2.0, n=7, names=NAMES, md5=True):
    """The plate file OrcaSlicer wrote when a plate was sent: .<pid>.<n>.3mf, holding the plate's G-code."""
    os.makedirs(FOLDER, exist_ok=True)
    path = os.path.join(FOLDER, f'.{PID}.{n}.3mf')
    plates = ''.join(f'<plate><metadata key="plater_id" value="{k}"/><metadata key="plater_name" value="{v.replace("&", "&amp;")}"/></plate>' for k, v in names.items())
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', '<Types/>')
        zf.writestr('Metadata/model_settings.config', f'<config>{plates}</config>')
        zf.writestr(f'Metadata/plate_{plate}.gcode', text)
        if md5: zf.writestr(f'Metadata/plate_{plate}.gcode.md5', hashlib.md5(text.encode()).hexdigest().upper())
    t = time.time() - age
    os.utime(path, (t, t))
    return path


def drain(q):
    out = []
    while not q.empty(): out.append(q.get())
    return out


def reset():
    shutil.rmtree(mod.CAPTURE_DIR, ignore_errors=True)
    shutil.rmtree(REAL, ignore_errors=True)
    mod._SENT_EVENTS.clear(); mod._SEND_SEEN.clear(); mod._IMPORT_LOG.clear(); mod._FILE_EVENTS.clear(); mod._TEMP_SEEN.clear()
    drain(posts)


def sent_event(name='H3R6_Full_Lids_0p6_H3R6 Lid 2  male V  variable layers'):
    page.on_lifecycle_event(types.SimpleNamespace(name='SendJobStarted'), types.SimpleNamespace(name=name, source='send_job'))


JOBN, FILEN = 'H3R6_full_enclosed_lids_parametric_v11_lids', 'H3R6_full_enclosed_lids_parametric_v11_lids.gcode.3mf'


def pick(pct, remain, total=23, speed=1.0, state='running', have=''):
    drain(posts)
    page.on_message({'cmd': 'live_pick', 'job': JOBN, 'file': FILEN, 'state': state, 'total': total, 'have': have, 'pct': pct, 'remain': remain, 'speed': speed})
    got, end = [], time.time() + 20
    while time.time() < end:
        try: m = posts.get(timeout=0.2)
        except queue.Empty: continue
        got.append(m)
        if m.get('cmd') == 'live_pick_result' and not m.get('searching'): return m, got
    raise AssertionError(got)


def slices(layers=None):
    return [m for m in mod.list_captures() if layers is None or m['layers'] == layers]


LID1, LID2 = gtext(23, 60, 'lid 1 female v10'), gtext(23, 60, 'lid 2 male v11')         # the same layers, the same minutes: only the G-code tells them apart

# ---------------------------------------------------------------- 1. where OrcaSlicer's temp folder is
reset()
path = send_file(LID2)
assert mod.temp_send_files() == [] and not any(r.startswith(REAL) for r in mod.temp_roots()), 'this Python looks in the wrong folder: nothing found'
gcode_path = os.path.join(FOLDER, f'.{PID}.7.gcode'); open(gcode_path, 'w').write(LID2)
page.on_lifecycle_event(types.SimpleNamespace(name='GCodeExportFinished'), types.SimpleNamespace(name='export', msg=gcode_path))
assert REAL in mod.temp_roots(), mod.temp_roots()
assert [row[0] for row in mod.temp_send_files()] == [path] and [row[0] for row in mod.temp_plate_files()] == [gcode_path], 'an export event shows where the temp folder is'
mod._TEMP_SEEN.clear(); assert REAL not in mod.temp_roots()
capture(gcode_path, LID1)                                                            # a slice whose name is the temp path (OrcaSlicer hands the capture step that path)
assert REAL in mod.temp_roots() and [row[0] for row in mod.temp_send_files()] == [path], 'and so does the name of a saved slice'
mod._TEMP_SEEN.clear(); shutil.rmtree(mod.CAPTURE_DIR, ignore_errors=True); assert REAL not in mod.temp_roots()
mod._user_temp_dir = lambda: real_parent                                             # the operating system's temp folder, whatever TMPDIR says
assert REAL in mod.temp_roots() and [row[0] for row in mod.temp_send_files()] == [path]
mod._user_temp_dir = lambda: ''
assert mod.note_temp_path('/a/b/orcaslicer_501/orcaslicer_model/Sun/x#1#2/Metadata/.1.7') == '/a/b/orcaslicer_501' and mod.note_temp_path('/a/b/c.gcode') is None and mod.note_temp_path('') is None
assert mod.note_temp_path('relative/orcaslicer_model/x') is None, 'only a full path says where the folder is'
print('the temp folder is found from the paths OrcaSlicer names, and from the operating system: ok')

# ---------------------------------------------------------------- 2. the report's case: plate 2 is sent, plate 1's slice of the day before has the same layers and minutes
reset(); mod._TEMP_SEEN.add(REAL)
old = capture('Lid 1', LID1); mod.tag_sent('Lid 1')                                  # yesterday's print, sent from its slice
newest = capture('Time saver clip', gtext(9, 10, 'clip'))                              # and the slice made last, which a send is tied to when the job's name says nothing
send_file(LID2)
sent_event()
made = slices(23)
assert len(made) == 2, ('plate 2 became a slice', [m['name'] for m in mod.list_captures()])
new = next(m for m in made if m['id'] != old['id'])
assert new['name'] == NAMES[2] and new['layers'] == 23 and new.get('send_mtime', 0) > 0 and 'send_file' in new, new
assert mod.current_capture()['id'] == new['id'], ('the send is tied to the plate that was sent', mod.current_capture()['id'], new['id'])
assert 'its G-code is what the send\'s plate file holds' in mod._SENT_EVENTS[-1][4], mod._SENT_EVENTS[-1]
told = [m for m in drain(posts) if m.get('cmd') == 'print_sent']
assert told and told[-1]['id'] == new['id'] and told[-1]['name'] == NAMES[2], told
res, got = pick(3, 58)                                                               # the printer's job: 23 layers, 3%, 58 minutes left: both Lid slices fit exactly
assert res['found'] and res['stamp'] == 'k' + new['id'] and res['misfit'] is False and res['alike'] == 2, (res, old['id'], new['id'])
assert 'plate file OrcaSlicer wrote' in mod._LIVE_JOB['fit'] and str(new['id']) in mod._LIVE_JOB['fit'], mod._LIVE_JOB['fit']
n = len(mod.list_captures())
res, got = pick(3, 58, have='k' + new['id']); assert res['same'] is True
mod._SEND_SEEN.clear()                                                               # looked at again from scratch: the same G-code is the same slice
res, got = pick(3, 58)
assert res['stamp'] == 'k' + new['id'] and len(mod.list_captures()) == n, 'no second copy of the plate'
assert 'looked at' not in '\n'.join(mod.temp_plate_report()) and 'the plate file of a send' in '\n'.join(mod.temp_plate_report()) and new['id'] in '\n'.join(mod.temp_plate_report())
print('the plate that was sent is the print, not the other plate with the same layers and minutes: ok')

# ---------------------------------------------------------------- 3. the plugin was started after the send: the file says it
reset(); mod._TEMP_SEEN.add(REAL)
old = capture('Lid 1', LID1); mod.tag_sent('Lid 1')
mod._SENT_EVENTS.append((time.time(), 'printer', 'job', str(old['id']), 'a false retie'))                  # build 54 had moved the send to yesterday's slice
meta = mod._bare(next(m for m in mod.list_captures() if m['id'] == old['id'])); meta['sent'].append({'t': time.time(), 'source': "printer's job", 'job': 'x'}); mod._write_meta(meta)
send_file(LID2, age=400.0)
mod._SENT_EVENTS.clear()                                                             # nothing in memory remembers the send
res, got = pick(3, 58)
new = next(m for m in slices(23) if m['id'] != old['id'])
assert res['stamp'] == 'k' + new['id'] and res['sent'] is True, (res, new['id'])
assert mod.current_capture()['id'] == new['id'], 'it is the print last sent now (the false mark on yesterday\'s slice does not outlast it)'
res, got = pick(3, 58); assert res['stamp'] == 'k' + new['id'] and len(slices(23)) == 2
assert len(next(m for m in slices(23) if m['id'] == new['id'])['sent']) == 1, 'marked once'
print('after a restart: the plate file says which plate is printing: ok')

# ---------------------------------------------------------------- 4. a plate file that is not the printer's job changes nothing
reset(); mod._TEMP_SEEN.add(REAL)
old = capture('Lid 1', LID1); mod.tag_sent('Lid 1')
send_file(gtext(31, 90, 'another plate'), plate=3)                                    # 31 layers: not the printer's 23
res, got = pick(3, 58)
assert res['stamp'] == 'k' + old['id'], 'the printer\'s layer count rules it out'
send_file(gtext(23, 200, 'a long plate'), plate=3)                                    # 23 layers, but 200 minutes against the printer's 58 left
mod._SEND_SEEN.clear()
res, got = pick(3, 58)
assert res['stamp'] == 'k' + old['id'], 'and so does the printer\'s time'
# two sends, the later one a plate that does not fit the printer's minutes: the earlier send's plate is the print
reset(); mod._TEMP_SEEN.add(REAL)
old = capture('Lid 1', LID1); mod.tag_sent('Lid 1')
send_file(LID2, n=7, age=60.0)                                                        # plate 2, sent a minute ago
send_file(gtext(23, 200, 'a long plate'), plate=3, n=8, age=2.0)                      # plate 3, sent just now: 200 minutes
res, got = pick(3, 58)
a2 = next(m for m in slices(23) if m['name'] == NAMES[2])
assert res['stamp'] == 'k' + a2['id'], ('the plate that fits the printer, not the newest send and not yesterday\'s slice', res['stamp'], a2['id'], old['id'])
print('a plate file of another job is not taken for the print: ok')

# ---------------------------------------------------------------- 5. a slice made here and sent again is that slice, not a copy of it
reset(); mod._TEMP_SEEN.add(REAL)
a = capture('Lid 2', LID2); b = capture('Other', gtext(9, 10, 'clip'))
send_file(LID2)
sent_event()
assert len(mod.list_captures()) == 2, 'the G-code is a saved slice\'s: nothing is saved again'
assert mod.current_capture()['id'] == a['id'] and 'plate file holds' in mod._SENT_EVENTS[-1][4], (mod.current_capture()['id'], mod._SENT_EVENTS[-1])
assert next(m for m in mod.list_captures() if m['id'] == a['id']).get('send_mtime', 0) > 0
res, got = pick(3, 58); assert res['stamp'] == 'k' + a['id']
print('a slice that is sent is recognised by its G-code: ok')

# ---------------------------------------------------------------- 6. the permission prompt, a damaged file, a file still being written
reset(); mod._TEMP_SEEN.add(REAL)
send_file(LID2)
real_zip = mod.zipfile.ZipFile
def refused(*a, **k): raise PermissionError(1, 'refused')
mod.zipfile.ZipFile = refused
assert mod.import_sent_plates() == [] and 'permission gate refused' in '\n'.join(t for _, t in mod._IMPORT_LOG), mod._IMPORT_LOG
mod.zipfile.ZipFile = real_zip
assert not mod._SEND_SEEN, 'a refusal is tried again'
ids = mod.import_sent_plates(); assert len(ids) == 1 and slices(23)[0]['id'] == ids[0]
assert mod.import_sent_plates() == ids and len(mod.list_captures()) == 1, 'and once it works, once'
reset(); mod._TEMP_SEEN.add(REAL)
os.makedirs(FOLDER, exist_ok=True); bad = os.path.join(FOLDER, f'.{PID}.7.3mf'); open(bad, 'wb').write(b'not a zip file at all'); t = time.time() - 30; os.utime(bad, (t, t))
assert mod.import_sent_plates() == [] and 'could not be read' in '\n'.join(t for _, t in mod._IMPORT_LOG)
n = len(mod._IMPORT_LOG); assert mod.import_sent_plates() == [] and len(mod._IMPORT_LOG) == n, 'a damaged file is not read again until it changes'
reset(); mod._TEMP_SEEN.add(REAL)
send_file(LID2, age=0.0); mod.stable = lambda p, w=4.0: False
assert mod.import_sent_plates() == [] and not mod._SEND_SEEN, 'still being written: next time'
mod.stable = lambda p, w=4.0: True
assert len(mod.import_sent_plates()) == 1
reset(); mod._TEMP_SEEN.add(REAL)
send_file(LID2, age=8 * 86400.0); assert mod.import_sent_plates() == [], 'a week old is not the print'
send_file(LID2, age=300.0); assert mod.import_sent_plates(since=time.time() - 120) == [], 'and one written before the send started is not that send\'s'
assert len(mod.import_sent_plates()) == 1
print('a refused read, a damaged file, a file being written, an old file: ok')

# the prompt for reading the plate file is up: yesterday's slice for now, and the tab is told to look again
reset(); mod._TEMP_SEEN.add(REAL)
old = capture('Lid 1', LID1); mod.tag_sent('Lid 1'); send_file(LID2)
mod.zipfile.ZipFile = refused
res, got = pick(3, 58)
assert res['stamp'] == 'k' + old['id'] and res['recheck'] is True, res
mod.zipfile.ZipFile = real_zip
res, got = pick(3, 58)
new = next(m for m in slices(23) if m['id'] != old['id'])
assert res['stamp'] == 'k' + new['id'] and res['timed'] is True, res
mod._SEND_STATE['refused'] = 0.0
res, got = pick(3, 58); assert res['recheck'] is False, 'and the tab need not look again'
print('a refused read: the tab looks again, and gets the plate that was sent: ok')

# ---------------------------------------------------------------- 7. the plate file is read after the send was handled (a permission prompt took the time)
reset(); mod._TEMP_SEEN.add(REAL)
old = capture('Lid 1', LID1); mod.tag_sent('Lid 1')
newest = capture('Time saver clip', gtext(9, 10, 'clip'))
send_file(LID2)
slow = mod.import_sent_plates
mod.import_sent_plates = lambda since=0.0: (time.sleep(5.2), slow(since))[1]
t0 = time.time(); sent_event(); took = time.time() - t0
mod.import_sent_plates = slow
assert took < 6.5, ('the send handler waits 4 s at most', took)
assert mod.current_capture()['id'] == newest['id'], 'tied to the newest slice at first'
end = time.time() + 20
while time.time() < end and (mod.current_capture() or {}).get('layers') != 23: time.sleep(0.2)
cur = mod.current_capture()
assert cur['layers'] == 23 and cur['name'] == NAMES[2] and cur['id'] not in (old['id'], newest['id']), ('then moved to the plate that was sent', cur)
told = [m for m in drain(posts) if m.get('cmd') == 'print_sent']
assert told[-1]['id'] == cur['id'], told
print('read after the send was handled: the send moves to its plate: ok')

# ---------------------------------------------------------------- 8. the helpers
reset()
m1 = {'id': '1', 'layers': 23, 'layers_declared': 23, 'sent': [], 'send_mtime': 100.0, 'path': ''}
m2 = {'id': '2', 'layers': 23, 'layers_declared': 23, 'sent': [], 'send_mtime': 200.0, 'path': ''}
m3 = {'id': '3', 'layers': 40, 'layers_declared': 40, 'sent': [], 'send_mtime': 300.0, 'path': ''}
m4 = {'id': '4', 'layers': 23, 'layers_declared': 23, 'sent': [], 'path': ''}
assert mod.identified_send([m1, m2, m3, m4], 23)['id'] == '2', 'the one sent last that has the printer\'s layers'
assert mod.identified_send([m4], 23) is None and mod.identified_send([m1, m2, m3], 99) is None and mod.identified_send([m3], 0)['id'] == '3'
note = {}
got, why = mod.pick_capture([m1, m2, m4], 'x', 23, note=note, prefer=m1)
assert got['id'] == '1' and note['identified'] == '1', 'a preferred slice wins over a newer one'
got, why = mod.pick_capture([m2, m4], 'x', 23, note=note, prefer=m3)
assert got['id'] != '3', 'a preferred slice with another layer count is not taken'
reset()
a = capture('Same layers A', LID1); b = capture('Same layers B', LID2)
mod.tag_sent('Same layers A')                                                         # tied to A
meta_b = next(m for m in mod.list_captures() if m['id'] == b['id'])
assert mod.retie_sent(meta_b, 23, 'running', 'job') is False, 'the same layers: no evidence, not moved'
assert mod.retie_sent(meta_b, 23, 'running', 'job', exact=True) is True and mod.current_capture()['id'] == b['id'], 'but the plate file says it is B'
tagged = mod.tag_sent('whatever', 'x', 0, prefer=a['id'])
assert tagged['id'] == a['id'] and 'plate file' in mod._SENT_EVENTS[-1][4]
assert mod.tag_sent('Same layers B', 'x', 0, prefer='no such slice')['id'] == b['id'], 'a preferred slice that is gone: by the name, as before'
print('the helpers: ok')

# ---------------------------------------------------------------- 9. temp G-code that is a saved slice's is not saved again
reset(); mod._TEMP_SEEN.add(REAL)
os.makedirs(FOLDER, exist_ok=True)
g7 = os.path.join(FOLDER, f'.{PID}.7.gcode'); open(g7, 'w').write(LID2); t = time.time() - 60; os.utime(g7, (t, t))
assert [p for p, _, _ in mod.pending_temp_plates()] == [g7], 'nobody has it'
send_file(LID2)
mod.import_sent_plates()
assert mod.pending_temp_plates() == [] and mod.import_temp_plates() == [], 'it is the plate saved from the send\'s plate file: not saved a second time'
g8 = os.path.join(FOLDER, f'.{PID}.8.gcode'); open(g8, 'w').write(gtext(23, 70, 'other')); t = time.time() - 60; os.utime(g8, (t, t))
assert [p for p, _, _ in mod.pending_temp_plates()] == [g8], 'another G-code still is'
print('temp G-code that is already a saved slice is not saved again: ok')

# ---------------------------------------------------------------- 10. the slice a send wrote knows which plate of how many it is (for the ghost)
reset(); mod._TEMP_SEEN.add(REAL)
send_file(gtext(31, 40, 'plate two of three'), plate=2, n=21, names={1: 'a', 2: 'b', 3: ''})          # (a plate with no name counts too)
ids = mod.import_sent_plates()
m = next(x for x in mod.list_captures() if str(x['id']) == ids[0])
assert m.get('plate') == 2 and m.get('plates') == 3, ('saved from the plate file: plate 2 of 3', m.get('plate'), m.get('plates'))
sl = capture('already here', gtext(19, 30, 'plate three'))
send_file(gtext(19, 30, 'plate three'), plate=3, n=22, names={1: 'a', 2: 'b'})
ids = mod.import_sent_plates()
m = next(x for x in mod.list_captures() if str(x['id']) == str(sl['id']))
assert ids[0] == str(sl['id']) and m.get('plate') == 3 and m.get('plates') == 3, ('a slice that was already saved learns its plate too; never fewer plates than its number', m.get('plate'), m.get('plates'))
print('the plate a send wrote is kept with its slice: ok')

print('send plate: all ok')
