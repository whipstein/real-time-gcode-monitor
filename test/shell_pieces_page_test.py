"""A print whose shell is stretched by a piece printed apart from the model (a tower counted as shell): the real tab measures the
shell in pieces, sends the sizes the model may have without them, and the shadow is found; the problem report lists the pieces.
Real page, real plugin file, a fake OrcaSlicer model. Needs playwright + chromium."""
import sys, os, json, shutil, time, queue, importlib.util, types, tempfile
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


project = {'model': None, 'other': False, 'grow': 0.0}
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



def gcode(boxes, layers, tags):
    L = ['M83', 'G1 X10 Y10 Z0.3 F18000']
    for z in range(layers):
        L += ['; CHANGE_LAYER', 'G1 Z%.3f F1200' % (0.2 * (z + 1))]
        for i, b in enumerate(boxes):
            L += ['; FEATURE: ' + tags[i], 'G1 X%s Y%s F30000' % (b[0], b[1])]
            for x, y in ((b[2], b[1]), (b[2], b[3]), (b[0], b[3]), (b[0], b[1])): L.append('G1 X%s Y%s E1.2 F9000' % (x, y))
            L += ['; FEATURE: Sparse infill', 'G1 X%s Y%s F30000' % (b[0] + 3, b[1] + 3), 'G1 X%s Y%s E1.5 F9000' % (b[2] - 3, b[3] - 3)]
    return '\n'.join(L) + '\n'


MODEL_BOX, TOWER = (57, 59, 171, 178.5), (39, 199, 74, 234)
project['model'] = box_model(114, 119.5, 1.2, at=(114.0, 118.75))        # x 57..171, y 59..178.5, 1.2 tall: the part
OTHER_MODEL = project['model']


