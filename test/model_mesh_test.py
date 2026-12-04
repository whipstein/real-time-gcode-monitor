"""The shadow's mesh, read from OrcaSlicer's model through a fake orca.host: which parts print, how an instance's transform
is applied, how the right instances are chosen when the project holds more than the print, how the mesh reaches the tab.
No browser needed. Run after `python3 build.py` (it loads dist/orca_playback.py)."""
import sys, os, json, math, base64, struct, importlib.util, tempfile, shutil, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mock'))
import orca

here = os.path.dirname(os.path.abspath(__file__))
work = tempfile.mkdtemp(prefix='orca_model_')
pdir = os.path.join(work, 'plugin'); os.makedirs(pdir)
DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
shutil.copy(os.path.join(here, '..', 'dist', DIST), pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

# ---------------------------------------------------------------- a fake host.model()
def box(x0, y0, z0, x1, y1, z1):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v, t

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

class Xf:                      # offset / rotation / scaling_factor / mirror, as properties (the binding may use methods: both are handled)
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

def cube(w=20, d=30, h=10): return box(-w / 2, -d / 2, 0, w / 2, d / 2, h)      # an object's own frame: centred in XY, sitting on z = 0

# the print: shell dims are the model's minus a line width in X and Y
def target_for(w, d, h, cx, cy, top, line=0.45): return {'dims': [w - line, d - line, h], 'center': [cx, cy], 'top': top, 'line': line}
def stats(r):
    v = r['verts']; return [(min(v[k::3]), max(v[k::3])) for k in range(3)]

# ---------------------------------------------------------------- 1. one object: placed where the print is, size checked
v, t = cube()
m1 = Model([Obj([Vol(v, t)], [Inst(offset=(128, 128, 0))])])
res, why = mod.build_model_mesh(m1, target_for(20, 30, 10, 100, 90, 10.2), [256, 256])
assert why is None and res['how'] == 'python', why
assert len(res['verts']) // 3 == 8 and len(res['tris']) // 3 == 12 and res['parts'] == 1
s_ = stats(res)
assert abs(sum(s_[0]) / 2 - 100) < 1e-4 and abs(sum(s_[1]) / 2 - 90) < 1e-4, 'centred on the print in X and Y'
assert abs(s_[2][1] - 10.2) < 1e-4 and abs(s_[2][0] - 0.2) < 1e-4, 'its top at the print\'s top'
print('one object, placed on the print: ok')

# ---------------------------------------------------------------- 2. the transform: offset, scale, rotation, mirror
v, t = cube()
big = Model([Obj([Vol(v, t)], [Inst(offset=(50, 50, 0), scale=(2, 1, 0.5))])])
res, why = mod.build_model_mesh(big, target_for(40, 30, 5, 0, 0, 5), None)
assert why is None, why
d = [b - a for a, b in stats(res)]
assert all(abs(x - y) < 1e-4 for x, y in zip(d, [40, 30, 5])), d
spin = Model([Obj([Vol(v, t)], [Inst(offset=(50, 50, 0), rotation=(0, 0, math.pi / 2))])])     # 20 x 30 turned a quarter: 30 x 20
res, why = mod.build_model_mesh(spin, target_for(30, 20, 10, 0, 0, 10), None)
assert why is None, why
res2, why2 = mod.build_model_mesh(spin, target_for(20, 30, 10, 0, 0, 10), None)
assert res2 is None and 'not the one in this print' in why2, 'a rotated model is not the unrotated one'
deg = Model([Obj([Vol(v, t)], [Inst(offset=(50, 50, 0), rotation=(0, 0, 90))])])           # the binding might send degrees
res, why = mod.build_model_mesh(deg, target_for(30, 20, 10, 0, 0, 10), None)
assert why is None, 'degrees are recognised: ' + str(why)
# a volume's own frame is applied before the instance's
vol_shift = Model([Obj([Vol(v, t, offset=(0, 0, 3))], [Inst(offset=(50, 50, 0), scale=(1, 1, 2))])])      # lifted 3, then doubled in Z: 6 .. 26
res, why = mod.build_model_mesh(vol_shift, target_for(20, 30, 20, 0, 0, 26), None)
assert why is None, why
assert abs(stats(res)[2][0] - 6) < 1e-4 and abs(stats(res)[2][1] - 26) < 1e-4, stats(res)
# a mirrored instance turns inside out: the winding is restored (the outward normal of every face still points away from the centre)
mirror = Model([Obj([Vol(v, t)], [Inst(offset=(0, 0, 0), mirror=(-1, 1, 1))])])
res, why = mod.build_model_mesh(mirror, target_for(20, 30, 10, 0, 0, 10), None)
assert why is None, why
V, T = res['verts'], res['tris']
cx, cy, cz = (sum(V[k::3]) / (len(V) // 3) for k in range(3))
for a, b, c in (T[i:i + 3] for i in range(0, len(T), 3)):
    p = [(V[i * 3], V[i * 3 + 1], V[i * 3 + 2]) for i in (a, b, c)]
    u, w = [p[1][k] - p[0][k] for k in range(3)], [p[2][k] - p[0][k] for k in range(3)]
    n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
    mid = [sum(q[k] for q in p) / 3 - c_ for k, c_ in enumerate((cx, cy, cz))]
    assert sum(n[k] * mid[k] for k in range(3)) > 0, 'a face of a mirrored part points inwards'
plain = Model([Obj([Vol(v, t)], [Inst()])])
resp, _ = mod.build_model_mesh(plain, target_for(20, 30, 10, 0, 0, 10), None)
Vp, Tp = resp['verts'], resp['tris']
for a, b, c in (Tp[i:i + 3] for i in range(0, len(Tp), 3)):
    p = [(Vp[i * 3], Vp[i * 3 + 1], Vp[i * 3 + 2]) for i in (a, b, c)]
    u, w = [p[1][k] - p[0][k] for k in range(3)], [p[2][k] - p[0][k] for k in range(3)]
    n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
    mid = [sum(q[k] for q in p) / 3 - (0, 0, 5)[k] for k in range(3)]
    assert sum(n[k] * mid[k] for k in range(3)) > 0, 'the test cube is wound outwards to begin with'
print('offset, scale, rotation (radians or degrees), mirror, volume frame: ok')

# ---------------------------------------------------------------- 3. only the parts that print
mod_v, mod_t = box(-30, -30, 0, 30, 30, 40)
parts = Model([Obj([Vol(v, t, 'ModelPart', 'body'), Vol(mod_v, mod_t, 'ParameterModifier', 'mod'), Vol(mod_v, mod_t, 'NegativeVolume', 'hole'),
                    Vol(mod_v, mod_t, 'SupportBlocker', 'blocker')], [Inst(offset=(10, 10, 0))])])
res, why = mod.build_model_mesh(parts, target_for(20, 30, 10, 0, 0, 10), None)
assert why is None and res['parts'] == 1 and len(res['tris']) // 3 == 12, 'modifiers, negative volumes and blockers are not drawn'
class Typed(Vol):                       # a binding with is_model_part() instead of a type
    def __init__(self, *a, printing=True, **k): super().__init__(*a, **k); self.printing = printing; del self.type
    def is_model_part(self): return self.printing
alt = Model([Obj([Typed(v, t), Typed(mod_v, mod_t, printing=False)], [Inst()])])
res, why = mod.build_model_mesh(alt, target_for(20, 30, 10, 0, 0, 10), None)
assert why is None and res['parts'] == 1
none = Model([Obj([Vol(v, t)], [Inst()])]); [setattr(x, 'type', None) for x in none.objects()[0].volumes()]
assert mod._is_model_part(none.objects()[0].volumes()[0]) is True, 'with no type information a volume counts as a part'
print('parts that print only: ok')

# ---------------------------------------------------------------- 4. a project with more than the print
v2, t2 = cube(50, 50, 50)
two = Model([Obj([Vol(v2, t2)], [Inst(offset=(40, 40, 0))], 'other'), Obj([Vol(v, t)], [Inst(offset=(200, 200, 0))], 'mine')])
res, why = mod.build_model_mesh(two, target_for(20, 30, 10, 100, 100, 10), [256, 256])
assert why is None and res['name'] == 'mine' and len(res['tris']) // 3 == 12, (why, res and res['name'])
# two objects on the plate that is printing, a third on the plate beside it (a bed and a fifth further along)
va, ta = cube(20, 20, 10)
plates = Model([Obj([Vol(va, ta)], [Inst(offset=(60, 60, 0))], 'a'), Obj([Vol(va, ta)], [Inst(offset=(160, 60, 0))], 'b'),
                Obj([Vol(va, ta)], [Inst(offset=(60 + 256 * 1.2, 60, 0))], 'c')])
res, why = mod.build_model_mesh(plates, target_for(120, 20, 10, 100, 100, 10), [256, 256])     # a and b: 120 apart, centre to centre 100
assert why is None and res['parts'] == 2 and res['name'] == 'a, b', (why, res and (res['parts'], res['name']))
res, why = mod.build_model_mesh(plates, target_for(20, 20, 10, 5, 5, 10), [256, 256])           # any single one will do
assert why is None and res['parts'] == 1
print('chosen among several objects and plates: ok')

# ---------------------------------------------------------------- 5. not this model, no model, too big
res, why = mod.build_model_mesh(m1, target_for(60, 60, 60, 0, 0, 60), [256, 256])
assert res is None and '20.0 x 30.0 x 10.0' in why and 'not the one in this print' in why, why
res, why = mod.build_model_mesh(Model([]), target_for(20, 30, 10, 0, 0, 10), None)
assert res is None and 'no model' in why
saved = mod.MODEL_MAX_TRIANGLES; mod.MODEL_MAX_TRIANGLES = 5
res, why = mod.build_model_mesh(m1, target_for(20, 30, 10, 0, 0, 10), None)
mod.MODEL_MAX_TRIANGLES = saved
assert res is None and 'too many' in why and '12' in why, why
print('not this model / no model / too big: said so: ok')

# ---------------------------------------------------------------- 6. what reaches the tab
posted = []
page_cls = orca._registered[0] if orca._registered else None
orca._pkg().register_capabilities(); PageCls = orca._registered[0]
page = PageCls.__new__(PageCls); page.post = posted.append
fake = types.SimpleNamespace(model=lambda: m1)
orca.host = fake
msg = {'cmd': 'get_model', 'key': 'k1', 'bed': [256, 256], 'target': target_for(20, 30, 10, 100, 90, 10.2)}
page.on_message(msg)
kinds = [p['cmd'] for p in posted]
assert kinds[0] == 'model_begin' and kinds[-1] == 'model_end' and set(kinds[1:-1]) == {'model_chunk'}, kinds
begin = posted[0]
assert begin['key'] == 'k1' and begin['vertices'] == 8 and begin['triangles'] == 12 and begin['how'] == 'python' and begin['chunks'] == len(kinds) - 2
blob = base64.b64decode(''.join(p['data'] for p in posted if p['cmd'] == 'model_chunk'))
assert len(blob) == 8 * 12 + 12 * 12, len(blob)
xyz = struct.unpack('<24f', blob[:96]); idx = struct.unpack('<36I', blob[96:])
assert abs(min(xyz[0::3]) - 90) < 1e-4 and abs(max(xyz[0::3]) - 110) < 1e-4 and max(idx) == 7, 'floats, then indices, little endian'
print('the mesh reaches the tab in pieces: ok')
posted.clear(); page.on_message({'cmd': 'get_model', 'key': 'k2', 'target': target_for(60, 60, 60, 0, 0, 60)})
assert [p['cmd'] for p in posted] == ['model_result'] and posted[0]['ok'] is False and posted[0]['key'] == 'k2' and 'not the one' in posted[0]['reason'], posted
posted.clear(); page.on_message({'cmd': 'get_model', 'key': 'k3', 'target': {'dims': 'x'}})
assert posted[0]['cmd'] == 'model_result' and posted[0]['ok'] is False and 'not understood' in posted[0]['reason'], posted
orca.host = types.SimpleNamespace(model=lambda: (_ for _ in ()).throw(RuntimeError('not ready')))
posted.clear(); page.on_message({'cmd': 'get_model', 'key': 'k4', 'target': target_for(20, 30, 10, 0, 0, 10)})
assert posted[0]['ok'] is False and 'would not give the model' in posted[0]['reason'] and 'not ready' in posted[0]['reason'], posted
print('a refusal, a bad request and a model that is not ready: said so: ok')

# ---------------------------------------------------------------- 7. numpy, when it is installed: OrcaSlicer's own matrices
try:
    import numpy as np
except Exception:
    np = None
if np is not None:
    class NMesh(Mesh):
        def vertices(self): return np.array(self.v, dtype=np.float32)
        def triangles(self): return np.array(self.t, dtype=np.int32)
    def with_matrix(model, spin):
        for o in model.objects():
            for vol in o.volumes():
                vol._mesh = NMesh(vol._mesh.v, vol._mesh.t); vol.matrix = lambda: np.eye(4)
            for inst in o.instances():
                c, s = math.cos(spin), math.sin(spin)
                inst.matrix = lambda c=c, s=s, off=inst.offset: np.array([[c, -s, 0, off[0]], [s, c, 0, off[1]], [0, 0, 1, off[2]], [0, 0, 0, 1]])
        return model
    nm = with_matrix(Model([Obj([Vol(v, t)], [Inst(offset=(50, 50, 0))])]), math.pi / 2)
    res, why = mod.build_model_mesh(nm, target_for(30, 20, 10, 0, 0, 10), None, np)
    assert why is None and res['how'] == 'numpy' and len(res['verts']) // 3 == 8, why
    sx = stats(res); assert abs((sx[0][1] - sx[0][0]) - 30) < 1e-3 and abs((sx[1][1] - sx[1][0]) - 20) < 1e-3, 'the matrices decide, not the tuple accessors'
    mm = with_matrix(Model([Obj([Vol(v, t)], [Inst(offset=(0, 0, 0))])]), 0)
    mm.objects()[0].instances()[0].matrix = lambda: np.diag([-1.0, 1.0, 1.0, 1.0])
    r3, w3 = mod.build_model_mesh(mm, target_for(20, 30, 10, 0, 0, 10), None, np)
    assert w3 is None, w3
    Vn, Tn = r3['verts'], r3['tris']
    cxn, cyn, czn = (sum(Vn[k::3]) / 8 for k in range(3))
    for a, b, c in (Tn[i:i + 3] for i in range(0, len(Tn), 3)):
        p = [(Vn[i * 3], Vn[i * 3 + 1], Vn[i * 3 + 2]) for i in (a, b, c)]
        u, w = [p[1][k] - p[0][k] for k in range(3)], [p[2][k] - p[0][k] for k in range(3)]
        n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        assert sum(n[k] * (sum(q[k] for q in p) / 3 - (cxn, cyn, czn)[k]) for k in range(3)) > 0, 'mirrored: winding restored (numpy path)'
    # numpy that does not work out: the plain way takes over
    class Broken(NMesh):
        def vertices(self): raise RuntimeError('nope')
    bm = Model([Obj([Vol(v, t)], [Inst(offset=(50, 50, 0))])])
    for o in bm.objects():
        for vol in o.volumes(): vol._mesh = Broken(v, t); vol.matrix = lambda: np.eye(4)
        for inst in o.instances(): inst.matrix = lambda: np.eye(4)
    orca.host = types.SimpleNamespace(model=lambda: bm)
    mod._NUMPY['np'] = np; posted.clear(); page.on_message({'cmd': 'get_model', 'key': 'k5', 'target': target_for(20, 30, 10, 0, 0, 10)})
    assert posted[0]['cmd'] == 'model_begin' and posted[0]['how'] == 'python', 'numpy failing falls back to reading the plain way'
    mod._NUMPY.clear()
    print('numpy path, with OrcaSlicer\'s own matrices, and the fallback: ok')
else:
    print('numpy not installed here: numpy path skipped')

# ---------------------------------------------------------------- 8. the diagnostics report shows what OrcaSlicer says
lines = mod.model_report(m1)
text = '\n'.join(lines)
assert 'numpy:' in text and '1 object(s)' in text and '12' in text and 'prints: True' in text and 'offset' in text, text
assert 'instance 1: offset (128.0, 128.0, 0.0)' in text, text
print('model report: ok')
# ---------------------------------------------------------------- 9. the model is kept with the slice (another project may be opened while it prints)
import threading
mod._NUMPY['np'] = None                      # the plain way, whatever is installed here
cap = os.path.join(work, 'captures'); os.makedirs(cap)
mod.CAPTURE_DIR = cap; mod.CAPTURE_META = os.path.join(cap, 'latest.json'); mod.CAPTURE_FILE = os.path.join(cap, 'latest.gcode')
CID = '1700000000001'
other_v, other_t = cube(50, 50, 50)
other = Model([Obj([Vol(other_v, other_t)], [Inst(offset=(60, 60, 0))])])      # some other project, opened while the print runs
mine = m1                                                                      # the project that was sliced (20 x 30 x 10)
tgt = target_for(20, 30, 10, 100, 90, 10.2)


def ask(model, key, cid=CID, target=tgt, bed=(256, 256)):
    orca.host = types.SimpleNamespace(model=lambda: model)
    posted.clear()
    msg = {'cmd': 'get_model', 'key': key, 'target': target, 'bed': list(bed)}
    if cid is not None: msg['cid'] = cid
    page.on_message(msg)
    return list(posted)


def mesh_bytes(out):
    return base64.b64decode(''.join(p['data'] for p in out if p['cmd'] == 'model_chunk'))


first = ask(mine, 's1')
assert first[0]['cmd'] == 'model_begin' and first[0]['saved'] is False and first[0]['how'] == 'python' and not first[0]['approx'], first[0]
assert os.path.isfile(os.path.join(cap, CID + '.model')), 'matching the open project saved it with the slice'
want = mesh_bytes(first)

again = ask(other, 's2')                                   # now another project is open: the saved model is used
assert again[0]['cmd'] == 'model_begin' and again[0]['saved'] is True and again[0]['how'] == 'saved', again[0]
assert mesh_bytes(again) == want, 'the very same mesh as when it was read from the project'
print('saved with the slice, used after another project is opened: ok')

gone = ask(other, 's3', cid=None)                          # without the slice's id there is nothing to go by
assert gone[0]['cmd'] == 'model_result' and not gone[0]['ok'] and 'not the one in this print' in gone[0]['reason'], gone
nosave = ask(other, 's4', cid='999')                       # a slice nothing was saved for
assert nosave[0]['cmd'] == 'model_result' and 'No model was saved with this slice' in nosave[0]['reason'], nosave
assert not os.path.exists(os.path.join(cap, '999.model')), 'a project that is not the print is never saved'
print('another project, nothing saved: said so, nothing wrong saved: ok')

# what is on disk
kept = mod.load_project(CID)
assert kept and kept['source'] == 'matched' and len(kept['instances']) == 1 and kept['instances'][0]['box'], kept
inst = kept['instances'][0]
assert len(inst['parts'][0][0]) == 24 and len(inst['parts'][0][1]) == 36, 'all 8 corners and 12 triangles'
assert abs(inst['box'][1][0] - inst['box'][0][0] - 20) < 1e-4 and abs(inst['box'][1][1] - inst['box'][0][1] - 30) < 1e-4
assert mod._clean_cid('../a/b') == 'ab' and mod._clean_cid('x' * 80) == 'x' * 40 and mod._clean_cid(None) == '', 'an id is never a path'
for damage in (lambda b: b[:-5], lambda b: b[:20], lambda b: b'junk' + b[4:], lambda b: b + b'x', lambda b: b''):
    good = open(os.path.join(cap, CID + '.model'), 'rb').read()
    open(os.path.join(cap, CID + '.model'), 'wb').write(damage(good))
    assert mod.load_project(CID) is None, 'a damaged file is not used'
    out = ask(other, 'sd')
    assert out[0]['cmd'] == 'model_result' and not out[0]['ok'], 'and does not make the shadow wrong'
    out = ask(mine, 'sd2')                                 # the project is open again: it is read, and saved afresh
    assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is False and mod.load_project(CID) is not None
    assert mesh_bytes(out) == want
print('damaged copies are ignored and replaced: ok')

# only a matching project is saved, and only exactly
ask(Model([Obj([Vol(*cube(22, 30, 10))], [Inst(offset=(50, 50, 0))])]), 'sa', cid='555')       # 2 mm wider than the print: close, not exact
sa = posted[0]
assert sa['cmd'] == 'model_begin' and sa['approx'] and 'close in size' in sa['approx'] and sa['saved'] is False, sa
k = mod.load_project('555')
assert k and k['source'] == 'approx' and len(k['instances']) == 1, 'a near match is kept all the same (and marked as one): ' + str(k and k['source'])
ask(Model([Obj([Vol(*cube(22, 30, 10))], [Inst(offset=(50, 50, 0))])]), 'sa2', cid='555')       # again: the kept copy serves, roughly
assert posted[0]['cmd'] == 'model_begin' and posted[0]['saved'] is True and posted[0]['approx'], posted[0]
ask(Model([Obj([Vol(*cube())], [Inst(offset=(50, 50, 0))])]), 'sa3', cid='555')                  # the right project is open: it replaces the rough copy
assert posted[0]['cmd'] == 'model_begin' and not posted[0]['approx'] and mod.load_project('555')['source'] == 'matched', posted[0]
# a rough match never replaces a copy that is already kept (the copy of an earlier, exact match stays)
ask(Model([Obj([Vol(*cube(40, 30, 10))], [Inst(offset=(50, 50, 0))])]), 'sk1', cid='557', target=target_for(40, 30, 10, 50, 50, 10))
assert posted[0]['cmd'] == 'model_begin' and not posted[0]['approx'] and mod.load_project('557')['source'] == 'matched', posted[0]
ask(Model([Obj([Vol(*cube(22, 30, 10))], [Inst(offset=(50, 50, 0))])]), 'sk2', cid='557')            # another project is open, close to the default target
assert posted[0]['cmd'] == 'model_begin' and posted[0]['approx'] and posted[0]['saved'] is False, posted[0]
k = mod.load_project('557')
assert k['source'] == 'matched' and abs(k['instances'][0]['box'][1][0] - k['instances'][0]['box'][0][0] - 40) < 1e-4, ('the kept copy stays', k['source'])
far = ask(Model([Obj([Vol(*cube(27, 30, 10))], [Inst(offset=(50, 50, 0))])]), 'sb', cid='556')
assert far[0]['cmd'] == 'model_result' and not far[0]['ok'] and '27.0 x 30.0 x 10.0' in far[0]['reason'], far[0]
print('close in size: shown and kept as a rough copy, replaced by an exact one; further off: refused: ok')

# which objects were printed: any combination, not just everything, one plate or one object
A, B, C = (Obj([Vol(*cube())], [Inst(offset=o)]) for o in ((10, 10, 0), (110, 110, 0), (210, 10, 0)))
three = Model([A, B, C])
res, why = mod.build_model_mesh(three, target_for(220, 30, 10, 0, 0, 10), [256, 256])
assert why is None and res['parts'] == 2 and not res['approx'], (why, res and res['parts'])
res, why = mod.build_model_mesh(three, target_for(220, 130, 10, 0, 0, 10), [256, 256])
assert why is None and res['parts'] == 3, why
print('a combination of the objects: ok')

# the match log says what was seen (the diagnostics show it)
mod.build_model_mesh(other, tgt, [256, 256])
log = '\n'.join(mod._MATCH_LOG['lines'])
assert 'nothing fits' in log and '50.0 x 50.0 x 50.0' in log and "the print's shell is 20.0 x 30.0 x 10.0" in log, log
assert 'the last time the tab looked' in '\n'.join(mod.model_report(other)), 'the report carries the log'
print('what was seen is logged for the diagnostics: ok')

# a print is sent: its project is kept at once (shadow on), once, only for a saved slice, and not when the shadow is off
cid2 = '1700000000002'
gfile = os.path.join(cap, cid2 + '.gcode'); open(gfile, 'w').write('G1 X1\n')
meta = {'id': cid2, 'file': cid2 + '.gcode', 'name': 'Part', 'time': 1.0, 'layers': 3, 'layers_declared': 3, 'sent': []}
json.dump(meta, open(os.path.join(cap, cid2 + '.json'), 'w')); json.dump(meta, open(mod.CAPTURE_META, 'w'))
page.slice_done_at = 0
orca.host = types.SimpleNamespace(model=lambda: mine)
page.get_config = lambda: json.dumps({'prefs': {'shadow': False}})
page.on_message({'cmd': 'save_model', 'id': cid2})
assert not os.path.exists(os.path.join(cap, cid2 + '.model')), 'shadow off: nothing is read from the project'
page.get_config = lambda: json.dumps({'prefs': {'shadow': True}})
page.on_message({'cmd': 'save_model'})                                   # no slice named
page.on_message({'cmd': 'save_model', 'id': '999'})                       # not a saved slice
page.on_message({'cmd': 'save_model', 'id': '../x'})
assert not [f for f in os.listdir(cap) if f.endswith('.model') and f.startswith(('999', 'x', '..'))], 'only a saved slice gets a model'
assert not os.path.exists(os.path.join(cap, cid2 + '.model'))
page.on_message({'cmd': 'save_model', 'id': cid2})
snap = mod.load_project(cid2)
assert snap and snap['source'] == 'sent' and len(snap['instances']) == 1, snap
stamp = os.path.getmtime(os.path.join(cap, cid2 + '.model'))
orca.host = types.SimpleNamespace(model=lambda: other)
page.on_message({'cmd': 'save_model', 'id': cid2})
assert os.path.getmtime(os.path.join(cap, cid2 + '.model')) == stamp and len(mod.load_project(cid2)['instances']) == 1, 'saved once per slice'
out = ask(other, 'sc', cid=cid2)                           # the tab never asked while the project was open; it still finds it
assert out[0]['cmd'] == 'model_begin' and out[0]['how'] == 'saved', out[0]
print('kept when the print is sent: ok')

# the tab is told which slice it is looking at
page.lock = threading.Lock(); page.transfer_id = 0; page.transfer_url, page.transfer_last = '', None
page.gcode_ways = {'server': 0, 'unread': 0, 'messages': 0, 'why': ''}
posted.clear(); page.transfer(gfile, 1.0, 'Part', 'capture', 'k' + cid2, True)
assert [p for p in posted if p['cmd'] == 'gcode_begin'][0]['cid'] == cid2, posted[0]
posted.clear(); page.transfer(gfile, 1.0, 'Part', 'temp', 's1', True)
assert [p for p in posted if p['cmd'] == 'gcode_begin'][0]['cid'] == '', 'only a saved slice has an id'
print('the tab gets the slice id: ok')

# housekeeping: a dropped capture takes its model with it; the list says which have one
assert 'model saved' in '\n'.join(mod.capture_facts()), mod.capture_facts()
for n, cid_ in enumerate(('1700000000003', '1700000000004')):
    m = {'id': cid_, 'file': cid_ + '.gcode', 'name': 'P' + str(n), 'time': 100.0 + n, 'layers': 3, 'layers_declared': 3, 'sent': []}
    open(os.path.join(cap, cid_ + '.gcode'), 'w').write('G1 X1\n'); json.dump(m, open(os.path.join(cap, cid_ + '.json'), 'w'))
    mod.save_project(cid_, 'zyx', kept['instances'], 'matched')
m0 = {'id': CID, 'file': CID + '.gcode', 'name': 'P', 'time': 50.0, 'layers': 3, 'layers_declared': 3, 'sent': []}
open(os.path.join(cap, CID + '.gcode'), 'w').write('G1 X1\n'); json.dump(m0, open(os.path.join(cap, CID + '.json'), 'w'))
assert os.path.isfile(os.path.join(cap, CID + '.model'))
for f in os.listdir(cap):
    if f.startswith('555') or f.startswith('556') or f.startswith('557'): os.remove(os.path.join(cap, f))      # the models the earlier checks left
mod.HISTORY_MAX = 2
mod.prune_captures()
left = sorted(f for f in os.listdir(cap) if f.endswith('.model'))
assert left == ['1700000000003.model', '1700000000004.model'], left
assert not [f for f in os.listdir(cap) if f.startswith(CID) or f.startswith(cid2)], 'the dropped captures are gone with their models'
print('pruned together with the slice: ok')

# ---------------------------------------------------------------- 11. a print with no model of its own takes an earlier slice's, when it fits exactly
mod.HISTORY_MAX = 12


def real_capture(cid_, name='plate file'):
    m = {'id': cid_, 'file': cid_ + '.gcode', 'name': name, 'time': 300.0 + int(cid_[-2:]), 'layers': 3, 'layers_declared': 3, 'sent': []}
    open(os.path.join(cap, cid_ + '.gcode'), 'w').write('G1 X1\n'); json.dump(m, open(os.path.join(cap, cid_ + '.json'), 'w'))


SIB, PLATE, FAR, NEAR = '1700000000003', '1700000000019', '1700000000020', '1700000000021'
assert os.path.isfile(os.path.join(cap, SIB + '.model')) and os.path.isfile(os.path.join(cap, '1700000000004.model'))
for c_ in (PLATE, FAR, NEAR): real_capture(c_)
out = ask(other, 'si1', cid=PLATE)                          # a plate file was sent: its G-code is a slice with no model; another project is open
assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is True and out[0]['how'] == 'saved' and not out[0]['approx'], out[0]
assert mesh_bytes(out) == want, 'the very same mesh as the earlier slice\'s'
own = mod.load_project(PLATE)
assert own and own['source'] == 'from 1700000000004' and len(own['instances']) == 1, ('the newest earlier slice that fits', own['source'])
os.remove(os.path.join(cap, SIB + '.model'))
os.remove(os.path.join(cap, '1700000000004.model'))
out = ask(other, 'si1b', cid=PLATE)                         # and it keeps it when the earlier slices are gone
assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is True and mesh_bytes(out) == want
out = ask(other, 'si2', cid=FAR, target=target_for(80, 80, 80, 100, 90, 80))
assert out[0]['cmd'] == 'model_result' and not out[0]['ok'] and not os.path.exists(os.path.join(cap, FAR + '.model')), out
out = ask(other, 'si3', cid=NEAR, target=target_for(22, 30, 10, 100, 90, 10.2))        # an earlier slice that is only close is not this print
assert out[0]['cmd'] == 'model_result' and not out[0]['ok'] and not os.path.exists(os.path.join(cap, NEAR + '.model')), out
out = ask(other, 'si4', cid='1700000000088')                # not a saved slice: nothing is borrowed for it
assert out[0]['cmd'] == 'model_result' and not out[0]['ok'] and not os.path.exists(os.path.join(cap, '1700000000088.model')), out
print('a print with no model of its own takes the exact fit of an earlier slice, and keeps it: ok')

print('model mesh: all ok')
