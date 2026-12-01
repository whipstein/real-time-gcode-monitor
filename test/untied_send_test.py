"""A print sent to one printer must not be shown as another printer's print. A G-code file opened in OrcaSlicer and sent (or a project
whose process settings lack the capture step) is no slice here: such a send used to be tied to the newest slice, which was the other
printer's print. Now (1) what OrcaSlicer exports to its temp folder is saved when it says so, before the project closes and the folder
goes, and (2) a send that no saved slice can be is tied to nothing rather than to a slice already sent elsewhere. Run after `python3 build.py`."""
import sys, os, json, types, time, queue, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_untied_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('t_untied_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page, cap = PageCls(), CapCls()
posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
A1, X2D = '0390AA000003470', '20P00A000000281'
mod.EXPORT_SETTLE_S = 0.0
mod.import_sent_plates = lambda since=0.0: []            # (no plate files of sends in this test)


def gtext(layers, minutes, tag):
    out = ['; HEADER_BLOCK_START', f'; total layer number: {layers}', f'; {tag}', '; HEADER_BLOCK_END', 'G28', 'M83', f'M73 P0 R{minutes}']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'M73 L{i + 1}', f'G1 X{10 + i} Y10 E1 F1800']
        p = round(100.0 * (i + 1) / layers)
        if p < 100: out.append(f'M73 P{p} R{max(0, round(minutes * (1 - p / 100.0)))}')
    return '\n'.join(out + ['M73 P100 R0']) + '\n'


def capture(name, text):
    src = os.path.join(work, name.replace('/', '_') + '.src'); open(src, 'w', newline='').write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host='File', output_name=name + '.gcode')
    assert cap.execute(ctx).status == 'Success'
    time.sleep(0.003)
    return mod.read_capture_meta()


def send(job, dev):
    ctx = types.SimpleNamespace(name=job, source='print_job', device_id=dev, code=orca.LifecycleEvtCode.Ok)
    page.on_lifecycle_event(types.SimpleNamespace(name='PrintJobStarted'), ctx)
    return mod._SENT_EVENTS[-1]


def export(path, name):
    page.on_lifecycle_event(types.SimpleNamespace(name='GCodeExportFinished'), types.SimpleNamespace(name=name, msg=path))


def wait(pred, timeout=10.0, what=''):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v: return v
        time.sleep(0.05)
    raise AssertionError('timed out: ' + what)


def drain():
    out = []
    while not posts.empty(): out.append(posts.get())
    return out


# ---- Matt's morning: the A1's print is sliced and sent; then a G-code file is opened and sent to the X2D
guide = capture('Part A w/Filament Guide', gtext(21, 30, 'guide'))
send('Filament Guide', X2D)
dess = capture('Standard Dessicant Compartment', gtext(99, 90, 'dess'))
ev = send('Dry+Filament+Shelf+-+Standard_updated_Standard Dessicant Compartment', A1)
assert ev[3] == str(dess['id']), ev
drain()
ev = send('Retraction_Test_R0.6-1.4_ASA_52m6s_retraction.gcode', X2D)
assert ev[3] == '-' and 'not tied' in ev[4] and str(dess['id']) in ev[4] and '039…3470' in ev[4], ev
assert not [m for m in drain() if m.get('cmd') == 'print_sent'], 'the tab is not told to show the A1\'s print'
d = next(m for m in mod.list_captures() if m['id'] == dess['id'])
assert mod.sent_to(d) == {A1}, 'the A1\'s slice is not marked as sent to the X2D'
cur = mod.current_capture(dev=X2D)
assert cur is None or cur['id'] != dess['id'], 'the X2D\'s print is not the A1\'s'
assert mod.current_capture(dev=A1)['id'] == dess['id']
print('a send no saved slice can be: tied to nothing, not to the other printer\'s print: ok')

# ---- the newest slice, not sent anywhere yet, is still what a send of an unnamed job is (the old rule, where it is right)
fresh = capture('Untitled', gtext(40, 20, 'fresh'))
ev = send('plate_1', X2D); assert ev[3] == str(fresh['id']), ev
ev = send('plate_1 again', X2D); assert ev[3] == str(fresh['id']), 'sent again to the same printer: the same slice'
ev = send('something else', A1); assert ev[3] == '-', ('already sent to the X2D: not the A1\'s new print', ev)
ev = send('no printer named', ''); assert ev[3] == str(fresh['id']), 'OrcaSlicer did not say which printer: as before'
print('a fresh slice is still tied; one already sent elsewhere is not: ok')

# ---- what OrcaSlicer exports to its temp folder is saved at once, before the folder goes
root = os.path.join(work, 'T'); pid = os.getpid()
folder = os.path.join(root, 'orcaslicer_model', 'Sun_Nov_29', f'07_40_07#{pid}#4165', 'Metadata'); os.makedirs(folder)
plate = os.path.join(folder, 'plate_1.gcode'); open(plate, 'w').write(gtext(100, 52, 'retraction'))
n0 = len(mod.list_captures())
export(plate, 'Retraction test 0.6 / 1.0 / 1.4')
got = wait(lambda: next((m for m in mod.list_captures() if m.get('layers') == 100), None), what='the opened G-code file saved')
assert len(mod.list_captures()) == n0 + 1
shutil.rmtree(os.path.join(root, 'orcaslicer_model', 'Sun_Nov_29'))           # the project closes: OrcaSlicer empties its folder
ev = send('Retraction_Test_R0.6-1.4_ASA_52m6s_retraction.gcode', X2D)
assert ev[3] == str(got['id']), ('the X2D\'s send is that file', ev)
assert mod.current_capture(dev=X2D)['id'] == got['id']
best, why = mod.pick_capture(mod.list_captures(), 'Retraction_test_0.6_1.0_1.4', 100, dev=X2D)
assert best and best['id'] == got['id'], why
print('an opened G-code file is saved when exported, and the send is tied to it: ok')

# a slice the capture step saved is exported too: nothing is saved twice
os.makedirs(folder)
again = capture('Spool', gtext(12, 5, 'spool'))
same = os.path.join(folder, f'.{pid}.3.gcode'); shutil.copy(again['path'], same)
os.utime(same, (time.time() - 10, time.time() - 10))
n1 = len(mod.list_captures())
export(same, 'Spool'); time.sleep(1.0)
assert len(mod.list_captures()) == n1, 'the capture step had it already'
export(os.path.join(work, 'elsewhere.gcode'), 'x'); time.sleep(0.3)           # an export outside the temp folder: not looked at
assert len(mod.list_captures()) == n1
rep = mod.temp_plate_report()
assert any('plate_1.gcode: not saved before' in l for l in rep), rep
print('nothing saved twice; only the temp folder: ok')
print('OK')
