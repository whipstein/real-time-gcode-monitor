"""The buttons at the right of the view, in three small boxes that fold away from their headings: Camera (Iso, Top, Front, Cam, Mine, Fit), Mouse (L<->R) and Model (Color,
Travel, All Layers, the camera's Free/Follow/Fixed drop-down, Ghost); the top bar keeps only Export and Options. The Ghost button shows and hides the ghost of the
model (the shadow), the same as the option in Options, and the two always agree; it is lit while the ghost is on and greyed out when
there is no model to show; the Opacity slider under it sets the ghost's opacity (1 solid, 0 not there). The printer card sits to the left of
the boxes. Browser test; run after `python3 build.py`."""
import base64, struct
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
A1 = open('bambu.gcode').read().replace('0x0,180x0,180x180,0x180', '0x0,256x0,256x256,0x256')

# a box for the fake OrcaSlicer to send back when the tab asks for the model (or, with window.__noModel, a "none found")
V = [(x, y, z) for z in (0.0, 10.0) for y in (80.0, 120.0) for x in (80.0, 120.0)]
T = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
BOX = base64.b64encode(b''.join(struct.pack('<3f', *v) for v in V) + b''.join(struct.pack('<3I', *t) for t in T)).decode()
HOST = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = []; window.__noModel = false;
const say = (m) => setTimeout(() => window.__handlers.forEach(h => h(m)), 5);
window.orca = { postMessage: (m) => { window.__got.push(m);
  if (m.cmd !== 'get_model') return;
  if (window.__noModel) { say({ cmd: 'model_result', key: m.key, ok: false, reason: 'No model in this plate file.' }); return; }
  say({ cmd: 'model_begin', key: m.key, chunks: 1, vertices: 8, triangles: 12, name: 'part' });
  say({ cmd: 'model_chunk', key: m.key, i: 0, data: '%s' }); say({ cmd: 'model_end', key: m.key }); },
  onMessage: (cb) => window.__handlers.push(cb) };
