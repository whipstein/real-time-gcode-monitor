"""Anti-aliasing in the page: the Options dropdown switches how the 3D view is smoothed, on the fly. Every mode draws the same picture (same
colours, bed grid intact), the supersampled modes really smooth the edges the browser's own multisampling leaves hard, 'refined when
still' sharpens in steps and then stops (and not at all while the view changes or the tab is away), a saved picture is never left half
refined, and the choice, the caption and the soften choice (off, by line width, by visible thickness) are kept. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import io, json, math, time
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
BAMBU = open('bambu.gcode').read()
INIT = """
window.orca = {postMessage: d => window.__toPy(JSON.stringify(d)), onMessage: () => {}};
window.__focus = true; document.hasFocus = () => window.__focus;
"""

# one long thin line at an angle and a gentle arc of short moves: isolated, so its edge can be measured
FIL, H, W = 1.75, 0.2, 0.42
epm = H * (W - H * (1 - math.pi / 4)) / (math.pi * (FIL / 2) ** 2)
g = ['G90', 'M83', ';LAYER_CHANGE', ';Z:0.2', ';HEIGHT:0.2', 'G1 Z0.2 F600', ';TYPE:Outer wall', 'G0 X20 Y20 F12000']
x, y = 20, 20
for nx, ny in ((48, 32),):
    g.append('G1 X%.3f Y%.3f E%.6f F3000' % (nx, ny, math.hypot(nx - x, ny - y) * epm)); x, y = nx, ny
g.append('G0 X20 Y50 F12000'); x, y = 20, 50
for i in range(1, 90):
    a = i / 89 * 1.2; nx, ny = 20 + 30 * math.sin(a), 50 + 12 - 12 * math.cos(a)
    g.append('G1 X%.3f Y%.3f E%.6f F3000' % (nx, ny, math.hypot(nx - x, ny - y) * epm)); x, y = nx, ny
LINE = '\n'.join(g)

MODES = ['browser', 'off', 'msaa4', 'ss2', 'still']


def boundary_blend(img):
    """Of the pixels along the edge of the orange line, the share that are neither line nor background: a smooth edge has many."""
    a = np.array(img.convert('RGB')).astype(float)[320:1100, 700:1600]
    sat = a.max(axis=2) - a.min(axis=2)               # the line is saturated orange; the grid and the background are grey
    fg, bg = sat > 120, sat < 25

    def dil(m):
        o = m.copy(); o[1:, :] |= m[:-1, :]; o[:-1, :] |= m[1:, :]; o[:, 1:] |= m[:, :-1]; o[:, :-1] |= m[:, 1:]; return o
    zone = dil(fg) & dil(bg)
    inter = zone & ~fg & ~bg
    return 100.0 * inter.sum() / max(1, zone.sum()), int(fg.sum())


def detail(img, box):
    """High-frequency energy of the luminance (what flickers and beats against the pixel grid) inside a box."""
    a = np.array(img.convert('L')).astype(float)[box[1]:box[3], box[0]:box[2]]
    lap = 4 * a[1:-1, 1:-1] - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:]
    return float(np.sqrt((lap ** 2).mean()))


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    ctx = b.new_context(viewport={'width': 900, 'height': 700}, device_scale_factor=2)
    pg = ctx.new_page(); pg.on('pageerror', lambda e: errs.append(str(e)))
    sent = []; pg.expose_function('__toPy', lambda s: sent.append(json.loads(s)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(400)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    aa = lambda: ev("()=>PlaybackApp._aa()")

    def settle(limit=150):
        t0 = time.time()
        while time.time() - t0 < limit:
            a = aa()
            if a['step'] >= a['refine']: return a
            pg.wait_for_timeout(150)
        raise AssertionError(('refinement did not finish', aa()))

    def shot():
        pg.wait_for_timeout(250)
        return Image.open(io.BytesIO(pg.screenshot())).convert('RGB')

    def choose(mode):                                  # what picking it in the (closed) panel does, without the panel covering the picture
        ev("m=>{const s=document.getElementById('aaSel'); s.value=m; s.dispatchEvent(new Event('change', {bubbles:true}))}", mode)

    def choose_soft(mode):                             # the soften dropdown, without the panel covering the picture
        ev("m=>{const s=document.getElementById('softSel'); s.value=m; s.dispatchEvent(new Event('change', {bubbles:true}))}", mode)

    def pick(mode):
        choose(mode); pg.wait_for_timeout(300)
        return settle()

    # ---- the dropdown: five choices, 'Browser default' first, and a caption that says what the screen gives
    ev("t=>PlaybackApp.loadText(t,{name:'b'})", BAMBU); pg.wait_for_timeout(600)
    ev("()=>{PlaybackApp.setPrefs({head:false,gantry:false}); PlaybackApp.seek(1e9)}"); pg.wait_for_timeout(300)
    opts = ev("()=>[...document.getElementById('aaSel').options].map(o=>o.value)")
    assert opts == MODES, opts
    a0 = aa()
    assert a0['mode'] == 'browser' and ev("()=>document.getElementById('aaSel').value") == 'browser', a0
    assert a0['webgl2'] is True and a0['samples'] >= 0 and a0['attrAA'] is True, a0
    assert str(a0['samples']) + '× multisampling' in a0['note'] or 'no multisampling' in a0['note'], a0['note']
    notes = {}
    for m in MODES:
        a = pick(m); notes[m] = a['note']
        assert a['mode'] == m and a['shown'] == m, (m, a)
        assert ev("()=>document.getElementById('aaSel').value") == m
    assert len(set(notes.values())) == len(MODES), ('each mode explains itself', notes)
    assert 'Supersample' in notes['browser'] or 'look the same' in notes['browser'], notes['browser']
    print('dropdown: five choices, switches live, the caption explains each: ok')

    # ---- memory: what a mode does not need is given back
    for m, want in (('browser', (0, False)), ('off', (1, False)), ('msaa4', (1, False)), ('ss2', (1, False))):
        a = pick(m)
        assert (a['targets'], a['acc']) == want, (m, a['targets'], a['acc'])
    a = pick('still')
    assert a['targets'] == 2 and a['acc'] is True and a['step'] == a['refine'], a
    a = pick('browser')
    assert a['targets'] == 0 and a['acc'] is False, a
    print('mode changes free the targets the new mode does not use: ok')

    # ---- every mode draws the same picture: same colours, the bed grid still there (a 16-bit depth buffer would eat it)
    imgs = {}
    for m in MODES:
        pick(m); imgs[m] = shot()
    base = np.array(imgs['browser']).astype(float)
    for m in MODES[1:]:
        cur = np.array(imgs[m]).astype(float)
        assert abs(cur.mean() - base.mean()) < 0.6, (m, 'overall colour', cur.mean(), base.mean())
        diff = np.abs(cur - base).max(axis=2)
        assert (diff > 40).mean() < 0.02, (m, 'share of pixels that differ a lot', (diff > 40).mean())
    box = (700, 500, 1700, 1300)
    g_browser = detail(imgs['browser'], box)
    for m in MODES[1:]:
        assert detail(imgs[m], box) > 0.45 * g_browser, (m, 'grid and detail kept', detail(imgs[m], box), g_browser)
    print('all five modes give the same picture (colour, bed grid, model): ok')

    # ---- supersampling smooths what the browser's multisampling leaves hard
    ev("t=>PlaybackApp.loadText(t,{name:'line.gcode',when:'x'})", LINE); pg.wait_for_timeout(700)
    ev("()=>{PlaybackApp.setPrefs({head:false,gantry:false}); PlaybackApp.seek(1e9)}"); pg.wait_for_timeout(300)
    piv = ev("()=>PlaybackApp._cam().pivot"); cx, cy = 34, 38
    ev("v=>PlaybackApp.look(v[0],v[1],v[2],v[3],v[4],v[5])", [cx - piv[0], cy - piv[1], 0 - piv[2], cx - piv[0], cy - piv[1] - 0.001, 140 - piv[2]])
    blend = {}
    for m in MODES:
        pick(m); blend[m] = boundary_blend(shot())
    print('  edge pixels that are in between (%):', {m: round(v[0]) for m, v in blend.items()})
    assert all(v[1] > 1500 for v in blend.values()), ('the line is in view in every mode', blend)
    assert blend['ss2'][0] >= blend['off'][0] + 10, ('supersampling smooths more than none', blend)
    assert blend['ss2'][0] >= blend['browser'][0] + 5, ('and more than the browser does', blend)
    assert blend['still'][0] >= blend['browser'][0] + 5, ('a refined picture is smoother than the browser\'s', blend)
    assert blend['still'][0] >= blend['ss2'][0] - 6, ('and as smooth as plain supersampling', blend)
    assert blend['off'][0] <= blend['browser'][0] + 2, ('off is never smoother than the browser default', blend)
    print('supersampling smooths the edges the browser leaves hard: ok')

    # ---- 'refined when still': cheap while anything changes, sharpens in steps once still, then stops
    pick('still')
    a = settle(); d_done = a['draws']
    pg.wait_for_timeout(900)
    assert aa()['draws'] == d_done and aa()['step'] == a['refine'], ('finished: nothing more is drawn', d_done, aa())
    print('still: refinement finishes (%d steps) and then nothing is drawn: ok' % a['refine'])
    ev("v=>PlaybackApp.look(v[0],v[1],v[2],v[3],v[4],v[5])", [cx - piv[0], cy - piv[1], 0 - piv[2], cx - piv[0] + 3, cy - piv[1] - 0.001, 150 - piv[2]])
    pg.wait_for_timeout(60)
    assert aa()['step'] < aa()['refine'], ('a change starts again from the cheap picture', aa())
    settle()
    # while the view keeps changing (a change every 90 ms: more often than the pause that must pass before it refines, but with idle
    # frames in between) the refinement never gets a turn
    r0 = aa()['refines']
    ev("""v=>{ window.__wig = setInterval(() => { const k = (window.__k = (window.__k || 0) + 1) % 2; PlaybackApp.look(v[0],v[1],v[2],v[3] + k * 0.5,v[4],v[5]); }, 90); }""",
       [cx - piv[0], cy - piv[1], 0 - piv[2], cx - piv[0], cy - piv[1] - 0.001, 150 - piv[2]])
    pg.wait_for_timeout(1500)
    ev("()=>clearInterval(window.__wig)")
    assert aa()['refines'] == r0, ('no refinement while the view keeps changing', r0, aa()['refines'])
    settle()
    assert aa()['refines'] > r0
    print('still: no refinement while the view changes, it resumes when it stops: ok')

    # ---- away: no refinement runs while the tab is out of view; back in view, it finishes
    ev("v=>PlaybackApp.look(v[0],v[1],v[2],v[3],v[4],v[5])", [cx - piv[0], cy - piv[1], 0 - piv[2], cx - piv[0] + 6, cy - piv[1] - 0.001, 150 - piv[2]])
    pg.wait_for_timeout(40)
    ev("()=>{PlaybackApp._focusLeaves(true); PlaybackApp._leaveGrace(0)}")          # (the wait before a lost focus counts as leaving is tested in playstop_page_test.py)
    ev("()=>{window.__focus=false; window.dispatchEvent(new Event('blur'))}"); pg.wait_for_timeout(200)
    assert ev("()=>PlaybackApp.away") is True
    s0, d0 = aa()['step'], aa()['draws']; pg.wait_for_timeout(900)
    assert (aa()['step'], aa()['draws']) == (s0, d0), ('nothing is drawn while away', s0, d0, aa())
    ev("()=>{window.__focus=true}"); pg.mouse.move(400, 400); pg.mouse.move(430, 420)
    settle()
    print('away: the refinement stops, and finishes when the tab is back: ok')

    # ---- a saved picture is never left half refined; every mode can be exported
    for m in MODES:
        pick(m)
        ev("q=>PlaybackApp._draw(q)", 2)
        a = aa()
        assert a['step'] >= a['refine'], (m, 'a saved picture is complete at once', a)
        blob = ev("""async () => { const b = await PlaybackApp._capture('render', 'png', '1'); return [b.size, b.type]; }""")
        assert blob[0] > 2000 and blob[1] == 'image/png', (m, blob)
    pick('still'); ev("()=>PlaybackApp._draw(1)")
    assert aa()['scale'] == 2, ('an exported frame is supersampled in still mode', aa())
    print('saved pictures are complete, exports work in every mode: ok')

    # ---- the choice is kept: the page's storage, the plugin's, a bad value, and what the plugin sends back
    assert ev("()=>[...document.getElementById('softSel').options].map(o=>o.value)") == ['off', 'width', 'view']
    sent.clear(); pick('ss2'); choose_soft('view'); pg.wait_for_timeout(700)
    saved = [m for m in sent if m.get('cmd') == 'save_prefs']
    assert saved and saved[-1]['prefs']['aa'] == 'ss2' and saved[-1]['prefs']['softenMode'] == 'view' and saved[-1]['prefs']['soften'] is True, saved[-1:]
    stored = ev("()=>Object.keys(localStorage).filter(k => /prefs$/.test(k)).map(k => JSON.parse(localStorage.getItem(k)))")
    assert stored and stored[0]['aa'] == 'ss2' and stored[0]['softenMode'] == 'view', stored
    pg.reload(); pg.wait_for_timeout(500)
    a = aa()
    assert a['mode'] == 'ss2' and a['softenMode'] == 'view' and a['soften'] == 2, a
    assert ev("()=>document.getElementById('aaSel').value") == 'ss2' and ev("()=>document.getElementById('softSel').value") == 'view'
    ev("()=>PlaybackApp.setPrefs({aa:'bogus'})"); assert aa()['mode'] == 'browser', 'a value that is not a mode means the browser default'
    ev("()=>PlaybackApp.onHostMessage({cmd:'status', prefs:{aa:'msaa4', softenMode:'off', soften:false}})"); pg.wait_for_timeout(200)
    a = aa(); assert a['mode'] == 'msaa4' and a['softenMode'] == 'off' and ev("()=>document.getElementById('softSel').value") == 'off', a
    # build 31 saved only an on-off switch: 'on' carries over as the line-width softening
    ev("()=>PlaybackApp.onHostMessage({cmd:'status', prefs:{soften:true, softenMode:'off'}})"); pg.wait_for_timeout(200)
    a = aa(); assert a['softenMode'] == 'width' and a['soften'] == 1 and ev("()=>document.getElementById('softSel').value") == 'width', a
    ev("()=>PlaybackApp.onHostMessage({cmd:'status', prefs:{softenMode:'sideways', soften:false}})"); pg.wait_for_timeout(200)
    assert aa()['softenMode'] == 'off', 'a value that is not a mode means off'
    print('the choices are saved with the other options, restored on reload, an old on-off switch carries over, a bad value is harmless: ok')

    # ---- soften fine detail: thin lines far away get steady shading; close up nothing changes
    ev("t=>PlaybackApp.loadText(t,{name:'b'})", BAMBU); pg.wait_for_timeout(600)
    ev("()=>{PlaybackApp.setPrefs({aa:'off', softenMode:'off', soften:false, head:false, gantry:false}); PlaybackApp.seek(1e9)}"); pg.wait_for_timeout(300)
    c = ev("()=>PlaybackApp._cam()"); pv = c['pivot']

    def view(dist):
        ev("v=>PlaybackApp.look(v[0],v[1],v[2],v[3],v[4],v[5])", [-pv[0] + 125, -pv[1] + 125, -pv[2] + 5, -pv[0] + 125, -pv[1] + 125 - dist * 0.35, -pv[2] + 5 + dist * 0.94])
        pg.wait_for_timeout(600)

    def soften(mode):
        choose_soft(mode); pg.wait_for_timeout(500)
        return shot()
    view(330); far_off = soften('off'); far_width = soften('width'); far_view = soften('view')
    ps = aa()['pixelScale']; assert ps > 0 and aa()['soften'] == 2 and aa()['softenMode'] == 'view', aa()
    arr = np.array(far_off).astype(float); sat = arr.max(axis=2) - arr.min(axis=2)
    sat[:170, :] = 0; sat[1230:, :] = 0; sat[:, 1500:] = 0; sat[:770, :520] = 0         # not the toolbar, the timeline, the buttons or the readout
    ys, xs = np.nonzero(sat > 100)
    box = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
    assert box[2] - box[0] > 100 and box[3] - box[1] > 100, ('the model is in view', box)
    e0, e1, e2 = detail(far_off, box), detail(far_width, box), detail(far_view, box)
    print('  detail energy of the model, far: off %.1f, by width %.1f, by visible thickness %.1f' % (e0, e1, e2))
    assert e1 < 0.85 * e0, ('softening by width calms thin lines', e0, e1)
    assert e2 <= e1 * 1.03, ('softening by visible thickness calms them at least as much', e1, e2)
    view(60); near_off = soften('off')
    for m in ('width', 'view'):
        near_on = soften(m)
        d = np.abs(np.array(near_on).astype(float) - np.array(near_off).astype(float)).max(axis=2)
        assert (d > 24).mean() < 0.003, ('close up, softening by %s changes nothing' % m, (d > 24).mean())
    print('soften: thin lines calmer far away, close-ups untouched: ok')

    # ---- the layer lines of a wall: a pixel or so apart when zoomed out, they beat against the pixel grid. Only the visible thickness sees them
    R, N = 40.0, 120
    wall = ['G90', 'M83']
    for Ln in range(250):
        z = H * (Ln + 1)
        wall += [';LAYER_CHANGE', ';Z:%.2f' % z, ';HEIGHT:0.2', 'G1 Z%.2f F600' % z, ';TYPE:Outer wall', 'G0 X%.3f Y%.3f F12000' % (60 + R, 60)]
        px, py = 60 + R, 60
        for i in range(1, N + 1):
            ang = 2 * math.pi * i / N; nx, ny = 60 + R * math.cos(ang), 60 + R * math.sin(ang)
            wall.append('G1 X%.3f Y%.3f E%.6f F3000' % (nx, ny, math.hypot(nx - px, ny - py) * epm)); px, py = nx, ny
    ev("t=>PlaybackApp.loadText(t,{name:'wall.gcode',when:'x'})", '\n'.join(wall)); pg.wait_for_timeout(1500)
    ev("()=>{PlaybackApp.setPrefs({aa:'off', softenMode:'off', soften:false, head:false, gantry:false}); PlaybackApp.seek(1e9)}"); pg.wait_for_timeout(500)
    pv = ev("()=>PlaybackApp._cam().pivot")

    def wall_view(k):                                      # k = 1: about 6 device pixels per mm of wall height, the scale of the zoomed-out pictures
        ev("v=>PlaybackApp.look(v[0],v[1],v[2],v[3],v[4],v[5])", [60 - pv[0], 100 - pv[1], 25 - pv[2], 60 - pv[0], 100 - pv[1] - 190 * k, 25 - pv[2] + 130 * k]); pg.wait_for_timeout(700)
    wall_view(1)
    pxmm = 2 * abs(ev("()=>PlaybackApp._project([60,20,0])")[1] - ev("()=>PlaybackApp._project([60,20,10])")[1]) / 10
    assert 5 < pxmm < 8, ('the wall is shown at the scale where its layer lines are a pixel or so', pxmm)
    wimg = {m: soften(m) for m in ('off', 'width', 'view')}
    arr = np.array(wimg['off']).astype(float); sat = arr.max(axis=2) - arr.min(axis=2)
    sat[:170] = 0; sat[1250:] = 0; sat[:, 1500:] = 0
    low = sat.copy(); low[:800] = 0; lx = np.nonzero(low > 100)[1]; cx = int((lx.min() + lx.max()) // 2)          # the wall's middle, from its lower part (the info box is up at the left)
    sat[:, :600] = 0; ys = np.nonzero(sat > 100)[0]; y0 = int(ys.min()) + 250                                  # and a place 250 px below its top edge, clear of the info box (10px and 260px wide, 2 pixels to the px)
    wbox = (cx - 120, y0, cx + 120, y0 + 100)
    w0, w1, w2 = (detail(wimg[m], wbox) for m in ('off', 'width', 'view'))
    print('  layer-line energy of the wall: off %.1f, by width %.1f, by visible thickness %.1f' % (w0, w1, w2))
    assert w2 < 0.5 * w0 and w2 < 0.6 * w1, ('softening by visible thickness calms the layer lines of a wall; by width it hardly does', w0, w1, w2)
    wall_view(0.2); w_off = soften('off'); w_view = soften('view')               # close up the layer lines are 5 px or more and are left alone
    d = np.abs(np.array(w_view).astype(float) - np.array(w_off).astype(float)).max(axis=2)
    assert (d > 24).mean() < 0.003, ('close up, the layer lines stay', (d > 24).mean())
    print('soften by visible thickness calms the layer lines of a wall, and leaves them in a close-up: ok')

    # ---- the report says what is in use, and the panel still fits the window
    ev("()=>PlaybackApp.setPrefs({aa:'still', softenMode:'view', soften:true})"); settle(); pg.click('#optBtn'); pg.wait_for_timeout(150)
    assert pg.is_visible('#aaSel') and pg.is_visible('#softSel') and pg.is_visible('#aaNote')
    r = pg.eval_on_selector('#optPanel', 'e=>{const r=e.getBoundingClientRect(), s=document.getElementById("stage").getBoundingClientRect(); return {top:r.top, bottom:r.bottom, stageBottom:s.bottom, scroll:e.scrollHeight>e.clientHeight+1, overflowY:getComputedStyle(e).overflowY}}')
    assert r['bottom'] <= r['stageBottom'] + 1 or (r['scroll'] and r['overflowY'] in ('auto', 'scroll')), ('the options panel is taller than the view and cannot scroll', r)
    pg.click('#optBtn'); pg.wait_for_timeout(100)
    ev("()=>PlaybackApp.openReport()"); pg.wait_for_timeout(4600)
    line = [l for l in ev("()=>document.getElementById('repText').value").split('\n') if l.startswith('anti-aliasing:')]
    assert len(line) == 1 and 'still; soften view' in line[0] and 'WebGL 2' in line[0] and 'refine 8/8' in line[0] and 'half float' in line[0], line
    print('the problem report names the mode, the screen\'s samples and the refinement: ok')
    assert not errs, errs
    b.close()
print('anti-aliasing page test: ok')
