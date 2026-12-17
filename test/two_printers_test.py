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


def begun(timeout=5.0):                                  # the next G-code the plugin starts sending, or None
    end = time.time() + timeout
    while time.time() < end:
        for x in drain():
            if x.get('cmd') == 'gcode_begin': return x
        time.sleep(0.05)
    return None


# ---- the tab already keeps a print for the printer picked again: the plugin sends the printer's last send only when it is not that one, and
# says which printer each G-code was asked for (a tab that has gone on to another printer meanwhile does not show it)
drain(); page.on_message({'cmd': 'load_current', 'have': 'k' + str(none['id']), 'for': 'p2'})
assert begun(1.0) is None, 'the tab has the X2D\'s last send: nothing is sent'
page.on_message({'cmd': 'load_current', 'have': 'k' + str(three['id']), 'for': 'p2'})
g = begun(); assert g and g['stamp'] == 'k' + str(none['id']) and g['pid'] == 'p2', ('an older print kept: the last send comes, for the X2D', g)
later = capture('Opened later', gtext(12, 9, 'later'))        # sliced (or read from the printer) after the X2D's last send: what is shown stays
metas = mod.list_captures(); cur = mod.current_capture(metas, dev=X2D)
assert not mod.current_needed(cur, 'k' + str(later['id']), X2D, metas), 'a print that came after the last send stays'
assert mod.current_needed(cur, 'k' + str(three['id']), X2D, metas) and mod.current_needed(cur, '', X2D, metas) and mod.current_needed(cur, 'k999', X2D, metas)
assert not mod.current_needed(None, '', X2D, metas) and not mod.current_needed(cur, 'k' + str(none['id']), X2D, metas)
page.on_message({'cmd': 'load_current', 'have': 'k' + str(later['id']), 'for': 'p2'}); assert begun(1.0) is None
page.on_message({'cmd': 'load_capture', 'id': str(three['id']), 'for': 'p1'}); g = begun(); assert g and g['pid'] == 'p1', g
page.on_message({'cmd': 'load_capture', 'id': str(three['id']), 'for': 'x"; alert(1)'}); g = begun(); assert g and g['pid'] == '', 'only a printer id passes'
page.on_message({'cmd': 'load_current'}); g = begun(); assert g and g['pid'] == '' and g['stamp'] == 'k' + str(none['id']), 'a tab that says nothing: as before'
real = mod.import_sent_plates; mod.import_sent_plates = lambda since=0.0: []
page.on_message({'cmd': 'live_pick', 'job': 'Spool+Adapter', 'total': 30, 'have': '', 'state': 'running', 'for': 'p2'}); g = begun()
mod.import_sent_plates = real
assert g and g['pid'] == 'p2', ('Live\'s pick says its printer too', g)
print('a print kept by the tab: sent again only when the printer was sent another since; each G-code says its printer: ok')
# ---- a send tied to the newest slice (plate 12, sliced as the print was sent) while the printer prints the plate sliced a minute before (fewer
# layers); another plate with as many layers was sent the day before. Matt's A1 (6 Dec) looked like this, but its print was neither plate: their
# time (8 h) is not the printer's (23.6 h). Then nothing is shown; when the plate's time is the printer's, it is shown.
def at(meta, t):
    m = mod._bare(next(x for x in mod.list_captures() if x['id'] == meta['id'])); m['time'] = t; mod._write_meta(m)
    return next(x for x in mod.list_captures() if x['id'] == meta['id'])