""" % BOX
GROUPS = {'gCamera': ['vIso', 'vTop', 'vFront', 'vCam', 'vMine', 'vFit'], 'gMouse': ['vMouse'],
          'gModel': ['colorSel', 'tTravel', 'tLayer', 'camMode', 'vGhost']}


def open_page(b, init):
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); errs = []; pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(init)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    return pg, errs


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
    pg, errs = open_page(b, HOST)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    settle = lambda: pg.wait_for_timeout(450)       # (past the 300 ms wait before the settings are saved)
    ev("()=>PlaybackApp.setPrefs({shadow: false})")
    ev("t=>PlaybackApp.loadText(t,{name:'A1 print.gcode'})", A1); pg.wait_for_timeout(800)

    # ---- the three boxes
    got = ev("()=>Object.fromEntries([...document.getElementById('viewbtns').children].map(g => [g.id, [...g.querySelectorAll('.vbody button, .vbody select')].map(e => e.id)]))")
    assert got == GROUPS, ('the buttons are in their three boxes, in order', got)
    heads = ev("()=>[...document.querySelectorAll('#viewbtns .vgrp > .vh')].map(e => e.textContent)")
    assert ev("()=>document.querySelector('#gModelB #ghostFade').type") == 'range', 'the Opacity slider is in the Model box'
    assert heads == ['Camera', 'Mouse', 'Model'], heads
    in_top = ev("ids=>ids.filter(id => document.getElementById('top').contains(document.getElementById(id)))", sum(GROUPS.values(), []))
    assert in_top == [], ('none of them is left in the top bar', in_top)
    assert ev("()=>['expBtn','optBtn'].every(id => document.getElementById('top').contains(document.getElementById(id)))"), 'Export and Options stay in the top bar'
    rects = ev("""()=>{ const R = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
        const st = R(document.getElementById('stage'));
        return { stage: st, groups: [...document.querySelectorAll('#viewbtns .vgrp')].map(g => ({ box: R(g), border: getComputedStyle(g).borderTopWidth,
                 kids: [...g.querySelectorAll('.vbody button, .vbody select')].map(R) })) }; }""")
    st, gs = rects['stage'], rects['groups']
    for g in gs:
        x0, y0, x1, y1 = g['box']
        assert g['border'] != '0px', ('each box has a border', g)
        assert st[0] <= x0 and x1 <= st[2] and st[1] <= y0 and y1 <= st[3], ('inside the view', g['box'], st)
        for k in g['kids']:
            assert x0 <= k[0] + 0.5 and k[2] <= x1 + 0.5 and y0 <= k[1] + 0.5 and k[3] <= y1 + 0.5 and k[2] - k[0] > 20, ('each button inside its box', k, g['box'])
    for a, c in zip(gs, gs[1:]):
        assert c['box'][1] >= a['box'][3] + 2, ('the boxes are stacked with a gap, top to bottom', a['box'], c['box'])
    assert abs(gs[0]['box'][2] - gs[1]['box'][2]) < 1 and abs(gs[1]['box'][2] - gs[2]['box'][2]) < 1, 'lined up at the right'
    cam = gs[0]['kids']
    assert abs(cam[0][1] - cam[1][1]) < 1 and cam[1][0] > cam[0][2], ('the camera buttons in two columns: Iso and Top side by side', cam[:2])
    print('three boxes: Camera, Mouse and Model, with the top bar\'s buttons moved over: ok')

    # ---- each box folds away with a click on its heading, and opens again; remembered
    box = lambda id: ev("""id=>{ const g = document.getElementById(id), h = document.getElementById(id + 'H'), b = document.getElementById(id + 'B'), r = g.getBoundingClientRect();
        return { closed: g.classList.contains('closed'), exp: h.getAttribute('aria-expanded'), body: b.offsetParent !== null, h: r.height, head: h.offsetParent !== null,
                 title: h.title, saved: !!((window.__got.filter(m => m.cmd === 'save_prefs').pop() || {prefs: {}}).prefs.boxClosed || {})[id] }; }""", id)
    tall = ev("()=>document.getElementById('viewbtns').getBoundingClientRect().height")
    for gid in ('gCamera', 'gMouse', 'gModel'):
        o = box(gid); assert not o['closed'] and o['exp'] == 'true' and o['body'] and 'Fold' in o['title'], (gid, 'open to begin with', o)
        pg.click('#' + gid + 'H'); settle()
        c = box(gid)
        assert c['closed'] and c['exp'] == 'false' and not c['body'] and c['head'] and c['h'] < o['h'] - 10 and c['saved'] and 'Open' in c['title'], (gid, 'folded: only its heading is left', c)
        pg.click('#' + gid + 'H'); settle()
        o2 = box(gid); assert not o2['closed'] and o2['body'] and abs(o2['h'] - o['h']) < 1 and not o2['saved'], (gid, 'opened again as it was', o2)
    pg.click('#gCameraH'); pg.click('#gModelH'); settle()
    assert ev("()=>document.getElementById('viewbtns').getBoundingClientRect().height") < tall - 150, 'folded boxes take less room'
    assert ev("()=>document.getElementById('vIso').offsetParent") is None, 'a folded box\'s buttons are out of the way'
    ev("()=>PlaybackApp.setPrefs({boxClosed: {gMouse: true}})"); settle()
    assert [box(g)['closed'] for g in ('gCamera', 'gMouse', 'gModel')] == [False, True, False], 'settings put back (an import, the next start): the boxes follow'
    ev("()=>PlaybackApp.setPrefs({boxClosed: {}})"); settle()
    print('each box folds away and opens again from its heading, and is remembered: ok')

    # ---- the printer card sits to the left of the boxes, never over them
    ev("()=>{ document.getElementById('prn').hidden = false; }")
    for w in (1300, 1000, 820):
        pg.set_viewport_size({'width': w, 'height': 800}); pg.wait_for_timeout(250)
        r = ev("()=>{ const a = document.getElementById('prn').getBoundingClientRect(), v = document.getElementById('viewbtns').getBoundingClientRect(), h = document.getElementById('hud').getBoundingClientRect(); return [a.left, a.right, v.left, h.right]; }")
        assert r[1] <= r[2] - 4, (w, 'the printer card ends left of the boxes', r)
        assert r[0] >= r[3] - 1 or w < 820, (w, 'and right of the info box', r)
    pg.set_viewport_size({'width': 1300, 'height': 800}); ev("()=>{ document.getElementById('prn').hidden = true; }"); settle()
    print('the printer card sits beside the boxes, not over them: ok')

    # ---- the moved buttons still work where they are now
    lit = lambda id: ev("id=>document.getElementById(id).classList.contains('on')", id)
    before = lit('tTravel'); pg.click('#tTravel'); settle(); assert lit('tTravel') != before, 'Travel'
    pg.click('#tTravel'); settle(); assert lit('tTravel') == before
    before = lit('tLayer'); pg.click('#tLayer'); settle(); assert lit('tLayer') != before, 'All Layers'
    pg.click('#tLayer'); settle()
    # Follow and Fixed: one drop-down, Free (neither, the default), Follow or Fixed; kept as the two settings they always were
    cam = lambda: ev("()=>{ const s = document.getElementById('camMode'), p = (window.__got.filter(m => m.cmd === 'save_prefs').pop() || {prefs: {}}).prefs;"
                     " return { v: s.value, opts: [...s.options].map(o => o.value + ':' + o.text), follow: !!p.follow, fixed: !!p.fixed, title: s.title }; }")
    c = cam(); assert c['v'] == 'free' and c['opts'] == ['free:Free', 'follow:Follow', 'fixed:Fixed'], ('Free to begin with; three choices', c)
    assert ev("()=>document.getElementById('camMode').tagName") == 'SELECT' and ev("()=>!document.getElementById('tFollow') && !document.getElementById('tFixed')"), 'a drop-down, not two buttons'
    pg.select_option('#camMode', 'fixed'); settle(); c = cam(); assert c['v'] == 'fixed' and c['fixed'] and not c['follow'] and 'still' in c['title'], ('Fixed', c)
    pg.select_option('#camMode', 'follow'); settle(); c = cam(); assert c['v'] == 'follow' and c['follow'] and not c['fixed'] and 'nozzle' in c['title'], ('Follow: Fixed goes', c)
    pg.select_option('#camMode', 'free'); settle(); c = cam(); assert c['v'] == 'free' and not c['follow'] and not c['fixed'], ('Free: neither', c)
    pg.click('#vTop'); pg.keyboard.press('x'); settle(); c = cam(); assert c['v'] == 'fixed' and c['fixed'], ('X: Fixed', c)
    pg.keyboard.press('f'); settle(); c = cam(); assert c['v'] == 'follow' and c['follow'] and not c['fixed'], ('F: Follow', c)
    pg.keyboard.press('f'); settle(); c = cam(); assert c['v'] == 'free' and not c['follow'], ('F again: Free', c)
    ev("()=>PlaybackApp.setPrefs({fixed: true, follow: false})"); settle(); assert cam()['v'] == 'fixed', 'settings put back: the drop-down follows'
    ev("()=>PlaybackApp.setPrefs({fixed: false})"); settle(); assert cam()['v'] == 'free'
    pg.select_option('#colorSel', 'speed'); settle()
    assert ev("()=>window.__got.filter(m => m.cmd === 'save_prefs').pop().prefs.color") == 'speed', 'Color'
    pg.select_option('#colorSel', 'feature'); settle()
    print('Color, Travel, All Layers and the Free/Follow/Fixed drop-down work from the box: ok')

    # ---- Ghost
    state = lambda: ev("""()=>{ const g = document.getElementById('vGhost'), s = PlaybackApp._shadow();
        return { lit: g.classList.contains('on'), pressed: g.getAttribute('aria-pressed'), chk: document.getElementById('shadowChk').checked, dis: g.disabled,
                 pref: !!((window.__got.filter(m => m.cmd === 'save_prefs').pop() || {prefs: {}}).prefs.shadow),
                 built: s.built, shown: s.shown, title: g.title, asks: window.__got.filter(m => m.cmd === 'get_model').length }; }""")
    assert ev("()=>document.getElementById('vGhost').textContent") == 'Ghost'
    s = state()
    assert not s['dis'] and not s['lit'] and s['pressed'] == 'false' and not s['chk'] and not s['shown'], ('off, and usable: not asked for yet', s)
    assert 'hidden' in s['title'], s['title']
    pg.click('#vGhost'); settle()
    s = state()
    assert s['lit'] and s['pressed'] == 'true' and s['chk'] and s['pref'], ('on: lit, the option in Options ticked, and kept', s)
    assert s['asks'] >= 1 and s['built'] and s['shown'], ('turning it on asks for the model and draws the ghost', s)
    # the Opacity slider: usable while the ghost is shown; 0.22 (the opacity the ghost always had) to begin with; 1 solid, 0 not there
    fade = lambda: ev("()=>({ dis: document.getElementById('ghostFade').disabled, v: +document.getElementById('ghostFade').value, min: +document.getElementById('ghostFade').min, max: +document.getElementById('ghostFade').max, label: document.getElementById('ghostFadeV').value, tdis: document.getElementById('ghostFadeV').disabled, name: document.getElementById('ghostFadeL').firstChild.textContent.trim(), alpha: PlaybackApp._shadow().alpha })")
    f = fade(); assert not f['dis'] and f['v'] == 0.22 and f['label'] == '0.22' and abs(f['alpha'] - 0.22) < 1e-6, ('the slider at its default', f)
    assert f['name'] == 'Opacity' and f['min'] == 0 and f['max'] == 1, ('named Opacity, from 0 to 1', f)
    setv = lambda v: (ev("v=>{ const s = document.getElementById('ghostFade'); s.value = v; s.dispatchEvent(new Event('input')); }", v), settle())
    setv(0.6); f = fade(); assert f['label'] == '0.60' and abs(f['alpha'] - 0.60) < 1e-6, ('0.6: the ghost at an opacity of 0.6, more solid', f)
    assert ev("()=>window.__got.filter(m => m.cmd === 'save_prefs').pop().prefs.ghostOpacity") == 0.6, 'kept'
    setv(1); f = fade(); assert f['label'] == '1.00' and abs(f['alpha'] - 1) < 1e-6, ('1: solid', f)
    setv(0); f = fade(); assert f['label'] == '0.00' and abs(f['alpha']) < 1e-6, ('0: not there at all', f)
    ev("()=>PlaybackApp.setPrefs({ghostOpacity: 3})"); settle()
    assert fade()['label'] == '1.00', 'a stored value out of range is kept inside it'
    ev("()=>PlaybackApp.setPrefs({ghostOpacity: undefined, ghostFade: 40})"); settle()
    f = fade(); assert f['label'] == '0.60' and abs(f['alpha'] - 0.6) < 1e-6, ('a setting from build 101 (40 % see-through) is read as an opacity of 0.6', f)
    # the value can be typed in where it is shown: Enter sets it, Escape leaves it, 45% is 0.45, out of range is brought inside, not a number is undone
    def typed(text, key='Enter'):
        pg.click('#ghostFadeV'); pg.keyboard.type(text); pg.keyboard.press(key); settle()      # (a click selects what is there: typing replaces it)
        return fade()
    setv(0.3)
    f = typed('0.5'); assert f['label'] == '0.50' and abs(f['alpha'] - 0.5) < 1e-6 and f['v'] == 0.5, ('typed 0.5: set, and the slider follows', f)
    assert ev("()=>window.__got.filter(m => m.cmd === 'save_prefs').pop().prefs.ghostOpacity") == 0.5, 'a typed value is kept'
    assert ev("()=>document.activeElement.id") != 'ghostFadeV', 'Enter leaves the box'
    f = typed('45%'); assert f['label'] == '0.45' and abs(f['alpha'] - 0.45) < 1e-6, ('45% is 0.45', f)
    f = typed('.8'); assert f['label'] == '0.80' and abs(f['alpha'] - 0.8) < 1e-6, ('.8', f)
    f = typed('7'); assert f['label'] == '1.00' and abs(f['alpha'] - 1) < 1e-6, ('above 1: solid', f)
    f = typed('-2'); assert f['label'] == '0.00' and abs(f['alpha']) < 1e-6, ('below 0: not there', f)
    setv(0.6)
    f = typed('abc'); assert f['label'] == '0.60' and abs(f['alpha'] - 0.6) < 1e-6, ('not a number: put back as it was', f)
    f = typed('0.1', 'Escape'); assert f['label'] == '0.60' and abs(f['alpha'] - 0.6) < 1e-6, ('Escape: left as it was', f)
    f = typed('0,35'); assert f['label'] == '0.35' and abs(f['alpha'] - 0.35) < 1e-6, ('a decimal comma', f)
    follow = ev("()=>document.getElementById('camMode').value")
    typed('f'); assert ev("()=>document.getElementById('camMode').value") == follow, 'typing in the box is not a shortcut (F: Follow)'
    pg.click('#ghostFadeV'); pg.keyboard.type('9'); pg.click('#vTop'); settle()
    assert fade()['label'] == '1.00', 'clicking away sets what was typed too'
    setv(0.45)
    print('the Opacity slider sets the opacity of the ghost: ok')
    assert 'shown' in s['title'], s['title']
    pg.click('#vGhost'); settle()
    s = state()
    assert not s['lit'] and s['pressed'] == 'false' and not s['chk'] and not s['pref'] and not s['shown'], ('off again: hidden and unticked', s)
    assert ev("()=>document.getElementById('ghostFade').disabled") and ev("()=>document.getElementById('ghostFadeL').classList.contains('off')"), 'the ghost off: the slider greyed out'
    assert ev("()=>document.getElementById('ghostFadeV').disabled"), 'and the typed value with it'
    ev("()=>{ const c = document.getElementById('shadowChk'); c.checked = true; c.onchange(); }"); settle()
    s = state(); assert s['lit'] and s['shown'], ('ticked in Options: the button lights and the ghost is back', s)
    ev("()=>{ const c = document.getElementById('shadowChk'); c.checked = false; c.onchange(); }"); settle()
    s = state(); assert not s['lit'] and not s['shown'], ('unticked in Options: the button goes out', s)
    ev("()=>PlaybackApp.setPrefs({shadow: true})"); settle()
    s = state(); assert s['lit'] and s['chk'], ('settings put back (a printer switch, an import): the button follows', s)
    pg.click('#vTop'); settle(); assert ev("()=>PlaybackApp._viewLit()") == ['vTop']
    pg.click('#vGhost'); settle(); assert ev("()=>PlaybackApp._viewLit()") == ['vTop'], 'it is not a view: the view is untouched'
    print('the Ghost button shows and hides the ghost, and agrees with Options: ok')

    # ---- no model for the print: greyed out, says why, and Options looks again
    ev("()=>{ window.__noModel = true; }")
    ev("t=>PlaybackApp.loadText(t,{name:'Plate file.gcode'})", A1.replace('G90', 'G90 ', 1).replace('0x0,256x0', '0x0,255x0')); pg.wait_for_timeout(800)
    s = state(); assert not s['dis'], ('a new print, the ghost off: not known yet, so usable', s)
    pg.click('#vGhost'); settle()
    s = state()
    assert s['dis'] and not s['lit'] and s['pressed'] == 'false' and not s['shown'], ('no model found: greyed out, not lit', s)
    assert 'No model to show' in s['title'] and 'No model in this plate file' in s['title'] and 'Options' in s['title'], s['title']
    assert fade()['dis'], 'no model: the slider is greyed out too'
    assert s['chk'], ('the option stays as it was set', s)
    pg.click('#vGhost', force=True); settle(); assert state()['asks'] == s['asks'], 'a greyed-out button does nothing'
    ev("()=>{ window.__noModel = false; const c = document.getElementById('shadowChk'); c.checked = false; c.onchange(); c.checked = true; c.onchange(); }"); settle()
    s = state(); assert not s['dis'] and s['lit'] and s['shown'], ('off and on in Options looks again; found: usable and lit', s)
    ev("()=>{ window.__noModel = true; }")
    ev("t=>PlaybackApp.loadText(t,{name:'Another.gcode'})", A1.replace('G90', 'G90  ', 1).replace('0x0,256x0', '0x0,254x0')); pg.wait_for_timeout(900)
    s = state(); assert s['dis'] and not s['lit'], ('the ghost on, a print with no model: greyed out at once', s)
    ev("()=>{ window.__noModel = false; }")
    ev("t=>PlaybackApp.loadText(t,{name:'A1 print.gcode'})", A1); pg.wait_for_timeout(900)
    s = state(); assert not s['dis'] and s['lit'] and s['shown'], ('the next print with a model: usable again', s)
    f = fade(); assert not f['dis'] and f['v'] == 0.45 and abs(f['alpha'] - 0.45) < 1e-6, ('a new print\'s ghost is drawn as it was set', f)
    print('no model: the Ghost button is greyed out and says why: ok')
    assert errs == [], errs
    pg.close()

    # ---- the page outside OrcaSlicer (no plugin, so no model ever)
    pg, errs = open_page(b, "delete window.showSaveFilePicker;")
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("t=>PlaybackApp.loadText(t,{name:'A1 print.gcode'})", A1); pg.wait_for_timeout(800)
    g = ev("()=>({ dis: document.getElementById('vGhost').disabled, title: document.getElementById('vGhost').title })")
    assert g['dis'] and 'plugin' in g['title'], ('not in OrcaSlicer: greyed out, and says why', g)
    print('outside OrcaSlicer: greyed out: ok')

    # ---- a short window: the legend (bottom right) stops under the boxes and scrolls, it does not run into them
    ev("()=>PlaybackApp.setPrefs({color: 'feature'})"); pg.wait_for_timeout(300)
    for h in (800, 520, 460):
        pg.set_viewport_size({'width': 1000, 'height': h}); pg.wait_for_timeout(400)
        r = ev("""()=>{ const a = document.getElementById('viewbtns').getBoundingClientRect(), l = document.getElementById('legend'), lr = l.getBoundingClientRect();
                       return { boxes: a.bottom, left: a.left, legend: lr.top, lright: lr.right, rows: l.querySelectorAll('.row').length, scrolls: l.scrollHeight > l.clientHeight + 1 }; }""")
        # under the boxes, or beside them (to their left) when there is no room under them
        assert r['rows'] >= 3 and (r['legend'] >= r['boxes'] + 4 or r['lright'] <= r['left'] - 4), ('the legend clear of the boxes', h, r)
        if h == 460: assert r['lright'] <= r['left'] - 4, ('no room under the boxes: beside them', r)
        if h == 800: assert not r['scrolls'], ('tall enough: the whole legend shows', r)
    print('a short window: the legend stays clear of the boxes: ok')
    assert errs == [], errs
    b.close()
print('side buttons page: all ok')
