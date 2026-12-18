"""The info box in the upper left keeps one width whatever the G-code line shows (a long line is cut off, the tooltip has the line), is wide
enough for its details, is wider only while the G-code listing is open, and never wider than the view. Browser test; run after `python3 build.py`.
Needs bambu.gcode."""
import re
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
G = open('bambu.gcode').read()
LONG = ' ; ' + 'a very long comment that goes on and on ' * 8
INIT = "window.orca = {postMessage: () => {}, onMessage: () => {}};"

# the same print with a long comment on one of its moves
m = re.search(r'(?m)^(G1 X75\.400 Y104\.600 E1\.01976 F18000)$', G); assert m, 'the move to give a long comment'
long_line_no = G[:m.start()].count('\n') + 1
GL = G[:m.end()] + LONG + G[m.end():]

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("t=>PlaybackApp.loadText(t,{name:'x'})", GL); pg.wait_for_timeout(900)
    total = ev("()=>PlaybackApp.job.total")
    box = lambda: ev("()=>{ const r = document.getElementById('hud').getBoundingClientRect(); return {w: r.width, h: r.height}; }")
    fits = lambda: ev("""()=>{ const h = document.getElementById('hud'), r = h.getBoundingClientRect(), cs = getComputedStyle(h), inner = r.right - parseFloat(cs.paddingRight) - 1;
        const bad = [...h.querySelectorAll('.t, .layerBox, table, .layerBar, .srcRow')].filter(e => e.getBoundingClientRect().right > inner + 0.5).map(e => e.className || e.tagName);
        return {bad, scroll: h.scrollWidth - h.clientWidth}; }""")

    # ---- the same width everywhere in the print
    widths = []
    for i in range(40):
        ev("t=>PlaybackApp.seek(t)", total * i / 40); pg.wait_for_timeout(40); widths.append(round(box()['w'], 1))
    assert len(set(widths)) == 1 and widths[0] == 260, ('one width all through the print', sorted(set(widths)))
    f = fits(); assert not f['bad'] and f['scroll'] <= 0, ('the details fit', f)
    print('the info box is', widths[0], 'px wide all through the print: ok')

    # ---- a very long line: cut off, the box does not grow, the tooltip has the line
    ev("n=>{ const j = PlaybackApp.job, k = j.line.indexOf(n); PlaybackApp.seek(j.t0[k] + j.dur[k] * 0.5); }", long_line_no); pg.wait_for_timeout(250)
    st = ev("()=>{ const s = document.getElementById('hSrc'); return {text: s.textContent, title: s.title, cut: s.scrollWidth > s.clientWidth}; }")
    assert str(long_line_no) in st['text'] and 'a very long comment' in st['text'], ('the line with the long comment is showing', st['text'][:80])
    assert box()['w'] == 260 and st['cut'], ('the long line is cut off and the box stays', box(), st['cut'])
    assert st['title'] == st['text'] and len(st['title']) > 150, 'what the line says (the box reads up to 160 characters of it) is the tooltip'
    f = fits(); assert not f['bad'] and f['scroll'] <= 0, ('nothing sticks out', f)
    print('a long line: cut off, the box keeps its width, the tooltip has the line: ok')

    # ---- the widest the details get
    ev("""()=>{ const set = (id, t) => { document.getElementById(id).textContent = t; };
        set('hTime', '12:34:56'); set('hOf', 'left of'); set('hTotal', '12:34:56'); set('hFeat', 'Support interface'); set('hSpeed', '300 mm/s'); set('hSpeedSet', 'of 300 set');
        set('hFlow', '21.5 mm\\u00b3/s'); set('hBead', '0.62 \\u00d7 0.20 mm'); set('hAcc', '20000 mm/s\\u00b2'); set('hZ', '125.20 mm \\u00b7 h 0.28'); set('hRemain', '12h 34m 56s after setup'); }""")
    f = fits(); assert box()['w'] == 260 and not f['bad'] and f['scroll'] <= 0, ('the widest details fit without the box growing', box(), f)
    print('the widest details: they fit, the box keeps its width: ok')

    # ---- the G-code listing open: the box is wider, then back
    ev("t=>PlaybackApp.seek(t)", total * 0.5); pg.wait_for_timeout(150)
    pg.click('#codeToggle'); pg.wait_for_timeout(700)
    assert abs(box()['w'] - 466) < 0.6, ('wider while the listing is open', box())
    assert not fits()['bad'], 'the listing fits in it'
    pg.click('#codeToggle'); pg.wait_for_timeout(700)
    assert box()['w'] == 260, ('and back to the same width when it is closed', box())
    print('G-code listing open: 466 px; closed: back to 260: ok')

    # ---- a narrow view: never wider than the view
    pg.set_viewport_size({'width': 420, 'height': 800}); pg.wait_for_timeout(300)
    stage = ev("()=>document.getElementById('stage').getBoundingClientRect().width")
    assert box()['w'] <= stage - 20 + 0.5, ('not wider than the view', box(), stage)
    pg.click('#codeToggle'); pg.wait_for_timeout(700)
    assert box()['w'] <= stage - 20 + 0.5, ('and the listing does not make it wider than the view', box(), stage)
    print('narrow view: the box fits in it: ok')

    assert not errs, errs
    print('hud width page: all ok')
    b.close()
