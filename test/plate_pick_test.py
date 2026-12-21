"""Several plates of one project: the same layer count, the same job name, parts of one size. Which slice is on the printer (told by the
printer's percent and minutes left against each slice's own M73 timeline), and which parts are the ghost (told by the first layer's outline,
then by the plate's name in the job that was sent).
No browser needed. Run after `python3 build.py` (it loads dist/orca_playback.py; PLAYBACK_DIST=orca_playback_local.py tests the local build)."""
import sys, os, json, math, re, types, time, queue, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import wait_for

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_plates_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('v_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page, cap = PageCls(), CapCls()
posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
count = [0]


def drain(q):
    out = []
    while not q.empty(): out.append(q.get())
    return out


def plate_gcode(layers, minutes, markers=True, header=False, steps=20):
    """A Bambu-style slice: `layers` layers and an M73 timeline that runs `minutes` down to 0 as the percent goes up."""
    out = ['; HEADER_BLOCK_START', '; BambuStudio', f'; total layer number: {layers}']
    if header: out.append(f'; model printing time: {minutes - 1}m 0s; total estimated time: {minutes}m 0s')
    out += ['; HEADER_BLOCK_END', 'G28', 'M83']
    if markers: out.append(f'M73 P0 R{minutes}')
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'; layer num/total_layer_count: {i + 1}/{layers}', f'M73 L{i + 1}', f'G1 X{10 + i} Y10 E1 F1800']
        if markers:
            p = round(100.0 * (i + 1) / layers)
            if p < 100: out.append(f'M73 P{p} R{max(0, round(minutes * (1 - p / 100.0)))}')
    if markers: out.append('M73 P100 R0')
    return '\n'.join(out) + '\n'


def capture(name, text):
    count[0] += 1
    src = os.path.join(work, f'src_{count[0]}.gcode')
    with open(src, 'w', newline='') as f: f.write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host='File', output_name=name + '.gcode')
    assert cap.execute(ctx).status == 'Success'
    time.sleep(0.003)
    return mod.read_capture_meta()


def reset():
    shutil.rmtree(mod.CAPTURE_DIR, ignore_errors=True)
    mod._SENT_EVENTS.clear()


# ---------------------------------------------------------------- 1. the timeline of a slice, and how far the printer's numbers are from it
reset()
fast = capture('plate', plate_gcode(23, 29)); slow = capture('plate', plate_gcode(23, 41)); mid = capture('plate', plate_gcode(23, 35))
tl = mod.capture_timeline(fast)
assert tl[0] == (0, 29) and tl[-1] == (100, 0) and [p for p, _ in tl] == sorted(p for p, _ in tl), tl[:3]
assert mod.timeline_gap(tl, 0, 29) == 0 and mod.timeline_gap(tl, 0, 30) == 1
p48 = next(p for p, _ in tl if p >= 47)                                        # a percent the slice has a marker for: its own minutes
assert mod.timeline_gap(tl, p48, dict(tl)[p48]) == 0
assert 0 < mod.timeline_gap([(0, 30), (40, 20)], 20, 20) <= 5.0 and abs(mod.timeline_gap([(0, 30), (40, 20)], 20, 25)) < 1e-9, 'between two markers: interpolated'
assert mod.timeline_gap([], 10, 5) is None
hdr = capture('plate', plate_gcode(23, 33, markers=False, header=True))
assert mod.capture_timeline(hdr) == [(0, 33.0), (100, 0)], mod.capture_timeline(hdr)
assert abs(mod.timeline_gap(mod.capture_timeline(hdr), 50, 16.5)) < 1e-9, 'no markers: the header\'s total time, running down evenly'
assert mod.capture_timeline(capture('bare', plate_gcode(23, 33, markers=False))) == [], 'nothing to go by'
assert mod.capture_timeline({'path': os.path.join(work, 'gone')}) == [] and mod.capture_timeline({}) == []
print('a slice\'s timeline, from its M73 markers or its header: ok')

# ---------------------------------------------------------------- 2. picking among slices with the printer's layer count
reset()
a = capture('plate', plate_gcode(23, 29)); b = capture('plate', plate_gcode(23, 41)); c = capture('plate', plate_gcode(23, 35))     # c is the newest
other = capture('other', plate_gcode(14, 20))
metas = mod.list_captures()
note = {}
assert mod.pick_capture(metas, 'x', 23)[0]['id'] == c['id'], 'no times: the newest of them, as before'
for pct, remain, want in ((5, 28, a), (5, 39, b), (5, 33, c), (50, 15, c), (50, 21, b), (50, 15, c)):
    note = {}
    got = mod.pick_capture(metas, 'x', 23, pct, remain, note)[0]
    exact = {'a': a, 'b': b, 'c': c}
    assert note['same'] == 3, note
    if (pct, remain) in ((5, 28), (5, 39), (5, 33)):
        assert got['id'] == want['id'] and note['timed'] is True, (pct, remain, got['id'], want['id'], note)
for pct, remain, want in ((10, 26, a), (10, 37, b), (10, 31, c)):
    note = {}
    got = mod.pick_capture(metas, 'x', 23, pct, remain, note)[0]
    assert got['id'] == want['id'] and note['timed'] and len(note['out']) == 2, (pct, remain, got['id'], want['id'], note)
    assert want['id'] not in note['out'] and set(note['out']) == {a['id'], b['id'], c['id']} - {want['id']}, note
# a slice that was sent does not beat the printer's own numbers; without them it still does
mod.tag_sent('anything')                                                         # tied to the newest, c
metas = mod.list_captures()
assert mod.pick_capture(metas, 'x', 23)[0]['id'] == c['id']
note = {}
assert mod.pick_capture(metas, 'x', 23, 10, 26, note)[0]['id'] == a['id'], 'the minutes left say it is a, not the one that was sent'
assert mod.pick_capture(metas, 'x', 23, 10, -1)[0]['id'] == c['id'] and mod.pick_capture(metas, 'x', 23, -1, 26)[0]['id'] == c['id'], 'not known: no evidence'
note = {}
assert mod.pick_capture(metas, 'x', 23, 10, 90, note)[0]['id'] == c['id'] and note['timed'] is False, ('nothing fits (another speed): the old order', note)
note = {}
assert mod.pick_capture(metas, 'x', 23, 100, 0, note)[0]['id'] == c['id'] and note['timed'] is False, 'finished: every timeline ends alike'
assert mod.pick_capture(metas, 'x', 23, 'x', None)[0]['id'] == c['id'], 'odd values are tolerated'
# two slices that agree (the same plate sliced twice) leave the old order to decide between them; a one that disagrees is out
a2 = capture('plate', plate_gcode(23, 29))
metas = mod.list_captures()
note = {}
got = mod.pick_capture(metas, 'x', 23, 10, 26, note)[0]
assert got['id'] in (a['id'], a2['id']) and set(note['out']) == {b['id'], c['id']}, (got['id'], note)
assert got['id'] == a2['id'] or a['id'] != got['id'], 'among equals the newest'
assert mod.pick_capture(metas, 'x', 14, 10, 18)[0]['id'] == other['id'], 'another layer count is still decided by the count'
print('picking by the printer\'s percent and minutes left: ok')

