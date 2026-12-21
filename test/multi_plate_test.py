"""The shadow with more than one plate, and how much of the project is read to get it. A project is laid out the way OrcaSlicer
lays plates out (side by side, a fifth of a bed apart) and in ways it does not; the print of each plate must be found, only its
objects may be read, and what the UI thread is made to do stays small. Run after `python3 build.py`."""
import sys, os, json, math, base64, importlib.util, tempfile, shutil, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mock'))
import orca

here = os.path.dirname(os.path.abspath(__file__))
work = tempfile.mkdtemp(prefix='orca_plates_')
pdir = os.path.join(work, 'plugin'); os.makedirs(pdir)
DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
shutil.copy(os.path.join(here, '..', 'dist', DIST), pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
mod._NUMPY['np'] = None                         # the plain way: that is what OrcaSlicer's own Python has

READS = {'vertex': 0, 'triangle': 0, 'meshes': 0}


def box(x0, y0, z0, x1, y1, z1):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v, t


class Box3:
    def __init__(self, lo, hi, with_min_max): 
        self.size = tuple(h - l for l, h in zip(lo, hi))
        if with_min_max: self.min, self.max = tuple(lo), tuple(hi)


class Mesh:
    def __init__(self, v, t, native=True, lie=None, pretend_triangles=None, shrink=None):
        self.v, self.t, self.native, self.lie, self.pretend, self.shrink = v, t, native, lie, pretend_triangles, shrink
    def vertex_count(self): return len(self.v)
    def triangle_count(self): return self.pretend if self.pretend is not None else len(self.t)
    def is_empty(self): return not self.v
    def vertex(self, i): READS['vertex'] += 1; return self.v[i]
    def triangle(self, i): READS['triangle'] += 1; return self.t[i]
    def bounding_box(self):
        lo, hi = [min(p[k] for p in self.v) for k in range(3)], [max(p[k] for p in self.v) for k in range(3)]
        if self.lie: lo, hi = [a + self.lie for a in lo], [b + self.lie for b in hi]
        if self.shrink: hi = [a + (b - a) * self.shrink for a, b in zip(lo, hi)]
        return Box3(lo, hi, self.native)


class Xf:
    def __init__(self, offset=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1), mirror=(1, 1, 1)):
        self.offset, self.rotation, self.scaling_factor, self.mirror = offset, rotation, scale, mirror


class Vol(Xf):
    def __init__(self, mesh, **kw): super().__init__(**kw); self._mesh = mesh; self.type = 'ModelPart'
    def mesh(self): READS['meshes'] += 1; return self._mesh


class Inst(Xf): pass


class Obj:
    def __init__(self, vols, insts, name='obj'): self._v, self._i, self.name = vols, insts, name
    def volumes(self): return self._v
    def instances(self): return self._i


class Model:
    def __init__(self, objs): self._o = objs
    def objects(self): return self._o


def part(w, d, h, **mesh_kw): return Vol(Mesh(*box(-w / 2, -d / 2, 0, w / 2, d / 2, h), **mesh_kw))
def target_for(w, d, h, cx=100, cy=100, top=None, line=0.45): return {'dims': [w - line, d - line, h], 'center': [cx, cy], 'top': top or h, 'line': line}
def stats(r):
    v = r['verts']; return [(min(v[k::3]), max(v[k::3])) for k in range(3)]
def reset(): READS.update(vertex=0, triangle=0, meshes=0)


BED = 256
SIZES = [(20, 30, 10), (35, 25, 12), (18, 18, 22), (40, 22, 8), (26, 33, 15), (30, 30, 30)]      # a different object for every slot


