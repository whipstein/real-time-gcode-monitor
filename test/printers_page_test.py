"""Several printers: a picker next to Live lists them (and "Add a printer..."); picking one tells the plugin, and Live and the camera then follow
that printer. Each printer learns its own timing (what was learned before there could be several is the first printer's) and has its own Cam view
settings. The printer dialog names, adds and removes printers. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import json, random
from playwright.sync_api import sync_playwright

random.seed(5)
html = open('../dist/playback.html').read()
GCODE = open('bambu.gcode').read()
A1 = GCODE.replace('0x0,180x0,180x180,0x180', '0x0,256x0,256x256,0x256')
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(typeof m === 'string' ? JSON.parse(m) : m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""


def rows(key, n, fac=1.0, slow=1.2):
    out = []
    for _ in range(n):
        x = [0.0] * 15                       # (the learned timing's terms since build 89: 13 before)
        for k in range(6): x[k] = random.uniform(1, 20)
        x[8] = 1.0
        y = slow * sum(x[:6]) / fac + 0.6
        out.append({'x': x, 'y': y, 's2': 0.72 + 0.0009 * y * y, 'key': key, 'f': fac})
    return out


def settings(active, printers, **kw):
    return dict({'cmd': 'live_settings', 'id': active, 'name': next((p['name'] for p in printers if p['id'] == active), ''),
                 'host': next((p['host'] for p in printers if p['id'] == active), ''), 'serial': 'S' + active, 'has_code': True, 'running': False,
                 'printers': [dict(p, serial='S' + p['id'], has_code=True) for p in printers]}, **kw)


ONE = [{'id': 'p1', 'name': 'A1', 'host': '10.0.0.5'}]
TWO = ONE + [{'id': 'p2', 'name': 'X2D', 'host': '10.0.0.6'}]

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1600, 'height': 900}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    host = lambda m: ev("m=>PlaybackApp.onHostMessage(m)", m)
    sent = lambda cmd: [m for m in ev("()=>window.__got") if m.get('cmd') == cmd]
    saved = lambda: [m['prefs'] for m in ev("()=>window.__got") if m.get('cmd') == 'save_prefs']
    opts = lambda: ev("()=>[...document.getElementById('prnSel').options].map(o=>[o.value,o.textContent])")
    shown = lambda i: ev("i=>{const e=document.getElementById(i); return !e.hidden && e.offsetParent !== null}", i)
    settle = lambda: pg.wait_for_timeout(250)

    # learned before there could be several printers: the A1's (keys without a printer)
    ev("t=>PlaybackApp.loadText(t,{name:'A1 print.gcode'})", A1); pg.wait_for_timeout(800)
    key = ev("()=>PlaybackCore.tmKey(PlaybackApp.job, {speed_level: 2, speed_pct: 100})")
    store = ev("r=>{ const s = PlaybackCore.tmStore(); PlaybackCore.tmFold(s, r, 1, true, 'old'); return s; }", rows(key, 120))
    e0 = store['models'][key]; e0['A'] = [e0['A'][i * 15 + j] for i in range(13) for j in range(13)]; e0['b'] = e0['b'][:13]      # (and 13 terms, as before build 89)
    ev("s=>PlaybackApp.setPrefs({timeModel: s})", store); settle()
    assert list(store['models']) == [key] and ':' not in key

    # ---- one printer: the picker is there (to add another), learned timing is the first printer's
    host(settings('p1', ONE)); settle()
    assert shown('prnSel') and opts() == [['p1', 'A1'], ['__add', 'Add a printer…']], opts()
    ev("()=>PlaybackApp._retime()"); settle()
    L = ev("()=>PlaybackApp.job.learned")
    assert L and L['key'] == 'p1:' + key, ('what was learned before is the first printer\'s', L)
    print('one printer: the picker offers another; what was learned is the first printer\'s: ok')

    # ---- a second printer: picking it tells the plugin; its timing is its own (nothing yet: the plan), its Cam view settings its own
    host(settings('p1', TWO)); settle()
    assert opts() == [['p1', 'A1'], ['p2', 'X2D'], ['__add', 'Add a printer…']] and ev("()=>document.getElementById('prnSel').value") == 'p1'
    ev("()=>{const s=document.getElementById('prnSel'); s.value='p2'; s.dispatchEvent(new Event('change'))}"); settle()
    assert sent('live_select')[-1]['id'] == 'p2', sent('live_select')
    host(settings('p2', TWO)); settle()
    assert ev("()=>document.getElementById('prnSel').value") == 'p2' and 'X2D' in ev("()=>document.getElementById('toast').textContent")
    assert ev("()=>PlaybackApp.job.learned") is None, 'the X2D has learned nothing: the plan times the print'
    ev("()=>document.getElementById('optBtn').click()"); settle()
    assert 'Nothing learned yet for X2D' in ev("()=>document.getElementById('learnNote').textContent"), ev("()=>document.getElementById('learnNote').textContent")
    ev("()=>{const e=document.getElementById('cvFov'); e.value='90'; e.dispatchEvent(new Event('input', {bubbles:true}))}"); pg.wait_for_timeout(600)
    by = saved()[-1]['camViewBy']; assert by.get('p2', {}).get('fov') == 90 and 'p1' not in by, ('the X2D\'s Cam view', by)
    # rows learned while the X2D is picked go to the X2D
    ev("r=>{ PlaybackApp.live.trk.tm.rows.push(...r); }", rows(key, 100, slow=0.9))          # (not folded in yet: the switch does it)
    # back to the A1: what the X2D collected is folded in as the X2D's, the A1's model times the print again, its Cam view is its own
    ev("()=>{const s=document.getElementById('prnSel'); s.value='p1'; s.dispatchEvent(new Event('change'))}"); host(settings('p1', TWO)); pg.wait_for_timeout(600)
    L = ev("()=>PlaybackApp.job.learned"); assert L and L['key'] == 'p1:' + key, L
    tm = saved()[-1]['timeModel']['models']
    assert ('p2:' + key) in tm and tm['p2:' + key]['rows'] == 100 and tm['p1:' + key]['rows'] == 120 and key not in tm, sorted(tm)
    up = tm['p1:' + key]; assert len(up['A']) == 225 and len(up['b']) == 15 and up['n'] == e0['n'], ('the A1\'s 13 terms kept, the first layer\'s two added', len(up['A']), up['n'], e0['n'])
    assert ev("()=>document.getElementById('cvFov').value") == '66', 'the A1 keeps its Cam view settings'
    note = ev("()=>document.getElementById('learnNote').textContent"); assert note.startswith('A1:') and '1 print' in note, note
    print('a second printer: picked, its own timing and Cam view; what it learned stays its own: ok')

    # ---- prints sent to both printers: only the followed printer's takes over the tab (the A1 is followed now; serials are 'S' + id)
    n0 = len(sent('load_capture'))
    host({'cmd': 'print_sent', 'id': '111', 'name': 'No Clips', 'dev': 'Sp2', 'when': 'just now'}); settle()
    assert len(sent('load_capture')) == n0, 'a print sent to the X2D does not replace the A1\'s'
    t = ev("()=>document.getElementById('toast').textContent"); assert 'sent to X2D' in t and 'follows A1' in t, t
    ev("()=>{ PlaybackApp.live.pickKey = 'old' }")
    host({'cmd': 'print_sent', 'id': '222', 'name': '3 Clips', 'dev': 'sp1', 'when': 'just now'}); settle()
    assert sent('load_capture')[-1]['id'] == '222' and ev("()=>PlaybackApp.live.pickKey") == '', 'one sent to the A1 does, and Live looks again'
    host({'cmd': 'print_sent', 'id': '333', 'name': 'Old', 'when': 'just now'}); settle()
    assert sent('load_capture')[-1]['id'] == '333', 'a send that names no printer (an older OrcaSlicer) shows as before'
    host({'cmd': 'print_sent', 'id': '444', 'name': 'Third', 'dev': 'ZZZ', 'when': 'just now'}); settle()
    assert sent('load_capture')[-1]['id'] == '333' and 'another printer' in ev("()=>document.getElementById('toast').textContent")
    # changing printer asks for the new printer's print
    n1 = len(sent('load_current'))
    ev("()=>{const s=document.getElementById('prnSel'); s.value='p2'; s.dispatchEvent(new Event('change'))}"); host(settings('p2', TWO)); settle()
    assert len(sent('load_current')) == n1 + 1, 'the X2D\'s print is asked for'
    ev("()=>{const s=document.getElementById('prnSel'); s.value='p1'; s.dispatchEvent(new Event('change'))}"); host(settings('p1', TWO)); settle()
    print('prints sent to two printers: only the followed printer\'s is shown: ok')

    # ---- forgetting forgets the picked printer's only
    ev("()=>{ document.getElementById('learnReset').click(); document.getElementById('learnReset').click(); }"); pg.wait_for_timeout(500)
    tm = saved()[-1]['timeModel']['models']; assert ('p2:' + key) in tm and ('p1:' + key) not in tm, sorted(tm)
    ev("()=>document.getElementById('optBtn').click()"); settle()
    print('forget: only the picked printer\'s: ok')

    # ---- the dialog: name, add, remove
    ev("()=>document.getElementById('liveCfg').click()"); settle()
    assert ev("()=>document.getElementById('lName').value") == 'A1' and shown('lRemove') and shown('lAdd')
    ev("()=>document.getElementById('lName').value='A1 mini'"); ev("()=>document.getElementById('lGo').click()"); settle()
    m = sent('live_settings_save')[-1]; assert m['id'] == 'p1' and m['name'] == 'A1 mini' and m['host'] == '10.0.0.5', m
    host(settings('p1', [{'id': 'p1', 'name': 'A1 mini', 'host': '10.0.0.5'}, TWO[1]])); settle()
    assert ev("()=>document.getElementById('liveDlg').hidden") and opts()[0] == ['p1', 'A1 mini']
    ev("()=>{const s=document.getElementById('prnSel'); s.value='__add'; s.dispatchEvent(new Event('change'))}"); settle()
    assert not ev("()=>document.getElementById('liveDlg').hidden") and ev("()=>document.getElementById('liveTitle').textContent") == 'Add a printer'
    assert ev("()=>[document.getElementById('lName').value, document.getElementById('lHost').value]") == ['', ''] and not shown('lRemove')
    assert ev("()=>document.getElementById('prnSel').value") == 'p1', 'the picker still shows the printer in use'
    ev("()=>{document.getElementById('lName').value='P1S'; document.getElementById('lHost').value='10.0.0.7'; document.getElementById('lSerial').value='01P00A1'; document.getElementById('lCode').value='abcd1234'; document.getElementById('lGo').click()}"); settle()
    m = sent('live_settings_save')[-1]; assert m['id'] == 'new' and m['name'] == 'P1S' and m['code'] == 'abcd1234', m
    ev("()=>document.getElementById('lCancel').click()")
    ev("()=>document.getElementById('liveCfg').click()"); settle()
    ev("()=>document.getElementById('lRemove').click()"); assert not sent('live_remove'), 'the first click only asks'
    assert ev("()=>document.getElementById('lRemove').textContent") == 'Click again to remove'
    ev("()=>document.getElementById('lRemove').click()"); settle()
    assert sent('live_remove')[-1]['id'] == 'p1' and ev("()=>document.getElementById('liveDlg').hidden")
    print('the dialog: names, adds and removes printers: ok')

    # ---- outside OrcaSlicer (no plugin) there is no picker
    pg2 = b.new_page(viewport={'width': 1200, 'height': 800}); pg2.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg2.goto('http://x.local/'); pg2.wait_for_timeout(300)
    pg2.evaluate("m=>PlaybackApp.onHostMessage(m)", settings('p1', TWO)); pg2.wait_for_timeout(200)
    assert pg2.evaluate("()=>document.getElementById('prnSel').hidden") is True
    assert errs == [], errs
    b.close()
print('printers page: all ok')