# ---------------------------------------------------------------- 3. a send tied to the wrong plate moves to the one the printer is on
reset()
a = capture('plate', plate_gcode(23, 29)); b = capture('plate', plate_gcode(23, 41)); c = capture('plate', plate_gcode(23, 35))
JOB = 'AMS_Lite_Desiccant_Covers_0p6_R31_13  Rear braced D4  Optional 0.80 lines  Coupon first'
page.on_lifecycle_event(orca.LifecycleEvent.PrintJobStarted, types.SimpleNamespace(name=JOB, source='print_job', code=None, device_id='X', job_id='1', msg=''))
sent_to = [m for m in mod.list_captures() if m.get('sent')]
assert [m['id'] for m in sent_to] == [c['id']] and sent_to[0]['sent'][-1]['job'] == JOB, 'tied to the newest, with the job\'s name kept'
assert mod.job_hint(c['id']) == JOB and mod.job_hint(a['id']) == ''
drain(posts)
page.on_message({'cmd': 'live_pick', 'job': 'AMS_Lite_R31_desiccant_vent_covers_-_0.6_mm', 'file': 'x.gcode.3mf', 'state': 'running', 'total': 23,
                 'have': 'k' + c['id'], 'pct': 12, 'remain': 25})
res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert res['found'] and res['stamp'] == 'k' + a['id'] and res['same'] is False and res['alike'] == 3 and res['timed'] is True and res['sent'] is True, res
begin = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
assert begin['stamp'] == 'k' + a['id'] and begin['cid'] == a['id'], begin
tied = {m['id']: m for m in mod.list_captures()}
assert tied[a['id']].get('sent') and tied[a['id']]['sent'][-1]['job'] == JOB, 'the send moved to the plate the printer is on, and it carries the job\'s name'
assert not tied[c['id']].get('sent'), 'and is no longer on the wrong one'
assert mod.job_hint(a['id']) == JOB
assert mod.current_capture()['id'] == a['id'], 'the print last sent is now the right one'
text = '\n'.join(mod.report_text(page).splitlines())
assert 'the printer shows 12% and 25 min left' in text and 'minutes off' in text and f'shown: {a["id"]}' in text and 'do not fit' in text, text[-1500:]
assert 'but the printer\'s percent and minutes left do not fit it' in text, text[-2500:]
print('a send tied to the newest plate moves to the one the printer\'s minutes fit, and the report says why: ok')

# ---------------------------------------------------------------- 3b. the printer has not reported its minutes yet: ask again once it has (the tab does)
drain(posts)
page.on_message({'cmd': 'live_pick', 'job': 'j', 'file': 'f', 'state': 'prepare', 'total': 23, 'have': 'k' + a['id'], 'pct': 0, 'remain': -1})
res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert res['found'] and res['alike'] == 3 and res['timed'] is False, ('the tab sees several slices and no evidence yet', res)
page.on_message({'cmd': 'live_pick', 'job': 'j', 'file': 'f', 'state': 'running', 'total': 23, 'have': res['stamp'], 'pct': 3, 'remain': 40})
res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert res['stamp'] == 'k' + b['id'] and res['timed'] is True, res
print('no minutes yet: several slices, no evidence; with them: decided: ok')
drain(posts)

# ---------------------------------------------------------------- 3c. one slice has the printer's layer count but not its time: the print's own G-code was never saved
# (another plate of the project, sliced earlier, is 23 layers too; the plate that is printing was sent as a plate file, which nothing sliced)
import zipfile
mod.config_files = lambda: [os.path.join(work, 'none.conf')]                    # never the real settings of whoever runs this
tl60 = [(0, 60), (50, 30), (100, 0)]
assert mod.timeline_misfit(tl60, 25, 45) is False, 'on its timeline'
assert mod.timeline_misfit(tl60, 15, 25) is True and mod.timeline_misfit(tl60, 15, 120) is True, 'a plate of half the time, or of twice'
assert mod.timeline_misfit(tl60, 15, 44) is False, 'a few minutes off is not a contradiction (11 of 44)'
assert mod.timeline_misfit(tl60, 15, 40) is False and mod.timeline_misfit(tl60, 15, 35) is True, 'the share of the minutes left it takes: 30% and the slack'
assert mod.timeline_misfit(tl60, 15, 31, 1.66) is False and mod.timeline_misfit(tl60, 15, 31) is True, 'a faster mode: the printer\'s minutes are shorter'
assert mod.timeline_misfit(tl60, 15, 102, 0.5) is False and mod.timeline_misfit(tl60, 15, 51, 0.5) is False, 'a slower mode: longer; the slicer\'s own minutes still fit'
assert mod.timeline_misfit(tl60, 15, 31, 0) is True and mod.timeline_misfit(tl60, 15, 31, float('nan')) is True and mod.timeline_misfit(tl60, 15, 31, None) is True, 'no speed: as they stand'
for bad in ((tl60, -1, 25), (tl60, 15, -1), (tl60, 100, 0), (tl60, 99.9, 25), ([], 15, 25), (tl60, None, 25), (tl60, 15, 'x')):
    assert mod.timeline_misfit(*bad) is False, ('not known, or over: no evidence', bad)
print('the printer\'s minutes against a slice\'s timeline: a contradiction is more than a speed mode or a pause: ok')

reset(); drain(posts); mod._IMPORT_LOG.clear(); mod._FILE_EVENTS.clear()
old = capture('Job', plate_gcode(23, 60))                                       # sliced earlier: 23 layers, an hour
JOBN, FILEN = 'Job_plate_3', 'Job_plate_3.gcode.3mf'


def make_3mf(path, minutes):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', '<Types/>'); zf.writestr('Metadata/plate_3.gcode', plate_gcode(23, minutes))
    return path


def pick(pct, remain, speed=1.0, state='running', have=''):
    drain(posts)
    page.on_message({'cmd': 'live_pick', 'job': JOBN, 'file': FILEN, 'state': state, 'total': 23, 'have': have, 'pct': pct, 'remain': remain, 'speed': speed})
    got, end = [], time.time() + 15
    while time.time() < end:
        try: m = posts.get(timeout=0.2)
        except queue.Empty: continue
        got.append(m)
        if m.get('cmd') == 'live_pick_result' and not m.get('searching'): return m, got
    raise AssertionError(got)


searched = lambda got: [m for m in got if m.get('searching')]
res, got = pick(15, 50)
assert res['found'] and res['stamp'] == 'k' + old['id'] and res['misfit'] is False and res['recheck'] is False and not searched(got), (res, got)
res, got = pick(15, 31, speed=1.66)
assert res['found'] and res['stamp'] == 'k' + old['id'] and res['misfit'] is False and not searched(got), 'a faster mode is not a contradiction'
res, got = pick(-1, -1, state='prepare')
assert res['found'] and res['misfit'] is False and res['recheck'] is True and not searched(got), 'no numbers yet: nothing to check, and look again when they are in'
bare = capture('Job', plate_gcode(23, 33, markers=False))
res, got = pick(-1, -1, state='prepare')
assert res['stamp'] == 'k' + bare['id'] and res['recheck'] is False, 'a slice with no timeline can never be checked: no use in looking again'
reset(); z = capture('Job', plate_gcode(23, 60))
res, got = pick(0, 0)                    # a printer's first seconds of a print: 0% done and 0 min left, before it has worked its time out
assert res['found'] and res['stamp'] == 'k' + z['id'] and res['misfit'] is False and res['recheck'] is True and not searched(got), \
    ('0% and 0 min left is not known yet: the slice is shown at once, not looked for on the printer, and looked at again later', res, got)
reset(); old = capture('Job', plate_gcode(23, 60)); mod._IMPORT_LOG.clear()
print('a slice that fits the printer\'s numbers, at any speed, is shown without a search (and 0% with 0 min left is not a time yet): ok')