T = time.time() - 6 * 3600                                # the morning's send, six hours ago
yday = capture('Shelf (compartment plate)', gtext(29, 500, 'compartment')); yday = at(yday, T - 14 * 3600)
mm = mod._bare(yday); mm['sent'] = [{'t': T - 14 * 3600 + 12, 'source': 'print_job', 'job': 'Shelf_Compartment', 'dev': A1}]; mod._write_meta(mm)
early = capture('Shelf (rack, first try)', gtext(29, 498, 'rack v1')); early = at(early, T - 1200)      # sliced before it, as many layers
right = capture('Shelf (rack plate)', gtext(29, 503, 'rack')); right = at(right, T - 76)
p12 = capture('Shelf (plate 12)', gtext(31, 377, 'plate 12')); p12 = at(p12, T)
mm = mod._bare(p12); mm['sent'] = [{'t': T, 'source': 'print_job', 'job': 'Shelf_plate_12', 'dev': A1}]; mod._write_meta(mm)
metas = mod.list_captures()
started = T + 154                                         # the printer's start time (gcode_start_time)
plate, tied, mark = mod.sent_plate(metas, 29, started, A1)
assert plate['id'] == right['id'] and tied['id'] == p12['id'], ('the plate sliced just before the send', plate['name'], tied['name'])
assert mod.sent_plate(metas, 29, started, X2D)[0] is None, 'the X2D was sent nothing then'
assert mod.sent_plate(metas, 29, started + 86400, A1)[0] is None, 'a print started a day later (from the printer\'s screen) is not that send'
assert mod.sent_plate(metas, 29, 0, A1)[0] is None, 'no start time: nothing to go by'
assert mod.sent_plate(metas, 31, started, A1)[0]['id'] == p12['id'], 'the slice the send was tied to, when it has the layers'
best, _ = mod.pick_capture(metas, 'Dry_Filament_Rack', 29, dev=A1); assert best['id'] == yday['id'], 'without the start time: the plate sent to the A1 before (as before)'
page.on_message({'cmd': 'live_select', 'id': 'p1'}); drain()
def live_pick(remain):
    real = mod.import_sent_plates; mod.import_sent_plates = lambda since=0.0: []
    real_fetch = mod.fetch_from_printer; mod.fetch_from_printer = lambda *a, **k: []      # (the printer has no file of it)
    try:
        drain(); page.pick_worker('Dry_Filament_Rack', 29, '', file='Dry_Filament_Rack.gcode.3mf', state='running', pct=28, remain=remain, speed=1.0, started=started)
        return [x for x in drain() if x.get('cmd') == 'live_pick_result'][-1]
    finally:
        mod.import_sent_plates = real; mod.fetch_from_printer = real_fetch

res = live_pick(1013)                                     # Matt's: the printer's time is three times the plates'
assert not res['found'] and res['blank'] and "do not fit the printer's time" in res['reason'] and res['retry'] == 60, ('nothing is shown rather than another plate; look again later', res)
assert mod.list_captures() and next(x for x in mod.list_captures() if x['id'] == p12['id']).get('sent'), 'and no send is moved on a guess'
res = live_pick(362)                                      # the plate's time is the printer's (503 min at 28%: 362 left)
assert res['found'] and res['stamp'] == 'k' + str(right['id']), ('Live shows the plate that was printed', res, right['id'], yday['id'])
metas = mod.list_captures(); by = {x['id']: x for x in metas}
assert mod._last_sent(by[right['id']], A1) == T and not by[p12['id']].get('sent'), 'the send moved to that plate'
assert mod.current_capture([by[i] for i in (yday['id'], right['id'], p12['id'])], dev=A1)['id'] == right['id'], 'of these, what the A1 was last sent'
assert by[right['id']]['sent'][-1]['dev'] == A1 and by[right['id']]['sent'][-1]['source'] == "printer's job" and by[right['id']]['sent'][-1]['timed']
assert mod.sent_plate(metas, 29, started, A1)[0]['id'] == right['id'], 'and stays so'
# a slice sliced hours before it was sent (opened again and sent as it was): the send is still that slice
old_slice = capture('Sent as it was', gtext(17, 90, 'as it was')); old_slice = at(old_slice, T - 5 * 3600)
mm = mod._bare(old_slice); mm['sent'] = [{'t': T + 4000, 'source': 'print_job', 'job': 'As it was', 'dev': X2D}]; mod._write_meta(mm)
assert mod.sent_plate(mod.list_captures(), 17, T + 4100, X2D)[0]['id'] == old_slice['id'], 'the slice the send was tied to, sliced long before'
# build 83 moved such sends without the time (Matt's A1): put back when the plugin starts; a timed move stays
mm = mod._bare(by[early['id']]); mm['sent'] = [{'t': T - 30, 'source': "printer's job", 'job': 'Shelf_plate_x', 'dev': A1,
                                                'why': f"the printer's print has 29 layers, as this plate has; the send was first tied to slice {old_slice['id']}"}]
