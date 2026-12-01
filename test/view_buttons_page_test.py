"""The view buttons: only the button whose view is on screen is lit (Iso, Top, Front, Mine, Cam), never two, and none once the view has been
turned, panned or zoomed. Follow and moving over for the camera picture do not count as changing it. Browser test; run after `python3 build.py`."""
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
A1 = open('bambu.gcode').read().replace('0x0,180x0,180x180,0x180', '0x0,256x0,256x256,0x256')
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    lit = lambda: ev("()=>PlaybackApp._viewLit()")
    settle = lambda: pg.wait_for_timeout(200)
    ev("t=>PlaybackApp.loadText(t,{name:'A1 print.gcode'})", A1); pg.wait_for_timeout(800)
    assert lit() == ['vIso'], ('a new print opens in Iso: Iso is lit', lit())
    r = ev("()=>{const r=document.getElementById('gl').getBoundingClientRect(); return [r.left + r.width/2, r.top + r.height/2]}")
    cx, cy = r
    def drag(dx, dy, button='left'):
        pg.mouse.move(cx, cy); pg.mouse.down(button=button); pg.mouse.move(cx + dx, cy + dy, steps=5); pg.mouse.up(button=button); settle()

    for btn, want in (('vTop', 'vTop'), ('vFront', 'vFront'), ('vIso', 'vIso'), ('vCam', 'vCam'), ('vFit', 'vIso')):
        pg.click('#' + btn); settle(); assert lit() == [want], (btn, lit())
    print('each view button lights itself, and only itself: ok')

    # turned, panned, zoomed: none lit
    pg.click('#vTop'); settle(); drag(80, 30); assert lit() == [], ('turned', lit())
    pg.click('#vFront'); settle(); drag(60, 20, 'right'); assert lit() == [], ('panned', lit())
    pg.click('#vIso'); settle(); pg.mouse.move(cx, cy); pg.mouse.wheel(0, -300); settle(); assert lit() == [], ('zoomed', lit())
    pg.click('#vCam'); settle(); drag(40, 10); assert lit() == [], ('the Cam view turned', lit())
    pg.click('#vIso'); settle(); pg.mouse.move(cx, cy); pg.mouse.down(); settle()
    ev("a=>document.getElementById('gl').dispatchEvent(new PointerEvent('pointermove', {clientX: a[0], clientY: a[1], buttons: 1, pointerId: 1, pointerType: 'mouse', bubbles: true}))", [cx, cy])
    pg.mouse.up(); settle(); assert lit() == ['vIso'], ('a click that does not move it changes nothing', lit())
    print('a view the user has moved lights no button: ok')

    # Mine: saved (Shift-click) is the view on screen; picked again later; Cam then Mine: only one lit
    pg.click('#vIso'); settle(); drag(-50, 25)
    pg.click('#vMine', modifiers=['Shift']); settle()
    assert lit() == ['vMine'], ('the view just saved as mine is Mine', lit())
    assert ev("()=>PlaybackApp._view().saved") is not None
    pg.click('#vCam'); settle(); assert lit() == ['vCam'], ('Cam after Mine: only Cam is lit', lit())
    pg.click('#vMine'); settle(); assert lit() == ['vMine'], ('Mine after Cam: only Mine', lit())
    pg.click('#vTop'); settle(); assert lit() == ['vTop'], ('Mine is not lit just because new prints open in it', lit())
    assert ev("()=>document.getElementById('viewSel').value") == 'custom', 'new prints open in Mine'
    ev("()=>PlaybackApp.setPrefs({travel: true})"); settle(); ev("()=>PlaybackApp.setPrefs({travel: false})"); settle()
    assert lit() == ['vTop'], ('the options changing do not light Mine either', lit())
    ev("t=>PlaybackApp.loadText(t,{name:'Another.gcode'})", A1.replace('G90', 'G90 ', 1)); pg.wait_for_timeout(800)
    assert lit() == ['vTop'], ('the same model again keeps the view, and its button', lit())
    pg.click('#vMine'); settle(); ev("()=>PlaybackApp._viewClear()"); settle(); assert lit() == [], ('forgotten: the view stays, no button is its own', lit())
    print('Mine: lit when it is the view on screen, not because new prints open in it: ok')

    # Follow and the camera picture move the view along without changing it
    pg.click('#vIso'); settle()
    ev("()=>PlaybackApp.setPrefs({follow: true})"); ev("t=>PlaybackApp.seek(t)", ev("()=>PlaybackApp.job.total") * 0.6); pg.wait_for_timeout(500)
    assert lit() == ['vIso'], ('Follow keeps the view the button set', lit())
    ev("()=>PlaybackApp.setPrefs({follow: false})"); pg.click('#vCam'); settle()
    ev("()=>{ PlaybackApp.live.settings = { host: '10.0.0.5', has_code: true, serial: 'X' }; }")
    box = ev("()=>PlaybackApp._view().box"); ev("p=>PlaybackApp.setPrefs({pip: p})", {'x': (box[0] + box[2]) / 2 - 120, 'y': (box[1] + box[3]) / 2 - 40, 'w': 240})
    ev("()=>document.getElementById('camBtn').click()"); pg.wait_for_timeout(400)
    assert any(abs(x) > 1e-6 for x in ev("()=>PlaybackApp._view().shift")) and lit() == ['vCam'], ('moved over for the camera picture: still the Cam view', lit())
    print('Follow and the camera picture: the view is still the one the button set: ok')
    assert errs == [], errs
    b.close()
print('view buttons page: all ok')