# no plate file is known: the slice is not the print (its time is not the printer's), so nothing is shown rather than it (build 84; it was
# shown before and said not to fit)
res, got = pick(15, 25)
assert not res['found'] and res['blank'] and "do not fit the printer's time (15% done, 25 min left)" in res['reason'] and 'stamp' not in res, res
lookups = searched(got)
assert len(lookups) == 1 and 'does not fit the printer' in lookups[0]['reason'] and "looking for this print's G-code" in lookups[0]['reason'], lookups
assert 'does not fit what the printer shows (15% and 25 min left)' in mod._LIVE_JOB['fit'] and 'no plate file or printer copy' in mod._LIVE_JOB['fit'], mod._LIVE_JOB['fit']
assert not mod.current_capture(), 'a misfit is not tied to the print that was sent'
other = capture('Job', plate_gcode(14, 20)); mod.tag_sent(JOBN)                  # the send was tied to the newest slice, which has another layer count
res, got = pick(15, 25)
assert res['blank'] and mod.current_capture()['id'] == other['id'], 'a send is not moved onto a slice the printer\'s time contradicts'
assert not [m for m in mod.list_captures() if m['id'] == old['id'] and m.get('sent')]
print('no G-code for the print to be found: nothing is shown rather than a slice that does not fit: ok')

# the plate file the print came from is on disk (OrcaSlicer opened it): its G-code is saved, and it is the one that fits
three = make_3mf(os.path.join(work, FILEN), 30)
page.on_lifecycle_event(types.SimpleNamespace(name='ProjectOpened'), types.SimpleNamespace(name=three, msg='', code=None, source='', device_id='', job_id=''))
res, got = pick(15, 25)
fresh = [m for m in mod.list_captures() if m.get('from_file') == three]
assert len(fresh) == 1 and fresh[0]['layers'] == 23, fresh
assert res['found'] and res['stamp'] == 'k' + fresh[0]['id'] and res['misfit'] is False and res['recheck'] is False and res['alike'] == 2 and res['timed'] is True, res
assert len(searched(got)) == 1 and f'shown: {fresh[0]["id"]}' in mod._LIVE_JOB['fit'] and 'does not fit what the printer shows' not in mod._LIVE_JOB['fit'], mod._LIVE_JOB['fit']
res, got = pick(15, 25, have=res['stamp'])
assert res['same'] is True and res['stamp'] == 'k' + fresh[0]['id'] and not searched(got), ('found again without a search', res, got)
# and at the speed the printer says it runs at, the same
res, got = pick(15, 15, speed=1.66)
assert res['stamp'] == 'k' + fresh[0]['id'] and res['misfit'] is False, res
print('a layer-count match the printer\'s time contradicts sends the tab to the plate file\'s G-code: ok')

# the plate file holds a plate that does not fit either: nothing better, so the first stays and is still said not to fit
reset(); old = capture('Job', plate_gcode(23, 60)); mod._FILE_EVENTS.clear(); mod._IMPORT_LOG.clear()
three = make_3mf(os.path.join(work, FILEN), 90)
page.on_lifecycle_event(types.SimpleNamespace(name='ProjectOpened'), types.SimpleNamespace(name=three, msg='', code=None, source='', device_id='', job_id=''))
res, got = pick(15, 25)
assert not res['found'] and res['blank'] and 'the 2 with 23 layers' in res['reason'], res
print('a plate file that does not fit either: still nothing shown: ok')

# an early place holds a plate that does not fit (another plate of the same file), and the printer's own copy holds the one that does: the search goes on
reset(); old = capture('Job', plate_gcode(23, 60)); mod._FILE_EVENTS.clear(); mod._IMPORT_LOG.clear()
real = (mod.import_temp_plates, mod.fetch_from_printer)
calls = []
mod.import_temp_plates = lambda: calls.append('temp') or [capture('Job', plate_gcode(23, 90))]
mod.fetch_from_printer = lambda cfg, file, job, total: calls.append('printer') or [capture('Job', plate_gcode(23, 30))]
try:
    res, got = pick(15, 25)
finally:
    mod.import_temp_plates, mod.fetch_from_printer = real
fits = [m for m in mod.list_captures() if mod.capture_timeline(m) and mod.capture_timeline(m)[0] == (0, 30)]
assert calls[:2] == ['temp', 'printer'] and len(fits) == 1, (calls, fits)
assert res['found'] and res['stamp'] == 'k' + fits[0]['id'] and res['misfit'] is False and res['alike'] == 3 and res['timed'] is True, res
print('a slice found early that does not fit does not end the search: ok')
reset(); mod._FILE_EVENTS.clear(); mod._IMPORT_LOG.clear(); drain(posts)

# ---------------------------------------------------------------- 4. the ghost: parts of one size
sys.path.insert(0, here)


def box(x0, y0, z0, x1, y1, z1):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v, t


def merged(*boxes):
    v, t = [], []
    for bv, bt in boxes:
        t += [tuple(i + len(v) for i in tri) for tri in bt]; v += bv
    return v, t


def plain():                    # 40 x 30 x 6, solid
    return box(-20, -15, 0, 20, 15, 6)


def holed():                    # the same size with a 16 x 10 hole through the middle (four boxes around it)
    return merged(box(-20, -15, 0, 20, -5, 6), box(-20, 5, 0, 20, 15, 6), box(-20, -5, 0, -8, 5, 6), box(8, -5, 0, 20, 5, 6))


def slotted():                  # the same size with two long slots
    return merged(box(-20, -15, 0, 20, -12, 6), box(-20, -8, 0, 20, -2, 6), box(-20, 2, 0, 20, 8, 6), box(-20, 12, 0, 20, 15, 6), box(-20, -12, 0, -17, -8, 6),
                  box(17, -12, 0, 20, -8, 6), box(-20, -2, 0, -17, 2, 6), box(17, -2, 0, 20, 2, 6), box(-20, 8, 0, -17, 12, 6), box(17, 8, 0, 20, 12, 6))



class Size:
    def __init__(self, lo, hi): self.size = tuple(h - l for l, h in zip(lo, hi))

class Mesh:
    def __init__(self, v, t): self.v, self.t = v, t
    def vertex_count(self): return len(self.v)
    def triangle_count(self): return len(self.t)
    def is_empty(self): return not self.v
    def vertex(self, i): return self.v[i]
    def triangle(self, i): return self.t[i]
    def bounding_box(self): return Size([min(p[k] for p in self.v) for k in range(3)], [max(p[k] for p in self.v) for k in range(3)])

class Xf:
    def __init__(self, offset=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1), mirror=(1, 1, 1)):
        self.offset, self.rotation, self.scaling_factor, self.mirror = offset, rotation, scale, mirror

class Vol(Xf):
    def __init__(self, v, t, kind='ModelPart', name='part', **kw):
        super().__init__(**kw); self._mesh = Mesh(v, t); self.type = kind; self.name = name
    def mesh(self): return self._mesh

class Inst(Xf): pass

class Obj:
    def __init__(self, vols, insts, name='obj'): self._v, self._i, self.name = vols, insts, name
    def volumes(self): return self._v
    def instances(self): return self._i

class Model:
    def __init__(self, objs): self._o = objs
    def objects(self): return self._o

def target_for(w, d, h, cx, cy, top, line=0.45): return {'dims': [w - line, d - line, h], 'center': [cx, cy], 'top': top, 'line': line}


def wall_loop(cx, cy, hw, hh, e=True):
    pts = [(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh), (cx - hw, cy - hh)]
    return [f'G1 X{x:.3f} Y{y:.3f} E0.05 F1800' if i else f'G1 X{x:.3f} Y{y:.3f} F9000' for i, (x, y) in enumerate(pts)]


