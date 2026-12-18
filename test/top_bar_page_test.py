"""The top bar keeps its buttons on the right, in one row, whatever the width and whatever it says on the left: what is said there (the file, how it
was timed, what the printer is doing) is cut off with an ellipsis, shown in full by pointing at it, by a click (which keeps it up) and by the (i)
button, which is there while anything is cut off. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
BAMBU = open('bambu.gcode').read()
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(m); }, onMessage: (cb) => window.__handlers.push(cb) };
"""
LONG_NAME = '/var/folders/mz/6cwxk97148s9x022y33sp09r0000gn/T/orcaslicer_501/orcaslicer_model/Sun_Nov_15/00_35_52#83961#3488/Metadata/.83961.7.gcode'
TIMING = 'Learned from your printer · 3h 45m 6s'
LIVE = 'Live · layer 35 / 207 · 43% · Standard ×1.00'
BUTTONS = ['expBtn', 'optBtn']      # (Color, Travel, All Layers, Follow and Fixed are in the Model box at the right of the view)

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1288, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("a=>PlaybackApp.loadText(a[0], {name:a[1]})", [BAMBU, LONG_NAME]); pg.wait_for_timeout(800)
    rect = lambda i: ev("i=>{const r=document.getElementById(i).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]}", i)
    say = lambda t, l, ttl='': ev("""a=>{ const t=document.getElementById('timingBadge'), l=document.getElementById('liveBadge');
        t.hidden=!a[0]; t.className='badge ok'; t.textContent=a[0]; l.hidden=!a[1]; l.className='badge ok'; l.textContent=a[1]; if (a[2]) l.title=a[2]; else l.removeAttribute('title'); }""", [t, l, ttl])
    cutting = lambda i: ev("i=>{const e=document.getElementById(i); return e.scrollWidth>e.clientWidth+1}", i)
    tip = lambda: ev("()=>{const t=document.getElementById('topTip'); return t.hidden ? null : t.innerText}")
    more_idle = lambda: ev("()=>document.getElementById('topMore').classList.contains('idle')")
    settle = lambda: pg.wait_for_timeout(250)

    # ---- every width: one row, the buttons at the right, nothing sticking out
    say(TIMING, LIVE); settle()
    heights = set()
    for w in (2400, 1600, 1288, 1100, 900, 780):
        pg.set_viewport_size({'width': w, 'height': 800}); settle()
        top, topL, topR = rect('top'), rect('topL'), rect('topR')
        heights.add(round(top[3] - top[1]))
        assert abs(topR[2] - (w - 10)) <= 1, (w, 'the buttons end at the right edge', topR)
        assert topL[2] <= topR[0] + 1, (w, 'the left side does not run under the buttons', topL, topR)
        rows = {round((rect(i)[1] + rect(i)[3]) / 2) for i in BUTTONS}
        assert len(rows) == 1, (w, 'the buttons are in one row', rows)
        assert all(rect(i)[2] <= w and rect(i)[0] >= topR[0] - 1 for i in BUTTONS), (w, 'all in view, inside the right side')
        assert ev("()=>document.documentElement.scrollWidth <= window.innerWidth") and ev("()=>document.getElementById('app').scrollWidth <= window.innerWidth"), (w, 'no sideways scrolling')
        clipped = ev("""()=>{ const L=document.getElementById('topL'), out=[];
            for (const e of L.children) { if (e.hidden || getComputedStyle(e).display==='none') continue;
              if (e.getBoundingClientRect().right > L.getBoundingClientRect().right + 1 && !['hidden','clip'].includes(getComputedStyle(L).overflowX)) out.push(e.id || e.tagName); }
            return out }""")
        assert clipped == [], (w, 'what does not fit on the left is cut off at its edge, not drawn over the buttons', clipped)
    assert len(heights) == 1, ('the bar is the same height at every width', heights)
    print('one row, the buttons at the right, at every width: ok')

    # ---- the right side does not move when what is said on the left changes
    pg.set_viewport_size({'width': 1288, 'height': 800}); settle()
    before = rect('topR')
    for name, t, l in (('x.gcode', '', ''), (LONG_NAME, TIMING, LIVE), ('a', TIMING, ''), ('b ' * 40, '', LIVE)):
        ev("n=>{document.getElementById('fileName').textContent=n}", name); say(t, l); settle()
        assert rect('topR') == before and round(rect('top')[3] - rect('top')[1]) in heights, (name[:10], 'nothing on the right moved', rect('topR'), before)
    print('what is said on the left changes nothing on the right: ok')

    # ---- cut off, and shown in full (at 900 px: the bar's right side has only Export and Options, so it takes a narrower window to cut all three)
    pg.set_viewport_size({'width': 900, 'height': 800}); settle()
    ev("n=>{document.getElementById('fileName').textContent=n}", LONG_NAME); say(TIMING, LIVE, 'Printing at the printer\'s Standard speed'); settle()
    assert cutting('fileName') and cutting('timingBadge') and cutting('liveBadge'), 'all three are cut off at this width'
    assert not more_idle(), 'the (i) button is there while anything is cut off'
    assert ev("()=>getComputedStyle(document.getElementById('topMore')).visibility") == 'visible'
    pg.hover('#fileName'); settle()
    t = tip(); assert t and LONG_NAME in t and ev("()=>document.getElementById('fileInfo').textContent") in t, ('pointing at the file shows all of it', t)
    pg.mouse.move(700, 400); settle(); assert tip() is None, 'and moving away puts it away'
    pg.hover('#timingBadge'); settle(); assert tip() and TIMING in tip(), tip()
    pg.mouse.move(700, 400); settle()
    pg.hover('#liveBadge'); settle(); t = tip()
    assert t and LIVE in t and "Printing at the printer's Standard speed" in t, ('the badge\'s own title is shown under it', t)
    assert ev("()=>document.getElementById('liveBadge').title") == '', 'and is not shown a second time by the browser while it is up'
    ev("()=>{document.getElementById('liveBadge').textContent='Live · layer 36 / 207 · 44% · Standard ×1.00'}"); settle()
    assert tip() and 'layer 36' in tip(), ('it follows what is said', tip())
    pg.mouse.move(700, 400); settle(); assert tip() is None and ev("()=>document.getElementById('liveBadge').title") == "Printing at the printer's Standard speed", 'the title is back'
    say(TIMING, LIVE); settle()
    print('pointing at what is cut off shows all of it: ok')

    # ---- a click keeps it up until the next click or Esc
    pg.click('#fileName'); settle(); pg.mouse.move(700, 400); settle()
    assert tip() and LONG_NAME in tip(), 'it stays after the pointer left'
    pg.click('#topTip'); settle(); assert tip(), 'a click in it (to copy from it) keeps it'
    pg.mouse.click(900, 500); settle(); assert tip() is None, 'a click elsewhere puts it away'
    pg.click('#fileName'); settle(); assert tip(); pg.keyboard.press('Escape'); settle(); assert tip() is None, 'so does Esc'
    pg.click('#fileName'); settle(); pg.click('#fileName'); settle(); assert tip() is None, 'a second click on it too'
    print('a click keeps it up: ok')

    # ---- the (i) button shows everything
    pg.click('#topMore'); settle(); t = tip()
    assert t and LONG_NAME in t and TIMING in t and LIVE in t and ev("()=>document.getElementById('fileInfo').textContent") in t, ('all of it at once', t)
    assert ev("()=>document.getElementById('topMore').getAttribute('aria-expanded')") == 'true'
    r, tr = rect('topTip'), rect('topMore'); assert r[0] >= 8 and r[2] <= 1288 - 8 and r[1] >= tr[3], ('it is inside the window, under the button', r, tr)
    pg.click('#topMore'); settle(); assert tip() is None and ev("()=>document.getElementById('topMore').getAttribute('aria-expanded')") == 'false'
    pg.click('#topMore'); settle(); assert tip(); pg.mouse.click(900, 500); settle(); assert tip() is None
    print('the (i) button shows all of it: ok')

    # ---- in a very narrow window the tip is still inside it
    pg.set_viewport_size({'width': 560, 'height': 800}); settle(); pg.click('#topMore'); settle()
    r = rect('topTip'); assert tip() and r[0] >= 8 - 0.5 and r[2] <= 560 - 8 + 0.5, ('inside the window', r)
    pg.mouse.click(300, 500); settle(); pg.set_viewport_size({'width': 1288, 'height': 800}); settle()

    # ---- room for everything: nothing is cut off, no button, nothing to point at
    pg.set_viewport_size({'width': 2400, 'height': 800})
    ev("n=>{document.getElementById('fileName').textContent=n}", 'Cylinder test'); say('Match the slicer', 'Live'); settle()
    assert not cutting('fileName') and not cutting('timingBadge') and not cutting('liveBadge')
    assert more_idle() and ev("()=>getComputedStyle(document.getElementById('topMore')).visibility") == 'hidden', 'no (i) button when nothing is cut off'
    pg.hover('#fileName'); settle(); assert tip() is None, 'and nothing to show'
    before = rect('topR'); ev("n=>{document.getElementById('fileName').textContent=n}", LONG_NAME); say(TIMING, LIVE); settle()
    assert rect('topR') == before, 'the button taking its place moves nothing'
    # narrowing it while the tip is up on the (i) button puts the tip away when there is no more to show
    pg.set_viewport_size({'width': 1288, 'height': 800}); settle(); pg.click('#topMore'); settle(); assert tip()
    pg.set_viewport_size({'width': 2400, 'height': 800}); ev("n=>{document.getElementById('fileName').textContent=n}", 'Cylinder test'); say('', 'Live'); settle()
    assert tip() is None and more_idle(), ('widened: it goes', tip())
    print('with room for everything: nothing to show, no button: ok')

    # ---- the plate selector and the buttons on the left are kept whole (they give way last, by being cut off at the edge)
    pg.set_viewport_size({'width': 1288, 'height': 800}); say(TIMING, LIVE); ev("n=>{document.getElementById('fileName').textContent=n}", LONG_NAME); settle()
    assert rect('btnLatest')[0] >= 0 and rect('btnLatest')[2] - rect('btnLatest')[0] > 100, 'the first button is whole'
    assert errs == [], errs
    b.close()
print('top bar: all ok')
