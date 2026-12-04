"""The tab and the plugin together, for the shadow's model: the tab says which saved slice it is showing, so the model is kept with
that slice and still found after another project is opened; a finished slice has its model kept at once (shadow on); and a model
that is only close in size is said to be. Real page, real plugin file, a fake OrcaSlicer model. Needs playwright + chromium."""
import sys, os, json, math, shutil, time, queue, importlib.util, types, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mock'))
import orca
from playwright.sync_api import sync_playwright

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_modelpage_')
pdir = os.path.join(work, 'orca_plugins', 'playback'); os.makedirs(pdir)
shutil.copy(os.path.join('..', 'dist', DIST), pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
mod._NUMPY['np'] = None
orca._registered[:] = []
orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page_cap, capture = PageCls(), CapCls()
CAP = os.path.join(pdir, '.captures')


# ---- a fake OrcaSlicer model: a box
class Mesh:
    def __init__(s, v, t): s.v, s.t = v, t
    def vertex_count(s): return len(s.v)
    def triangle_count(s): return len(s.t)
    def is_empty(s): return not s.v
    def vertex(s, i): return s.v[i]
    def triangle(s, i): return s.t[i]
class Frame:
    offset = (0.0, 0.0, 0.0); rotation = (0.0, 0.0, 0.0); scaling_factor = (1.0, 1.0, 1.0); mirror = (1.0, 1.0, 1.0)
class Vol(Frame):
    type = 'ModelPart'
    def __init__(s, mesh): s._m = mesh
    def mesh(s): return s._m
class Inst(Frame):
    def __init__(s, offset): s.offset = offset
class Obj:
    name = 'part'
    def __init__(s, mesh, offset): s._v, s._i = [Vol(mesh)], [Inst(offset)]
    def volumes(s): return s._v
    def instances(s): return s._i
class Model:
    def __init__(s, objs): s._o = objs
    def objects(s): return s._o


def box_model(w, d, h, at=(100.0, 100.0)):
    v = [(x * w / 2, y * d / 2, z * h) for z in (0, 1) for y in (-1, 1) for x in (-1, 1)]
    t = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return Model([Obj(Mesh(v, t), (at[0], at[1], 0.0))])


def prism_model(w, d, h, at=(100.0, 100.0), n=48):
    """An elliptical prism (a cylinder when w == d): the shape of the sample slice, which is a cylinder."""
    ring = [(w / 2 * math.cos(2 * math.pi * k / n), d / 2 * math.sin(2 * math.pi * k / n)) for k in range(n)]
    v = [(x, y, 0.0) for x, y in ring] + [(x, y, h) for x, y in ring] + [(0.0, 0.0, 0.0), (0.0, 0.0, h)]
    t = []
    for k in range(n):
        j = (k + 1) % n
        t += [(k, j, n + k), (j, n + j, n + k), (2 * n, j, k), (2 * n + 1, n + k, n + j)]
    return Model([Obj(Mesh(v, t), (at[0], at[1], 0.0))])


project = {'model': None, 'other': False, 'grow': 0.0, 'shape': 'box'}
orca.host = types.SimpleNamespace(model=lambda: project['model'])
OTHER = box_model(80, 80, 80)                                            # some other project, opened while the print runs

outq = queue.Queue()
orca.pages.PagesPluginCapabilityBase.sender = outq.put
BRIDGE = r"""
(function () {
  var handlers = [];
  window.orca = { postMessage: function (d) { window.__toPy(JSON.stringify({channel:'orca',kind:'message',data:d===undefined?null:d})); },
                  onMessage: function (cb) { if (typeof cb === 'function') handlers.push(cb); } };
  window.__orcaDispatch = function (p) { var d = p ? p.data : null; for (var i = 0; i < handlers.length; i++) { try { handlers[i](d); } catch (e) { console.error(e); } } };
})();"""
errs, asked, to_page, from_page = [], [], [], []


def pump(pg, ms=300):
    end = time.time() + ms / 1000
    while time.time() < end:
        try:
            m = outq.get(timeout=0.05)
            to_page.append(json.loads(m))
            pg.evaluate("m => window.__orcaDispatch({data: JSON.parse(m)})", m)
        except queue.Empty:
            pg.wait_for_timeout(30)                 # lets the browser's calls (page -> plugin) through while nothing is waiting


def until(pg, test, ms=30000):
    end = time.time() + ms / 1000
    while time.time() < end:
        pump(pg, 150)
        if test():
            return True
    return False


def captures():
    return sorted(f[:-5] for f in os.listdir(CAP) if f.endswith('.json') and f != 'latest.json') if os.path.isdir(CAP) else []


def slice_it(gcode, name):
    src = os.path.join(work, 'tmpgcode'); os.makedirs(src, exist_ok=True)
    shutil.copy(gcode, os.path.join(src, 'plate_1.gcode'))
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=os.path.join(src, 'plate_1.gcode'), host='File', output_name=name)
    assert capture.execute(ctx).status, 'capture ran'
    page_cap.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, types.SimpleNamespace(code=orca.LifecycleEvtCode.Ok))