def first_layer(path, loops, height=0.3):
    lines = ['; HEADER_BLOCK_START', '; total layer number: 3', '; HEADER_BLOCK_END', 'G90', 'M83', 'G1 X5 Y5 F9000', 'G1 X6 Y5 E2 F1800',
             '; CHANGE_LAYER', f'; Z_HEIGHT: {height}', '; FEATURE: Brim', *wall_loop(128, 128, 30, 24), '; FEATURE: Outer wall']
    for cx, cy, hw, hh in loops: lines += wall_loop(cx, cy, hw, hh)
    lines += ['; FEATURE: Inner wall', *wall_loop(128, 128, 17, 12), '; CHANGE_LAYER', '; Z_HEIGHT: 0.5', '; FEATURE: Outer wall', *wall_loop(128, 128, 5, 5)]
    open(path, 'w').write('\n'.join(lines) + '\n')


def model_of(names, makers, step=100):
    return Model([Obj([Vol(*mk())], [Inst(offset=(60 + step * i, 60, 0))], name=nm) for i, (nm, mk) in enumerate(zip(names, makers))])


# the print is the holed plate, wherever it sits: the plain plate comes first in the project and is as big, so size alone takes it
g_holed, g_plain = os.path.join(work, 'holed.gcode'), os.path.join(work, 'plain.gcode')
first_layer(g_holed, [(128, 128, 19.775, 14.775), (128, 128, 8.4, 5.4)])
first_layer(g_plain, [(128, 128, 19.775, 14.775)])
tgt = target_for(40, 30, 6, 128, 128, 6)                     # 39.55 x 29.55 x 6
model = model_of(['D3 Fast 0.80 lines', 'D4 Fast 0.80 lines', 'D4 Rear braced'], [plain, holed, plain])
mod._JOB_HINT.update(text='', gcode='')
res, why = mod.build_model_mesh(model, tgt, [256, 256])
first = res['name']
log = ' '.join(mod._MATCH_LOG['lines'])
assert why is None and '3 sets fit about as well' in log and 'the job that sent this print is not known' in log, ('no job, no G-code: the first of the equal fits', first, log)
mod._JOB_HINT.update(text='', gcode=g_holed)
res, why = mod.build_model_mesh(model, tgt, [256, 256])
assert why is None and res['name'] == 'D4 Fast 0.80 lines', ('the first layer has a hole: only the holed plate has one', res and res['name'])
log = ' '.join(mod._MATCH_LOG['lines'])
assert 'first-layer outlines' in log and 'taking [2]' in log, log
mod._JOB_HINT.update(text='', gcode=g_plain)
res, why = mod.build_model_mesh(model, tgt, [256, 256])
assert res['name'] in ('D3 Fast 0.80 lines', 'D4 Rear braced'), 'a solid first layer is one of the plain ones'
assert 'the pick stands' in ' '.join(mod._MATCH_LOG['lines']), mod._MATCH_LOG['lines']
# two plain plates look alike: the plate's name in the job tells them apart
mod._JOB_HINT.update(text=JOB, gcode=g_plain)
res, why = mod.build_model_mesh(model, tgt, [256, 256])
assert res['name'] == 'D4 Rear braced', ('equal outlines: the plate name (rear braced D4) points to the third', res['name'])
assert 'points to [3]' in ' '.join(mod._MATCH_LOG['lines']), mod._MATCH_LOG['lines']
mod._JOB_HINT.update(text='D3 Fast 0.80 lines', gcode=g_plain)
res, why = mod.build_model_mesh(model, tgt, [256, 256])
assert res['name'] == 'D3 Fast 0.80 lines', 'and the other plain one when the name says so'
# a name that has nothing to do with the parts' names tells nothing
mod._JOB_HINT.update(text='Zzz Qqq 12', gcode='')
res, why = mod.build_model_mesh(model, tgt, [256, 256])
assert res['name'] == first and 'does not tell them apart' in ' '.join(mod._MATCH_LOG['lines']), mod._MATCH_LOG['lines']
# and when the G-code says a hole while the name says the plain one, the shape wins
mod._JOB_HINT.update(text=JOB, gcode=g_holed)
res, why = mod.build_model_mesh(model, tgt, [256, 256])
assert res['name'] == 'D4 Fast 0.80 lines', 'the outline is evidence, the name is a hint'
# sets with more triangles than can be read for the comparison are not compared (reading them would keep OrcaSlicer waiting): the pick stands
saved_ot, mod.OUTLINE_TRIANGLES = mod.OUTLINE_TRIANGLES, 5
mod._JOB_HINT.update(text='', gcode=g_holed)
realized, real_realize = [], mod.Project.realize
mod.Project.realize = lambda self, insts, grp: (realized.append(list(grp)), real_realize(self, insts, grp))[1]
res, why = mod.build_model_mesh(model, tgt, [256, 256])
mod.Project.realize = real_realize; mod.OUTLINE_TRIANGLES = saved_ot
assert why is None and res['name'] == first and 'first-layer outlines' not in ' '.join(mod._MATCH_LOG['lines']), (res and res['name'], mod._MATCH_LOG['lines'])
assert len(realized) == 1, ('only the set that is taken is read: none of them was read for the comparison', realized)
# slots against a hole against a plain plate
first_layer(g_holed, [(128, 128, 19.775, 14.775), (128, 128, 8.4, 5.4)])
model3 = model_of(['plain', 'holed', 'slotted'], [plain, holed, slotted])
mod._JOB_HINT.update(text='', gcode=g_holed)
assert mod.build_model_mesh(model3, tgt, [256, 256])[0]['name'] == 'holed'
# a missing or unreadable G-code, or a first layer without walls, leaves the pick alone
mod._JOB_HINT.update(text='', gcode='')
base = mod.build_model_mesh(model3, tgt, [256, 256])[0]['name']
for bad in ('', os.path.join(work, 'gone.gcode')):
    mod._JOB_HINT.update(text='', gcode=bad)
    assert mod.build_model_mesh(model3, tgt, [256, 256])[0]['name'] == base
open(os.path.join(work, 'nowalls.gcode'), 'w').write('; CHANGE_LAYER\n; Z_HEIGHT: 0.3\n; FEATURE: Brim\nG1 X1 Y1 E1\n; CHANGE_LAYER\n')
mod._JOB_HINT.update(text='', gcode=os.path.join(work, 'nowalls.gcode'))
assert mod.build_model_mesh(model3, tgt, [256, 256])[0]['name'] == base
# a part that fits more loosely is not a tie, however well its name matches the job's
wide = Model([Obj([Vol(*plain())], [Inst(offset=(60, 60, 0))], name='D3 Fast 0.80 lines'), Obj([Vol(*box(-20.5, -15, 0, 20.5, 15, 6))], [Inst(offset=(160, 60, 0))], name='D4 Rear braced')])
mod._JOB_HINT.update(text=JOB, gcode='')
res, why = mod.build_model_mesh(wide, tgt, [256, 256])
assert why is None and res['name'] == 'D3 Fast 0.80 lines' and 'about as well' not in ' '.join(mod._MATCH_LOG['lines']), (res and res['name'], mod._MATCH_LOG['lines'])
# copies of one object are no doubt
copies = Model([Obj([Vol(*plain())], [Inst(offset=(60, 60, 0)), Inst(offset=(160, 60, 0))], name='plate')])
mod._JOB_HINT.update(text='', gcode=g_holed)
res, why = mod.build_model_mesh(copies, tgt, [256, 256])
assert why is None and 'sets fit about as well' not in ' '.join(mod._MATCH_LOG['lines']), mod._MATCH_LOG['lines']
mod._JOB_HINT.update(text='', gcode='')
print('parts of one size: told apart by the first layer\'s outline, then by the plate\'s name: ok')

# ---------------------------------------------------------------- 4a. the plate a send named: parts of one size, of one shape, on other plates
# (Matt's report: lid seals A and B, one per plate, the same size and place on their plates, outlines too alike to tell; plate 2 was sent and the
# ghost was seal A from plate 1, the print before)
def cols_cpp(n):                                  # OrcaSlicer's compute_colum_count, as written (float)
    import struct
    v = struct.unpack('f', struct.pack('f', math.sqrt(n)))[0]; r = math.floor(v + 0.5)
    return int(r + 1 if v > r else r)
