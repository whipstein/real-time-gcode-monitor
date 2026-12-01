"""The large timer (time passed or time left), "My view" (the camera saved with the preferences, framing any print the same way, used to open
prints in place of the isometric view when chosen) and the camera picture (the print is moved over, by panning, just far enough not to be under
it, and back when the picture goes). Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import math
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
import re
BAMBU = open('bambu.gcode').read()
def moved(g, k, dx):                                   # the same print, bigger by k in X and Y and set over to the right (no overlap with the original: a new print, not a re-slice)
    def line(m):
        t = re.sub(r'\bX(-?\d+(?:\.\d+)?)', lambda a: 'X%.3f' % (float(a.group(1)) * k + dx), m.group(0))
        t = re.sub(r'\bY(-?\d+(?:\.\d+)?)', lambda a: 'Y%.3f' % (float(a.group(1)) * k), t)
        return re.sub(r'\b([IJ])(-?\d+(?:\.\d+)?)', lambda a: a.group(1) + '%.3f' % (float(a.group(2)) * k), t)          # arcs: the centre offsets too
    return re.sub(r'(?m)^G[0123]\b[^;\n]*', line, g)
MARLIN = moved(BAMBU, 1.4, 150)
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""

def ft(s):
    s = int(s); h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f'{h}:{m:02d}:{sec:02d}' if h else f'{m}:{sec:02d}'
def fl(s):
    s = round(s); h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return (f'{h}h ' if h else '') + (f'{m}m ' if h or m else '') + f'{sec}s'
unit = lambda v: [x / math.sqrt(sum(y * y for y in v)) for x in v]
near = lambda a, b, tol=1e-3: all(abs(x - y) < tol for x, y in zip(a, b))
cut = lambda a, b: max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    text = lambda i: ev("i=>document.getElementById(i).textContent", i)
    saved = lambda: [m['prefs'] for m in ev("()=>window.__got") if m.get('cmd') == 'save_prefs']
    def kept(act):                                      # does something, waits for the preferences to be sent on (they are sent a moment after a change), -> the last one sent
        n = len(saved()); act(); pg.wait_for_function("n=>window.__got.filter(m=>m.cmd==='save_prefs').length > n", arg=n, timeout=5000); return saved()[-1]
    load = lambda g, name='x.gcode', meta=None: (ev("a=>PlaybackApp.loadText(a[0], Object.assign({name:a[1]}, a[2]||{}))", [g, name, meta]), pg.wait_for_timeout(800))
    load(BAMBU, 'Cyl test.gcode')
    total = ev("()=>PlaybackApp.job.total")
    cam = lambda: ev("()=>PlaybackApp._cam()")
    view = lambda: ev("()=>PlaybackApp._view()")

    # ================= the large timer
    ev("t=>PlaybackApp.seek(t)", total * 0.4); pg.wait_for_timeout(200)
    t = ev("()=>PlaybackApp.time")
    assert text('hTime') == ft(t) and text('hOf') == '/' and text('hTotal') == ft(total) and text('hRemainLbl') == 'Remaining' and text('hRemain') == fl(total - t), ('time passed by default', text('hTime'), ft(t))
    sp = kept(lambda: ev("()=>document.getElementById('hTimer').click()")); pg.wait_for_timeout(150)
    t = ev("()=>PlaybackApp.time")
    assert text('hTime') == ft(total - t) and text('hOf') == 'left of' and text('hTotal') == ft(total) and text('hRemainLbl') == 'Elapsed' and text('hRemain') == fl(t), ('time left after a click', text('hTime'), ft(total - t))
    assert ev("()=>document.getElementById('timeShowSel').value") == 'remaining' and sp['timeShow'] == 'remaining', 'the option follows the click and is kept'
    ev("t=>PlaybackApp.seek(t)", 0); pg.wait_for_timeout(150); assert text('hTime') == ft(total), ('all of it left at the start', text('hTime'))
    ev("t=>PlaybackApp.seek(t)", total); pg.wait_for_timeout(150); assert text('hTime') == '0:00', ('none left at the end', text('hTime'))
    ev("()=>{ const e = document.getElementById('timeShowSel'); e.value = 'elapsed'; e.dispatchEvent(new Event('change')); }"); ev("t=>PlaybackApp.seek(t)", total * 0.4); pg.wait_for_timeout(150)
    t = ev("()=>PlaybackApp.time"); assert text('hTime') == ft(t) and text('hOf') == '/' and text('hRemainLbl') == 'Remaining', 'back to the time passed by the options'
    assert 'time passed' in ev("()=>PlaybackApp.reportText()"), 'the problem report says which'
    print('large timer: time passed or time left, by click or option, the row below shows the other one')

    # ================= my view
    v = view(); assert v['saved'] is None and v['start'] == 'iso', v
    assert ev("()=>document.getElementById('viewSel').disabled") is True and ev("()=>document.getElementById('viewClear').disabled") is True, 'nothing to choose before a view is saved'
    cc = cam(); tc = [cc['pos'][i] + cc['dir'][i] * cc['dist'] for i in range(3)]
    ev("a=>PlaybackApp.look(...a)", [tc[0] + 4, tc[1] - 3, tc[2]] + [tc[0] - 30, tc[1] + 60, tc[2] + 40]); pg.wait_for_timeout(100)          # (somewhere that is not the isometric frame)
    c0 = cam(); assert not near(c0['pos'], cc['pos'], 1e-3), 'the camera was moved away from the isometric frame'
    ev("()=>document.getElementById('vMine').click()"); pg.wait_for_timeout(150)
    assert near(cam()['pos'], c0['pos'], 1e-6) and 'No saved view' in text('toast'), ('Mine without a view only says so', text('toast'))
    m = ev("()=>PlaybackApp.job.bed.model"); size = max(m['maxX'] - m['minX'], m['maxY'] - m['minY'], m['maxZ'] - m['minZ'], 20); d0 = size * 1.7 + 18
    centre = [(m['minX'] + m['maxX']) / 2, (m['minY'] + m['maxY']) / 2, (m['minZ'] + m['maxZ']) / 2]
    off, dirv = [3.0, -2.0, 5.0], [40.0, 70.0, 55.0]
    tgt = [centre[i] + off[i] for i in range(3)]
    ev("a=>PlaybackApp.look(...a)", tgt + [tgt[i] + dirv[i] for i in range(3)])
    sp = kept(lambda: ev("()=>PlaybackApp._viewSave()")); pg.wait_for_timeout(150)
    sv = view()['saved']; assert sv and near(sv['dir'], unit(dirv), 1e-4), ('the direction was kept', sv)
    assert abs(sv['k'] - math.sqrt(sum(x * x for x in dirv)) / d0) < 1e-3 and near(sv['off'], [o / size for o in off], 1e-3), ('the distance and the target, in print sizes', sv, d0, size)
    assert view()['start'] == 'custom' and sp['view']['k'] == sv['k'] and sp['viewDefault'] == 'custom', 'the first view saved becomes the one prints open in, and is kept'
    assert 'Options' in text('toast'), 'and the toast says so'
    print('my view saved:', sv)

    # another print opens in it, framed the same way (in print sizes)
    def expect_custom(target=True):          # (a print just loaded is framed before the bed has slid to where the nozzle is: only the direction and the distance are exact then)
        mm = ev("()=>PlaybackApp.job.bed.model"); sz = max(mm['maxX'] - mm['minX'], mm['maxY'] - mm['minY'], mm['maxZ'] - mm['minZ'], 20)
        ce = [(mm['minX'] + mm['maxX']) / 2, (mm['minY'] + mm['maxY']) / 2, (mm['minZ'] + mm['maxZ']) / 2]
        c = cam(); d = [-x for x in c['dir']]                                         # from the target toward the camera
        assert near(d, sv['dir'], 2e-3), ('looks from the saved direction', d, sv['dir'])
        assert abs(c['dist'] - sv['k'] * (sz * 1.7 + 18)) < 0.05, ('at the saved distance for this print', c['dist'], sv['k'] * (sz * 1.7 + 18))
        tb = [c['posBed'][i] + c['dir'][i] * c['dist'] for i in range(3)]
        if target: assert near(tb, [ce[i] + sv['off'][i] * sz for i in range(3)], 0.05), ('the target lies where it did against the print', tb, ce, sz)
    load(MARLIN, 'Other print.gcode'); m2 = ev("()=>PlaybackApp.job.bed.model"); assert m2['minX'] > m['maxX'] and m2['maxY'] - m2['minY'] > 1.3 * (m['maxY'] - m['minY']), ('another print: set apart and bigger', m, m2)
    expect_custom(False)
    ev("()=>{ document.getElementById('vIso').click(); }"); pg.wait_for_timeout(150)
    assert near([-x for x in cam()['dir']], unit([-0.6, -1, 0.75]), 2e-3), 'Iso is still the isometric view'
    ev("()=>document.getElementById('vFit').click()"); pg.wait_for_timeout(150); expect_custom()        # Fit frames the print in the view that is chosen to open prints in
    ev("()=>document.getElementById('vTop').click()"); pg.wait_for_timeout(100)
    ev("()=>document.getElementById('vMine').click()"); pg.wait_for_timeout(150); expect_custom()
    print('another print opens in it, Fit and Mine return to it, Iso stays isometric')

    # a re-slice that keeps the view keeps it
    ev("a=>PlaybackApp.look(...a)", [0, 0, 0, 0, -100, 50]); keep = cam()['pos']
    load(MARLIN, 'Other print.gcode', {'keepView': True}); assert near(cam()['pos'], keep, 1e-4), 'keepView: the camera is left alone'

    # the choice: isometric for new prints, the saved view still there
    sp = kept(lambda: ev("()=>{ const e = document.getElementById('viewSel'); e.value = 'iso'; e.dispatchEvent(new Event('change')); }"))
    assert view()['start'] == 'iso' and view()['saved'] and sp['viewDefault'] == 'iso', 'iso chosen: the view stays saved'
    load(BAMBU, 'Cyl test.gcode'); assert near([-x for x in cam()['dir']], unit([-0.6, -1, 0.75]), 2e-3), 'a new print opens isometric'
    ev("()=>document.getElementById('vMine').click()"); pg.wait_for_timeout(150); expect_custom()
    ev("()=>{ const e = document.getElementById('viewSel'); e.value = 'custom'; e.dispatchEvent(new Event('change')); }"); assert view()['start'] == 'custom'

    # forget it
    sp = kept(lambda: ev("()=>document.getElementById('viewClear').click()")); pg.wait_for_timeout(100)
    assert view()['saved'] is None and view()['start'] == 'iso' and sp['view'] == {} and sp['viewDefault'] == 'iso', 'forgotten, and prints open isometric'
    # damaged values are not used
    for bad in ({'dir': [0, 0, 0], 'k': 1, 'off': [0, 0, 0]}, {'dir': [1, 'a', 0], 'k': 1, 'off': [0, 0, 0]}, {'dir': [1, 0, 0], 'k': -2, 'off': [0, 0, 0]}, {'dir': [1, 0, 0], 'k': 1}, {'dir': [1, 0, 0], 'k': 1, 'off': [0, 'a', 0]}, {'dir': [1, 0, 0], 'k': 1, 'off': [0, 0]}, {'dir': [1, 0], 'k': 1, 'off': [0, 0, 0]}, {'dir': [1, 0, 0], 'k': 'far', 'off': [0, 0, 0]}, 'x', None):
        ev("v=>PlaybackApp.setPrefs({view: v, viewDefault: 'custom'})", bad)
        assert view()['saved'] is None and view()['start'] == 'iso', ('a damaged view is not used', bad)
    ev("()=>PlaybackApp.setPrefs({view: {}, viewDefault: 'iso'})")
    print('my view: chosen, kept, forgotten, damaged values ignored')

    # ================= the camera picture
    load(BAMBU, 'Cyl test.gcode'); ev("()=>document.getElementById('vIso').click()"); pg.wait_for_timeout(150)          # (the same print again keeps the camera: back to the whole print in view)
    c = cam(); tg = [c['pos'][i] + c['dir'][i] * c['dist'] for i in range(3)]           # a little further back: the print does not fill the view (it could not be moved clear of anything then)
    ev("a=>PlaybackApp.look(...a)", tg + [tg[i] - c['dir'][i] * c['dist'] * 2.4 for i in range(3)]); pg.wait_for_timeout(150)
    ev("()=>{ PlaybackApp.live.settings = { host: '10.0.0.5', has_code: true, serial: 'X' }; }")
    sizes = ev("()=>{ const r = document.getElementById('gl').getBoundingClientRect(); return [r.width, r.height]; }")
    box = view()['box']; bw = box[2] - box[0]
    assert bw > 40, ('the print is on screen', box)
    c_before = cam(); sv_before = None
    # the picture lands on the middle of the print
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    ev("p=>PlaybackApp.setPrefs({pip: p})", {'x': cx - 120, 'y': cy - 40, 'w': 240})
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(300)
    assert ev("()=>PlaybackApp.live.settings && !document.getElementById('pip').hidden") is True, 'the camera picture is up'
    v = view(); pr = v['pip']; bx = v['box']; room = [pr[0] - 14 + 1, pr[1] - 14 + 1, pr[2] + 14 - 1, pr[3] + 14 - 1]
    assert cut(bx, room) == 0, ('the print is clear of the picture', bx, pr)
    assert any(abs(x) > 1e-6 for x in v['shift']), ('moved by panning the camera', v['shift'])
    c_after = cam(); assert near(c_after['dir'], c_before['dir'], 1e-6) and abs(c_after['dist'] - c_before['dist']) < 1e-6, 'only panned: same direction, same distance'
    assert 0.85 < (bx[2] - bx[0]) / bw < 1.15, ('and the same size on screen', bw, bx[2] - bx[0])
    assert bx[0] >= -1 and bx[2] <= sizes[0] + 1 and bx[1] >= -1 and bx[3] <= sizes[1] + 1, ('and still on the screen', bx, sizes)
    assert 'moved over' in ev("()=>PlaybackApp.reportText()"), 'the problem report says so'
    print('picture over the print: moved by', [round(x, 1) for x in v['shift']], 'to clear it')

    # a view saved meanwhile does not carry the room made for the picture
    ev("()=>PlaybackApp._viewSave()"); sv_on = view()['saved']
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(200)          # the picture goes: the print is back
    assert near(cam()['pos'], c_before['pos'], 1e-6) and all(abs(x) < 1e-12 for x in view()['shift']), ('the print is back where it was', cam()['pos'], c_before['pos'])
    ev("()=>PlaybackApp._viewSave()"); sv_off = view()['saved']
    assert near(sv_on['off'], sv_off['off'], 1e-4) and abs(sv_on['k'] - sv_off['k']) < 1e-4 and near(sv_on['dir'], sv_off['dir'], 1e-5), ('saved the same with the picture up or not', sv_on, sv_off)
    ev("()=>PlaybackApp._viewClear()")

    # a little to the side is cheaper than a lot up: the print is moved over rather than up when the picture is only a little further across than up
    box0 = view()['box']
    ev("p=>PlaybackApp.setPrefs({pip: p})", {'x': box0[2] - 156, 'y': box0[3] - 130, 'w': 240})
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(300)
    v = view(); dxs, dys = v['box'][0] - box0[0], v['box'][1] - box0[1]
    assert dxs < -100 and abs(dys) < 1, ('moved over, not up', dxs, dys, box0, v['pip'])
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(200)

    # a picture that is not over the print leaves it alone
    ev("p=>PlaybackApp.setPrefs({pip: p})", {'x': sizes[0] - 260, 'y': sizes[1] - 190, 'w': 240})
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(300)
    v = view(); assert cut(v['box'], [v['pip'][0] - 14, v['pip'][1] - 14, v['pip'][2] + 14, v['pip'][3] + 14]) == 0 and all(abs(x) < 1e-12 for x in v['shift']), ('clear already: not moved', v)
    # dragged onto the print: it moves over when dropped, and back when the picture is dragged away
    bar = ev("()=>{ const r = document.querySelector('#pip .pbar').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }")
    cr = ev("()=>{ const r = document.getElementById('gl').getBoundingClientRect(); return [r.left, r.top]; }")
    pg.mouse.move(bar[0], bar[1]); pg.mouse.down(); pg.mouse.move(cr[0] + cx - 20, cr[1] + cy - 10, steps=8); pg.mouse.up(); pg.wait_for_timeout(300)
    v = view(); room = [v['pip'][0] - 13, v['pip'][1] - 13, v['pip'][2] + 13, v['pip'][3] + 13]
    assert cut(v['box'], room) == 0 and any(abs(x) > 1e-6 for x in v['shift']), ('dropped on the print: it moved over', v['box'], v['pip'], v['shift'])
    bar = ev("()=>{ const r = document.querySelector('#pip .pbar').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }")
    pg.mouse.move(bar[0], bar[1]); pg.mouse.down(); pg.mouse.move(cr[0] + sizes[0] - 150, cr[1] + sizes[1] - 100, steps=8); pg.mouse.up(); pg.wait_for_timeout(300)
    v = view(); assert all(abs(x) < 1e-9 for x in v['shift']) and near(cam()['pos'], c_before['pos'], 1e-4), ('dragged away: the print is back', v['shift'])
    up = lambda: ev("()=>!document.getElementById('pip').hidden")
    # a picture that is clear of the print leaves it alone, even when the print is under the panels at the side (they do not count as a reason to move it)
    if up(): ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(200)
    def slide(px):                                      # moves the print sideways on the screen by about px (positive: to the right), by moving the camera
        c = cam(); d = c['dir']; r = unit([d[1], -d[0], 0]); tg = [c['pos'][i] + d[i] * c['dist'] for i in range(3)]
        def to(mm): ev("a=>PlaybackApp.look(...a)", [tg[i] + mm * r[i] for i in range(3)] + [c['pos'][i] + mm * r[i] for i in range(3)]); pg.wait_for_timeout(80); return view()['box']
        b0 = to(0); b1 = to(1.0); per = (b1[0] - b0[0])          # px per mm along r
        to(px / per if abs(per) > 1e-6 else 0)
    slide(100 - view()['box'][0])
    pb = view()['box']; assert pb[0] < 130 and pb[2] > 346, ('the print is under the panel at the left', pb)
    ev("p=>PlaybackApp.setPrefs({pip: p})", {'x': pb[2] + 20, 'y': 250, 'w': 240}); ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(300)
    v = view(); assert cut(v['box'], [v['pip'][0] - 14, v['pip'][1] - 14, v['pip'][2] + 14, v['pip'][3] + 14]) == 0, ('the picture is clear of the print', v['box'], v['pip'])
    assert all(abs(x) < 1e-12 for x in v['shift']) and near(v['box'], pb, 1e-6), ('so it stays where it is', v['shift'], v['box'], pb)
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(200)
    ev("()=>document.getElementById('vIso').click()"); pg.wait_for_timeout(150)
    c = cam(); tg = [c['pos'][i] + c['dir'][i] * c['dist'] for i in range(3)]
    ev("a=>PlaybackApp.look(...a)", tg + [tg[i] - c['dir'][i] * c['dist'] * 2.4 for i in range(3)]); pg.wait_for_timeout(150)

    # a view chosen while it is up makes room too
    if up(): ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(200)
    assert not up() and all(abs(x) < 1e-9 for x in view()['shift']), 'the picture is off'
    ev("p=>PlaybackApp.setPrefs({pip: p})", {'x': sizes[0] / 2 - 100, 'y': sizes[1] / 2 - 40, 'w': 240}); ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(200)
    assert up(), 'and up again'
    ev("()=>document.getElementById('vTop').click()"); pg.wait_for_timeout(200)
    v = view(); room = [v['pip'][0] - 13, v['pip'][1] - 13, v['pip'][2] + 13, v['pip'][3] + 13]
    assert cut(v['box'], room) == 0, ('Top with the picture up: the print is clear of it', v['box'], v['pip'])
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(200)
    assert all(abs(x) < 1e-9 for x in view()['shift']), 'gone: nothing left to undo'
    top_up = cam()['pos']; ev("()=>document.getElementById('vTop').click()"); pg.wait_for_timeout(150)
    assert near(top_up, cam()['pos'], 1e-6), ('the picture went: the print is exactly where the view puts it', top_up, cam()['pos'])
    print('camera picture: moved over, back when it goes, saved views unaffected, views and drags handled')
    assert not errs, errs
    print('view page: all ok')
    b.close()