def run(pg, gc_name, boxes, tags, report=False):
    path = os.path.join(work, gc_name)
    open(path, 'w').write(gcode(boxes, 6, tags))
    n_asked = len(asked)
    slice_it(path, gc_name)
    assert until(pg, lambda: pg.evaluate("()=>!!PlaybackApp.job")), 'the slice reached the tab'
    pg.click('#btnLatest')
    assert until(pg, lambda: gc_name[:-6] in pg.evaluate("()=>document.getElementById('fileName').textContent")), ('the new slice is on screen', pg.evaluate("()=>document.getElementById('fileName').textContent"))
    pg.evaluate("()=>{const c = document.getElementById('shadowChk'); if (!c.checked) { c.checked = true; c.onchange(); }}")
    assert until(pg, lambda: len(asked) > n_asked and shadow(pg)['state'] in ('ok', 'failed')), ('the tab asked', shadow(pg))
    return asked[-1]


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist",   # (the tab reads the G-code from the plugin's local server: Chrome's local-network permission off, as in OrcaSlicer's WebKit view)
        "--disable-features=LocalNetworkAccessChecks,PrivateNetworkAccessSendPreflights,PrivateNetworkAccessRespectPreflightResults,BlockInsecurePrivateNetworkRequests"])
    pg = b.new_page(viewport={'width': 1400, 'height': 860})
    pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
    pg.on('pageerror', lambda e: errs.append('pageerror: ' + str(e)))

    def _toPy(s):
        d = json.loads(s)['data']; from_page.append(d)
        if d.get('cmd') == 'get_model': asked.append(d)
        page_cap.on_message(d)
    pg.expose_function('__toPy', _toPy)
    pg.add_init_script(BRIDGE)
    pg.route('http://orca.local/', lambda r: r.fulfill(body=page_cap.get_ui(), content_type='text/html'))
    pg.goto('http://orca.local/'); pump(pg, 600)

    # 1) the tower counted as shell: the shell is 132 x 175, the part 114 x 119.5
    ask = run(pg, 'with_tower.gcode', [MODEL_BOX, TOWER], ['Outer wall', 'Outer wall'])
    t = ask['target']
    assert abs(t['dims'][0] - 132) < 0.01 and abs(t['dims'][1] - 175) < 0.01, ('the shell as measured is stretched', t)
    alts = ask.get('alts') or []
    assert alts, ('the tab sends the sizes without the separate pieces', ask.keys())
    assert any(abs(a['dims'][0] - 114) < 0.01 and abs(a['dims'][1] - 119.5) < 0.01 and abs(a['center'][0] - 114) < 0.01 for a in alts), alts
    assert all('note' in a and len(a['dims']) == 3 for a in alts)
    assert abs(t['bottom']) < 1e-6 and t.get('wall', 0) > 0.2, ('the lowest line and the wall width go with the print', t)
    assert all(abs(a['bottom']) < 1e-6 and a.get('wall') == t['wall'] for a in alts), ('and with its alternatives', alts)
    assert until(pg, lambda: shadow(pg)['state'] == 'ok' and shadow(pg)['built']), ('the shadow was made', shadow(pg), [m for m in to_page if m.get('cmd') == 'model_result'])
    begin_m = [m for m in to_page if m.get('cmd') == 'model_begin'][-1]
    assert begin_m['name'] == 'part' and not begin_m['approx'], begin_m
    log = '\n'.join(mod._MATCH_LOG['lines'])
    assert 'taking the shell without one separate piece' in log and '35.0 x 35.0' in log, log
    print('a tower counted as shell: the shell is sent in pieces and the shadow is found: ok')

    # the problem report names the pieces and the lines by kind
    pg.evaluate("()=>PlaybackApp.openReport()"); pump(pg, 800)
    text = pg.evaluate("()=>document.getElementById('repText').value")
    for want in ('the print\'s lines by kind', 'Outer wall: ', 'Sparse infill: ', 'the outer walls in 2 separate piece(s)', '35.0 x 35.0 x 1.2 mm, x 39.0..74.0 y 199.0..234.0',
                 '114.0 x 119.5 x 1.2 mm, x 57.0..171.0 y 59.0..178.5', 'other size(s)', 'taking the shell without one separate piece'):
        assert want in text, (want, text)
    print('the problem report lists the pieces and the lines by kind: ok')

    # 2) the tower tagged as a tower: one piece, nothing to try instead, found as before
    ask = run(pg, 'tagged.gcode', [MODEL_BOX, TOWER], ['Outer wall', 'Prime tower'])
    assert not ask.get('alts'), ('one piece: no alternatives', ask.get('alts'))
    assert until(pg, lambda: shadow(pg)['state'] == 'ok' and shadow(pg)['built']), ('the shadow was made', shadow(pg))
    assert 'taking the shell' not in '\n'.join(mod._MATCH_LOG['lines'])
    print('a tagged tower: no alternatives, same as before: ok')

    # 2b) a skirt loop the slicer tagged as a bottom surface, 4 mm outside the walls: the walls measure the print, so it is still exact
    project['model'] = OTHER_MODEL
    ask = run(pg, 'stray.gcode', [MODEL_BOX, (53, 90, 53, 140)], ['Outer wall', 'Bottom surface'])
    t = ask['target']
    assert abs(t['dims'][0] - 114) < 0.01 and abs(t['dims'][1] - 119.5) < 0.01, ('a stray surface line does not stretch the print', t['dims'])
    assert until(pg, lambda: shadow(pg)['state'] == 'ok' and shadow(pg)['built']), ('the shadow was made', shadow(pg))
    assert [m for m in to_page if m.get('cmd') == 'model_begin'][-1]['approx'] == '', 'and it is an exact fit'
    print('a stray surface line outside the walls: measured by the walls, exact: ok')

    # 4) a different part altogether stays "not the one": the alternatives do not make anything fit
    project['model'] = box_model(60, 40, 20)
    ask = run(pg, 'other_part.gcode', [(57, 59, 150, 140), TOWER], ['Outer wall', 'Outer wall'])
    assert until(pg, lambda: shadow(pg)['state'] == 'failed'), ('a part of another size is not shown', shadow(pg))
    assert 'is not the one in this print' in pg.evaluate("()=>document.getElementById('toast').textContent"), 'and the reason is given'
    print('another part: still not the one: ok')
    b.close()
print('\n'.join(errs) or 'no page errors')
assert not errs, errs
print('shell pieces page: all ok')