assert [mod.plate_cols(n) for n in range(1, 41)] == [cols_cpp(n) for n in range(1, 41)], [mod.plate_cols(n) for n in range(1, 13)]
assert [mod.plate_cols(n) for n in (1, 2, 3, 4, 5, 9, 10)] == [1, 2, 2, 2, 3, 3, 4]
S = 256 * mod.PLATE_STRIDE
bx = lambda cx, cy: [[cx - 20, cy - 15, 0], [cx + 20, cy + 15, 6]]
assert [mod.plate_of(bx(128 + c * S, 128 - r * S), [256, 256], 3) for r, c in ((0, 0), (0, 1), (1, 0))] == [1, 2, 3]
assert [mod.plate_of(bx(128 + c * S, 128 - r * S), [256, 256], 9) for r, c in ((0, 2), (1, 0), (2, 2))] == [3, 4, 9]
assert mod.plate_of(bx(128 + 2 * S, 128), [256, 256], 3) is None and mod.plate_of(bx(-100, 128), [256, 256], 3) is None and mod.plate_of(bx(128, 400), [256, 256], 3) is None
assert mod.plate_of(bx(128, 128), None, 3) is None and mod.plate_of(bx(128, 128), [256, 256], 0) is None
assert mod._sent_plate({'plate': 2, 'plates': 3}) == (2, 3) and mod._sent_plate({'plate': 4, 'plates': 3}) == (4, 4) and mod._sent_plate({}) is None and mod._sent_plate({'plate': 'x'}) is None
seals = Model([Obj([Vol(*plain())], [Inst(offset=(128, 128, 0))], name='R17 Lid seal A - uniform width'),
               Obj([Vol(*plain())], [Inst(offset=(128 + S, 128, 0))], name='R17 Lid seal B - uniform width'),
               Obj([Vol(*box(-10, -5, 0, 10, 5, 2))], [Inst(offset=(128, 128 - S, 0))], name='H3R6 V-groove TPU liner')])
mod._JOB_HINT.update(text='T4, ID tag) — 0.8 mm; print this plate twice', gcode=g_plain, plate=None)
res, why = mod.build_model_mesh(seals, tgt, [256, 256])
assert why is None and res['name'].startswith('R17 Lid seal A'), ('no plate known: the first, as before', res and res['name'])
for plate, want in (((2, 3), 'R17 Lid seal B'), ((1, 3), 'R17 Lid seal A')):
    mod._JOB_HINT.update(plate=plate)
    res, why = mod.build_model_mesh(seals, tgt, [256, 256])
    log = ' '.join(mod._MATCH_LOG['lines'])
    assert why is None and res['name'].startswith(want), (plate, 'the plate the send named', res and res['name'], log)
    if plate[0] == 2: assert f"the send's plate file says plate 2 of 3: [2]" in log, log
mod._JOB_HINT.update(plate=(3, 3))                # a plate with nothing of the print's size: the plate says nothing, the fits stand
res, why = mod.build_model_mesh(seals, tgt, [256, 256]); assert why is None and res['name'].startswith('R17 Lid seal A'), res and res['name']
mod._JOB_HINT.update(plate=(2, 3), gcode=g_holed)  # the plate wins over a first layer that looks like neither
res, why = mod.build_model_mesh(seals, tgt, [256, 256]); assert res['name'].startswith('R17 Lid seal B'), res['name']
mod._JOB_HINT.update(text='', gcode='', plate=None)
# and model_for takes the plate from the slice's facts (what the send's plate file said)
reset()
sl = capture('seal B', open(g_plain).read())
meta = mod._capture_of(sl['id']); meta = mod._bare(meta); meta['plate'], meta['plates'] = 2, 3; mod._write_meta(meta)
res, why = mod.model_for(sl['id'], tgt, [256, 256], lambda: seals)
assert why is None and res['name'].startswith('R17 Lid seal B') and mod._JOB_HINT['plate'] is None, (res and res['name'], why)
print('the plate the send named picks among parts of one size and shape: ok')

# ---------------------------------------------------------------- 4b. a model saved with another slice is borrowed only when it is this print's part
reset()
sib = capture('sib', plate_gcode(3, 10)); new = capture('new', open(g_holed).read())
sink = {}
mod.build_model_mesh(Model([Obj([Vol(*plain())], [Inst(offset=(60, 60, 0))], name='plain')]), tgt, [256, 256], None, sink)
mod.save_project(sib['id'], sink['order'], sink['instances'], 'sent')                       # the other slice kept a solid plate: the print's size, not its shape
nothing = lambda: Model([])
res, why = mod.model_for(new['id'], tgt, [256, 256], nothing)
assert res is None and 'not this part' in why, (res and res['how'], why)
assert not os.path.exists(mod.model_path(new['id'])), 'and it is not kept for this slice'
assert any('first layer is not the print' in l for l in mod._MATCH_LOG['lines']), mod._MATCH_LOG['lines']
sink = {}
mod.build_model_mesh(Model([Obj([Vol(*holed())], [Inst(offset=(60, 60, 0))], name='holed')]), tgt, [256, 256], None, sink)
mod.save_project(sib['id'], sink['order'], sink['instances'], 'sent')                       # the same size with the print's hole: this one is borrowed
res, why = mod.model_for(new['id'], tgt, [256, 256], nothing)
assert why is None and res['saved'] is True and res['how'] == 'saved' and res['name'] == 'holed', (res, why)
assert any('its first layer is the print' in l for l in mod._MATCH_LOG['lines']) and os.path.exists(mod.model_path(new['id'])), mod._MATCH_LOG['lines']
# a print whose G-code has no walls to go by borrows as before
bare = capture('bare', 'G1 X1 Y1 E1\n; CHANGE_LAYER\n; Z_HEIGHT: 0.3\nG1 X2 Y2 E1\n; CHANGE_LAYER\n')
sink = {}
mod.build_model_mesh(Model([Obj([Vol(*plain())], [Inst(offset=(60, 60, 0))], name='plain')]), tgt, [256, 256], None, sink)
mod.save_project(sib['id'], sink['order'], sink['instances'], 'sent')
res, why = mod.model_for(bare['id'], tgt, [256, 256], nothing)
assert why is None and res['saved'] is True, (res, why)
# a saved copy of a whole small project (several parts of one size): the same choice, from the saved parts
two_model = Model([Obj([Vol(*plain())], [Inst(offset=(60, 60, 0))], name='plain'), Obj([Vol(*holed())], [Inst(offset=(160, 60, 0))], name='holed')])
proj = mod.Project(two_model, None); insts = proj.scan(mod._ROTATION_ORDERS[0]); proj.realize(insts, range(len(insts)))
for gname, want_name in ((g_holed, 'holed'), (g_plain, 'plain')):
    two = capture('two', open(gname).read())
    assert mod.save_project(two['id'], mod._ROTATION_ORDERS[0], insts, 'sent')
    res, why = mod.model_for(two['id'], tgt, [256, 256], nothing)
    assert why is None and res['saved'] is True and res['name'] == want_name, (gname, res and res['name'], why, mod._MATCH_LOG['lines'][-1])
for gname, want_name in ((g_holed, 'holed'), (g_plain, 'plain')):                         # and borrowed from an earlier slice that kept the whole project
    for m_ in mod.list_captures():                                                          # no other copy to fall back on
        if os.path.exists(mod.model_path(m_['id'])): os.remove(mod.model_path(m_['id']))
    sibling = capture('sibling', plate_gcode(3, 10))
    assert mod.save_project(sibling['id'], mod._ROTATION_ORDERS[0], insts, 'sent')
    mine = capture('mine', open(gname).read())
    res, why = mod.model_for(mine['id'], tgt, [256, 256], nothing)
    assert why is None and res['saved'] is True and res['name'] == want_name, (gname, res and res['name'], why)
