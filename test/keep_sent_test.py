"""Each printer's print stays saved. Slices are kept to the newest 12; the one last sent was kept too, but only one for all printers: a day of
slicing for the X2D pushed out the slice the A1 was printing, and switching to the A1 had nothing to show for it. Now the last slice sent to
each printer is kept, and the slices recordings were printed from. Slicing one project again and again (a temp file saved each time, when the
capture step is not set up for it) keeps only the newest of it. A recording finds its slice by what was sent to its printer just before it
started. Run after `python3 build.py`."""
import sys, os, json, types, time, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_keep_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('t_keep', os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
cap = CapCls()
A1, X2D = '0390AA000003470', '20P00A000000281'


def gtext(layers, minutes, tag):
    out = ['; HEADER_BLOCK_START', f'; total layer number: {layers}', f'; {tag}', '; HEADER_BLOCK_END', 'G28', 'M83', f'M73 P0 R{minutes}']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'M73 L{i + 1}', f'G1 X{10 + i % 50} Y10 E1 F1800']
        p = round(100.0 * (i + 1) / layers)
        if p < 100: out.append(f'M73 P{p} R{max(0, round(minutes * (1 - p / 100.0)))}')
    return '\n'.join(out + ['M73 P100 R0']) + '\n'


def capture(name, text):
    src = os.path.join(work, name + '.src'); open(src, 'w', newline='').write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host='File', output_name=name + '.gcode')
    assert cap.execute(ctx).status == 'Success'
    time.sleep(0.003)
    return mod.read_capture_meta()


ids = lambda: {m['id'] for m in mod.list_captures()}

# ---- the A1's long print, sent in the morning; then the X2D gets a day of calibration slices and sends
rack = capture('Dry_Filament_Rack', gtext(99, 900, 'rack'))
mod.tag_sent('Dry_Filament_Rack', 'print_job', dev=A1)
for i in range(16):
    c = capture(f'calib {i}', gtext(10 + i, 20, f'calib {i}'))
    if i % 3 == 0: mod.tag_sent(f'calib {i}', 'print_job', dev=X2D)
assert rack['id'] in ids(), 'the A1\'s print is kept, however many slices came after'
assert mod.current_capture(dev=A1)['id'] == rack['id']
assert len(ids()) <= mod.HISTORY_MAX + 3
print('the last slice sent to each printer is kept: ok')

# ---- a recording waiting for the tab keeps its slice
old = capture('Old print', gtext(55, 30, 'old'))
folder = os.path.join(mod.REC_DIR, 'p2'); os.makedirs(folder, exist_ok=True)
mod.write_json(os.path.join(folder, '1.json'), {'id': '1', 'printer': 'p2', 'start': 1, 'end': 2, 'cid': old['id']})
for i in range(14): capture(f'more {i}', gtext(5, 5, f'more {i}'))
assert old['id'] in ids(), 'kept for the recording that was printed from it'
os.remove(os.path.join(folder, '1.json'))
capture('one more', gtext(6, 5, 'one more'))
assert old['id'] not in ids(), 'and let go once the recording is learned'
print('a recording\'s slice is kept until it is learned: ok')

# ---- one project sliced again and again: its temp file saved once (the newest), unless an earlier one was sent
pid = os.getpid()
tdir = os.path.join(work, 'T', 'orcaslicer_model', 'Sun_Nov_29', f'12_55_22#{pid}#1087', 'Metadata'); os.makedirs(tdir)
tfile = os.path.join(tdir, f'.{pid}.4.gcode')
mod._TEMP_SEEN.add(os.path.join(work, 'T'))
made = []
for i in range(4):
    open(tfile, 'w').write(gtext(30, 10, 'tuning ' + 'x' * i)); mod.stable = lambda path, wait: True; t = time.time() + 60 * i; os.utime(tfile, (t, t))     # (sliced again a minute later each time)
    made += mod.import_temp_plates()
same = [m for m in mod.list_captures() if m.get('name') == made[0]['name']]
assert len(made) == 4 and [m['id'] for m in same] == [made[-1]['id']], ('only the newest slicing of it', [m['id'] for m in same], [m['id'] for m in made], mod._IMPORT_LOG[-5:])
assert any('in place of 1 earlier slicing' in line for _, line in mod._IMPORT_LOG), mod._IMPORT_LOG
mod.tag_sent('Spool_Insert', 'print_job', dev=X2D)                       # the newest is sent ...
open(tfile, 'w').write(gtext(30, 10, 'tuning xxxxxxxx')); t = time.time() + 300; os.utime(tfile, (t, t))
newer = mod.import_temp_plates()[0]
names = [m['id'] for m in mod.list_captures() if m.get('name') == made[0]['name']]
assert made[-1]['id'] in names and newer['id'] in names, '... so it stays when the project is sliced again'
print('a project sliced again and again: the newest kept, a sent one too: ok')

# ---- a recording finds the slice sent to its printer just before it started (whatever the printer's minutes left say)
sent_x2d = capture('Flow calibration', gtext(10, 29, 'flow'))
mod.tag_sent('Orca YOLO Flow Calibration', 'print_job', dev=X2D)
start = time.time() + 30
cid, why = mod.match_recording(X2D, 'Orca YOLO Flow Calibration', 10, pct=50, remain=200, speed=1.0, start=start)
assert cid == mod._clean_cid(sent_x2d['id']), (cid, why)
cid, why = mod.match_recording(A1, 'Orca YOLO Flow Calibration', 10, pct=50, remain=200, speed=1.0, start=start)
assert cid != mod._clean_cid(sent_x2d['id']), 'not another printer\'s send'
cid, why = mod.match_recording(X2D, 'x', 11, pct=50, remain=200, speed=1.0, start=start)
assert cid != mod._clean_cid(sent_x2d['id']), 'not when the layer count is another'
cid, why = mod.match_recording(X2D, 'x', 10, pct=50, remain=200, speed=1.0, start=start + 3600)
assert cid is None, ('sent an hour before: not by that rule (and the time rules it out)', cid, why)
print('a recording\'s slice: the one sent to its printer just before: ok')
print('OK')
