"""Layer only with the model's shadow: the layers already printed are drawn from the printed lines (the shell: outer and overhang walls, top and
bottom surfaces), ghosted or in colour, and the model's own shape is cut away from below the layer; with the old choice the whole model is
shown as before. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import base64, struct
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
GCODE = open('bambu.gcode').read()
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""
CLIP_OFF = -1e6

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1200, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    total = ev("()=>PlaybackApp.job.total")
    past = lambda: ev("()=>PlaybackApp._past()")
    shell_before = lambda: ev("""()=>{                         // the shell segments of the layers before the one being shown, counted from the job itself
        const j = PlaybackApp.job, C = PlaybackCore, want = new Set(C.SHELL_FEATURES.map((n) => C.FEATURES.findIndex((f) => f[0] === n)));
        const k0 = C.moveAt(j, PlaybackApp.time), L = j.layer[k0]; let n = 0, all = 0;
        for (let k = 0; k < j.moves; k++) { if ((j.flags[k] & C.FL_SKIP) || !(j.flags[k] & C.FL_EXTRUDE) || !want.has(j.feat[k])) continue; all++; if (j.layer[k] < L) n++; }
        return { n, all, layer: L, start: !!(j.layers[L] && j.layers[L].start) }; }""")

    # ---- off by default: the shadow is off, and nothing is drawn
    assert past()['wanted'] is False and ev("()=>PlaybackApp._past().look") == 'ghost', 'the default look is the ghost, and it is not used without Layer only and the shadow'
    ev("()=>PlaybackApp.setPrefs({layerOnly: true})"); assert past()['wanted'] is False, 'Layer only alone: nothing below the layer'
    ev("()=>PlaybackApp.setPrefs({layerOnly: false, shadow: true})"); assert past()['wanted'] is False, 'the shadow alone: the usual shadow, no lines'

    # ---- both on: the printed layers are lines, revealed as far as the layer shown
    ev("()=>PlaybackApp.setPrefs({layerOnly: true, shadow: true})")
    shown = []
    for f in (0.0, 0.2, 0.45, 0.7, 0.95, 1.0):
        ev("t=>PlaybackApp.seek(t)", total * f); pg.wait_for_timeout(150)
        want, got = shell_before(), past()
        assert got['wanted'] and got['total'] == want['all'], ('the shell is counted from the job', got, want)
        assert got['shown'] == (0 if want['start'] else want['n']) and got['count'] == got['shown'], ('revealed up to the layer shown', f, got, want)
        assert got['visible'] == (got['shown'] > 0), ('hidden when there is nothing under the layer', got)
        shown.append(got['shown'])
    assert shown == sorted(shown) and shown[0] == 0 and shown[-1] > shown[2] > 0, ('more is shown as the print goes on', shown)
    print('shell lines under the layer shown, at 6 places in the print:', shown, 'of', got['total'])

    # ---- the two looks: faded into the background, or in the colours of the view
    ev("t=>PlaybackApp.seek(t)", total * 0.6); pg.wait_for_timeout(200)
    ev("()=>PlaybackApp.setPrefs({pastLook: 'ghost'})"); pg.wait_for_timeout(100); g = past()
    ev("()=>PlaybackApp.setPrefs({pastLook: 'colour'})"); pg.wait_for_timeout(100); c = past()
    assert g['built'] and c['built'] and g['shown'] == c['shown'] > 0 and g['visible'] and c['visible'], (g, c)
    assert g['c0'] != c['c0'], ('the ghost differs from the colours of the view', g['c0'], c['c0'])
    bg = ev("()=>{ const h = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim().replace('#',''); const v = parseInt(h.substring(0,6),16); return [(v>>16&255)/255, (v>>8&255)/255, (v&255)/255]; }")
    dist = lambda a: sum((x - y) ** 2 for x, y in zip(a, bg)) ** 0.5
    assert dist(g['c0']) < dist(c['c0']) or dist(g['c0']) < 0.5, ('the ghost lies nearer the background than the colours do', g['c0'], c['c0'], bg)
    first = ev("()=>{ const C = PlaybackCore, j = PlaybackApp.job; for (let k = 0; k < j.moves; k++) if ((j.flags[k] & C.FL_EXTRUDE) && C.SHELL_FEATURES.indexOf(C.FEATURES[j.feat[k]][0]) >= 0) return C.FEATURES[j.feat[k]][1]; return null; }")
    h = first.lstrip('#'); h = ''.join(ch * 2 for ch in h) if len(h) == 3 else h
    want_c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    assert all(abs(x - y) < 0.01 for x, y in zip(c['c0'], want_c)), ('in colour: the line type colour of the first shell line', c['c0'], want_c, first)
    # the choice in the options, by hand: each look is built for it
    sel = lambda v: ev("v=>{ const e = document.getElementById('pastSel'); e.value = v; e.dispatchEvent(new Event('change')); }", v)
    sel('ghost'); pg.wait_for_timeout(150); gs = past(); sel('colour'); pg.wait_for_timeout(150); cs = past()
    assert gs['look'] == 'ghost' and cs['look'] == 'colour' and gs['c0'] != cs['c0'] and cs['c0'] == c['c0'] and gs['c0'] == g['c0'], ('the select rebuilds the lines', gs, cs)
    # the colour of the view changed: the lines follow
    ev("()=>{ const e = document.getElementById('colorSel'); e.value = 'speed'; e.dispatchEvent(new Event('change')); }"); pg.wait_for_timeout(200)
    c2 = past(); assert c2['c0'] != c['c0'] and c2['shown'] == c['shown'], ('lines in colour follow the colour mode', c['c0'], c2['c0'])
    ev("()=>{ const e = document.getElementById('colorSel'); e.value = 'feature'; e.dispatchEvent(new Event('change')); }"); pg.wait_for_timeout(200)
    # the theme changed: the ghost fades into the new background
    ev("()=>PlaybackApp.setPrefs({pastLook: 'ghost'})"); g1 = past()['c0']
    ev("()=>{ document.documentElement.style.setProperty('--bg', '#f4f4f0'); PlaybackApp._applyTheme(); }"); pg.wait_for_timeout(200); g2 = past()['c0']
    assert g1 != g2 and sum(g2) > sum(g1), ('a light background lightens the ghost', g1, g2)
    ev("()=>{ document.documentElement.style.removeProperty('--bg'); PlaybackApp._applyTheme(); }"); pg.wait_for_timeout(200)

    # ---- thin lines, and lines of one width: the same shell, revealed the same way
    for lines in ('thin', 'uniform', 'fat'):
        ev("l=>PlaybackApp.setPrefs({lines: l, pastLook: 'ghost'})", lines); pg.wait_for_timeout(500); ev("t=>PlaybackApp.seek(t)", total * 0.6); pg.wait_for_timeout(200)
        q = past(); assert q['built'] and q['visible'] and q['shown'] > 0 and q['count'] == q['shown'], (lines, q)
    ev("()=>PlaybackApp.setPrefs({pastLook: 'ghost'})")

    # ---- the old look: the model's own shape below the layer, no lines
    ev("()=>PlaybackApp.setPrefs({pastLook: 'mesh'})"); pg.wait_for_timeout(100)
    m = past(); assert m['wanted'] is False and m['visible'] is False and m['shown'] == 0, m
    ev("()=>PlaybackApp.setPrefs({pastLook: 'nonsense'})"); assert ev("()=>PlaybackApp._past().look") == 'ghost', 'an unknown look is the ghost'
    ev("()=>PlaybackApp.setPrefs({pastLook: 'ghost'})")

    # ---- the model's shape is cut away below the layer when lines stand for it (a box as the model)
    key = ev("()=>PlaybackApp._shadow().key"); assert key, 'the model was asked for'
    j = ev("()=>({ x0: PlaybackApp.job.bed.model.minX, x1: PlaybackApp.job.bed.model.maxX, y0: PlaybackApp.job.bed.model.minY, y1: PlaybackApp.job.bed.model.maxY, z1: PlaybackApp.job.bed.model.maxZ })")
    V = [(x, y, z) for z in (0, j['z1']) for y in (j['y0'], j['y1']) for x in (j['x0'], j['x1'])]
    T = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    raw = b''.join(struct.pack('<3f', *v) for v in V) + b''.join(struct.pack('<3I', *t) for t in T)
    ev("m=>{ PlaybackApp.onHostMessage({cmd:'model_begin', key:m.key, chunks:1, vertices:8, triangles:12}); PlaybackApp.onHostMessage({cmd:'model_chunk', key:m.key, i:0, data:m.data}); PlaybackApp.onHostMessage({cmd:'model_end', key:m.key}); }",
       {'key': key, 'data': base64.b64encode(raw).decode()}); pg.wait_for_timeout(400)
    assert ev("()=>PlaybackApp._shadow().built") is True, ev("()=>PlaybackApp._shadow()")
    z = lambda: ev("()=>{ const j = PlaybackApp.job, k = PlaybackCore.moveAt(j, PlaybackApp.time); return j.layers[j.layer[k]].z; }")
    clip = lambda: ev("()=>PlaybackApp._shadow().clipZ")
    ev("t=>PlaybackApp.seek(t)", total * 0.6); pg.wait_for_timeout(200)
    assert abs(clip() - (z() - 0.001)) < 1e-6, ('lines stand for the printed part: the model is cut at the layer', clip(), z())
    ev("()=>PlaybackApp.setPrefs({pastLook: 'colour'})"); pg.wait_for_timeout(100)
    assert abs(clip() - (z() - 0.001)) < 1e-6, 'the same in colour'
    ev("()=>PlaybackApp.setPrefs({pastLook: 'mesh'})"); pg.wait_for_timeout(100)
    assert clip() == CLIP_OFF, ('the old look: the whole model', clip())
    ev("()=>PlaybackApp.setPrefs({pastLook: 'ghost', layerOnly: false})"); pg.wait_for_timeout(100)
    assert abs(clip() - (z() - 0.001)) < 1e-6 and past()['wanted'] is False, 'without Layer only: as always, the model above the layer and every line below'
    # a print with no shell lines in it keeps the whole model (nothing would stand for it)
    ev("()=>PlaybackApp.setPrefs({layerOnly: true})"); pg.wait_for_timeout(100)
    assert abs(clip() - (z() - 0.001)) < 1e-6
    ev("()=>{ PlaybackApp._noShell(true); }"); pg.wait_for_timeout(100)
    assert past()['wanted'] is False and clip() == CLIP_OFF, ('no shell: the whole model, as before', past(), clip())
    ev("()=>{ PlaybackApp._noShell(false); }")

    # ---- the choice is in the options, kept with the others, and in the problem report
    ev("()=>PlaybackApp.setPrefs({pastLook: 'colour'})")
    assert ev("()=>document.getElementById('pastSel').value") == 'colour'
    ev("()=>{ const e = document.getElementById('pastSel'); e.value = 'mesh'; e.dispatchEvent(new Event('change')); }")
    pg.wait_for_function("()=>window.__got.some(m=>m.cmd==='save_prefs' && m.prefs.pastLook==='mesh')", timeout=5000)
    assert 'the model' in ev("()=>PlaybackApp.reportText()").split('printed layers with All Layers off')[1].split('\n')[0], 'the problem report says which look'
    assert not errs, errs
    print('printed-lines ghost page: all ok')
    b.close()