print('a model borrowed from another slice has to have this print\'s first layer: ok')

# ---------------------------------------------------------------- 4c. the same objects laid out another way (a bucket and a small part: centred on one plate, flush on the other)
# Two plates of one project, 307.2 mm apart. Both hold 'a bucket and a small part': 108.8 x 97.4 mm. On plate 2 the small part is centred on the bucket's
# length, on plate 1 it is flush with the bucket's far end. Same names, same triangles: only the layout tells them apart (and the place on the plate).
BUCKET = lambda: box(-32.5, -48.7, 0, 32.5, 48.7, 98)
SMALL = lambda: box(-20.85, -26.5, 0, 20.85, 26.5, 8.1)
LAYOUTS = {'p1': [('Action bucket.stl_2', BUCKET, (117.6, 133.3)), ('Action bucket.stl_1', SMALL, (62.2, 155.5))],
           'p2': [('Action bucket.stl_2', BUCKET, (456.9, 127.4)), ('Action bucket.stl_1', SMALL, (401.5, 127.4))]}
LAYOUTS['p3'] = [(nm, mk, (x + 307.2, y)) for nm, mk, (x, y) in LAYOUTS['p2']]            # plate 3: plate 2's layout again


def lay(order):
    return Model([Obj([Vol(*mk())], [Inst(offset=(x, y, 0))], name=nm) for key in order for nm, mk, (x, y) in LAYOUTS[key]])


def small_middle(res, cx=127.8):             # the y of the middle of the small part in the mesh made (it is the part left of the bucket)
    v = res['verts']; ys = [v[k + 1] for k in range(0, len(v), 3) if v[k] < cx - 33]
    return (min(ys) + max(ys)) / 2


tgt2 = target_for(108.8, 97.4, 98, 127.8, 127.4, 98)                                        # the print of plate 2, in its own frame
bed = [256, 256]
for order, want in ((('p1', 'p2'), [3, 4]), (('p2', 'p1'), [1, 2])):                          # whichever comes first in the project
    mod._JOB_HINT.update(text='', gcode='')
    res, why = mod.build_model_mesh(lay(order), tgt2, bed)
    log = ' '.join(mod._MATCH_LOG['lines'])
    assert why is None and f'instances {want}' in log, ('the pair that stands where the print does on its plate', order, want, log)
    assert 'by where the print stands on its plate' in log and '2 sets fit about as well' in log, log
    assert abs(small_middle(res) - 127.4) < 0.6, ('the small part is centred on the bucket, as printed', small_middle(res))
    # a name that points at neither changes nothing; the place decides
    mod._JOB_HINT.update(text='Action Bucket, no support - One Side', gcode='')
    res, why = mod.build_model_mesh(lay(order), tgt2, bed)
    assert why is None and abs(small_middle(res) - 127.4) < 0.6, 'the job name has no say between objects named alike'
    # no bed known: no place to go by, and the first layer's outline tells them apart
    g_p2 = os.path.join(work, 'p2.gcode')
    first_layer(g_p2, [(149.7, 127.4, 32.275, 48.475), (94.3, 127.4, 20.625, 26.275)])
    mod._JOB_HINT.update(text='', gcode=g_p2)
    res, why = mod.build_model_mesh(lay(order), tgt2, None)
    log = ' '.join(mod._MATCH_LOG['lines'])
    assert why is None and abs(small_middle(res) - 127.4) < 0.6 and 'by where the print stands' not in log, (order, small_middle(res), log)
    # the print is not where its plate frame says (another origin): the place says nothing, the outline does
    g_off = os.path.join(work, 'off.gcode')
    first_layer(g_off, [(149.7 + 40, 127.4 + 30, 32.275, 48.475), (94.3 + 40, 127.4 + 30, 20.625, 26.275)])
    mod._JOB_HINT.update(text='', gcode=g_off)
    res, why = mod.build_model_mesh(lay(order), target_for(108.8, 97.4, 98, 167.8, 157.4, 98), bed)
    log = ' '.join(mod._MATCH_LOG['lines'])
    assert why is None and abs(small_middle(res, 167.8) - 157.4) < 0.6 and 'by where the print stands' not in log and 'first-layer outlines' in log, (order, log)
mod._JOB_HINT.update(text='', gcode='')
# the helpers
inst = mod.Project(lay(('p1', 'p2')), None).scan(mod._ROTATION_ORDERS[0])
assert mod._plate_miss(inst, [2, 3], bed, tgt2) < 0.1 and 30 < mod._plate_miss(inst, [0, 1], bed, tgt2) < 35 and mod._plate_miss(inst, [2, 3], None, tgt2) is None
assert not mod._same_set(inst, [0, 1], [2, 3]) and mod._same_set(inst, [0, 1], [1, 0]), 'a layout is a set\'s identity, not the order'
inst3 = mod.Project(lay(('p2', 'p3')), None).scan(mod._ROTATION_ORDERS[0])
assert mod._same_set(inst3, [0, 1], [2, 3]), 'the same layout on another plate is a copy'
for obj in (inst3,):
    moved = [dict(i, box=[[c + (0.3 if n == 1 else 0) for c in i['box'][0]], [c + (0.3 if n == 1 else 0) for c in i['box'][1]]]) for n, i in enumerate(obj)]
    assert mod._same_set(moved, [0, 1], [2, 3]), 'within half a millimetre is the same layout'
    moved = [dict(i, box=[[c + (1.0 if n == 1 else 0) for c in i['box'][0]], [c + (1.0 if n == 1 else 0) for c in i['box'][1]]]) for n, i in enumerate(obj)]
    assert not mod._same_set(moved, [0, 1], [2, 3]), 'a millimetre off is another'
# the same layout on two plates: copies, no doubt, whichever of them is taken
mod._JOB_HINT.update(text='', gcode='')
res, why = mod.build_model_mesh(lay(('p2', 'p3')), tgt2, bed)
assert why is None and 'sets fit about as well' not in ' '.join(mod._MATCH_LOG['lines']) and abs(small_middle(res) - 127.4) < 0.6, mod._MATCH_LOG['lines']
# the copy saved with the slice (the whole project, as it was) is read the same way, from the saved parts
reset()
for order in (('p1', 'p2'), ('p2', 'p1')):
    proj = mod.Project(lay(order), None); insts = proj.scan(mod._ROTATION_ORDERS[0]); proj.realize(insts, range(len(insts)))
    for gname, tg, mid in ((g_p2, tgt2, 127.4), (g_off, target_for(108.8, 97.4, 98, 167.8, 157.4, 98), 157.4), (None, tgt2, 127.4)):
        saved = capture('saved', open(gname).read() if gname else plate_gcode(3, 10))
        assert mod.save_project(saved['id'], mod._ROTATION_ORDERS[0], insts, 'sent')
        res, why = mod.model_for(saved['id'], tg, bed, nothing)
        assert why is None and res['how'] == 'saved' and abs(small_middle(res, 127.8 if mid < 150 else 167.8) - mid) < 0.6, (order, gname, why, mod._MATCH_LOG['lines'][-3:])
print('the same objects laid out another way: told apart by their layout, the place on the plate and the first layer: ok')

