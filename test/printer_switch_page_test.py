"""Switching between printers: each keeps its own print and its own view. A printer picked again gets back the print it had (already read: not
asked for, not read again), at the moment it was left and in the view it was left in; Live then only checks it is still what the printer prints.
A printer that was sent something new meanwhile is asked for its print again. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import json
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
GCODE = open('bambu.gcode').read()
A1 = GCODE.replace('0x0,180x0,180x180,0x180', '0x0,256x0,256x256,0x256')
INIT = """
delete window.showSaveFilePicker;
window.__got = [];
window.orca = { postMessage: (m) => { window.__got.push(typeof m === 'string' ? JSON.parse(m) : m); }, onMessage: () => {} };
"""
PRINTERS = [{'id': 'p1', 'name': 'A1', 'host': '10.0.0.5'}, {'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6'}]


def settings(active):
    p = next(x for x in PRINTERS if x['id'] == active)
    return {'cmd': 'live_settings', 'id': active, 'name': p['name'], 'host': p['host'], 'serial': 'S' + active, 'has_code': True, 'running': False,
            'printers': [dict(x, serial='S' + x['id'], has_code=True) for x in PRINTERS]}


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1400, 'height': 850}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    host = lambda m: ev("m=>PlaybackApp.onHostMessage(m)", m)
    sent = lambda cmd: [m for m in ev("()=>window.__got") if m.get('cmd') == cmd]
    saved = lambda: [m['prefs'] for m in ev("()=>window.__got") if m.get('cmd') == 'save_prefs']
    settle = lambda ms=300: pg.wait_for_timeout(ms)
    ev("()=>{ window.__parsed = 0; const f = PlaybackCore.parseGcode; PlaybackCore.parseGcode = (...a) => { window.__parsed++; return f(...a); }; }")
    parsed = lambda: ev("()=>window.__parsed")
    name = lambda: ev("()=>document.getElementById('fileName').textContent")
    lit = lambda: [i for i in ('vIso', 'vTop', 'vFront', 'vMine', 'vCam') if ev("i=>document.getElementById(i).classList.contains('on')", i)]

    def gcode(text, nm, stamp, pid=''):                  # the plugin sends a print (over messages), asked for printer `pid`
        n = 3; step = len(text) // n + 1; gid = 'g' + stamp
        host({'cmd': 'gcode_begin', 'id': gid, 'name': nm, 'size': len(text), 'when': 'sliced just now', 'stamp': stamp, 'chunks': n, 'pid': pid})
        for i in range(n): host({'cmd': 'gcode_chunk', 'id': gid, 'i': i, 'data': text[i * step:(i + 1) * step]})
        host({'cmd': 'gcode_end', 'id': gid}); settle(1200)

    def pick(pid):                                       # picked next to Live; the plugin answers with the printer's settings
        ev("v=>{const s=document.getElementById('prnSel'); s.value=v; s.dispatchEvent(new Event('change'))}", pid)
        host(settings(pid)); settle(900)

    def turn():                                          # the view turned and zoomed by hand
        box = pg.locator('#stage').bounding_box(); x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
        pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x + 90, y + 40, steps=6); pg.mouse.up()
        pg.mouse.wheel(0, -300); settle(400)

    def near(a, b_, tol=1e-3):
        return a['v'] == b_['v'] and a['cam'] == b_['cam'] and all(abs(x - y) < tol for k in ('dir', 'off') for x, y in zip(a[k], b_[k])) and abs(a['k'] - b_['k']) < tol

    host(settings('p1')); settle()
    gcode(A1, 'A1 print', 'k111')
    assert name() == 'A1 print' and parsed() == 1
    ev("()=>PlaybackApp.seek(PlaybackApp.job.total*0.4)"); turn()
    a1_view, a1_t, a1_layers = ev("()=>PlaybackApp._viewNow()"), ev("()=>PlaybackApp.time"), ev("()=>PlaybackApp.job.layers.length")
    assert a1_view and a1_view['v'] is None and lit() == [], ('a view moved by hand', a1_view, lit())

    # ---- to the X2D: nothing kept for it yet, so its print is asked for; the A1's print and view are kept
    n = len(sent('load_current')); pick('p2')
    assert len(sent('load_current')) == n + 1, 'the X2D\'s print is asked for'
    assert ev("()=>PlaybackApp._held()") == ['p1'], ev("()=>PlaybackApp._held()")
    assert near(saved()[-1]['viewBy']['p1'], a1_view), ('the A1\'s view is remembered', saved()[-1].get('viewBy'))
    gcode(GCODE, 'X2D print', 'k222')
    assert name() == 'X2D print' and parsed() == 2
    ev("()=>PlaybackApp.frame('top')"); settle()
    ev("()=>PlaybackApp.seek(PlaybackApp.job.total*0.7)"); x2_t = ev("()=>PlaybackApp.time")
    assert lit() == ['vTop']
    print('to another printer: its print is asked for; the one left and its view are kept: ok')

    # ---- back to the A1: its print as it was left, not read again, in its view, at its moment. The plugin is asked whether the A1 was sent
    # another print since, and told which it keeps (here it was not: it sends nothing)
    n = len(sent('load_current')); pick('p1')
    lc = sent('load_current'); assert len(lc) == n + 1 and lc[-1].get('have') == 'k111' and lc[-1].get('for') == 'p1', lc[-1:]
    assert parsed() == 2, ('nothing is read again', parsed())
    assert name() == 'A1 print' and ev("()=>PlaybackApp.job.layers.length") == a1_layers
    assert abs(ev("()=>PlaybackApp.time") - a1_t) < 0.01, (ev("()=>PlaybackApp.time"), a1_t)
    v = ev("()=>PlaybackApp._viewNow()"); assert near(v, a1_view), ('the A1\'s view, as it was left', v, a1_view)
    assert ev("()=>PlaybackApp._held()") == ['p2'] and saved()[-1]['viewBy']['p2']['v'] == 'top'
    assert 'prints kept for the other printers' in ev("()=>PlaybackApp.reportText()") and 'p2 X2D print (stamp k222)' in ev("()=>PlaybackApp.reportText()")
    # and to the X2D again: its print, in its Top view
    pick('p2')
    assert name() == 'X2D print' and parsed() == 2 and lit() == ['vTop'] and abs(ev("()=>PlaybackApp.time") - x2_t) < 0.01, (name(), parsed(), lit())
    print('back to a printer: its print and its view as they were, nothing read again: ok')

    # ---- following live: the print kept is only checked (the plugin is told which it is, so it answers "the same" and sends nothing)
    ev("()=>PlaybackApp.liveSet(true)"); settle()
    pick('p1')
    assert ev("()=>PlaybackApp.live.on") and name() == 'A1 print', 'Live goes on with the A1'
    host({'cmd': 'live_status', 'link': 'online', 'state': 'running', 'layer': 3, 'total': a1_layers - 1, 'percent': 10, 'remaining_min': 30, 'job': 'A1 print',
          'file': '', 'task': '', 'stage': 0, 'error': 0, 'error_text': '', 'hms': [], 'fault': '', 'speed_pct': 100, 'speed_name': 'Standard', 'speed_level': 2, 'speed_mag': 100})
    settle()
    lp = sent('live_pick')[-1]; assert lp['have'] == 'k111', ('the plugin is told the A1\'s print is on screen', lp)
    host({'cmd': 'live_pick_result', 'found': True, 'same': True, 'stamp': 'k111', 'name': 'A1 print', 'layers': a1_layers - 1}); settle()
    assert parsed() == 2 and name() == 'A1 print'
    ev("()=>PlaybackApp.liveSet(false)"); settle()
    print('following live: the print kept is checked, not sent again: ok')

    # ---- a print sent to the X2D meanwhile: what was kept for it is no longer its print, so it is asked for again
    host({'cmd': 'print_sent', 'id': '333', 'name': 'New X2D print', 'dev': 'Sp2', 'when': 'just now'}); settle()
    assert ev("()=>PlaybackApp._held()") == [], ev("()=>PlaybackApp._held()")
    n = len(sent('load_current')); pick('p2')
    lc = sent('load_current'); assert len(lc) == n + 1 and not lc[-1].get('have') and lc[-1].get('for') == 'p2', ('its print is asked for', lc[-1:])
    assert sent('live_pick')[-1].get('for') == 'p1', 'each ask says its printer'
    assert lit() == ['vTop'], ('the X2D\'s view is put on the print on screen, and kept for its print when it comes', lit())
    gcode(GCODE, 'New X2D print', 'k333', 'p2')
    assert name() == 'New X2D print' and parsed() == 3 and lit() == ['vTop'], (name(), lit())
    print('a printer sent something new meanwhile: its print is asked for again, in its view: ok')

    # ---- the A1 was sent a new print without the tab hearing of it: the print kept is shown, then the plugin sends the new one in its place
    pick('p1'); assert name() == 'A1 print' and sent('load_current')[-1].get('have') == 'k111'
    gcode(A1, 'New A1 print', 'k444', 'p1')
    assert name() == 'New A1 print' and parsed() == 4, (name(), parsed())
    print('a printer sent a print the tab did not hear of: the plugin sends it on the switch: ok')

    # ---- a G-code asked for the X2D arrives after the A1 was picked again: not shown on the A1; what was kept for the X2D is let go
    pick('p2'); pick('p1'); assert ev("()=>PlaybackApp._held()") == ['p2'] and name() == 'New A1 print'
    gcode(GCODE, 'Late X2D print', 'k555', 'p2')
    assert name() == 'New A1 print' and parsed() == 4 and ev("()=>PlaybackApp._held()") == [], (name(), parsed(), ev("()=>PlaybackApp._held()"))
    assert '1 not shown: asked for a printer that was no longer followed' in ev("()=>PlaybackApp.reportText()")
    # one already being read when the A1 was picked is not shown either
    pick('p2'); assert ev("()=>PlaybackApp._held()") == ['p1']
    host({'cmd': 'gcode_begin', 'id': 'gz', 'name': 'Slow X2D print', 'size': len(GCODE), 'when': 'now', 'stamp': 'k666', 'chunks': 1, 'pid': 'p2'})
    host({'cmd': 'gcode_chunk', 'id': 'gz', 'i': 0, 'data': GCODE})
    ev("st=>{ PlaybackApp.onHostMessage({cmd: 'gcode_end', id: 'gz'}); const s=document.getElementById('prnSel'); s.value='p1'; s.dispatchEvent(new Event('change')); PlaybackApp.onHostMessage(st); }", settings('p1'))
    settle(1500)
    assert ev("()=>window.__parsed") == 5, 'it was read, then not shown'
    assert name() == 'New A1 print', ('the A1\'s print, not the X2D\'s that was being read', name())
    host({'cmd': 'print_sent', 'id': '777', 'name': 'Sent to the A1', 'dev': 'Sp1', 'when': 'just now'}); settle()
    assert sent('load_capture')[-1] == {'cmd': 'load_capture', 'id': '777', 'quiet': True, 'for': 'p1'}, sent('load_capture')[-1]
    print('a G-code asked for the printer left is not shown on the one picked: ok')

    # ---- "Mine" saved from the Cam view comes back with the lens when its printer is picked again, as Mine and after it was moved by hand
    cam = lambda: ev("()=>{ const c = PlaybackApp._camView(); return [c.on, c.own, c.fov]; }")
    pick('p1'); ev("()=>PlaybackApp.frame('cam')"); turn(); ev("()=>PlaybackApp._viewSave()"); settle()
    left, lens = ev("()=>PlaybackApp._viewNow()"), cam(); assert lit() == ['vMine'] and lens[0] and lens[1] and lens[2] > 40, (lit(), lens)
    pick('p2'); ev("()=>PlaybackApp.frame('top')"); pick('p1')
    assert lit() == ['vMine'] and cam() == lens and near(ev("()=>PlaybackApp._viewNow()"), left), (lit(), cam(), lens)
    turn(); left = ev("()=>PlaybackApp._viewNow()"); pick('p2'); ev("()=>PlaybackApp.frame('top')"); pick('p1')
    assert lit() == [] and cam() == lens and near(ev("()=>PlaybackApp._viewNow()"), left), (lit(), cam(), lens)
    ev("()=>PlaybackApp._viewClear()")
    print('Mine with the camera\'s lens, kept for its printer: ok')

    # ---- exactly as it was left (Matt, 15 Dec: at every switch the plate moved over to the left). Live on, the camera picture up over the
    # print (the print moved over for it), the printers' prints moving on while the other is shown: the A1's bed slides with its print, so a
    # view kept relative to the print came back somewhere else, and the room made for the picture was worked out again before the printer
    # card was up. Now each printer's camera comes back exactly where it was, the print moved over by exactly as much.
    jpg = lambda w, h: ev("([w,h])=>{const c=document.createElement('canvas'); c.width=w; c.height=h; const g=c.getContext('2d'); g.fillStyle='#555'; g.fillRect(0,0,w,h); return c.toDataURL('image/jpeg').split(',')[1]; }", [w, h])
    WIDE, SQUARER = jpg(64, 36), jpg(64, 48)
    def frames(data=None):
        for _ in range(3): host({'cmd': 'camera_frame', 'data': data or WIDE}); settle(120)
    def status(pid, layer):
        nl = ev("()=>PlaybackApp.job.layers.length") - 1
        host({'cmd': 'live_status', 'link': 'online', 'state': 'running', 'layer': layer, 'total': nl, 'percent': 40, 'remaining_min': 30, 'job': 'print ' + pid,
              'file': '', 'task': '7' + pid[1], 'stage': 0, 'error': 0, 'error_text': '', 'hms': [], 'fault': '', 'speed_pct': 100, 'speed_name': 'Standard',
              'speed_level': 2, 'speed_mag': 100, 'nozzle': 220, 'nozzle_target': 220, 'bed': 60, 'bed_target': 60, 'line': -1})
    def follow(pid, layer):                              # picked (or already followed), Live finds its print the same, the camera's frames come
        if ev("()=>PlaybackApp.live.settings.id") != pid: pick(pid)
        status(pid, layer); settle(300)
        host({'cmd': 'live_pick_result', 'found': True, 'same': True, 'stamp': ev("()=>PlaybackApp._loadedStamp()"), 'name': 'x', 'layers': 10})
        settle(200); status(pid, layer); frames(); settle(300)
    shot = lambda: ev("()=>{ const c = PlaybackApp._cam(), v = PlaybackApp._view(); return { pos: c.pos, dist: c.dist, shift: v.shift, box: v.box, pip: v.pip }; }")
    def same(a, b_, tol=1e-4):
        return all(abs(x - y) < tol for k in ('pos', 'shift') for x, y in zip(a[k], b_[k])) and abs(a['dist'] - b_['dist']) < tol
    cover = lambda s: max(0, min(s['box'][2], s['pip'][2] + 14) - max(s['box'][0], s['pip'][0] - 14)) * max(0, min(s['box'][3], s['pip'][3] + 14) - max(s['box'][1], s['pip'][1] - 14))
    pick('p1'); ev("()=>PlaybackApp.liveSet(true)"); settle(); follow('p1', 3)
    ev("()=>PlaybackApp.frame('iso')"); pg.mouse.wheel(0, 600); settle(300)
    bx = shot()['box']; cx, cy = (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2
    ev("p=>PlaybackApp.setPrefs({pip: p})", {'x': cx - 60, 'y': cy - 60, 'w': 300})
    ev("()=>document.getElementById('camBtn').click()"); settle(300); frames()
    a1 = shot(); assert any(abs(x) > 1e-6 for x in a1['shift']), ('the print moved over for the picture', a1)
    follow('p2', 4); ev("()=>PlaybackApp.frame('top')"); pg.mouse.wheel(0, 400); settle(300)
    x2 = shot(); assert x2['pos'] != a1['pos']
    for rnd, (la, lx) in enumerate(((8, 9), (14, 15), (20, 21))):    # the prints moved on while the other printer was shown
        follow('p1', la); s = shot()
        assert same(s, a1), ('the A1 exactly as it was left', rnd, s, a1)
        assert ev("()=>!document.getElementById('prn').hidden"), 'the printer card is up'
        follow('p2', lx); s = shot()
        assert same(s, x2), ('the X2D exactly as it was left', rnd, s, x2)
        assert lit() == ['vTop'], ('its view button still lit', lit())
    # the X2D's camera has another shape: the print is moved only if the picture now covers more of it
    before = shot(); frames(SQUARER); after = shot()
    assert after['pip'][3] - after['pip'][1] > before['pip'][3] - before['pip'][1] + 5, ('the picture changed its shape', before['pip'], after['pip'])
    assert cover(after) <= cover(before) + 1 and same(after, before), ('it covers no more of the print here: the print stays where it is', before, after)
    frames(WIDE)
    # an old saved view (before build 93: no exact place) still comes back, relative to the print
    ev("v=>PlaybackApp.setPrefs({viewBy: v})", {'p1': {k: v for k, v in saved()[-1]['viewBy']['p1'].items() if k != 'x'}})
    pick('p2'); pick('p1'); assert ev("()=>PlaybackApp._viewNow()")['x']['bed'] == '0,256,0,256'
    print('each printer exactly as it was left: the camera, and the room made for the picture, with the prints moving on: ok')

    # ---- the printer card's buttons: one for each printer in place of its heading, the one followed outlined; a press follows another
    btns = lambda: ev("()=>[...document.querySelectorAll('#prnBtns button')].map(b=>[b.textContent, b.classList.contains('on'), b.getAttribute('aria-pressed')])")
    follow('p1', 22); a1 = shot()                       # (the A1's view as it is now: put back relative to its print just above)
    assert ev("()=>!document.getElementById('prn').hidden && !document.getElementById('prnBtns').hidden && document.getElementById('prnLabel').hidden")
    assert btns() == [['A1', True, 'true'], ['X2D', False, 'false']], btns()
    n = len(sent('live_select'))
    pg.click('#prnBtns button[data-id="p2"]'); settle(100)
    assert len(sent('live_select')) == n + 1 and sent('live_select')[-1]['id'] == 'p2', sent('live_select')[-1:]
    assert btns() == [['A1', False, 'false'], ['X2D', True, 'true']], ('outlined at once', btns())
    host(settings('p2')); settle(900); follow('p2', 23)
    assert btns() == [['A1', False, 'false'], ['X2D', True, 'true']] and ev("()=>document.getElementById('prnSel').value") == 'p2' and ev("()=>PlaybackApp.live.settings.id") == 'p2'
    assert same(shot(), x2), 'the X2D as it was left, from its button too'
    n = len(sent('live_select')); pg.click('#prnBtns button[data-id="p2"]'); settle(100)
    assert len(sent('live_select')) == n, 'the printer followed already: nothing to do'
    pg.click('#prnBtns button[data-id="p1"]'); settle(100); host(settings('p1')); settle(900); follow('p1', 24)
    assert btns() == [['A1', True, 'true'], ['X2D', False, 'false']] and same(shot(), a1), (btns(), shot(), a1)
    ev("()=>document.getElementById('camBtn').click()"); ev("()=>PlaybackApp.liveSet(false)"); settle()
    print('the printer card: a button for each printer, the one followed outlined, a press follows another: ok')

    # ---- a removed printer's print is not kept
    pick('p2'); pick('p1'); assert ev("()=>PlaybackApp._held()") == ['p2']
    host(dict(settings('p1'), printers=[dict(PRINTERS[0], serial='Sp1', has_code=True)])); settle()
    assert ev("()=>PlaybackApp._held()") == [], 'the X2D was removed'
    assert ev("()=>document.getElementById('prnBtns').hidden && !document.getElementById('prnLabel').hidden"), 'one printer: no buttons, the heading'
    print('a removed printer: its print is let go: ok')
    b.close()
assert errs == [], errs
print('printer switch page: all ok')
