"""The Cam view: a view like Iso, Top and Front, put where the printer's camera is, looking where it looks, with its field of view (the plate lands
where the camera's own picture has it). It takes the whole window: nothing is drawn over the view, and it can be turned, panned and zoomed after. The lens
keeps its place against the nozzle line while the bed slides; Options has its settings. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import math
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
BAMBU = open('bambu.gcode').read()
A1 = BAMBU.replace('0x0,180x0,180x180,0x180', '0x0,256x0,256x256,0x256')            # the A1's 256 mm plate (the test print is 180)
assert A1 != BAMBU
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""
# the plate's corners in the design's own picture of it (755 x 566 pixels), measured: (bed X, bed Y) -> (u, v)
DESIGN = {(0, 0): (91.1, 193.5), (256, 0): (251.3, 554.6), (256, 256): (702.5, 290.8), (0, 256): (425.7, 90.2)}
near = lambda a, b, tol=1e-6: all(abs(x - y) < tol for x, y in zip(a, b))
dist = lambda a, b: math.dist(a, b)

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    load = lambda g, name='x.gcode': (ev("a=>PlaybackApp.loadText(a[0], {name:a[1]})", [g, name]), pg.wait_for_timeout(800))
    cv = lambda: ev("()=>PlaybackApp._camView()")
    cam = lambda: ev("()=>PlaybackApp._cam()")
    toast = lambda: ev("()=>document.getElementById('toast').textContent")
    saved = lambda: [m['prefs'] for m in ev("()=>window.__got") if m.get('cmd') == 'save_prefs']
    pose = lambda slides, over=None: ev("a=>{const c=PlaybackCore.camViewCfg(a[1]||{}); return PlaybackCore.camViewPose(PlaybackApp.job.bed, c, a[0])}", [slides, over])
    vfov = lambda aspect, over=None: ev("a=>PlaybackCore.camViewFov(PlaybackCore.camViewCfg(a[1]||{}), a[0])", [aspect, over])
    settle = lambda: pg.wait_for_timeout(250)
    flush = lambda: pg.wait_for_timeout(500)                                           # (preferences are sent on a moment after a change)
    drag = lambda dx, dy: (pg.mouse.move(cx, cy), pg.mouse.down(), pg.mouse.move(cx + dx, cy + dy, steps=6), pg.mouse.up(), settle())

    load(A1, 'A1 print.gcode')
    assert ev("()=>PlaybackApp.job.bed.x1") == 256 and ev("()=>PlaybackApp.job.bed.bedSlinger") is True
    assert ev("()=>!document.getElementById('viewbtns').hidden") and ev("()=>document.getElementById('vCam').textContent") == 'Cam'
    assert cv()['on'] is False and cv()['fov'] == 35 and cv()['enabled'] and not cv()['btn'], cv()

    # ---- the plate lands where the design's own picture has it (the bed standing still: the Fixed view, the picture of the design)
    ev("()=>PlaybackApp.setPrefs({fixed: true})"); settle()
    pg.click('#vCam'); settle()
    c = cv(); w, h = c['canvas']
    assert c['on'] and c['btn'] and c['enabled'] and c['slides'] is False and not c['outline'], ('a view like the others: nothing drawn over it, free to move', c)
    assert ev("()=>!!document.getElementById('camShade') || !!document.getElementById('camFrameTag')") is False, 'no outline, dimming or label'
    assert abs(c['aspect'] - w / h) < 1e-9 and abs(c['fov'] - vfov(w / h)) < 1e-9 and abs(c['fov'] - 51.9) < 0.05, ('a wide window: the camera\'s picture fills the height', c)
    k = cam(); ps = pose(False)
    assert near(k['pos'], ps['pos'], 1e-6) and near(k['dir'], ps['dir'], 1e-6), ('the lens and the way it looks', k['pos'], k['dir'], ps)
    assert abs(k['up'][2]) > 0.5, 'upright'
    rect = ev("()=>{const r=document.getElementById('gl').getBoundingClientRect(); return [r.left, r.top]}")
    a = 4 / 3; fw, fh = (h * a, h) if w / h >= a else (w, w / a); fx, fy = (w - fw) / 2, (h - fh) / 2           # where the camera's picture lies in the window
    for (x, y), (u, v) in DESIGN.items():
        px, py = ev("pt=>PlaybackApp._project(pt)", [x, y, 0])
        du, dv = (px - rect[0] - fx) * 755 / fw, (py - rect[1] - fy) * 566 / fh
        assert math.hypot(du - u, dv - v) < 2.5, (f'plate corner {x},{y}: at {du:.1f},{dv:.1f} in the design\'s picture, which has it at {u},{v}')
    print('the plate is where the design\'s picture has it: ok')

    # ---- free to move, like the other views
    cx, cy = rect[0] + w / 2, rect[1] + h / 2
    ev("()=>{const t=document.getElementById('toast'); t.className='overlay'; t.textContent=''}")
    drag(120, 60); k2 = cam()
    assert dist(k2['pos'], k['pos']) > 1 and not cv()['untouched'], 'a drag turns it'
    assert toast() == '', ('and nothing is said', toast())
    pg.mouse.move(cx, cy); pg.mouse.wheel(0, -400); settle(); k3 = cam()
    assert dist(k3['pos'], k2['pos']) > 1, 'the wheel zooms it'
    c = cv(); assert c['on'] and not c['btn'] and abs(c['fov'] - vfov(w / h)) < 1e-9, ('it keeps the lens\'s field of view; moved, it is no longer the Cam view, so the button is not lit', c)
    pg.click('#vCam'); settle(); k4 = cam()
    assert near(k4['pos'], ps['pos'], 1e-6) and near(k4['dir'], ps['dir'], 1e-6) and cv()['untouched'] and cv()['btn'], 'the button puts it back where the camera is'
    drag(-80, 40); assert not cv()['untouched']; pg.keyboard.press('c'); settle()
    assert near(cam()['pos'], ps['pos'], 1e-6) and cv()['on'], 'so does C'
    print('free to move, put back by the button and C: ok')

    # ---- moved, it can be saved as "Mine", with the lens's wider view
    lit = lambda: ev("()=>PlaybackApp._viewLit()")
    drag(110, 50); pg.mouse.move(cx, cy); pg.mouse.wheel(0, -200); settle(); own = cam(); assert lit() == [] and not cv()['untouched']
    corner = lambda: ev("pt=>PlaybackApp._project(pt)", [256, 256, 0]); at = corner()
    pg.click('#vMine', modifiers=['Shift']); settle(); flush()
    assert 'View saved' in toast() and lit() == ['vMine'] and cv()['own'], ('Shift-click on Mine saves it', toast(), lit())
    assert saved()[-1]['view']['cam'] is True and ev("()=>PlaybackApp._view().start") == 'custom', ('kept with the lens, and the view prints open in', saved()[-1]['view'])
    def is_own(what, tol=0.02):
        k, c = cam(), cv(); w, h = c['canvas']
        assert near(k['pos'], own['pos'], tol) and near(k['dir'], own['dir'], 1e-4), (what + ': where it was saved', k, own)
        assert c['on'] and c['own'] and abs(c['fov'] - vfov(w / h)) < 1e-9 and near(corner(), at, 0.5) and lit() == ['vMine'], (what + ': the same picture', c, corner(), at, lit())
    is_own('just saved')
    for other in ('vIso', 'vTop', 'vCam'):
        pg.click('#' + other); settle(); assert lit() == [other] and not cv()['own'], (other, lit())
        pg.click('#vMine'); settle(); is_own('Mine after ' + other)
    pg.click('#vCam'); settle(); assert near(cam()['pos'], ps['pos'], 1e-6) and cv()['btn'], 'Cam is still where the camera is'
    pg.click('#vFit'); settle(); is_own('Fit')
    load(A1.replace('; layer_height', '; another\n; layer_height', 1), 'Same place, another print.gcode'); settle(); is_own('a print over it')
    assert "with the camera\u2019s lens" in ev("()=>PlaybackApp.reportText()"), 'the problem report says so'
    # the camera's settings move the Cam view, not Mine (which takes the lens only)
    setcam = lambda i, v: ev("a=>{const e=document.getElementById(a[0]); e.value=a[1]; e.dispatchEvent(new Event('input', {bubbles:true}))}", [i, str(v)])
    setcam('cvH', 300); setcam('cvFov', 80); settle(); c = cv()
    assert near(cam()['pos'], own['pos'], 0.02) and abs(c['fov'] - vfov(c['canvas'][0] / c['canvas'][1], {'fov': 80})) < 1e-9 and lit() == ['vMine'], ('Mine stays put', cam()['pos'], own['pos'])
    ev("()=>document.getElementById('cvReset').click()"); settle(); is_own('the settings put back')
    # the bed starts sliding: Mine is not put back where the camera is
    ev("()=>PlaybackApp.setPrefs({fixed: false})"); settle(); assert near(cam()['pos'], own['pos'], 0.02) and cv()['slides'] is True, 'it stays put when the bed slides'
    ev("()=>PlaybackApp.setPrefs({fixed: true})"); settle()
    # a plate the camera is not made for: the usual lens, the print as big as it was
    ev("()=>document.getElementById('vMine').click()"); settle(); tall = lambda: (lambda b: b[3] - b[1])(ev("()=>PlaybackApp._view().box")); big = tall()
    load(BAMBU, 'Small plate.gcode'); pg.click('#vMine'); settle(); c = cv()
    assert not c['on'] and not c['own'] and c['fov'] == 35 and lit() == ['vMine'] and 0.75 < tall() / big < 1.3, ('a 180 mm plate', c, tall(), big)
    load(A1, 'A1 print.gcode'); pg.click('#vMine'); settle(); assert cv()['own']
    # an own view set from a usual view has the usual lens
    pg.click('#vIso'); settle(); drag(60, 30); pg.click('#vMine', modifiers=['Shift']); settle(); flush()
    assert 'cam' not in saved()[-1]['view'] and not cv()['on'] and cv()['fov'] == 35, saved()[-1]['view']
    # the Cam view just as it is can be saved too, and zoomed in close
    pg.click('#vCam'); settle(); ev("()=>PlaybackApp._viewSave()"); settle(); pg.click('#vIso'); settle(); pg.click('#vMine'); settle()
    assert near(cam()['pos'], ps['pos'], 0.02) and cv()['own']
    k = cam(); t = [k['pos'][i] + k['dir'][i] * k['dist'] for i in range(3)]
    ev("a=>PlaybackApp.look(...a)", t + [t[i] - k['dir'][i] * 2 for i in range(3)]); ev("()=>PlaybackApp._viewSave()"); assert ev("()=>PlaybackApp._view().saved") is not None, 'a close-up is kept, not only said to be'
    ev("()=>PlaybackApp._viewClear()"); assert ev("()=>PlaybackApp._view().saved") is None
    load(A1, 'A1 print.gcode'); pg.click('#vCam'); settle(); assert cv()['untouched']
    print('moved, it is saved as Mine with its lens: ok')

    # ---- Follow and the camera picture work as they do in the other views
    ev("()=>PlaybackApp.setPrefs({fixed: false, follow: true})"); settle(); pg.click('#vCam'); settle(); ps = pose(True); k = cam()
    assert cv()['slides'] is True and near(k['pos'], ps['pos'], 1e-6)
    ev("t=>PlaybackApp.seek(t)", ev("()=>PlaybackApp.job.total") * 0.5); pg.wait_for_timeout(600)
    assert dist(cam()['pos'], k['pos']) > 0.5, ('Follow takes the view along with the nozzle', cam()['pos'], k['pos'])
    ev("()=>PlaybackApp.setPrefs({follow: false})"); pg.click('#vCam'); settle(); assert near(cam()['pos'], ps['pos'], 1e-6)
    ev("()=>{ PlaybackApp.live.settings = { host: '10.0.0.5', has_code: true, serial: 'X' }; }")
    box = ev("()=>PlaybackApp._view().box"); bx, by = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    ev("p=>PlaybackApp.setPrefs({pip: p})", {'x': bx - 120, 'y': by - 40, 'w': 240})
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(400)
    assert ev("()=>!document.getElementById('pip').hidden") is True, 'the camera picture is up'
    v = ev("()=>PlaybackApp._view()"); assert any(abs(x) > 1e-6 for x in v['shift']), ('the view moves over to make room for the camera picture', v['shift'])
    assert cv()['untouched'], 'and is still the camera view as it was put'
    pg.click('#vCam'); settle(); v = ev("()=>PlaybackApp._view()")
    assert cv()['untouched'] and any(abs(x) > 1e-6 for x in v['shift']), ('put back with the camera picture up: room made again', v['shift'])
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(400)
    assert ev("()=>document.getElementById('pip').hidden") is True and all(abs(x) < 1e-9 for x in ev("()=>PlaybackApp._view().shift"))
    assert near(cam()['pos'], ps['pos'], 1e-6) and cv()['untouched'], 'the camera picture put away: the view is where the camera is'
    print('Follow and the camera picture: as in the other views: ok')

    # ---- the bed slides under the lens, which stays where it is
    ev("()=>PlaybackApp.seek(0)"); settle(); pg.click('#vCam'); settle()
    c = cv(); assert c['on'] and c['slides'] is True and near(cam()['pos'], ps['pos'], 1e-6), ('with the bed sliding the lens is in front of the nozzle line', cam()['pos'], ps['pos'])
    assert abs(cam()['pos'][1] - (128 - 179)) < 1e-9
    seen = set()
    for f in (0.2, 0.5, 0.8):
        ev("t=>PlaybackApp.seek(t)", ev("()=>PlaybackApp.job.total") * f); settle()
        assert near(cam()['pos'], ps['pos'], 1e-9) and near(cam()['dir'], ps['dir'], 1e-9), 'the lens stays while the print goes on'
        seen.add(round(cam()['posBed'][1], 1))
    assert len(seen) > 1, ('the bed moves under it', seen)
    ev("()=>PlaybackApp.setPrefs({motion: 'head'})"); settle()
    assert cv()['slides'] is False and near(cam()['pos'], pose(False)['pos'], 1e-6), 'the nozzle moving instead of the bed, and the view not touched: placed for that'
    ev("()=>PlaybackApp.setPrefs({motion: 'auto'})"); settle(); assert cv()['slides'] is True and near(cam()['pos'], ps['pos'], 1e-6)
    drag(90, 30); moved = cam()['pos']
    ev("()=>PlaybackApp.setPrefs({motion: 'head'})"); settle()
    assert cv()['slides'] is False and near(cam()['pos'], moved, 1e-9), 'a view that has been moved is left where it is'
    ev("()=>PlaybackApp.setPrefs({motion: 'auto'})"); settle()
    print('the lens stays against the nozzle line while the bed slides: ok')

    # ---- other windows
    pg.click('#vCam'); settle()
    pg.set_viewport_size({'width': 800, 'height': 900}); pg.wait_for_timeout(500)
    c = cv(); w, h = c['canvas']; assert w / h < 4 / 3, (w, h)
    assert abs(c['fov'] - vfov(w / h)) < 1e-9 and c['fov'] > 51.95, ('a narrow window: the camera\'s picture fills the width', c['fov'])
    pg.set_viewport_size({'width': 1300, 'height': 800}); pg.wait_for_timeout(500)
    c = cv(); w, h = c['canvas']; assert abs(c['fov'] - vfov(w / h)) < 1e-9
    print('narrow and wide windows: ok')

    # ---- other views
    pg.click('#vIso'); settle(); c = cv()
    assert not c['on'] and c['enabled'] and c['fov'] == 35 and not c['btn'], ('another view is another view', c)
    for view in ('vTop', 'vFront', 'vFit'):
        pg.click('#vCam'); settle(); assert cv()['on'] and cv()['btn']
        pg.click('#' + view); settle(); assert not cv()['on'] and cv()['fov'] == 35 and not cv()['btn'], view
    print('other views: ok')

    # ---- the settings
    pg.click('#vCam'); settle()
    ev("()=>{document.getElementById('optBtn').click(); document.getElementById('camSet').open = true}")
    val = lambda i: ev("i=>document.getElementById(i).value", i)
    assert [val(i) for i in ('cvFov', 'cvAspect', 'cvLensX', 'cvFront', 'cvH', 'cvHead', 'cvPitch')] == ['66', '1.3333333333333333', '346.6', '179', '223', '31.5', '45.75'], 'the mount as designed'
    def put(i, v, kind='input'): ev("a=>{const e=document.getElementById(a[0]); e.value=a[1]; e.dispatchEvent(new Event(a[2], {bubbles:true}))}", [i, str(v), kind])
    put('cvFov', 80); settle(); c = cv()
    assert abs(c['fov'] - vfov(c['canvas'][0] / c['canvas'][1], {'fov': 80})) < 1e-9, ('a wider lens', c)
    flush(); assert saved()[-1]['camViewBy']['p1']['fov'] == 80, 'kept with the preferences'
    put('cvPitch', 60); settle(); assert abs(cam()['dir'][2] + math.sin(math.radians(60))) < 1e-6, 'a steeper aim'
    put('cvH', 300); put('cvLensX', 330); put('cvFront', 150); put('cvHead', 20); settle()
    assert near(cam()['pos'], pose(True, {'fov': 80, 'pitch': 60, 'h': 300, 'lensX': 330, 'front': 150, 'head': 20})['pos'], 1e-6), 'the lens moved'
    put('cvAspect', 1.7777777777777777, 'change'); settle(); c = cv()
    assert abs(c['fov'] - vfov(c['canvas'][0] / c['canvas'][1], {'fov': 80, 'aspect': 16 / 9})) < 1e-9, ('another picture shape fits the window differently', c['fov'])
    flush(); before = saved()[-1]['camViewBy']['p1']
    put('cvFov', 5); put('cvFov', 'abc'); put('cvPitch', 95); put('cvH', ''); settle()
    flush(); assert saved()[-1]['camViewBy']['p1'] == before and abs(cam()['dir'][2] + math.sin(math.radians(60))) < 1e-6, 'a number that is not sensible is not taken'
    put('cvFov', 5, 'change'); settle(); assert val('cvFov') == '80', 'and the box shows what is used'
    ev("()=>document.getElementById('cvReset').click()"); settle(); flush(); c = cv()
    assert [val(i) for i in ('cvFov', 'cvAspect', 'cvLensX', 'cvFront', 'cvH', 'cvHead', 'cvPitch')] == ['66', '1.3333333333333333', '346.6', '179', '223', '31.5', '45.75']
    assert near(cam()['pos'], pose(True)['pos'], 1e-6) and saved()[-1]['camViewBy']['p1'] == {}, 'back to the mount as designed'
    ev("()=>document.getElementById('optBtn').click()"); settle()
    print('the settings: ok')

    # ---- the print changes: the view stays; a plate that is not the A1's has no camera view
    pg.click('#vCam'); settle()
    load(A1, 'Another A1 print.gcode'); settle(); assert cv()['on'] and near(cam()['pos'], pose(True)['pos'], 1e-6), 'a new print: still the camera view'
    shifted = A1.replace('0x0,256x0,256x256,0x256', '10x10,266x10,266x266,10x266'); assert shifted != A1
    load(shifted, 'A1 print, plate with another origin.gcode'); settle()
    assert cv()['on'] and near(cam()['pos'], pose(True)['pos'], 1e-6) and abs(cam()['pos'][0] - (138 + 346.6 - 128)) < 1e-6, ('a view that has not been moved goes with the plate\'s place', cam()['pos'])
    drag(70, 25); moved = cam()['pos']
    load(A1, 'A third A1 print.gcode'); settle(); assert cv()['on'] and near(cam()['pos'], moved, 1e-9), 'a view that has been moved stays where it is when the print changes'
    ev("()=>PlaybackApp.setPrefs({motion: 'auto'})")
    load(BAMBU, 'Small plate print.gcode'); settle(); assert not cv()['on'] and cv()['fov'] == 35 and cv()['enabled'], 'a 180 mm plate: back to the usual view'
    pg.click('#vCam'); settle(); assert not cv()['on'] and "A1's 256 mm plate" in toast(), ('and it says why', toast())
    print('the print changes: ok')
    assert errs == [], errs
    b.close()
print('cam view page: all ok')