# ---------------------------------------------------------------- 4d. the ghost is the print's, not the project open now
# (Matt's report: the slice printing was a cap, the project open was a set of clips about as big; the tab drew the clips.)
bed = [256, 256]
nothing = lambda: Model([])
wide = lambda: box(-21, -15, 0, 21, 15, 6)                                                  # 42 x 30 x 6: close to the print's 40 x 30 x 6, the same shape
corners = lambda: merged(box(-21, -15, 0, -13, -7, 6), box(13, 7, 0, 21, 15, 6))            # 42 x 30 x 6 all the same, but two small pieces at opposite corners
mk = lambda *makers: Model([Obj([Vol(*m()) for m in makers], [Inst(offset=(60, 60, 0))], name='part')])
reset(); mod._SENT_EVENTS.clear()
cap_ = capture('Cap', open(g_plain).read())

# a part that is only close in size has to have the print's first layer too, or it is not drawn
res, why = mod.model_for(cap_['id'], tgt, bed, lambda: mk(corners))
assert res is None and "not this print's shape" in why and 'Open the project this print was sliced from' in why, (res, why)
assert not os.path.exists(mod.model_path(cap_['id'])), 'a wrong part is not kept for the slice'
log = '\n'.join(mod._MATCH_LOG['lines'])
assert "close in size, but not this print's shape" in log, log
res, why = mod.model_for(cap_['id'], tgt, bed, lambda: mk(wide))                              # the same size, the print's shape: drawn, and said to be rough
assert why is None and res['approx'] is True and res['saved'] is False, (res and res['approx'], why)
assert mod.load_project(cap_['id'])['source'] == 'approx', 'and kept as a rough copy'
res, why = mod.model_for(cap_['id'], tgt, bed, nothing)
assert why is None and res['saved'] is True and res['approx'] is True, 'the right rough copy serves later'
# a rough copy of the wrong shape (kept by an earlier build) is not drawn either, and is replaced by a right one
proj = mod.Project(mk(corners), None); insts = proj.scan(mod._ROTATION_ORDERS[0]); proj.realize(insts, range(len(insts)))
mod.save_project(cap_['id'], mod._ROTATION_ORDERS[0], insts, 'approx')
res, why = mod.model_for(cap_['id'], tgt, bed, nothing)
assert res is None and 'OrcaSlicer has no project open' in why, (res, why)
assert any('close in size but its first layer is not the print' in l for l in mod._MATCH_LOG['lines']), mod._MATCH_LOG['lines']
res, why = mod.model_for(cap_['id'], tgt, bed, lambda: mk(corners))
assert res is None and "not this print's shape" in why, 'a wrong part open does not bring it back'
res, why = mod.model_for(cap_['id'], tgt, bed, lambda: mk(wide))
assert why is None and res['approx'] is True and res['saved'] is False, 'the right rough match replaces the wrong copy'
k = mod.load_project(cap_['id'])
assert k['source'] == 'approx' and abs(k['instances'][0]['box'][1][0] - k['instances'][0]['box'][0][0] - 42) < 1e-4 and len(k['instances'][0]['parts'][0][1]) == 36, ('the plain box (12 triangles), not the corner pieces (24)', k['source'])
res, why = mod.model_for(cap_['id'], tgt, bed, lambda: mk(plain))                               # and the exact project, once it is open, replaces the rough one
assert why is None and not res['approx'] and mod.load_project(cap_['id'])['source'] == 'matched'
# without the print's G-code (or with a first layer that has no outer walls) nothing is known about its shape: a close match is drawn as before
os.remove(mod.model_path(cap_['id']))                                                          # (no earlier slice has a model to borrow)
bare = capture('bare', 'G1 X1 Y1 E1\n; CHANGE_LAYER\n; Z_HEIGHT: 0.3\nG1 X2 Y2 E1\n; CHANGE_LAYER\n')
res, why = mod.model_for(bare['id'], tgt, bed, lambda: mk(corners))
assert why is None and res['approx'] is True, (res and res['approx'], why)
print('a part that is only close in size is drawn only when it has the print\'s first layer: ok')

# the project a print is sent from is kept with that send, and goes with it when the printer's job shows the send was another slice's
reset(); mod._SENT_EVENTS.clear()
page.get_config = lambda: json.dumps({'prefs': {'shadow': True}})
capC = capture('Cap', open(g_plain).read())                      # the print: 3 layers, a plain plate
stale = capture('Stale', plate_gcode(14, 20))                    # the newest slice, which the send is tied to (nothing in the job's name tells the plate)
mod.save_project(stale['id'], mod._ROTATION_ORDERS[0], insts, 'matched')       # and it already has a model of its own: the wrong one
sent = mod.tag_sent('Zzz Qqq')
assert sent['id'] == stale['id'], sent['id']
orca.host = types.SimpleNamespace(model=lambda: mk(plain))        # the project open at the time of the send is the cap's
page.on_message({'cmd': 'save_model', 'id': stale['id']})
marks = next(m for m in mod.list_captures() if m['id'] == stale['id'])['sent']
sid = marks[-1].get('model')
assert sid and sid == mod.snap_id(marks[-1]['t']) and os.path.isfile(mod.model_path(sid)), ('the send points at its own copy', marks)
assert mod.load_project(stale['id'])['source'] == 'matched', 'the slice\'s own model is left alone'
assert 'kept 1 instance(s)' in mod._SENT_LOG['line'] and 'with the send of slice ' + stale['id'] in mod._SENT_LOG['line'], mod._SENT_LOG['line']
stamp = os.path.getmtime(mod.model_path(sid))
page.on_message({'cmd': 'save_model', 'id': stale['id']})
assert os.path.getmtime(mod.model_path(sid)) == stamp, 'one copy per send'
assert mod.retie_sent(capC, 3, 'running', 'Zzz Qqq') is True
tied = {m['id']: m for m in mod.list_captures()}
assert not tied[stale['id']].get('sent') and tied[capC['id']]['sent'][-1].get('model') == sid, ('the copy moves with the send', tied[capC['id']].get('sent'))
assert 'sent project kept' in '\n'.join(mod.capture_facts()), mod.capture_facts()
res, why = mod.model_for(capC['id'], tgt, bed, lambda: mk(corners))                              # another project is open by now
assert why is None and res['saved'] is True and res['how'] == 'saved' and not res['approx'], (why, res)
assert 'first layer is the print' in ' '.join(mod._MATCH_LOG['lines']) and mod.load_project(capC['id'])['source'] == 'sent', mod._MATCH_LOG['lines']
# a wrong rough copy that was kept earlier (by an older build) loses to the copy kept with the send
os.remove(mod.model_path(capC['id']))
mod.save_project(capC['id'], mod._ROTATION_ORDERS[0], insts, 'approx')                            # `insts`: the corner pieces, 42 x 30 x 6
res, why = mod.model_for(capC['id'], tgt, bed, lambda: mk(corners))
assert why is None and res['saved'] is True and not res['approx'] and mod.load_project(capC['id'])['source'] == 'sent', (why, res and res['approx'])
# a copy that is the print's size but not its shape is passed over
os.remove(mod.model_path(capC['id']))
corners40 = lambda: merged(box(-20, -15, 0, -12, -7, 6), box(12, 7, 0, 20, 15, 6))
proj = mod.Project(mk(corners40), None); insts_c = proj.scan(mod._ROTATION_ORDERS[0]); proj.realize(insts_c, range(len(insts_c)))
mod.save_project(sid, mod._ROTATION_ORDERS[0], insts_c, 'sent')
res, why = mod.model_for(capC['id'], tgt, bed, nothing)
assert res is None, 'the print\'s size but not its shape: not used'
assert any('before that: the project kept when this slice was sent has a part the print' in l for l in mod._MATCH_LOG['lines']), mod._MATCH_LOG['lines']
assert not os.path.exists(mod.model_path(capC['id'])), 'and it is not kept as the slice\'s'
print('the project a print was sent from is kept with the send and moves with it: ok')