mod._write_meta(mm)
mod.tidy_captures(); by = {x['id']: x for x in mod.list_captures()}
assert not by[early['id']].get('sent') and by[old_slice['id']]['sent'][0]['t'] == T - 30 and by[old_slice['id']]['sent'][0]['source'] == 'print_job', \
    ('the guess is undone', by[early['id']].get('sent'), by[old_slice['id']].get('sent'))
assert by[old_slice['id']]['sent'][-1]['t'] == T + 4000 and by[right['id']]['sent'][-1]['timed'], 'in time order; the timed move stays'
print('a send tied to the newest plate: the plate sliced just before it is shown when its time is the printer\'s, nothing when no plate\'s is: ok')
# ---- the same model sent to both printers (Matt, 15 Dec: an overhang test, 273 layers, grey PETG on the X2D, then orange PLA on the A1). The
# X2D's Live found the A1's send (the last one) tied to the A1's slice, whose time is not the X2D's, and moved that send to the X2D's slice,
# without the A1's serial; the A1 then showed the X2D's slice (and its model's shadow in the X2D's colour), and the A1's Live moved it back.
# Each printer's Live may move only a send to that printer.
real = mod.import_sent_plates; mod.import_sent_plates = lambda since=0.0: []
grey = capture('.42215.7', gtext(273, 111, 'grey PETG @ X2D'))
send_event('Overhang_Test_tomi3d', X2D); grey_sent = time.time()
orange = capture('.42215.8', gtext(273, 132, 'orange PLA @ A1'))
send_event('Overhang_Test_tomi3d', A1); orange_sent = time.time()
drain()
def overhang(pid, pct, remain, started):
    page.on_message({'cmd': 'live_select', 'id': pid}); drain()
    page.pick_worker('Overhang_Test_tomi3d', 273, '', file='Overhang_Test_tomi3d.gcode.3mf', state='running', pct=pct, remain=remain,
                     speed=1.0, started=started, pid=pid)
    return [x for x in drain() if x.get('cmd') == 'live_pick_result'][-1]
for rnd in range(2):                                      # back and forth: each printer keeps its own print
    res = overhang('p2', 4, 106, grey_sent + 2)
    assert res['found'] and res['stamp'] == 'k' + str(grey['id']), ('the X2D shows its own slice', rnd, res)
    res = overhang('p1', 1, 126, orange_sent + 40)
    assert res['found'] and res['stamp'] == 'k' + str(orange['id']), ('the A1 shows its own slice, not the X2D\'s', rnd, res)
    by = {x['id']: x for x in mod.list_captures()}
    assert mod.sent_to(by[orange['id']]) == {A1.upper()} and mod.sent_to(by[grey['id']]) == {X2D.upper()}, \
        ('neither send moved', by[orange['id']].get('sent'), by[grey['id']].get('sent'))
    assert [x['dev'] for x in by[grey['id']]['sent']] == [X2D], ('the A1\'s send is not on the X2D\'s slice', by[grey['id']]['sent'])
assert mod.current_capture(dev=A1)['id'] == orange['id'] and mod.current_capture(dev=X2D)['id'] == grey['id']
assert mod.retie_sent(by[grey['id']], 273, 'running', 'Overhang_Test_tomi3d', out=(str(orange['id']),), dev=X2D) is False, \
    'the X2D\'s print does not take the A1\'s send, even when the A1\'s slice does not fit the X2D\'s time'