def shadow(pg): return pg.evaluate("()=>PlaybackApp._shadow()")


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist",       # (the tab reads the G-code from the plugin's local server: Chrome's own local-network permission off, OrcaSlicer's WebKit view has none)
                                "--disable-features=LocalNetworkAccessChecks,PrivateNetworkAccessSendPreflights,PrivateNetworkAccessRespectPreflightResults,BlockInsecurePrivateNetworkRequests"])
    pg = b.new_page(viewport={'width': 1400, 'height': 860})
    pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
    pg.on('pageerror', lambda e: errs.append('pageerror: ' + str(e)))

    def _toPy(s):
        d = json.loads(s)['data']; from_page.append(d)
        if d.get('cmd') == 'get_model':                       # the project open now: the print's own, a bit off, or another one
            asked.append(d); t = d['target']; line = t['line']
            project['model'] = OTHER if project['other'] else (prism_model if project['shape'] == 'prism' else box_model)(t['dims'][0] + line + project['grow'], t['dims'][1] + line, t['dims'][2])
        page_cap.on_message(d)
    pg.expose_function('__toPy', _toPy)
    pg.add_init_script(BRIDGE)
    pg.route('http://orca.local/', lambda r: r.fulfill(body=page_cap.get_ui(), content_type='text/html'))
    pg.goto('http://orca.local/'); pump(pg, 600)

    # 1) a slice; the tab loads it; the shadow is switched on: the tab names the slice, and the model is kept with it
    slice_it('bambu.gcode', 'Cylinder_PLA.gcode')
    assert until(pg, lambda: pg.evaluate("()=>!!PlaybackApp.job")), 'the slice reached the tab'
    cid1 = captures()[-1]
    begin = [m for m in to_page if m.get('cmd') == 'gcode_begin'][-1]
    assert begin['cid'] == cid1, ('the tab is told which saved slice it is', begin.get('cid'), cid1)
    pg.evaluate("()=>{const c = document.getElementById('shadowChk'); c.checked = true; c.onchange();}")
    assert until(pg, lambda: shadow(pg)['state'] == 'ok'), ('the shadow was made', shadow(pg), [m for m in to_page if m.get('cmd') == 'model_result'])
    assert asked and asked[-1]['cid'] == cid1, 'the request names the slice'
    begin_m = [m for m in to_page if m.get('cmd') == 'model_begin'][-1]
    assert begin_m['saved'] is False and not begin_m['approx'], begin_m
    assert os.path.isfile(os.path.join(CAP, cid1 + '.model')), 'the model is kept with the slice'
    assert shadow(pg)['built'], 'and it is on screen'
    print('shadow on: the tab names the slice and its model is kept with it: ok')

    # 2) another project is opened; the same slice is shown again: the saved model is used
    project['other'] = True
    n_before = len(to_page)
    pg.click('#btnLatest')
    assert until(pg, lambda: len([m for m in asked if m['cid'] == cid1]) >= 2), 'the tab asked again for the same slice'
    assert until(pg, lambda: shadow(pg)['state'] == 'ok' and shadow(pg)['built']), ('still a shadow', shadow(pg), [m for m in to_page[n_before:] if m.get('cmd') == 'model_result'])
    again = [m for m in to_page[n_before:] if m.get('cmd') == 'model_begin']
    assert again and again[-1]['saved'] is True and again[-1]['how'] == 'saved', again
    print('another project open: the saved model is used: ok')

    # 3) a print is sent while the shadow is on: its project is kept at once, whatever the tab asks for later
    project['other'] = False
    project['model'] = box_model(60, 40, 20)                    # the project that is sliced now (the tab never asks for it)
    project['grow'] = 0.0
    n = len(from_page)
    slice_it('marlin.gcode', 'Second.gcode')
    pump(pg, 1500)
    assert not any(m.get('cmd') == 'save_model' for m in from_page[n:]), 'slicing alone keeps nothing'
    cid2 = captures()[-1]
    assert cid2 != cid1
    page_cap.on_lifecycle_event(types.SimpleNamespace(name='SendJobStarted'), types.SimpleNamespace(name='Second', source='send_job'))
    assert until(pg, lambda: any(m.get('cmd') == 'save_model' and m.get('id') == cid2 for m in from_page[n:])), 'the tab asked for the model to be kept'
    assert until(pg, lambda: os.path.isfile(os.path.join(CAP, cid2 + '.model'))), 'kept for the new slice'
    assert mod.load_project(cid2)['source'] in ('sent', 'matched')
    print('a sent print has its model kept at once: ok')

    # 4) a model that is only close in size is used and said to be
    # (sending the print loaded this slice by itself; let that settle, so the next load is the one that is counted)
    assert until(pg, lambda: shadow(pg)['state'] == 'ok' and len([m for m in asked if m['cid'] == cid2]) >= 1), ('the sent print has its shadow', shadow(pg))
    pump(pg, 800)
    os.remove(os.path.join(CAP, cid2 + '.model'))
    os.remove(os.path.join(CAP, cid1 + '.model'))              # (the earlier slice's model fits this print exactly, and would be taken instead: see model_mesh_test)
    project['model'] = None
    project['grow'] = 2.0                                       # 2 mm wider than the print: not exact, close enough
    toast = lambda: pg.evaluate("()=>document.getElementById('toast').textContent")
    project['shape'] = 'box'                                    # the print is a cylinder: a box of that size is another part, and is not drawn in its place
    asked_before = len([m for m in asked if m['cid'] == cid2])
    pg.click('#btnLatest')
    assert until(pg, lambda: len([m for m in asked if m['cid'] == cid2]) > asked_before and shadow(pg)['state'] == 'failed' and "not this print's shape" in toast()), ('a box for a cylinder', shadow(pg), toast())
    assert not os.path.exists(os.path.join(CAP, cid2 + '.model')), 'and not kept'
    project['shape'] = 'prism'                                  # a cylinder a little wider than the print: the print's shape
    asked_before = len([m for m in asked if m['cid'] == cid2])
    pg.click('#btnLatest')
    assert until(pg, lambda: len([m for m in asked if m['cid'] == cid2]) > asked_before and shadow(pg)['state'] == 'ok' and 'close in size' in toast()), ('close model used', shadow(pg), toast())
    text = toast()
    assert 'close in size' in text, text
    kept2 = mod.load_project(cid2)
    assert kept2 and kept2['source'] == 'approx', ('a near match is kept, as a rough copy', kept2 and kept2['source'])
    print('close in size: used, said so, kept as a rough copy; another shape of that size is not drawn: ok')
    project['shape'] = 'box'

    # 5) a new G-code replaces the one on screen and a frame is drawn before the new one's paths are built (a live print moves the clock every
    #    frame): the model is asked for with the new print's own size, never with the new G-code read through the old one's tables
    def rect_print(cx, cy, w, d, layers, wipe):                # an A1-style slice: a wipe off the bed at the start, then a box of outer walls
        out = ['; HEADER_BLOCK_START', '; BambuStudio 02.04.00.70', f'; total layer number: {layers}', '; HEADER_BLOCK_END', 'G90', 'M83']
        if wipe: out += ['; FEATURE: Custom', 'G1 X-48.2 Y20 F9000', 'G1 X-48.2 Y60 E3 F1800', 'G1 X-30 Y60 E1 F1800', 'G1 X10 Y40 E1 F1800']
        for i in range(layers):
            z = 0.2 * (i + 1)
            out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {z:.2f}', '; LAYER_HEIGHT: 0.2', f'G1 Z{z:.2f} F1200', '; FEATURE: Outer wall',
                    f'G1 X{cx - w / 2:.3f} Y{cy - d / 2:.3f} F9000']
            for x, y in ((cx + w / 2, cy - d / 2), (cx + w / 2, cy + d / 2), (cx - w / 2, cy + d / 2), (cx - w / 2, cy - d / 2)):
                out.append(f'G1 X{x:.3f} Y{y:.3f} E0.4 F1800')
        return '\n'.join(out) + '\n'
    small = rect_print(60, 60, 20, 20, 3, False)                 # few moves: its tables are short
    big = rect_print(150, 100, 50, 30, 40, True)                 # more of them, and the wipe first

    def load_and_ask(text, cid):                                # the plain way: what the tab asks for when this G-code is loaded
        n = len(asked)
        pg.evaluate("([t, c]) => PlaybackApp.loadText(t, {cid: c, name: 'x'})", [text, cid])
        assert until(pg, lambda: len([m for m in asked[n:] if m['cid'] == cid]) >= 1 and shadow(pg)['state'] in ('ok', 'failed'), 8000), ('asked', cid, shadow(pg))
        return [m for m in asked[n:] if m['cid'] == cid]
    ref = load_and_ask(big, 'ref-big')[0]['target']
    assert [round(v, 2) for v in ref['dims']] == [50, 30, 8] and [round(v, 2) for v in ref['center']] == [150, 100], ref
    load_and_ask(small, 'ref-small')                           # a small print is on screen
    pg.evaluate("""() => { const st = window.setTimeout, old = PlaybackApp.job; window.__fired = 0; window.__st = st;
        window.setTimeout = function (fn, ms) { if (ms === 0 && PlaybackApp.job !== old && !window.__fired) { window.__fired = 1; PlaybackApp.seek(0); }
                                                 return st.apply(window, arguments); }; }""")
    try:
        raced = load_and_ask(big, 'race-big')
    finally:
        pg.evaluate("()=>{ window.setTimeout = window.__st; }")
    assert pg.evaluate("()=>window.__fired") == 1, 'a frame was drawn between the new G-code and its paths'
    for m in raced:
        t = m['target']
        assert all(abs(a - b) < 1e-6 for a, b in zip(t['dims'] + t['center'] + [t['top'], t['bottom']], ref['dims'] + ref['center'] + [ref['top'], ref['bottom']])), \
            ('asked with the new print\'s own size, not a mixture of the two G-codes', t, ref)
    assert shadow(pg)['state'] == 'ok', shadow(pg)
    print('a frame between a new G-code and its paths: the model is asked for with the new print\'s own size: ok')

    b.close()
print('\n'.join(errs) or 'no page errors')
assert not errs, errs
print('model page: all ok')