# a slice with no model of its own gets the send's copy as its model too
reset(); mod._SENT_EVENTS.clear()
fresh_ = capture('Fresh', open(g_plain).read())
orca.host = types.SimpleNamespace(model=lambda: mk(plain))
mod.tag_sent('Fresh')
page.on_message({'cmd': 'save_model', 'id': fresh_['id']})
sid = next(m for m in mod.list_captures() if m['id'] == fresh_['id'])['sent'][-1].get('model')
assert sid and mod.load_project(sid)['source'] == 'sent' and mod.load_project(fresh_['id'])['source'] == 'sent' and len(mod.load_project(fresh_['id'])['instances']) == 1
assert not os.path.exists(mod.model_path(fresh_['id']) + '.part'), 'no half-written copy is left'
# the same slice sent again: the new send has its own copy, and the earlier send's is dropped
two_ = capture('Two', open(g_plain).read())
mod.tag_sent('Two'); page.on_message({'cmd': 'save_model', 'id': two_['id']})
first_sid = next(m for m in mod.list_captures() if m['id'] == two_['id'])['sent'][-1].get('model')
assert first_sid and os.path.isfile(mod.model_path(first_sid))
time.sleep(0.01); mod.tag_sent('Two'); page.on_message({'cmd': 'save_model', 'id': two_['id']})
marks = next(m for m in mod.list_captures() if m['id'] == two_['id'])['sent']
assert len(marks) == 2 and 'model' not in marks[0] and marks[1].get('model') and marks[1]['model'] != first_sid, marks
assert not os.path.exists(mod.model_path(first_sid)) and os.path.isfile(mod.model_path(marks[1]['model'])), 'one copy per slice: the latest send\'s'
# the printer's job moved the send to another slice before the tab asked for the project to be kept: the copy goes with the send
reset(); mod._SENT_EVENTS.clear()
capC = capture('Cap', open(g_plain).read()); stale = capture('Stale', plate_gcode(14, 20))
mod.tag_sent('Zzz Qqq')
assert mod.retie_sent(capC, 3, 'running', 'Zzz Qqq') is True
page.on_message({'cmd': 'save_model', 'id': stale['id']})
by = {m['id']: m for m in mod.list_captures()}
sid = (by[capC['id']].get('sent') or [{}])[-1].get('model')
assert sid and os.path.isfile(mod.model_path(sid)) and not by[stale['id']].get('sent'), ('the copy follows the send to the slice it was moved to', by[capC['id']].get('sent'), by[stale['id']].get('sent'))
print('the send\'s copy: the slice\'s own model too, and after the send was moved: ok')

# the copy is made for a send a moment ago only; the slice's own model is still kept when it has none
reset(); mod._SENT_EVENTS.clear()
a = capture('One', open(g_plain).read())
orca.host = types.SimpleNamespace(model=lambda: mk(plain))
page.on_message({'cmd': 'save_model', 'id': a['id']})                           # nothing was sent: no copy of a send, but the slice gets its model as before
assert mod.load_project(a['id'])['source'] == 'sent' and not [f for f in os.listdir(mod.CAPTURE_DIR) if f.startswith('s') and f.endswith('.model')]
mod.tag_sent('One')
marks = next(m for m in mod.list_captures() if m['id'] == a['id'])
meta = mod._bare(marks); meta['sent'][-1]['t'] -= mod.SNAP_FRESH + 5; mod._write_meta(meta)    # the send was a while ago
page.on_message({'cmd': 'save_model', 'id': a['id']})
assert not [f for f in os.listdir(mod.CAPTURE_DIR) if f.startswith('s') and f.endswith('.model')], 'the open project is not the send\'s any more'
meta['sent'][-1]['t'] = time.time(); mod._write_meta(meta)
page.get_config = lambda: json.dumps({'prefs': {'shadow': False}})
page.on_message({'cmd': 'save_model', 'id': a['id']})
assert not [f for f in os.listdir(mod.CAPTURE_DIR) if f.startswith('s') and f.endswith('.model')], 'shadow off: nothing is read'
page.get_config = lambda: json.dumps({'prefs': {'shadow': True}})
page.on_message({'cmd': 'save_model', 'id': a['id']})                           # the slice has a model of its own already; the send gets its copy all the same
sid = next(m for m in mod.list_captures() if m['id'] == a['id'])['sent'][-1].get('model')
assert sid and os.path.isfile(mod.model_path(sid)) and mod.load_project(sid)['source'] == 'sent'
# the copy is kept for the newest sends only, and one nobody points to goes after a while
many = []
for n in range(6):
    c_ = capture('Many%d' % n, plate_gcode(5 + n, 10)); mod.tag_sent('Many%d' % n); many.append(c_['id'])
    page.on_message({'cmd': 'save_model', 'id': c_['id']})
snaps = sorted(f for f in os.listdir(mod.CAPTURE_DIR) if re.fullmatch(r's\d+\.model', f))
assert len(snaps) == mod.SNAP_KEEP, ('only the newest sends keep a copy', snaps)
pointed = {m['sent'][-1].get('model') + '.model' for m in mod.list_captures() if m.get('sent') and m['sent'][-1].get('model')}
assert set(snaps) <= pointed and set(snaps) >= {x for x in pointed if os.path.exists(os.path.join(mod.CAPTURE_DIR, x))}
stray = os.path.join(mod.CAPTURE_DIR, 's1.model'); open(stray, 'wb').write(b'x')
mod.prune_snapshots(); assert os.path.exists(stray), 'one just written (not yet pointed to) stays a while'
os.utime(stray, (time.time() - mod.SNAP_ORPHAN_S - 5,) * 2)
mod.prune_snapshots(); assert not os.path.exists(stray), 'and goes when nothing points to it'
mod.HISTORY_MAX = 2; mod.prune_captures(); mod.HISTORY_MAX = 12
snaps = [f for f in os.listdir(mod.CAPTURE_DIR) if re.fullmatch(r's\d+\.model', f)]
alive = {m['sent'][-1].get('model') + '.model' for m in mod.list_captures() if m.get('sent') and m['sent'][-1].get('model')}
assert set(snaps) == alive, ('a dropped slice\'s copy goes with it', snaps, alive)
print('the send\'s copy: made for a fresh send, kept for the newest, pruned with the slices: ok')

# ---------------------------------------------------------------- 5. the outline helpers
pts, h = mod.gcode_outline(g_holed)
assert abs(h - 0.3) < 1e-9 and len(pts) > 200, (h, len(pts))
xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
assert abs(min(xs) - (128 - 19.775)) < 1e-6 and abs(max(ys) - (128 + 14.775)) < 1e-6, 'the outer walls of the first layer only (not the brim, the inner wall, or layer 2)'
assert all(math.hypot(a[0] - b[0], a[1] - b[1]) <= mod.OUTLINE_CELL + 1e-6 for a, b in zip(pts[1:60], pts[:59]) if abs(a[0] - b[0]) < 5 and abs(a[1] - b[1]) < 5)
cut = mod.model_outline([(__import__('array').array('f', [c for p in plain()[0] for c in p]), __import__('array').array('I', [i for t in plain()[1] for i in t]))], 0.15)
assert len(cut) > 200 and all(abs(abs(x) - 20) < 1e-3 or abs(abs(y) - 15) < 1e-3 for x, y in cut), 'the cross-section of a box is its outline'
same = mod._cells(pts)
assert mod.outline_score(same, same) == 1.0 and mod.outline_score(same, set()) == 0.0
assert mod.outline_score(same, mod._cells(pts, 0.4, 0.4)) > 0.95, 'within half a millimetre is the same'
assert mod.outline_score(same, mod._cells(pts, 5, 0)) < 0.7, 'five millimetres off is not'
print('outline helpers: ok')

print('plate pick: all ok')