# a pick asked for one printer runs for that printer even when another was picked before it ran
page.on_message({'cmd': 'live_select', 'id': 'p1'}); drain()
page.pick_worker('Overhang_Test_tomi3d', 273, '', state='running', pct=4, remain=106, speed=1.0, started=grey_sent + 2, pid='p2')
res = [x for x in drain() if x.get('cmd') == 'live_pick_result'][-1]
assert res['stamp'] == 'k' + str(grey['id']) and mod.sent_to(next(x for x in mod.list_captures() if x['id'] == orange['id'])) == {A1.upper()}, res
# a printer's own send still moves to the slice its job shows, and stays that printer's
wrong = capture('.42215.9', gtext(273, 300, 'orange PLA, other settings'))
send_event('Overhang_Test_tomi3d', A1)                   # tied to the newest slice, which the A1's time rules out
mm = mod._bare(next(x for x in mod.list_captures() if x['id'] == wrong['id']))      # and the X2D was sent that slice too, after it
mm['sent'] = mm['sent'] + [{'t': time.time() + 1, 'source': 'print_job', 'job': 'Overhang_Test_tomi3d', 'dev': X2D}]; mod._write_meta(mm)
by = {x['id']: x for x in mod.list_captures()}
assert mod.retie_sent(by[orange['id']], 273, 'running', 'Overhang_Test_tomi3d', out=(str(wrong['id']),), dev=X2D) is False, 'not by the X2D'
assert mod.retie_sent(by[orange['id']], 273, 'running', 'Overhang_Test_tomi3d', out=(str(wrong['id']),), dev=A1) is True, 'by the A1'
by = {x['id']: x for x in mod.list_captures()}
assert [x['dev'] for x in by[wrong['id']]['sent']] == [X2D], ('the A1\'s mark left that slice, the X2D\'s stayed', by[wrong['id']]['sent'])
assert by[orange['id']]['sent'][-1]['source'] == "printer's job" and by[orange['id']]['sent'][-1].get('dev') == A1, \
    ('moved, with the A1\'s serial', by[orange['id']]['sent'])
assert [x['dev'] for x in by[grey['id']]['sent']] == [X2D], 'the X2D\'s send untouched'
report = mod.report_text(page)
assert 'Overhang_Test_tomi3d' in report and A1 not in report and X2D not in report, 'the report lists the sends, serials masked'
# ---- Matt's records after build 91 (15 Dec): the A1's send had been moved without its serial, and both slices are the G-code of their send's plate
# file. The X2D's Live took the A1's slice as "identified" by its plate file: the newest such, not known to be another printer's, as many layers,
# and at 43% both slices' times fit. But it was sent two minutes after the X2D's print had started: it cannot be that print.
now = time.time()
del mod._SENT_EVENTS[:]                                  # (this story's own sends only: the sends above happened "now", after its plates)
for m in mod.list_captures():
    if m['id'] not in (grey['id'], orange['id']) and m.get('sent'):
        mm = mod._bare(m); mm['sent'] = [dict(x, t=now - 900) for x in m['sent']]; mod._write_meta(mm)
for meta, t, marks in ((grey, now - 300, [{'t': now - 300, 'source': 'print_job', 'job': 'Overhang_Test_tomi3d', 'dev': X2D}]),
                       (orange, now - 150, [{'t': now - 100, 'source': "printer's job", 'job': 'Overhang_Test_tomi3d'}])):       # (no serial: the damage)
    mm = mod._bare(next(x for x in mod.list_captures() if x['id'] == meta['id'])); mm['send_mtime'] = t - 1; mm['sent'] = marks; mod._write_meta(mm)
