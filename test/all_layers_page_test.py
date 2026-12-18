"""All Layers (the button that was "Layer only", the other way round) and the Opacity slider under it. Lit, every layer printed so far is drawn;
out, only the layer being printed. The slider sets how solid the layers under the one being printed are, from 1 (solid, as always) to 0 (not
there); the layer being printed stays solid. Below 1 the layers under it are drawn once into the depth buffer and then in colour, each pixel
blended once, so they look like one see-through part with no bright specks where lines meet. The slider is greyed out with All Layers off,
and its value can be typed in. Browser test; run after `python3 build.py`."""
from io import BytesIO
from PIL import Image
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
A1 = open('bambu.gcode').read().replace('0x0,180x0,180x180,0x180', '0x0,256x0,256x256,0x256')
HOST = """
delete window.showSaveFilePicker;
window.__got = [];
window.orca = { postMessage: (m) => window.__got.push(m), onMessage: () => {} };
"""

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); errs = []; pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(HOST)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    settle = lambda: pg.wait_for_timeout(450)       # (past the 300 ms wait before the settings are saved)
    saved = lambda key: (ev("()=>(window.__got.filter(m => m.cmd === 'save_prefs').pop() || {prefs: {}}).prefs") or {}).get(key)
    ev("()=>PlaybackApp.setPrefs({shadow: false})")
    ev("t=>PlaybackApp.loadText(t,{name:'A1 print.gcode'})", A1); pg.wait_for_timeout(800)
    ev("()=>{ PlaybackApp.seek(PlaybackApp.job.total * 0.6); }"); settle()
    L = lambda: ev("()=>PlaybackApp._layers()")
    ui = lambda: ev("""()=>{ const b = document.getElementById('tLayer'), s = document.getElementById('layersFade'), t = document.getElementById('layersFadeV');
        return { text: b.textContent, lit: b.classList.contains('on'), pressed: b.getAttribute('aria-pressed'), title: b.title, v: +s.value, min: +s.min, max: +s.max,
                 label: t.value, dis: s.disabled, tdis: t.disabled, off: document.getElementById('layersFadeL').classList.contains('off'),
                 name: document.getElementById('layersFadeL').firstChild.textContent.trim(),
                 under: !!(b.nextElementSibling && b.nextElementSibling.id === 'layersFadeL') }; }""")

    # ---- the button: "All Layers", lit to begin with (every layer shown, as before), the slider under it at 1.00
    u = ui()
    assert u['text'] == 'All Layers' and u['lit'] and u['pressed'] == 'true' and 'All the layers' in u['title'], ('named All Layers, lit by default', u)
    assert u['under'] and u['name'] == 'Opacity' and u['min'] == 0 and u['max'] == 1 and u['v'] == 1 and u['label'] == '1.00', ('an Opacity slider under it, at 1', u)
    assert not u['dis'] and not u['tdis'] and not u['off'], ('usable', u)
    s = L()
    assert s['all'] and s['opacity'] == 1 and s['main']['visible'] and s['main']['count'] == s['done'] and not s['main']['glass'], ('at 1: every line, solid, as always', s)
    assert not s['depth']['visible'] and (s['layer'] is None or not s['layer']['visible']), ('nothing extra drawn at 1', s)
    print('All Layers, lit, with its Opacity slider at 1.00: ok')

    # ---- off: only the layer being printed (what "Layer only" did); the slider greyed out
    pg.click('#tLayer'); settle()
    u = ui(); s = L()
    assert not u['lit'] and u['pressed'] == 'false' and 'Only the layer' in u['title'], ('off', u)
    assert u['dis'] and u['tdis'] and u['off'], ('the slider and its value greyed out', u)
    assert saved('layerOnly') is True, 'kept (as the same setting as before)'
    assert not s['main']['visible'] and s['layer']['visible'] and s['layer']['count'] == s['done'] - s['layer']['base'], ('only the layer being printed', s)
    assert 'only the layer being printed' in ev("()=>PlaybackApp.reportText()").split('layers shown: ')[1].split('\n')[0], 'the problem report says so'
    pg.keyboard.press('l'); settle()
    assert ui()['lit'] and saved('layerOnly') is False and L()['main']['visible'], 'L turns it back on'
    ev("()=>PlaybackApp.setPrefs({layerOnly: true})"); settle(); assert not ui()['lit'], 'settings put back: the button follows'
    ev("()=>PlaybackApp.setPrefs({layerOnly: false})"); settle(); assert ui()['lit']
    print('All Layers off shows only the layer being printed, and greys the slider: ok')

    # ---- the slider: the layers under the one being printed see-through, the layer being printed solid
    def setv(v):
        ev("v=>{ const s = document.getElementById('layersFade'); s.value = v; s.dispatchEvent(new Event('input')); }", v); settle()
    setv(0.35)
    s = L()
    assert ui()['label'] == '0.35' and s['opacity'] == 0.35 and saved('layersOpacity') == 0.35, ('0.35, shown and kept', s)
    base = s['layer']['base']
    assert s['main']['visible'] and s['main']['count'] == base and s['main']['glass'] and abs(s['main']['alpha'] - 0.35) < 1e-6, ('the layers below, see-through at 0.35', s)
    assert s['main']['once'], ('each pixel blended once', s)
    assert s['depth']['visible'] and s['depth']['same'] and s['depth']['colour'] is False and s['depth']['order'] < s['main']['order'], ('their depth drawn first', s)
    assert s['layer']['visible'] and not s['layer']['glass'] and s['layer']['count'] == s['done'] - base and base > 0, ('the layer being printed, solid', s)
    setv(0)
    s = L(); assert not s['main']['visible'] and not s['depth']['visible'] and s['layer']['visible'], ('0: only the layer being printed is left', s)
    setv(1)
    s = L(); assert s['main']['visible'] and s['main']['count'] == s['done'] and not s['main']['glass'] and not s['depth']['visible'] and not s['layer']['visible'], ('1: as always', s)
    ev("()=>PlaybackApp.setPrefs({layersOpacity: 7})"); settle(); assert ui()['label'] == '1.00', 'a stored value out of range is kept inside it'
    ev("()=>PlaybackApp.setPrefs({layersOpacity: 'x'})"); settle(); assert ui()['label'] == '1.00' and L()['opacity'] == 1, 'nonsense: solid'
    # off and on again keeps the opacity it had
    setv(0.5); pg.click('#tLayer'); settle(); pg.click('#tLayer'); settle()
    assert L()['opacity'] == 0.5 and abs(L()['main']['alpha'] - 0.5) < 1e-6, 'off and on: the opacity it had'
    assert 'opacity of 0.50' in ev("()=>PlaybackApp.reportText()").split('layers shown: ')[1].split('\n')[0], 'the problem report gives the opacity'
    print('the slider fades the layers under the one being printed, which stays solid: ok')

    # ---- typed in where it is shown
    def typed(text, key='Enter'):
        pg.click('#layersFadeV'); pg.keyboard.type(text); pg.keyboard.press(key); settle()
        return ui()['label']
    assert typed('0.6') == '0.60' and L()['opacity'] == 0.6 and ui()['v'] == 0.6, 'typed 0.6: set, and the slider follows'
    assert typed('40%') == '0.40' and L()['opacity'] == 0.4, '40% is 0.40'
    assert typed('abc') == '0.40', 'not a number: put back'
    assert typed('0.9', 'Escape') == '0.40' and L()['opacity'] == 0.4, 'Escape: left as it was'
    assert typed('l') == '0.40' and ui()['lit'], 'typing in the box is not a shortcut (L: All Layers)'
    print('the value can be typed in: ok')

    # ---- what it looks like: a spot on the outer wall, well under the layer being printed
    ev("()=>{ const m = PlaybackApp.job.bed.model; PlaybackApp.look((m.minX + m.maxX) / 2, m.minY, 3, (m.minX + m.maxX) / 2 + 4, m.minY - 70, 14); }")
    pt = ev("()=>{ const m = PlaybackApp.job.bed.model; return [(m.minX + m.maxX) / 2, m.minY, 2.5]; }")
    x, y = ev("p=>PlaybackApp._project(p)", pt)
    def spot(v, r=20):
        setv(v); pg.wait_for_timeout(300)
        im = Image.open(BytesIO(pg.screenshot(clip={'x': x - r, 'y': y - r, 'width': 2 * r, 'height': 2 * r}))).convert('RGB')
        px = list(im.getdata())
        return [sum(c[i] for c in px) / len(px) for i in range(3)], px
    def far(a, c): return sum((a[i] - c[i]) ** 2 for i in range(3)) ** 0.5
    solid, _ = spot(1); half, px = spot(0.35); gone, _ = spot(0)
    assert far(solid, gone) > 40, ('the wall stands out from what is behind it', solid, gone)
    assert 0.2 * far(solid, gone) < far(half, gone) < 0.6 * far(solid, gone), ('0.35: about a third of the way from the background to the solid wall', solid, half, gone)
    # no bright specks where the lines meet (a pixel blended twice): none much brighter than the see-through wall around it (blended once, the
    # brightest is about 22 over its average; twice, a pixel in a hundred is 40 and more over it)
    lum = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
    specks = sum(1 for c in px if lum(c) > lum(half) + 32)
    assert specks <= 3, ('each pixel blended once: no bright specks', specks, len(px))
    print('the layers below look see-through, evenly: ok')

    # the same in every anti-aliasing mode: those that draw off screen need a stencil there too (and a multisampled one must still show a picture)
    for mode in ('off', 'msaa4', 'ss2', 'still'):
        ev("m=>PlaybackApp.setPrefs({aa: m})", mode); pg.wait_for_timeout(1500)
        sol, _ = spot(1); hf, px = spot(0.35); pg.wait_for_timeout(0)
        n = sum(1 for c in px if lum(c) > lum(hf) + 32)
        assert far(sol, gone) > 40 and 0.2 * far(sol, gone) < far(hf, gone) < 0.6 * far(sol, gone), (mode, 'drawn, and see-through', sol, hf, gone)
        assert n <= 3, (mode, 'no bright specks', n)
    ev("()=>PlaybackApp.setPrefs({aa: 'browser'})")
    print('and in every anti-aliasing mode: ok')

    assert errs == [], errs
    b.close()
print('all layers page: all ok')