def plates_model(n_plates, per_plate, stride=1.2, native=True, cols=None, extra=None):
    """Plates laid out as OrcaSlicer does (columns first, rows going down the negative Y), objects at spots on each plate."""
    cols = cols or max(1, round(math.sqrt(n_plates)) + (1 if math.sqrt(n_plates) > round(math.sqrt(n_plates)) else 0))
    objs, truth = [], {}
    for p in range(n_plates):
        ox, oy = (p % cols) * BED * stride, -(p // cols) * BED * stride
        names = []
        for k in range(per_plate):
            w, d, h = SIZES[(p + k) % len(SIZES)]
            w, d, h = w + p * 0.0, d, h
            cx, cy = ox + 40 + (k % 3) * 70, oy + 40 + (k // 3) * 80
            name = f'p{p + 1}o{k + 1}'
            objs.append(Obj([part(w, d, h, native=native)], [Inst(offset=(cx, cy, 0))], name)); names.append(name)
        truth[p] = names
    for o in (extra or []): objs.append(o)
    return Model(objs), truth


def union_dims(names, model, wh=None):
    boxes = []
    for o in model.objects():
        if o.name in names:
            m, i = o.volumes()[0]._mesh, o.instances()[0]
            lo = [min(p[k] for p in m.v) + i.offset[k] for k in range(3)]; hi = [max(p[k] for p in m.v) + i.offset[k] for k in range(3)]
            boxes.append((lo, hi))
    lo = [min(b[0][k] for b in boxes) for k in range(3)]; hi = [max(b[1][k] for b in boxes) for k in range(3)]
    return [hi[k] - lo[k] for k in range(3)], [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2], hi[2]


def ask(model, names, bed=(BED, BED), **kw):
    dims, centre, top = union_dims(names, model)
    return mod.build_model_mesh(model, target_for(*dims, cx=100, cy=100, top=top), list(bed), **kw)


# ---------------------------------------------------------------- 1. every plate of a six-plate project is found
model, truth = plates_model(6, 4)
assert len(model.objects()) == 24 > mod.SUBSET_MAX, 'more objects than combinations are tried for'
for p, names in truth.items():
    res, why = ask(model, names)
    assert why is None and not res['approx'], (p, why)
    got = set(res['name'].split(', '))
    assert got == set(names), (p, got, names)
    assert res['parts'] == len(names)
print('six plates, 24 objects: the print of each plate is found: ok')

# ---------------------------------------------------------------- 2. nothing in the way plates are laid out is relied on
for stride, cols in ((1.2, 2), (1.35, 3), (2.0, 2), (1.0, 4), (1.2, 1)):
    model, truth = plates_model(5, 4, stride=stride, cols=cols)
    for p, names in truth.items():
        res, why = ask(model, names)
        assert why is None and set(res['name'].split(', ')) == set(names), (stride, cols, p, why, res and res['name'])
print('plates a fifth apart, nearer, further, one column or four: found just the same: ok')

# a plate printed with one of its objects left out; objects of one plate that are alone in a window of their own
model, truth = plates_model(4, 5)
res, why = ask(model, truth[2][:3])
assert why is None and set(res['name'].split(', ')) == set(truth[2][:3]), (why, res and res['name'])
print('some of a plate\'s objects: ok')

# ---------------------------------------------------------------- 3. only the print's objects are read
model, truth = plates_model(6, 4)
reset(); res, why = ask(model, truth[3])
assert why is None
verts_per_object = 8
assert READS['vertex'] == len(truth[3]) * verts_per_object, ('only the matched objects\' vertices are read', READS)
assert READS['meshes'] <= len(model.objects()) + 1, ('each part is fetched once', READS)
print('with the box OrcaSlicer reports: just the print\'s own %d vertices were read of %d: ok' % (READS['vertex'], 24 * verts_per_object))

model, truth = plates_model(6, 4, native=False)             # a binding that does not give a mesh's box: each distinct part is read once
reset(); res, why = ask(model, truth[3])
assert why is None and READS['vertex'] <= len(model.objects()) * verts_per_object * 2, READS
print('without it: every part read once, no more: ok')

# many copies of one part cost one read of it
v, t = box(-10, -10, 0, 10, 10, 5)
copies = Model([Obj([Vol(Mesh(v, t, native=False))], [Inst(offset=(30 * i, 30 * j, 0)) for i in range(5) for j in range(4)], 'c')])
reset(); res, why = mod.build_model_mesh(copies, target_for(20, 20, 5), None)
assert why is None, why
assert READS['meshes'] == 1, ('the mesh of a part is fetched once however many instances show it', READS)
print('20 instances of one part: its mesh is fetched once: ok')

# ---------------------------------------------------------------- 4. a huge object elsewhere is never read, and does not stop the shadow
huge = Obj([Vol(Mesh(*box(-50, -50, 0, 50, 50, 40), pretend_triangles=6_000_000))], [Inst(offset=(BED * 1.2 + 128, 128, 0))], 'huge')      # (over SIMPLIFY_READ_MAX)
model, truth = plates_model(1, 3, extra=[huge])
reset(); res, why = ask(model, truth[0])
assert why is None and set(res['name'].split(', ')) == set(truth[0]), why
assert READS['vertex'] == 3 * 8, 'the 6 million triangle object on the next plate was not read'
res, why = mod.build_model_mesh(Model([huge]), target_for(100, 100, 40), None)
assert res is None and 'too many' in why and '6,000,000' in why, why
print('6 million triangles on another plate: not read, no obstacle; as the print itself: said to be too many: ok')

# ---------------------------------------------------------------- 4b. a plate of many dense parts: too many triangles to draw, so they are thinned
def sphere(rings, segs, r=6.8, bump=0.0):
    """A dense ball standing on z = 0 (a vertex list and a triangle list). With `bump` every vertex that is not at an extreme goes in by that much:
    the same size and the same number of triangles, another mesh."""
    v, t = [], []
    for i in range(rings + 1):
        th = math.pi * i / rings
        for j in range(segs):
            ph = 2 * math.pi * j / segs
            x, y, z = r * math.sin(th) * math.cos(ph), r * math.sin(th) * math.sin(ph), r * math.cos(th)
            if bump and max(abs(x), abs(y), abs(z)) < r * 0.999:
                k = (r - bump) / r; x, y, z = x * k, y * k, z * k
            v.append((x, y, z + r))
    for i in range(rings):
        for j in range(segs):
            a, b, c, d = i * segs + j, i * segs + (j + 1) % segs, (i + 1) * segs + j, (i + 1) * segs + (j + 1) % segs
            t += [(a, c, b), (b, c, d)]
    return v, t


def many_balls(cols=10, rows=5, odd_row=None):
    objs = []
    for j in range(rows):
        for i in range(cols):
            v, t = sphere(36, 36, bump=0.3 if j == odd_row else 0.0)
            objs.append(Obj([Vol(Mesh(v, t))], [Inst(offset=(20 + 15 * i, 20 + 15 * j, 0))], 'ball' if j != odd_row else 'ball'))     # separate objects with a mesh each, one name
    return Model(objs)


plate = many_balls(odd_row=4)                                         # 50 balls of 2 592 triangles: 129 600; the last row is another mesh of the same size
want = target_for(148.6, 73.6, 13.6, 87.5, 50.0)
saved_cap, saved_read = mod.MODEL_MAX_TRIANGLES, mod.SIMPLIFY_READ_MAX
mod.MODEL_MAX_TRIANGLES = 30_000
reset(); sink = {}
res, why = mod.build_model_mesh(plate, want, [256, 256], None, sink)
assert why is None, why
drawn = len(res['tris']) // 3
log = ' '.join(mod._MATCH_LOG['lines'])
assert 5000 < drawn <= 30_000, ('thinned to a number that can be drawn, and not to nothing', drawn)
assert 'thinned for the shadow: 129,600 triangles drawn as' in log and '2 different mesh(es)' in log and 'boxes as OrcaSlicer reports them' in log, log
assert READS['vertex'] < 10_000, ('the copies were read once, not fifty times', READS)
d = [b - a for a, b in stats(res)]
assert all(abs(x - y) < 0.7 for x, y in zip(d, [148.6, 73.6, 13.6])), ('the thinned model still fills the print\'s size', d)
assert sum(len(t) // 3 for i in sink['instances'] for _, t in i['parts']) == drawn, 'what is kept with the slice is what was drawn'
def mean_radius(res, cx, cy):                                          # of the vertices of the ball whose middle is here (z about 6.8 up)
    v = res['verts']; rs = [math.dist((v[k], v[k + 1], v[k + 2]), (cx, cy, 6.8)) for k in range(0, len(v), 3) if abs(v[k] - cx) < 7.2 and abs(v[k + 1] - cy) < 7.2]
    return sum(rs) / len(rs)
cx0, cy0 = 87.5 - 148.6 / 2 + 6.8, 50.0 - 73.6 / 2 + 6.8                # the ball in the corner, and one in the last row
assert mean_radius(res, cx0, cy0) > 6.7 and mean_radius(res, cx0, cy0 + 60) < 6.65, ('each copy is its own mesh thinned: the bumped one stays bumped', mean_radius(res, cx0, cy0), mean_radius(res, cx0, cy0 + 60))
# no triangle is drawn twice (a faint shadow would show it as a darker patch), and none has a corner twice
from array import array as _arr
for bv, bt, cell in ((*sphere(36, 36), 1.5), ([(0.1 * i, 0.1 * j, 0.0) for j in range(30) for i in range(30)],            # and a flat sheet, whose fine triangles pile up on few corners
                                              [t3 for j in range(29) for i in range(29) for t3 in ((j * 30 + i, j * 30 + i + 1, j * 30 + i + 30), (j * 30 + i + 1, j * 30 + i + 31, j * 30 + i + 30))], 1.0)):
    cv, ct = mod._cluster(_arr('f', [c for p in bv for c in p]), _arr('I', [i for tri in bt for i in tri]), (-6.8, -6.8, 0.0), cell)
    tris_ = [tuple(ct[k:k + 3]) for k in range(0, len(ct), 3)]
    norm = [min((t3, t3[1:] + t3[:1], t3[2:] + t3[:2])) for t3 in tris_]
    assert len(set(norm)) == len(norm) and all(len(set(t3)) == 3 for t3 in tris_) and 2 < len(tris_) < len(bt) and max(ct) < len(cv) // 3, (len(tris_), len(set(norm)), len(bt))
fan_v = [(0.1, 0.1 * k, 0.0) for k in range(8)] + [(1.1, 0.1 * k, 0.0) for k in range(8)] + [(0.6, 1.5, 0.0)]            # eight triangles that land on the same three corners
fan_t = [(k, 8 + k, 16) for k in range(8)]
cv, ct = mod._cluster(_arr('f', [c for p in fan_v for c in p]), _arr('I', [i for tri in fan_t for i in tri]), (0.0, 0.0, 0.0), 1.0)
assert len(ct) == 3 and len(cv) == 9, ('one triangle, not eight on top of each other', len(ct) // 3)
# the distinct meshes alone too many to read: as before, said to be too many
mod.SIMPLIFY_READ_MAX = 1000
res, why = mod.build_model_mesh(plate, want, [256, 256])
assert res is None and 'too many' in why and '129,600' in why, why
mod.SIMPLIFY_READ_MAX = saved_read
# a cap that no thinning reaches (every part keeps a hundred triangles at least, and there are fifty of them: the count is of what is drawn, not of the meshes)
for tiny in (20, 3000):
    mod.MODEL_MAX_TRIANGLES = tiny
    res, why = mod.build_model_mesh(plate, want, [256, 256])
    assert res is None and 'too many' in why, (tiny, why)
mod.MODEL_MAX_TRIANGLES = saved_cap
# the same with numpy (OrcaSlicer's Python has none, but the plugin uses it where it is installed): thinned from its arrays, placed with its matrices
try:
    import numpy as np
except Exception:
    np = None
if np is not None:
    class NMesh(Mesh):
        def vertices(self): return np.array(self.v, dtype=np.float32)
        def triangles(self): return np.array(self.t, dtype=np.int32)
    npl = many_balls(odd_row=4)
    for o in npl.objects():
        for vol in o.volumes(): vol._mesh = NMesh(vol._mesh.v, vol._mesh.t); vol.matrix = lambda: np.eye(4)
        for inst in o.instances(): inst.matrix = lambda off=inst.offset: np.array([[1, 0, 0, off[0]], [0, 1, 0, off[1]], [0, 0, 1, off[2]], [0, 0, 0, 1]])
    mod.MODEL_MAX_TRIANGLES = 30_000
    res, why = mod.build_model_mesh(npl, want, [256, 256], np)
    mod.MODEL_MAX_TRIANGLES = saved_cap
    assert why is None and res['how'] == 'numpy' and 5000 < len(res['tris']) // 3 <= 30_000, (why, res and res['how'])
    d = [b - a for a, b in stats(res)]
    assert all(abs(x - y) < 0.7 for x, y in zip(d, [148.6, 73.6, 13.6])), d
    assert mean_radius(res, cx0, cy0) > 6.7 and mean_radius(res, cx0, cy0 + 60) < 6.65, 'numpy: thinned the same way'
# under the cap nothing is thinned
reset(); res, why = mod.build_model_mesh(many_balls(cols=2, rows=1), target_for(28.6, 13.6, 13.6, 100, 100), [256, 256])
assert why is None and len(res['tris']) // 3 == 2 * 2592 and 'thinned' not in ' '.join(mod._MATCH_LOG['lines']), why
print('a plate of 50 dense parts (129 600 triangles) over a cap of 30 000: thinned, copies read once, size kept: ok')

# ---------------------------------------------------------------- 5. rotated objects
spin = Obj([part(20, 30, 10)], [Inst(offset=(60, 60, 0), rotation=(0, 0, math.radians(35)))], 'spun')       # by no quarter turn
lay = Obj([part(20, 30, 10)], [Inst(offset=(160, 60, 0), rotation=(math.pi / 2, 0, 0))], 'lying')              # on its side: 20 x 10 x 30
model = Model([spin, lay])
c, s_ = math.cos(math.radians(35)), math.sin(math.radians(35))
w = abs(20 * c) + abs(30 * s_); d = abs(20 * s_) + abs(30 * c)
reset(); res, why = mod.build_model_mesh(model, target_for(w, d, 10), None)
assert why is None and res['name'] == 'spun', (why, res and res['name'])
res, why = mod.build_model_mesh(model, target_for(20, 10, 30), None)
assert why is None and res['name'] == 'lying', why
print('turned by any angle, or laid on its side: found, with its true size: ok')

# ---------------------------------------------------------------- 6. a box OrcaSlicer reports that is wrong is found out
liar = Model([Obj([part(20, 30, 10, lie=7.0)], [Inst(offset=(60, 60, 0))], 'liar')])
res, why = mod.build_model_mesh(liar, target_for(20, 30, 10), None)
assert why is None and res['name'] == 'liar', ('the triangles decide when they disagree with the box', why)
# a reported box too small for the part, which would make a wrong-sized part look like the print
fat = Model([Obj([part(40, 30, 10, shrink=0.5)], [Inst(offset=(60, 60, 0))], 'fat')])        # it says 20 x 15 x 5, and is 40 x 30 x 10
res, why = mod.build_model_mesh(fat, target_for(20, 15, 5), None)
assert res is None and 'not the one in this print' in why, ('the triangles decide: a part that is not that size is not shown', why)
print('a wrong reported box does not fool it: ok')

# ---------------------------------------------------------------- 7. reading is given up on rather than made to wait for ever
model, truth = plates_model(2, 3, native=False)
saved = mod.READ_BUDGET_S; mod.READ_BUDGET_S = -1.0
res, why = ask(model, truth[0])
mod.READ_BUDGET_S = saved
assert res is None and 'took more than' in why, why
print('past the time allowed it stops and says so: ok')

# ---------------------------------------------------------------- 8. what is kept with a slice
cap = os.path.join(work, 'captures'); os.makedirs(cap)
mod.CAPTURE_DIR = cap; mod.CAPTURE_META = os.path.join(cap, 'latest.json'); mod.CAPTURE_FILE = os.path.join(cap, 'latest.gcode')
orca._pkg().register_capabilities(); PageCls = orca._registered[0]
page = PageCls.__new__(PageCls); posted = []; page.post = posted.append
page.tab = {'away': False, 'since': 0, 'why': '', 'log': []}


def ask_page(model, key, names, cid, of=None):
    dims, centre, top = union_dims(names, of or model)          # the print's size comes from the project it was sliced from
    orca.host = types.SimpleNamespace(model=lambda: model)
    posted.clear()
    page.on_message({'cmd': 'get_model', 'key': key, 'cid': cid, 'bed': [BED, BED], 'target': target_for(*dims, cx=100, cy=100, top=top)})
    return list(posted)


model, truth = plates_model(6, 4)
out = ask_page(model, 'a', truth[4], '1700000000011')
assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is False, out[0]
kept = mod.load_project('1700000000011')
assert kept and kept['source'] == 'matched' and len(kept['instances']) == len(truth[4]), ('only the print\'s own objects are kept', kept and len(kept['instances']))
size_one = os.path.getsize(os.path.join(cap, '1700000000011.model'))
assert size_one < 4000, size_one
other, _ = plates_model(1, 2)
out = ask_page(other, 'b', truth[4], '1700000000011', of=model)              # another project is open now: the kept objects serve
assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is True and out[0]['parts'] == len(truth[4]), out[0]
print('a plate\'s print keeps just that plate\'s objects (%d bytes), and they serve once another project is open: ok' % size_one)

# a print is sent: the whole project, when it is small enough to read at once; the reason is kept when it is not
def sent(model, cid, shadow=True):
    gfile = os.path.join(cap, cid + '.gcode'); open(gfile, 'w').write('G1 X1\n')
    meta = {'id': cid, 'file': cid + '.gcode', 'name': 'P', 'time': 1.0, 'layers': 3, 'layers_declared': 3, 'sent': []}
    json.dump(meta, open(os.path.join(cap, cid + '.json'), 'w'))
    orca.host = types.SimpleNamespace(model=lambda: model)
    page.get_config = lambda: json.dumps({'prefs': {'shadow': shadow}})
    page.on_message({'cmd': 'save_model', 'id': cid})


model, truth = plates_model(3, 4)
sent(model, '1700000000012')
snap = mod.load_project('1700000000012')
assert snap and snap['source'] == 'sent' and len(snap['instances']) == 12, snap and len(snap['instances'])
assert 'kept 12 instance(s)' in mod._SENT_LOG['line'], mod._SENT_LOG
out = ask_page(other, 'c', truth[1], '1700000000012', of=model)
assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is True and set(out[0]['name'].split(', ')) == set(truth[1]), out[0]
print('a small project is kept whole when the print is sent, and the plate that printed is found in it: ok')

# one part with more triangles than were once read to thin (Matt's "Spool B": one mesh of 1,207,624 triangles in a project of 1.9 million): before, the
# shadow said "too many" and nothing was kept with the slice, so the ghost was gone once another project was opened. Thinning that many takes about
# 0.6 s in OrcaSlicer's Python, so it is read and thinned now, and what was drawn is kept with the slice.
big_v, big_t = sphere(790, 792, r=60.0)                                       # 1,251,360 triangles
assert mod.SIMPLIFY_READ_MAX >= 1_207_624 < len(big_t) <= mod.SIMPLIFY_READ_MAX and len(big_t) > mod.MODEL_MAX_TRIANGLES, len(big_t)
spool = Model([Obj([Vol(Mesh(big_v, big_t))], [Inst(offset=(100, 100, 0))], 'spool'),
               Obj([Vol(Mesh(*box(-10, -10, 0, 10, 10, 5)))], [Inst(offset=(200, 40, 0))], 'coupon')])
saved_budget = mod.READ_BUDGET_S; mod.READ_BUDGET_S = 600.0                  # (the time limit has its own check below: a busy computer must not fail this one)
out = ask_page(spool, 'sp', ['spool'], '1700000000031')
mod.READ_BUDGET_S = saved_budget
assert out[0]['cmd'] == 'model_begin', ('the big part is drawn, thinned', out[0])
assert 0 < out[0]['triangles'] <= mod.MODEL_MAX_TRIANGLES, out[0]['triangles']
assert 'thinned for the shadow: 1,251,360 triangles drawn as' in ' '.join(mod._MATCH_LOG['lines']), mod._MATCH_LOG['lines']
kept = mod.load_project('1700000000031')
assert kept and kept['source'] == 'matched' and [i['name'] for i in kept['instances']] == ['spool'], ('kept with the slice', kept and kept['source'])
assert sum(len(t) // 3 for i in kept['instances'] for _, t in i['parts']) == out[0]['triangles'], 'what is kept is what was drawn (thinned)'
out = ask_page(other, 'sp2', ['spool'], '1700000000031', of=spool)           # another project open now: the kept copy serves
assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is True, out[0]
# thinning stops when the time is up, as the reading does (OrcaSlicer is kept waiting): each pass of it looks at the clock
try:
    mod._simplify(([c for p in big_v[:3000] for c in p], [i for tri in big_t[:3000] for i in tri]), 100, deadline=0.0)
    assert False, 'thinning past its deadline goes on'
except mod.ReadTooLong:
    pass
real_cluster, real_time = mod._cluster, mod.time
jump = [0.0]
class LateClock:                                                              # the clock jumps an hour on at the first thinning pass
    def __getattr__(self, name): return getattr(real_time, name)
    def time(self): return real_time.time() + jump[0]
def no_gain(v, t, lo, cell):                                                  # (a pass that removes nothing, so another is needed)
    jump[0] = 3600.0; return v, t
mod._cluster, mod.time = no_gain, LateClock()
try:
    res, why = mod.build_model_mesh(spool, target_for(*union_dims(['spool'], spool)[0], cx=100, cy=100), [BED, BED])
finally:
    mod._cluster, mod.time = real_cluster, real_time
assert res is None and 'took more than' in why, ('the project\'s own time limit stops the thinning', why)
print('one part of 1.25 million triangles (over the old limit of 1.2 million): thinned, drawn and kept with the slice; thinning stops at the time limit: ok')

big = Model(model.objects() + [Obj([Vol(Mesh(*box(-5, -5, 0, 5, 5, 5), pretend_triangles=300_000))], [Inst(offset=(10, 10, 0))], 'dense')])
reset(); sent(big, '1700000000013')
assert not os.path.exists(os.path.join(cap, '1700000000013.model')), 'a project too big to read at once is not read'
assert READS['vertex'] == 0 and 'not kept' in mod._SENT_LOG['line'] and '250,000' in mod._SENT_LOG['line'], (READS, mod._SENT_LOG)
text = '\n'.join(mod.model_report(model))
assert 'the last time a print was sent' in text and 'not kept' in text, text
print('a project too big to read at once: nothing is read, the reason is in the diagnostics: ok')

reset(); sent(model, '1700000000014', shadow=False)
assert READS['meshes'] == 0 and not os.path.exists(os.path.join(cap, '1700000000014.model')), 'shadow off: the project is not touched'
print('shadow off: the project is not touched: ok')

# ---------------------------------------------------------------- 9. what the UI thread was asked to do is on record
assert 'get_model' in mod._TIMES and mod._TIMES['get_model'][0] >= 3 and 'save_model' in mod._TIMES, mod._TIMES
print('timings are kept for the diagnostics: ok')


# ---------------------------------------------------------------- 10. the problem report: what the plugin knows, for the tab to show
model, truth = plates_model(3, 4)
page.feed = page.camera = None
orca.host = types.SimpleNamespace(model=lambda: model)
dims, _, top = union_dims(truth[0], model)
mod.build_model_mesh(model, target_for(dims[0] + 150, dims[1] + 90, dims[2] + 60, top=top), [BED, BED])
posted.clear(); page.on_message({'cmd': 'report_get'})
rep = [p for p in posted if p['cmd'] == 'report']
assert len(rep) == 1, posted
text = rep[0]['text']
for want in ('python', 'OrcaSlicer:', 'the project open now: 12 object(s), 12 instance(s)', 'the last search for the print\'s model',
             'nothing fits: the closest set is instance(s)', 'sets were tried', 'p1o1', 'running for the tab', 'saved slices', 'get_model'):
    assert want in text, (want, text)
assert 'code' not in text.lower().replace('codes', '').replace('barcode', '') or 'access code' not in text.lower(), 'no access codes'
print('the problem report carries the plugin\'s side of it: ok')
orca.host = types.SimpleNamespace(model=lambda: (_ for _ in ()).throw(RuntimeError('not ready')))
posted.clear(); page.on_message({'cmd': 'report_get'})
assert 'could not be looked at (RuntimeError: not ready)' in [p for p in posted if p['cmd'] == 'report'][0]['text']
print('and it still answers when OrcaSlicer will not give the model: ok')


# ---------------------------------------------------------------- 11. a piece printed apart stretches the shell: the model is looked for without it
# A user's report: the print's shell was 132 x 175 mm because a tower stood at the back-left corner, but the model is 114 x 119.5.
LINE = 0.45
def at(w, d, h, x0, y0, name):                       # an object whose box starts at x0, y0 on the bed
    return Obj([part(w, d, h)], [Inst(offset=(x0 + w / 2, y0 + d / 2, 0))], name)
def alt_of(w, d, h, x0, y0, note='without one separate piece of the shell (35.0 x 35.0 mm at x 39.0..74.0, y 199.0..234.0)'):
    return {'dims': [w - LINE, d - LINE, h], 'center': [x0 + w / 2, y0 + d / 2], 'top': h, 'line': LINE, 'note': note}

proj = Model([at(114, 119.5, 32, 57, 59, 'R18 quick fit'), at(31, 42, 68.7, 386, 107, 'wall H'), at(38, 21, 68.7, 443, 117, 'wall C'), at(44, 12, 1.2, 413, 82, 'label')])
stretched = target_for(132, 175, 32, cx=105, cy=146.5, top=32)         # the shell with the tower: bigger than any model
good = alt_of(114, 119.5, 32, 57, 59)
reset(); res, why = mod.build_model_mesh(proj, stretched, [BED, BED])
assert res is None and 'is not the one in this print' in why, ('no alternatives: nothing fits', why)
res, why = mod.build_model_mesh(proj, stretched, [BED, BED], alts=[good])
assert why is None and not res['approx'] and res['name'] == 'R18 quick fit', (why, res and res['name'])
sx, sy, sz = stats(res)
assert abs(sx[0] - 57) < 0.01 and abs(sx[1] - 171) < 0.01 and abs(sy[0] - 59) < 0.01 and abs(sy[1] - 178.5) < 0.01 and abs(sz[1] - 32) < 0.01, (sx, sy, sz)
log = '\n'.join(mod._MATCH_LOG['lines'])
assert 'fits exactly (taking the shell without one separate piece' in log and 'other sizes tried' in log, log
print('a shell stretched by a piece apart is matched through the shell without it, and the shadow sits at the model: ok')

# the print's own size, when it fits, is never replaced by an alternative
tiny = alt_of(44, 12, 1.2, 413, 82)                                    # would fit the label
res, why = mod.build_model_mesh(proj, target_for(114, 119.5, 32, cx=114, cy=118.75, top=32), [BED, BED], alts=[tiny, good])
assert why is None and res['name'] == 'R18 quick fit' and 'taking the shell' not in '\n'.join(mod._MATCH_LOG['lines']), (why, mod._MATCH_LOG['lines'])
print('alternatives only count when the whole shell fits nothing: ok')

# exact before approximate, whatever the order; nothing fits: still the plain reason, the alternatives listed in the diagnostics
loose = alt_of(118, 124, 32, 55, 57)
res, why = mod.build_model_mesh(proj, stretched, [BED, BED], alts=[loose])
assert why is None and res['approx'] is True and res['name'] == 'R18 quick fit', (why, res)
for order in ([loose, good], [good, loose]):
    res, why = mod.build_model_mesh(proj, stretched, [BED, BED], alts=order)
    assert why is None and res['approx'] is False, (order, why, res)
res, why = mod.build_model_mesh(proj, stretched, [BED, BED], alts=[alt_of(70, 70, 32, 0, 0), alt_of(10, 10, 5, 0, 0)])
assert res is None and 'is not the one in this print' in why and '132' in why, why
log = '\n'.join(mod._MATCH_LOG['lines'])
assert 'nothing fits' in log and 'other sizes tried when the whole shell fits nothing (2)' in log and 'without one separate piece' in log, log
print('exact before approximate; when nothing fits the alternatives are in the diagnostics: ok')

# what the tab sends is checked
assert mod.parse_alts(None) == [] and mod.parse_alts('x') == [] and mod.parse_alts({'a': 1}) == []
assert mod.parse_alts([None, 3, {}, {'dims': [1, 2], 'center': [0, 0], 'top': 1}, {'dims': [1, 2, float('nan')], 'center': [0, 0], 'top': 1},
                       {'dims': [1, 2, 3], 'center': [0, 0, 0], 'top': 1}, {'dims': ['a', 2, 3], 'center': [0, 0], 'top': 1}]) == []
ok = mod.parse_alts([{'dims': [1, 2, 3], 'center': [4, 5], 'top': 3}, {'dims': [1, 2, 3], 'center': [4, 5], 'top': 3, 'line': 0.4, 'note': 'x' * 900}])
assert len(ok) == 2 and ok[0]['line'] == 0.45 and len(ok[1]['note']) == 300 and ok[0]['note'] == '', ok
assert len(mod.parse_alts([good] * 100)) == mod.ALTS_MAX
print('the alternatives the tab sends are checked: ok')

# through the page, with the copy kept for the slice
def ask_alts(model, key, target, alts, cid):
    orca.host = types.SimpleNamespace(model=lambda: model)
    posted.clear()
    page.on_message({'cmd': 'get_model', 'key': key, 'cid': cid, 'bed': [BED, BED], 'target': target, 'alts': alts})
    return list(posted)
out = ask_alts(proj, 'x1', stretched, [], '1700000000021')
assert out[0]['cmd'] == 'model_result' and out[0]['ok'] is False and 'is not the one' in out[0]['reason'], out
out = ask_alts(proj, 'x2', stretched, [good], '1700000000021')
assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is False and out[0]['name'] == 'R18 quick fit' and not out[0]['approx'], out[0]
kept = mod.load_project('1700000000021')
assert kept and len(kept['instances']) == 1 and kept['instances'][0]['name'] == 'R18 quick fit', kept and [i['name'] for i in kept['instances']]
other, _ = plates_model(1, 2)
out = ask_alts(other, 'x3', stretched, [good], '1700000000021')                     # another project is open: the kept copy serves
assert out[0]['cmd'] == 'model_begin' and out[0]['saved'] is True and out[0]['name'] == 'R18 quick fit', out[0]
out = ask_alts(other, 'x4', stretched, [], '1700000000021')                         # without the alternatives the kept copy is not the print either
assert out[0]['cmd'] == 'model_result' and out[0]['ok'] is False, out[0]
out = ask_alts(proj, 'x5', stretched, 'rubbish', '1700000000021')                   # nonsense is ignored, not an error
assert out[0]['cmd'] == 'model_result' and out[0]['ok'] is False and 'is not the one' in out[0]['reason'], out
res, why = mod.model_for('1700000000021', stretched, [BED, BED], lambda: other, [good])
sx, sy, sz = stats(res)
assert why is None and res['saved'] is True and abs(sx[0] - 57) < 0.01 and abs(sx[1] - 171) < 0.01 and abs(sy[1] - 178.5) < 0.01 and abs(sz[1] - 32) < 0.01, (why, sx, sy, sz)
print('through the tab\'s message, and the copy kept with the slice serves it later: ok')

# a box OrcaSlicer reports wrongly sends the search round again: with the alternatives too
liar = Model([Obj([part(20, 30, 10, lie=7.0)], [Inst(offset=(60, 60, 0))], 'liar')])
res, why = mod.build_model_mesh(liar, target_for(60, 80, 10, cx=70, cy=70, top=10), [BED, BED], alts=[alt_of(20, 30, 10, 50, 45)])
sx, sy, sz = stats(res) if res else (0, 0, 0)
assert why is None and res['name'] == 'liar' and abs(sx[0] - 50) < 0.01 and abs(sy[0] - 45) < 0.01, (why, sx, sy)
# a kept copy that fits an alternative only roughly serves, roughly, when the open project is another
mod._NUMPY['np'] = None
pr = mod.Project(proj, None, True); inst = pr.scan('zyx'); pr.realize(inst, range(len(inst)))
mod.save_project('1700000000022', 'zyx', [inst[0]], 'matched')
res, why = mod.model_for('1700000000022', stretched, [BED, BED], lambda: other, [loose])
sx, sy, sz = stats(res) if res else (0, 0, 0)
assert why is None and res['saved'] is True and res['approx'] is True and abs(sx[0] - (55 + 59 - 57)) < 0.01, (why, res and (res['saved'], res['approx']), sx)
res, why = mod.model_for('1700000000022', stretched, [BED, BED], lambda: other, [])
assert res is None, 'without alternatives the kept copy does not fit'
print('the search again for a wrong box, and a rough fit from the kept copy, take the alternatives too: ok')




# ---------------------------------------------------------------- 12. the shadow reaches the print's edges
# The print's walls run through the middle of the lines, so the model reaches half a wall width past them. A model a little bigger or
# smaller than that (compensation, a wall wider than assumed) is stretched so its edges are where the print's are.
def fitted(w, d, h, wall=0.46, bottom=0.0, dims=(40, 40, 10), top=10, extra=None, keys=True):
    m = Model([Obj([part(w, d, h)], [Inst(offset=(300, -40, 0))], 'box')])
    t = {'dims': list(dims), 'center': [90, 90], 'top': top, 'line': 0.42}
    if keys: t.update(wall=wall, bottom=bottom)
    t.update(extra or {})
    return mod.build_model_mesh(m, t, [BED, BED])
def edges(r): return [(round(a, 3), round(b, 3)) for a, b in stats(r)]

res, why = fitted(40.9, 40.9, 10.3)                       # 0.44 wider than the print's edges, 0.3 taller
assert why is None and not res['approx'], why
assert edges(res) == [(69.77, 110.23), (69.77, 110.23), (0.0, 10.0)], edges(res)
res, why = fitted(40.1, 40.2, 9.8)                        # smaller
assert edges(res) == [(69.77, 110.23), (69.77, 110.23), (0.0, 10.0)], edges(res)
assert 'fitted to the print\'s edges' in '\n'.join(mod._MATCH_LOG['lines']) and '0.46 mm wide' in '\n'.join(mod._MATCH_LOG['lines'])
res, why = fitted(40.46, 40.46, 10)                       # already right: nothing moves
assert edges(res) == [(69.77, 110.23), (69.77, 110.23), (0.0, 10.0)], edges(res)
res, why = fitted(40.9, 40.9, 10.3, keys=False)           # a tab that does not say: placed by the middle and the top, as before
assert edges(res) == [(69.55, 110.45), (69.55, 110.45), (-0.3, 10.0)], edges(res)
res, why = fitted(40.9, 40.9, 10.3, wall=None, extra={'wall': None})
assert edges(res) == [(69.55, 110.45), (69.55, 110.45), (-0.3, 10.0)], ('no wall width, no stretching', edges(res))
res, why = fitted(43.0, 43.0, 10)                         # only close in size (loose): placed, not stretched
assert why is None and res['approx'] is True and edges(res) == [(68.5, 111.5), (68.5, 111.5), (0.0, 10.0)], (why, edges(res))
res, why = fitted(40.9, 40.9, 1.9, dims=(40, 40, 1.2), top=1.2)         # a flat part: z differs by more than a tenth, so z is left alone
assert why is None and edges(res)[0] == (69.77, 110.23) and edges(res)[2] == (-0.7, 1.2), edges(res)
res, why = fitted(40.9, 40.9, 10.3, bottom=0.2)           # the lowest line is 0.2 up (a raft's gap): the model's bottom goes there
assert edges(res)[2] == (0.2, 10.0), edges(res)
res, why = fitted(40.42, 40.42, 10, wall=2.0)             # a wall width that would need a stretch no exact fit allows: left alone
assert why is None and not res['approx'] and edges(res) == [(69.79, 110.21), (69.79, 110.21), (0.0, 10.0)], (why, edges(res))
res, why = fitted(43.0, 43.0, 10, wall=2.5)               # close in size only, though the walls say it could be stretched into place: not stretched
assert why is None and res['approx'] is True and edges(res) == [(68.5, 111.5), (68.5, 111.5), (0.0, 10.0)], (why, edges(res))
print('the shadow is stretched to the print\'s edges (a little, and only for an exact fit): ok')

# what the tab sends reaches the fit, for the print itself and for the alternatives
def decoded(msgs):
    begin = [m for m in msgs if m['cmd'] == 'model_begin'][0]
    blob = base64.b64decode(''.join(m['data'] for m in msgs if m['cmd'] == 'model_chunk'))
    xyz = struct.unpack('<%df' % (begin['vertices'] * 3), blob[:begin['vertices'] * 12])
    return [(round(min(xyz[k::3]), 3), round(max(xyz[k::3]), 3)) for k in range(3)]
import struct
one = Model([Obj([part(40.9, 40.9, 10.3)], [Inst(offset=(300, -40, 0))], 'box')])
orca.host = types.SimpleNamespace(model=lambda: one)
posted.clear()
page.on_message({'cmd': 'get_model', 'key': 'f1', 'cid': '', 'bed': [BED, BED], 'target': {'dims': [40, 40, 10], 'center': [90, 90], 'top': 10, 'bottom': 0, 'wall': 0.46, 'line': 0.42}})
assert decoded(posted) == [(69.77, 110.23), (69.77, 110.23), (0.0, 10.0)], decoded(posted)
posted.clear()
page.on_message({'cmd': 'get_model', 'key': 'f2', 'cid': '', 'bed': [BED, BED], 'target': {'dims': [40, 40, 10], 'center': [90, 90], 'top': 10, 'bottom': 'x', 'wall': 'y', 'line': 0.42}})
assert posted and posted[0]['cmd'] == 'model_result' and posted[0]['ok'] is False, 'nonsense is refused, not guessed at'
posted.clear()
tower_target = {'dims': [90, 90, 10], 'center': [110, 110], 'top': 10, 'bottom': 0, 'wall': 0.46, 'line': 0.42}
alt = {'dims': [40, 40, 10], 'center': [90, 90], 'top': 10, 'bottom': 0, 'wall': 0.46, 'line': 0.42, 'note': 'without one separate piece'}
page.on_message({'cmd': 'get_model', 'key': 'f3', 'cid': '', 'bed': [BED, BED], 'target': tower_target, 'alts': [alt]})
assert decoded(posted) == [(69.77, 110.23), (69.77, 110.23), (0.0, 10.0)], ('an alternative carries the wall and the bottom too', decoded(posted))
ok = mod.parse_alts([dict(alt, wall=float('nan'))])
assert ok == [], 'a wall that is not a number is dropped with its alternative'
assert mod.parse_alts([alt])[0]['wall'] == 0.46 and mod.parse_alts([alt])[0]['bottom'] == 0.0
print('the wall width and the bottom travel with the print and with its alternatives: ok')


# nothing open, nothing kept: it says what to do
out = ask_alts(Model([]), 'e1', stretched, [], '1700000000031')
assert out[0]['cmd'] == 'model_result' and 'no project open' in out[0]['reason'] and 'Open the project it was sliced from' in out[0]['reason'], out[0]
print('no project open and none kept: it says what to do: ok')
print('multi plate: all ok')