by = {x['id']: x for x in mod.list_captures()}
assert not mod.capture_misfit(by[orange['id']], 43, 63, 1.0) and not mod.capture_misfit(by[grey['id']], 43, 63, 1.0), 'both fit the X2D\'s time'
assert mod.identified_send(mod.list_captures(), 273, 43, 63, 1.0, dev=X2D)['id'] == grey['id'], 'without the start time: the plate sent to the X2D, not a newer one whose printer is not known'
assert mod.identified_send(mod.list_captures(), 273, 43, 63, 1.0)['id'] == orange['id'], 'no printer known at all: the newest plate (as before)'
assert mod.identified_send(mod.list_captures(), 273, 43, 63, 1.0, dev=X2D, started=now - 298)['id'] == grey['id'], 'sent after the X2D started: not its print'
assert mod.identified_send(mod.list_captures(), 273, 43, 63, 1.0, started=now - 140)['id'] == orange['id'], 'sent before it started: may be (no printer said)'
assert mod.identified_send(mod.list_captures(), 273, 43, 63, 1.0, started=now - 298)['id'] == grey['id'], 'but not after (no printer said)'
page.on_message({'cmd': 'live_select', 'id': 'p2'}); drain()
page.pick_worker('Overhang_Test_tomi3d', 273, 'k' + str(orange['id']), state='running', pct=43, remain=63, speed=1.0, started=now - 298, pid='p2')
res = [x for x in drain() if x.get('cmd') == 'live_pick_result'][-1]
assert res['found'] and res['stamp'] == 'k' + str(grey['id']) and not res['same'], ('the X2D shows its own slice, not the A1\'s it was showing', res)
page.on_message({'cmd': 'live_select', 'id': 'p1'}); drain()
page.pick_worker('Overhang_Test_tomi3d', 273, '', state='running', pct=43, remain=75, speed=1.0, started=now - 148, pid='p1')
res = [x for x in drain() if x.get('cmd') == 'live_pick_result'][-1]
assert res['found'] and res['stamp'] == 'k' + str(orange['id']), ('and the A1 its own', res)
# the X2D picked again once its print has finished: the printer may say no start time then, and the plugin's recording of it is closed (Matt, 15 Dec)
for pid_, have, want in (('p2', 'k' + str(grey['id']), grey), ('p1', 'k' + str(grey['id']), orange)):
    page.on_message({'cmd': 'live_select', 'id': pid_}); drain()
    page.pick_worker('Overhang_Test_tomi3d', 273, have, state='finished', pct=100, remain=0, speed=1.0, started=0, pid=pid_)
    res = [x for x in drain() if x.get('cmd') == 'live_pick_result'][-1]
    assert res['found'] and res['stamp'] == 'k' + str(want['id']), ('a finished print, no start time: still its own slice', pid_, res)
# ---- a plate file (.gcode.3mf) sent to the A1 as it is, after all this (Matt, 16 Dec): OrcaSlicer writes no plate file for it, so no slice is
# known to be that send's plate. The A1's earlier plate has as many layers, and while the A1 prepares it still shows the last print's 100%, which
# no slice's time contradicts: that plate was taken for the new print, and Live showed the old print and its model.
assert mod.identified_send(mod.list_captures(), 273, 100, 0, 1.0, dev=A1)['id'] == orange['id'], 'before the new send: the A1\'s plate'
mod._SENT_EVENTS.append((time.time(), 'print_job', 'Pattern_Plate_Speed_speeds.gcode', '-', 'not tied', mod._dev(A1)))
assert mod.identified_send(mod.list_captures(), 273, 100, 0, 1.0, dev=A1) is None, 'sent something since: its old plate is not this print'
assert mod.identified_send(mod.list_captures(), 273, 100, 0, 1.0, dev=X2D)['id'] == grey['id'], 'the X2D was not sent anything since: its plate still is'
del mod._SENT_EVENTS[:]                                  # after a restart only the slices' marks say it
mm = mod._bare(next(x for x in mod.list_captures() if x['id'] == wrong['id']))
mm['sent'] = mm['sent'] + [{'t': time.time(), 'source': 'print_job', 'job': 'Pattern_Plate_Speed_speeds.gcode', 'dev': A1}]; mod._write_meta(mm)
assert mod.identified_send(mod.list_captures(), 273, 100, 0, 1.0, dev=A1) is None, 'a send mark on a slice says it too'
mm = mod._bare(next(x for x in mod.list_captures() if x['id'] == wrong['id']))
mm['sent'] = mm['sent'][:-1] + [{'t': time.time(), 'source': "printer's job", 'job': 'x', 'dev': A1}]; mod._write_meta(mm)
assert mod.identified_send(mod.list_captures(), 273, 100, 0, 1.0, dev=A1)['id'] == orange['id'], 'a send moved later is no new send'
mod.import_sent_plates = real
print('the same model sent to both printers: each printer\'s Live keeps its own send and slice: ok')
print('a plate file sent as it is: an older plate sent to that printer is not taken for it: ok')
print('two printers: all ok')
