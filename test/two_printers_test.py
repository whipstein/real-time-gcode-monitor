"""Two printers busy at once: OrcaSlicer's print events name the printer a print went to (device_id, its serial number). Each send is kept
with its printer; the print the tab shows by itself, and the one Live picks for the printer it follows, are that printer's, not the
other's latest send. No browser needed. Run after `python3 build.py`."""
import sys, os, json, types, time, queue, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_two_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('t_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page, cap = PageCls(), CapCls()
posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
A1, X2D = '0390AA000000001', '0X2D00A0000000Q7'
count = [0]


def gtext(layers, minutes, tag):
    out = ['; HEADER_BLOCK_START', f'; total layer number: {layers}', f'; {tag}', '; HEADER_BLOCK_END', 'G28', 'M83', f'M73 P0 R{minutes}']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'M73 L{i + 1}', f'G1 X{10 + i} Y10 E1 F1800']
        p = round(100.0 * (i + 1) / layers)
        if p < 100: out.append(f'M73 P{p} R{max(0, round(minutes * (1 - p / 100.0)))}')
    return '\n'.join(out + ['M73 P100 R0']) + '\n'


def capture(name, text):
    count[0] += 1
    src = os.path.join(work, f'src_{count[0]}.gcode'); open(src, 'w', newline='').write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host='File', output_name=name + '.gcode')
    assert cap.execute(ctx).status == 'Success'
    time.sleep(0.003)
    return mod.read_capture_meta()


def drain():
    out = []
    while not posts.empty(): out.append(posts.get())
    return out


def send_event(name, dev):
    ctx = types.SimpleNamespace(name=name, source='print_job', device_id=dev, code=orca.LifecycleEvtCode.Ok)
    page.on_lifecycle_event(types.SimpleNamespace(name='PrintJobStarted'), ctx)


# ---- two printers saved; the A1 is the one followed
page.save_config_part('live', {'printers': [{'id': 'p1', 'name': 'A1', 'host': '10.0.0.5', 'serial': A1, 'code': '11112222'},
                                            {'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6', 'serial': X2D, 'code': '33334444'}], 'active': 'p1'})
assert page.active_serial() == A1
# Matt's morning: two spool adapters of one project (3 Clips, No Clips: about the same layers), one to each printer
three = capture('Spool Adapter 3 Clips', gtext(30, 40, 'three clips'))
drain(); mod.tag_sent('Spool+Adapter_3 Clips', 'print_job', dev=A1)
none = capture('Spool Adapter No Clips', gtext(30, 38, 'no clips'))
real = mod.import_sent_plates; mod.import_sent_plates = lambda since=0.0: []
send_event('Spool+Adapter_No Clips', X2D)
mod.import_sent_plates = real
m = [x for x in drain() if x.get('cmd') == 'print_sent']
assert m and m[-1]['id'] == str(none['id']) and m[-1]['dev'] == X2D, m
metas = mod.list_captures()
by = {x['id']: x for x in metas}
assert mod.sent_to(by[none['id']]) == {X2D.upper()} and mod.sent_to(by[three['id']]) == {A1.upper()}
assert mod.elsewhere(by[none['id']], A1) and not mod.elsewhere(by[three['id']], A1) and not mod.elsewhere(by[none['id']], '')
print('a send is kept with the printer it went to: ok')

# ---- the print the tab shows by itself is the followed printer's
assert mod.current_capture(metas)['id'] == none['id'], 'without a printer: the last send'
assert mod.current_capture(metas, dev=A1)['id'] == three['id'], "the A1's: the last sent to the A1"
assert mod.current_capture(metas, dev=X2D)['id'] == none['id']
assert mod.current_capture(metas, dev='SOMEOTHER') is None, 'a printer nothing was sent to has no sent print'
assert page.latest()['stamp'] == 'k' + str(three['id']), page.latest()
# Live picks for the A1: the other printer's later send has the A1's layer count too, but it went to the X2D
best, _ = mod.pick_capture(metas, 'Spool+Adapter', 30, dev=A1); assert best['id'] == three['id'], best['name']
best, _ = mod.pick_capture(metas, 'Spool+Adapter', 30, dev=X2D); assert best['id'] == none['id'], best['name']
best, _ = mod.pick_capture(metas, 'Spool+Adapter', 30); assert best['id'] == none['id'], 'no printer known: the newest send, as before'
# the plate file of a send identifies the print only for the printer it went to
for mm in (by[none['id']], by[three['id']]):
    mm = mod._bare(mm); mm['send_mtime'] = time.time() - (0 if mm['id'] == none['id'] else 100); mod._write_meta(mm)
metas = mod.list_captures()
assert mod.identified_send(metas, 30)['id'] == none['id'] and mod.identified_send(metas, 30, dev=A1)['id'] == three['id']
assert mod.identified_send(metas, 30, dev=X2D)['id'] == none['id']
# a send that did not say its printer (an older OrcaSlicer) is anybody's
old = capture('Old send', gtext(30, 39, 'old'))
mod.tag_sent('Old send', 'print_job')
metas = mod.list_captures()
assert not mod.elsewhere(next(x for x in metas if x['id'] == old['id']), A1)
assert mod.current_capture(metas, dev=A1)['id'] == three['id'], 'a send to the A1 beats one that names no printer'
assert not mod.elsewhere({'sent': [{'dev': A1.lower()}]}, A1) and mod.elsewhere({'sent': [{'dev': X2D.lower()}]}, A1.lower()), 'serial numbers in any case'
# the whole of Live's look, for the printer followed (the plate files of sends are not looked at here)
real = mod.import_sent_plates; mod.import_sent_plates = lambda since=0.0: []
drain(); page.pick_worker('Spool+Adapter', 30, '', state='running')
mod.import_sent_plates = real
res = [x for x in drain() if x.get('cmd') == 'live_pick_result']
assert res and res[-1]['found'] and str(three['id']) in json.dumps(res[-1]), res
print('the print shown and the print Live picks are the followed printer\'s: ok')

# ---- the tab follows the X2D: what is shown is its print; the page asks for it when the printer changes
page.on_message({'cmd': 'live_select', 'id': 'p2'}); drain()
assert page.active_serial() == X2D and page.latest()['stamp'] == 'k' + str(none['id'])
page.on_message({'cmd': 'load_current'})
got = None
for _ in range(100):
    for x in drain():
        if x.get('cmd') in ('gcode', 'gcode_start', 'load_begin', 'capture') or 'stamp' in x: got = got or x
    if got: break
    time.sleep(0.05)
assert got is not None and str(none['id']) in json.dumps(got), got
print('picking the other printer shows its print: ok')
print('two printers: all ok')
