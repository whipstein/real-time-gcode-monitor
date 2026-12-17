"""The Ghost button under L<->R: it shows and hides the ghost of the model (the shadow), the same as the option in Options, and the two
always agree. Lit while the ghost is on. Browser test; run after `python3 build.py`."""
import base64, struct
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
A1 = open('bambu.gcode').read().replace('0x0,180x0,180x180,0x180', '0x0,256x0,256x256,0x256')

# a box for the fake OrcaSlicer to send back when the tab asks for the model
V = [(x, y, z) for z in (0.0, 10.0) for y in (80.0, 120.0) for x in (80.0, 120.0)]
T = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
BOX = base64.b64encode(b''.join(struct.pack('<3f', *v) for v in V) + b''.join(struct.pack('<3I', *t) for t in T)).decode()
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
const say = (m) => setTimeout(() => window.__handlers.forEach(h => h(m)), 5);
window.orca = { postMessage: (m) => { window.__got.push(m);
  if (m.cmd === 'get_model') { say({ cmd: 'model_begin', key: m.key, chunks: 1, vertices: 8, triangles: 12, name: 'part' });
                               say({ cmd: 'model_chunk', key: m.key, i: 0, data: '%s' }); say({ cmd: 'model_end', key: m.key }); } },
  onMessage: (cb) => window.__handlers.push(cb) };
""" % BOX
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    settle = lambda: pg.wait_for_timeout(450)       # (past the 300 ms wait before the settings are saved)
    ev("()=>PlaybackApp.setPrefs({shadow: false})")
    ev("t=>PlaybackApp.loadText(t,{name:'A1 print.gcode'})", A1); pg.wait_for_timeout(800)
    state = lambda: ev("""()=>{ const g = document.getElementById('vGhost'), s = PlaybackApp._shadow();
        return { lit: g.classList.contains('on'), pressed: g.getAttribute('aria-pressed'), chk: document.getElementById('shadowChk').checked,
                 pref: !!((window.__got.filter(m => m.cmd === 'save_prefs').pop() || {prefs: {}}).prefs.shadow), built: s.built, shown: s.shown, title: g.title }; }""")

    # where it is: the button right under L<->R, in the column of view buttons
    order = ev("()=>[...document.getElementById('viewbtns').children].map(e => e.id)")
    assert order[-2:] == ['vMouse', 'vGhost'], ('the Ghost button comes right after L<->R', order)
    box = ev("()=>['vMouse','vGhost'].map(id => { const r = document.getElementById(id).getBoundingClientRect(); return [r.left, r.top, r.bottom, r.width]; })")
    assert box[1][1] >= box[0][2] and abs(box[1][0] - box[0][0]) < 1 and box[1][3] > 0, ('below L<->R, lined up with it', box)
    assert ev("()=>document.getElementById('vGhost').textContent") == 'Ghost'
    print('the Ghost button sits under L<->R: ok')

    s = state()
    assert not s['lit'] and s['pressed'] == 'false' and not s['chk'] and not s['pref'] and not s['shown'], ('off to begin with', s)
    assert 'hidden' in s['title'], s['title']
    pg.click('#vGhost'); settle()
    s = state()
    assert s['lit'] and s['pressed'] == 'true' and s['chk'] and s['pref'], ('on: lit, the option in Options ticked, and kept', s)
    assert ev("()=>window.__got.some(m => m.cmd === 'get_model')"), 'turning it on asks OrcaSlicer for the model'
    assert s['built'] and s['shown'], ('the ghost is drawn', s)
    assert 'shown' in s['title'], s['title']
    print('the Ghost button turns the ghost on: ok')

    pg.click('#vGhost'); settle()
    s = state()
    assert not s['lit'] and s['pressed'] == 'false' and not s['chk'] and not s['pref'] and not s['shown'], ('off again: hidden and unticked', s)
    print('the Ghost button turns the ghost off: ok')

    # the option in Options lights and unlights the button
    ev("()=>{ const c = document.getElementById('shadowChk'); c.checked = true; c.onchange(); }"); settle()
    s = state(); assert s['lit'] and s['shown'], ('ticked in Options: the button lights and the ghost is back', s)
    ev("()=>{ const c = document.getElementById('shadowChk'); c.checked = false; c.onchange(); }"); settle()
    s = state(); assert not s['lit'] and not s['shown'], ('unticked in Options: the button goes out', s)
    ev("()=>PlaybackApp.setPrefs({shadow: true})"); settle()
    s = state(); assert s['lit'] and s['chk'], ('settings put back (a printer switch, an import): the button follows', s)
    print('the button and the option in Options always agree: ok')

    # it is not a view: it never counts as the view button that is lit
    pg.click('#vTop'); settle(); assert ev("()=>PlaybackApp._viewLit()") == ['vTop']
    pg.click('#vGhost'); settle(); assert ev("()=>PlaybackApp._viewLit()") == ['vTop'], 'the view is untouched'
    assert errs == [], errs
    b.close()
print('ghost button page: all ok')
