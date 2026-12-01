"""The problem report: messages that vanish are kept, and the report (this tab's side plus the plugin's) can be opened from an error
and from the options, refreshed, and copied. Browser test; run after `python3 build.py`."""
from playwright.sync_api import sync_playwright
import json

html = open('../dist/playback.html').read()
GCODE = open('bambu.gcode').read()

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1200, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    ctx_perm = pg.context.grant_permissions(['clipboard-read', 'clipboard-write'], origin='https://x.local')
    sent = []; pg.expose_function('__toPy', lambda s: sent.append(json.loads(s)))
    pg.add_init_script("window.orca={postMessage:d=>window.__toPy(JSON.stringify(d)),onMessage:()=>{}};")
    pg.route('https://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('https://x.local/'); pg.wait_for_timeout(300)
    pg.evaluate("t=>PlaybackApp.loadText(t,{name:'Part_PLA'})", GCODE); pg.wait_for_timeout(500)
    dlg_hidden = lambda: pg.evaluate("()=>document.getElementById('repDlg').hidden")
    area = lambda: pg.evaluate("()=>document.getElementById('repText').value")
    assert dlg_hidden() is True

    # an error appears, and goes: the report still has it
    pg.evaluate("()=>PlaybackApp.toast('Model shadow: The model open in OrcaSlicer (50.0 x 50.0 x 50.0 mm) is not the one in this print.', true)")
    assert pg.evaluate("()=>document.getElementById('toast').classList.contains('err')") is True
    pg.evaluate("()=>PlaybackApp.toast('Something else', false)")           # a later message replaces it on screen
    pg.wait_for_timeout(100)
    pg.evaluate("()=>PlaybackApp.toast('Model shadow: again', true)")
    n = len(sent)
    pg.click('#toast'); pg.wait_for_timeout(200)
    assert dlg_hidden() is False, 'clicking an error opens the report'
    assert any(m.get('cmd') == 'report_get' for m in sent[n:]), 'and asks the plugin for its side'
    text = area()
    for want in ('Real-time G-code Monitor', 'web view:', '== This tab', 'Part_PLA', '== What this tab said', 'is not the one in this print', 'Something else',
                 '[error]', 'Model shadow: again', '== The plugin', 'asking the plugin'):
        assert want in text, (want, text)
    print('an error is kept after it vanishes, and clicking it opens the report: ok')

    # the plugin answers
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'report', text:'Playback; python 3.10 on Mac\\nthe project open now: 3 object(s)\\nnothing fits: the closest set is instance(s) [1]'})")
    text = area()
    assert 'nothing fits: the closest set' in text and 'asking the plugin' not in text, text
    print('the plugin\'s part arrives in it: ok')

    # copy
    pg.click('#repCopy'); pg.wait_for_timeout(300)
    clip = pg.evaluate("()=>navigator.clipboard.readText()")
    assert clip == area() and 'nothing fits' in clip, 'the whole report is on the clipboard'
    assert pg.evaluate("()=>document.getElementById('repCopy').textContent") == 'Copied'
    print('copy puts the whole report on the clipboard: ok')

    # refresh asks again; keys in the box do not drive playback
    n = len(sent); pg.click('#repRefresh'); pg.wait_for_timeout(100)
    assert [m['cmd'] for m in sent[n:]] == ['report_get'] and 'asking the plugin' in area()
    t0 = pg.evaluate("()=>PlaybackApp.time")
    pg.focus('#repText'); pg.keyboard.press('Space'); pg.keyboard.press('ArrowRight'); pg.wait_for_timeout(150)
    assert pg.evaluate("()=>PlaybackApp.time") == t0 and pg.evaluate("()=>document.querySelector('#playIco rect')!==null") is False, 'no shortcuts from inside the report'
    pg.keyboard.press('Escape'); pg.wait_for_timeout(100)
    assert dlg_hidden() is True
    print('refresh asks again; the box takes the keys; Escape closes: ok')

    # from the options
    pg.click('#optBtn'); pg.click('#repLink'); pg.wait_for_timeout(200)
    assert dlg_hidden() is False and pg.evaluate("()=>document.getElementById('optPanel').hidden") is True
    pg.click('#repClose'); assert dlg_hidden() is True
    print('Options -> Problem report: ok')

    # a plugin that does not answer, a script error
    pg.evaluate("()=>{setTimeout(()=>{throw new Error('boom')},0)}"); pg.wait_for_timeout(100)
    pg.evaluate("()=>PlaybackApp.openReport()"); pg.wait_for_timeout(4400)
    text = area()
    assert 'did not answer' in text and '[script error] Uncaught Error: boom' in text, text
    print('no answer from the plugin and a script error: both said: ok')
    # a web view with no clipboard API (not a secure page): the text is selected and copied the old way, or left selected for Cmd/Ctrl+C
    pg2 = b.new_page(viewport={'width': 1200, 'height': 800}); pg2.on('pageerror', lambda e: errs.append(str(e)))
    pg2.expose_function('__toPy', lambda s: None)
    pg2.add_init_script("window.orca={postMessage:d=>window.__toPy(JSON.stringify(d)),onMessage:()=>{}};")
    pg2.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg2.goto('http://x.local/'); pg2.wait_for_timeout(300)
    assert pg2.evaluate("()=>typeof navigator.clipboard") == 'undefined'
    pg2.evaluate("()=>PlaybackApp.openReport()"); pg2.wait_for_timeout(200)
    pg2.click('#repCopy'); pg2.wait_for_timeout(200)
    label = pg2.evaluate("()=>document.getElementById('repCopy').textContent")
    sel = pg2.evaluate("()=>{const t=document.getElementById('repText'); return t.selectionEnd - t.selectionStart}")
    assert label in ('Copied', 'Press Cmd/Ctrl+C') and sel > 100, (label, sel)
    print('no clipboard API: the whole text is selected, copied or ready to copy (%s): ok' % label)
    b.close()
    errs = [e for e in errs if 'boom' not in e]
    assert not errs, errs
    print('report page: all ok')
