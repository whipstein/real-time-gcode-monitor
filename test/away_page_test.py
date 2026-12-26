"""A tab that is out of view does nothing: no frames are drawn, no timer runs, nothing is fetched, read or asked for, the plugin is
told so it can shut down its connections to the printer, and coming back starts what was on. Browser test; run after
`python3 build.py`."""
from playwright.sync_api import sync_playwright
import json

html = open('../dist/playback.html').read()
INIT = """
window.orca = {postMessage: d => window.__toPy(JSON.stringify(d)), onMessage: () => {}};
window.__focus = true; document.hasFocus = () => window.__focus;
window.__hidden = %s; Object.defineProperty(document, 'hidden', {get: () => window.__hidden});
window.__raf = 0; const raf = window.requestAnimationFrame.bind(window);
window.requestAnimationFrame = f => raf(t => { window.__raf++; f(t); });
window.__intervals = new Set(); const si = window.setInterval.bind(window), ci = window.clearInterval.bind(window);
window.setInterval = (f, ms, ...a) => { const id = si(f, ms, ...a); window.__intervals.add(id); return id; };
window.clearInterval = id => { window.__intervals.delete(id); ci(id); };
"""
GCODE = open('bambu.gcode').read()


def cmds(sent, start=0): return [m.get('cmd') for m in sent[start:]]


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []

    def new_page(hidden='false'):
        pg = b.new_page(viewport={'width': 1200, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
        sent = []; pg.expose_function('__toPy', lambda s: sent.append(json.loads(s)))
        pg.add_init_script(INIT % hidden)
        pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
        return pg, sent

    ev = lambda pg, js: pg.evaluate(js)
    pg, sent = new_page()

    # ---- in view: it draws, Live and the camera are on
    assert ev(pg, "()=>PlaybackApp.looping") is True
    pg.evaluate("()=>{PlaybackApp._focusLeaves(true); PlaybackApp._leaveGrace(0)}")          # (the wait before a lost focus counts as leaving is tested in playstop_page_test.py: here the focus going is leaving at once)
    pg.evaluate("t=>PlaybackApp.loadText(t,{name:'b'})", GCODE); pg.wait_for_timeout(500)
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'live_settings', host:'1.2.3.4', serial:'ABC123', has_code:true})")
    pg.evaluate("()=>PlaybackApp.setPrefs({shadow:true, speed:2})")
    n = len(sent); pg.click('#camBtn'); pg.wait_for_timeout(200)
    assert 'camera_start' in cmds(sent, n), cmds(sent, n)
    pg.evaluate("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(200)
    assert 'live_start' in cmds(sent, n)
    r0 = ev(pg, "()=>window.__raf"); pg.wait_for_timeout(300); r1 = ev(pg, "()=>window.__raf")
    assert r1 > r0 + 3 and ev(pg, "()=>window.__intervals.size") >= 1, (r0, r1)
    print('in view: it draws, and the camera timer runs: ok')

    # ---- focus goes to something else (another OrcaSlicer tab): everything stops
    n = len(sent)
    pg.evaluate("()=>{window.__focus=false; window.dispatchEvent(new Event('blur'))}"); pg.wait_for_timeout(100)
    assert ev(pg, "()=>PlaybackApp.away") is True and ev(pg, "()=>PlaybackApp.looping") is False
    away = [m for m in sent[n:] if m.get('cmd') == 'tab_away']
    assert len(away) == 1 and away[0]['why'] == 'focus lost', cmds(sent, n)
    assert 'camera_pause' not in cmds(sent, n), 'the plugin closes the camera; there is nothing to pause'
    r0 = ev(pg, "()=>window.__raf"); pg.wait_for_timeout(700); r1 = ev(pg, "()=>window.__raf")
    assert r1 == r0, ('no frames while away', r0, r1)
    assert ev(pg, "()=>window.__intervals.size") == 0, 'no timer runs while away'
    print('focus lost: no frames, no timers, the plugin is told: ok')

    # ---- things that arrive meanwhile: nothing is fetched, read or asked for
    n = len(sent)
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'camera_frame', data:'AAAA'})")
    assert ev(pg, "()=>document.getElementById('pipImg').getAttribute('src')") in (None, ''), 'a picture that arrives late is dropped'
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'slice_ready', latest:{stamp:'c999', name:'New', when:'now'}})")
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'latest_info', latest:{stamp:'c1000', name:'New', when:'now'}})")
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'print_sent', id:'1700000000099', name:'Sent', when:'now'})")
    pg.wait_for_timeout(300)
    c = cmds(sent, n)
    assert not ({'load_latest', 'load_capture', 'get_model', 'check_latest'} & set(c)), c
    keep = [m for m in sent[n:] if m.get('cmd') == 'save_model']
    assert keep and keep[0]['id'] == '1700000000099', 'the project is kept at once: it may change before the tab is back'
    assert ev(pg, "()=>PlaybackApp.pendingSent && PlaybackApp.pendingSent.id") == '1700000000099'
    print('away: a late picture, a new slice, a sent print: nothing loaded; the model is still kept at once: ok')

    # ---- back: the pointer moves in
    n = len(sent)
    pg.evaluate("()=>{window.__focus=true}"); pg.mouse.move(400, 400); pg.mouse.move(430, 420); pg.wait_for_timeout(400)
    c = cmds(sent, n)
    assert ev(pg, "()=>PlaybackApp.away") is False and ev(pg, "()=>PlaybackApp.looping") is True
    for want in ('tab_back', 'check_latest', 'live_start', 'camera_start'):
        assert want in c, (want, c)
    loads = [m for m in sent[n:] if m.get('cmd') == 'load_capture']
    assert loads and loads[0]['id'] == '1700000000099', ('the print that was sent meanwhile is shown now', c)
    assert c.count('tab_back') == 1 and c.count('live_start') == 1, ('once', c)
    r0 = ev(pg, "()=>window.__raf"); pg.wait_for_timeout(300); assert ev(pg, "()=>window.__raf") > r0 + 3
    assert ev(pg, "()=>window.__intervals.size") == 1, 'the camera timer is back'
    print('back (pointer): drawing, Live and the camera restart, the print sent meanwhile is shown: ok')

    # ---- the page's own visibility
    n = len(sent)
    pg.evaluate("()=>{window.__hidden=true; document.dispatchEvent(new Event('visibilitychange'))}"); pg.wait_for_timeout(100)
    assert ev(pg, "()=>PlaybackApp.away") is True and [m for m in sent[n:] if m.get('cmd') == 'tab_away'][0]['why'] == 'hidden'
    r0 = ev(pg, "()=>window.__raf"); pg.wait_for_timeout(400); assert ev(pg, "()=>window.__raf") == r0
    n = len(sent)
    pg.evaluate("()=>{window.__hidden=false; document.dispatchEvent(new Event('visibilitychange'))}"); pg.wait_for_timeout(300)
    assert ev(pg, "()=>PlaybackApp.away") is False and 'tab_back' in cmds(sent, n) and ev(pg, "()=>PlaybackApp.looping") is True
    print('hidden / shown (visibilitychange): ok')

    # hidden and nobody said so: the next frame notices
    n = len(sent)
    pg.evaluate("()=>{window.__hidden=true}"); pg.wait_for_timeout(400)
    assert ev(pg, "()=>PlaybackApp.away") is True and 'tab_away' in cmds(sent, n)
    pg.evaluate("()=>{window.__hidden=false; window.dispatchEvent(new Event('focus'))}"); pg.wait_for_timeout(200)
    assert ev(pg, "()=>PlaybackApp.away") is False
    print('hidden without being told: noticed by the loop; focus brings it back: ok')

    # ---- Live off, camera off: nothing of either is restarted
    pg.evaluate("()=>PlaybackApp.liveSet(false)"); pg.click('#camBtn'); pg.wait_for_timeout(200)
    pg.evaluate("()=>{window.__focus=false; window.dispatchEvent(new Event('blur'))}"); pg.wait_for_timeout(100)
    n = len(sent)
    pg.evaluate("()=>{window.__focus=true; window.dispatchEvent(new Event('focus'))}"); pg.wait_for_timeout(300)
    c = cmds(sent, n)
    assert 'tab_back' in c and 'live_start' not in c and 'camera_start' not in c, c
    print('with Live and the camera off, coming back starts neither: ok')

    # ---- playback that goes on while away catches up by the time spent
    pg.evaluate("()=>PlaybackApp.setPrefs({pauseOnLeave:false, speed:2})")
    pg.evaluate("()=>PlaybackApp.seek(5)"); pg.evaluate("()=>PlaybackApp.setPlaying(true)"); pg.wait_for_timeout(100)
    res = pg.evaluate("""async () => { PlaybackApp.onLeave('test'); const a = PlaybackApp.time, t0 = performance.now();
        await new Promise(r => setTimeout(r, 1000)); const mid = PlaybackApp.time; PlaybackApp.onReturn('test');
        return {a, mid, b: PlaybackApp.time, dt: (performance.now() - t0) / 1000}; }""")
    assert res['mid'] == res['a'], ('the clock does not run while away', res)
    assert abs((res['b'] - res['a']) - res['dt'] * 2) < 0.1, ('and catches up on return', res)
    print('playback kept going while away: the clock stands still, then catches up: ok')
    pg.close()

    # ---- on the Mac a window in sight but not the focus stays live (Matt, 26 Dec: two OrcaSlicer windows side by side, one per printer)
    pg, sent = new_page()
    ua = ev(pg, "()=>navigator.userAgent")
    assert ev(pg, "()=>PlaybackApp._focusLeaves()") is ('Macintosh' not in ua), ('the focus counts as leaving only where the page is not told it is hidden', ua)
    pg.evaluate("()=>{PlaybackApp._focusLeaves(false); PlaybackApp._leaveGrace(0)}")
    pg.evaluate("t=>PlaybackApp.loadText(t,{name:'b'})", GCODE); pg.wait_for_timeout(500)
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'live_settings', host:'1.2.3.4', serial:'ABC123', has_code:true})")
    pg.evaluate("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(200)
    n = len(sent)
    pg.evaluate("()=>{window.__focus=false; window.dispatchEvent(new Event('blur'))}"); pg.wait_for_timeout(1800)      # (longer than the loop's own check for a hidden tab)
    r0 = ev(pg, "()=>window.__raf"); pg.wait_for_timeout(300); r1 = ev(pg, "()=>window.__raf")
    assert ev(pg, "()=>PlaybackApp.away") is False and 'tab_away' not in cmds(sent, n) and r1 > r0 + 3, ('the other window took the focus: still in view and drawing', cmds(sent, n), r0, r1)
    pg.evaluate("()=>{window.__hidden=true; document.dispatchEvent(new Event('visibilitychange'))}"); pg.wait_for_timeout(200)
    assert ev(pg, "()=>PlaybackApp.away") is True and [m for m in sent[n:] if m.get('cmd') == 'tab_away'][0]['why'] == 'hidden', cmds(sent, n)
    pg.evaluate("()=>{window.__hidden=false; window.__focus=true; document.dispatchEvent(new Event('visibilitychange'))}"); pg.wait_for_timeout(200)
    assert ev(pg, "()=>PlaybackApp.away") is False
    print('the Mac: a window not the focus stays live, a hidden one does not: ok')

    # ---- Live that cannot reach the printer says so, and why, instead of "connecting" for ever
    badge = lambda: ev(pg, "()=>({text: document.getElementById('liveBadge').textContent, title: document.getElementById('liveBadge').title})")
    assert badge()['text'] == 'Live · connecting…', badge()
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'live_status', link:'offline', detail:'the printer did not answer'})"); pg.wait_for_timeout(100)
    b1 = badge()
    assert b1['text'] == 'Live · printer unreachable, retrying' and 'did not answer' in b1['title'] and 'only a few connections' in b1['title'], b1
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'live_status', link:'connecting'})"); pg.wait_for_timeout(100)
    assert badge()['text'] == 'Live · printer unreachable, retrying', ('trying again: still unreachable until it answers', badge())
    assert 'Live on (connecting: the printer did not answer)' in ev(pg, "()=>PlaybackApp.reportText()")
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'live_status', link:'online', state:'idle', layer:0, total:0, percent:0, remaining_min:0})"); pg.wait_for_timeout(100)
    assert badge()['text'] != 'Live · printer unreachable, retrying' and 'could not be reached' not in badge()['title'], badge()
    print('a printer that does not answer: the badge says so, and why: ok')
    # the plugin counted the connections open to the printer from this computer: the tooltip says whose they are (and the report),
    # through the next try, until the printer answers
    crowd = 'From this computer, 4 connections to A1 are open: 2 in this OrcaSlicer window, 2 in another OrcaSlicer window.'
    pg.evaluate("c=>PlaybackApp.onHostMessage({cmd:'live_status', link:'offline', detail:'the printer did not answer', crowd:c})", crowd); pg.wait_for_timeout(100)
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'live_status', link:'connecting'})"); pg.wait_for_timeout(100)
    b2 = badge()
    assert b2['text'] == 'Live · printer unreachable, retrying' and crowd in b2['title'] and 'did not answer' in b2['title'] and 'only a few connections' not in b2['title'], b2
    assert 'Live on (connecting: the printer did not answer; ' + crowd + ')' in ev(pg, "()=>PlaybackApp.reportText()")
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'live_status', link:'online', state:'idle', layer:0, total:0, percent:0, remaining_min:0})"); pg.wait_for_timeout(100)
    assert crowd not in badge()['title'] and crowd not in ev(pg, "()=>PlaybackApp.reportText()"), badge()
    print('the connections open to the printer from this computer, by window: in the tooltip and the report: ok')
    pg.close()

    # ---- the page opens while its tab is not in view
    pg, sent = new_page(hidden='true')
    assert ev(pg, "()=>PlaybackApp.away") is True and ev(pg, "()=>PlaybackApp.looping") is False and ev(pg, "()=>window.__raf") == 0
    c = cmds(sent)
    assert c.index('hello') < c.index('tab_away') and [m for m in sent if m.get('cmd') == 'tab_away'][0]['why'] == 'hidden at start', c
    pg.evaluate("()=>PlaybackApp.onHostMessage({cmd:'status', capture_enabled:true, latest:{stamp:'c5', name:'S', when:'now'}, prefs:{}})")
    pg.wait_for_timeout(300)
    assert not ({'load_latest', 'load_capture', 'get_model'} & set(cmds(sent))), ('nothing is fetched for a tab nobody has seen', cmds(sent))
    n = len(sent)
    pg.evaluate("()=>{window.__hidden=false; document.dispatchEvent(new Event('visibilitychange'))}"); pg.wait_for_timeout(300)
    assert ev(pg, "()=>PlaybackApp.looping") is True and 'check_latest' in cmds(sent, n)
    print('a tab that opens out of view: idle until it is shown: ok')

    b.close()
    assert not errs, errs
    print('away page: all ok')
