"""Playback must not pause "by itself". A loss of focus that comes back within a few seconds (a pop-up menu, a dialog, a notification, a click in
another part of the window) is not leaving the tab; a slow frame in a page that was being used is not a hidden tab; and when playback does stop on
its own, the Problem report and the debug recording say why. Browser test; run after `python3 build.py`."""
from playwright.sync_api import sync_playwright
import json

html = open('../dist/playback.html').read()
INIT = """
window.orca = {postMessage: d => window.__toPy(JSON.stringify(d)), onMessage: () => {}};
window.__focus = true; document.hasFocus = () => window.__focus;
window.__hidden = false; Object.defineProperty(document, 'hidden', {get: () => window.__hidden});
"""
GCODE = open('bambu.gcode').read()
cmds = lambda sent, start=0: [m.get('cmd') for m in sent[start:]]

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1200, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    sent = []; pg.expose_function('__toPy', lambda s: sent.append(json.loads(s)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    away = lambda: ev("()=>PlaybackApp.away")
    playing_now = lambda: ev("()=>document.getElementById('playIco').innerHTML.includes('rect')")          # (the pause symbol is showing: playing)
    stops = lambda: ev("()=>PlaybackApp._stops().map(s => s.what)")
    blur = "()=>{ window.__focus = false; window.dispatchEvent(new Event('blur')); }"
    focus = "()=>{ window.__focus = true; window.dispatchEvent(new Event('focus')); }"
    ev("t=>PlaybackApp.loadText(t,{name:'b'})", GCODE); pg.wait_for_timeout(600)
    total = ev("()=>PlaybackApp.job.total")
    assert ev("()=>PlaybackApp._leaveGrace()") >= 1500, 'the wait before a lost focus counts as leaving is a few seconds'
    ev("()=>{PlaybackApp._focusLeaves(true); PlaybackApp._leaveGrace(1500)}")                                         # (shortened to keep the test quick)
    ev("()=>PlaybackApp.setPrefs({speed: 20})")
    def play_from(t):
        ev("t=>PlaybackApp.seek(t)", t); ev("()=>PlaybackApp.setPlaying(true)"); pg.wait_for_timeout(150); assert playing_now()

    # ---- a focus that goes and comes back: playback carries on, nothing is shut down
    play_from(total * 0.2); n = len(sent); t0 = ev("()=>PlaybackApp.time")
    ev(blur); pg.wait_for_timeout(250); ev(focus); pg.wait_for_timeout(1800)
    assert not away() and playing_now() and ev("()=>PlaybackApp.looping") is True, 'still playing and drawing'
    assert ev("()=>PlaybackApp.time") > t0 + 1, 'and the clock never stopped'
    assert 'tab_away' not in cmds(sent, n) and 'tab_back' not in cmds(sent, n), ('the plugin heard nothing', cmds(sent, n))
    assert any('came back: ignored' in w for w in stops()), ('it is noted', stops())
    print('focus away for a moment: playback carries on, the plugin is not told: ok')

    # ---- the pointer used in the page while the focus is elsewhere: it is in use, not left
    n = len(sent); ev(blur); pg.wait_for_timeout(200); pg.mouse.move(300, 300); pg.mouse.move(330, 320); pg.wait_for_timeout(1800)
    assert not away() and playing_now() and 'tab_away' not in cmds(sent, n), 'the pointer moving in the page cancels the wait'
    ev(focus); pg.wait_for_timeout(100)
    print('pointer moves in the page while the focus is elsewhere: not leaving: ok')

    # ---- the focus comes back without anyone saying so: looked at again when the wait is over
    n = len(sent); ev(blur); pg.wait_for_timeout(150); ev("()=>{ window.__focus = true; }"); pg.wait_for_timeout(1800)
    assert not away() and playing_now() and 'tab_away' not in cmds(sent, n), 'the focus is there when the wait is over: not leaving'

    # ---- the focus stays away: after the wait it is leaving, with playback paused where it was when the focus went
    n = len(sent); before = len(stops())
    t_blur = ev("()=>{ const t = PlaybackApp.time; window.__focus = false; window.dispatchEvent(new Event('blur')); return t; }")
    pg.wait_for_timeout(350); st = ev("()=>({mid: PlaybackApp.time, away: PlaybackApp.away, playing: document.getElementById('playIco').innerHTML.includes('rect')})")
    assert not st['away'] and st['playing'] and st['mid'] > t_blur + 0.5, ('within the wait it plays on', t_blur, st)
    pg.wait_for_timeout(1600)
    assert away() and not playing_now(), 'after the wait: away, and paused'
    assert abs(ev("()=>PlaybackApp.time") - t_blur) < 1e-9, ('paused where it was when the focus went', t_blur, ev("()=>PlaybackApp.time"))
    assert cmds(sent, n).count('tab_away') == 1 and [m for m in sent[n:] if m.get('cmd') == 'tab_away'][0]['why'] == 'focus lost', cmds(sent, n)
    assert stops()[before:] == ['you left the tab (focus lost)'], ('and says why', stops()[before:])
    assert 'you left the tab (focus lost)' in ev("()=>PlaybackApp.reportText()"), 'the Problem report lists it'
    ev(focus); pg.wait_for_timeout(300); assert not away() and not playing_now(), 'back: paused, as before'
    print('focus stays away: paused where it was, the plugin told, the reason kept: ok')

    # ---- the tab hidden is acted on at once
    play_from(total * 0.2); n = len(sent); before = len(stops())
    ev("()=>{ window.__hidden = true; document.dispatchEvent(new Event('visibilitychange')); }"); pg.wait_for_timeout(120)
    assert away() and not playing_now() and 'tab_away' in cmds(sent, n) and stops()[before:] == ['you left the tab (hidden)'], (away(), stops()[before:])
    ev("()=>{ window.__hidden = false; document.dispatchEvent(new Event('visibilitychange')); }"); pg.wait_for_timeout(300)
    print('hidden: leaves at once: ok')

    # ---- pause on leave switched off: playback goes on while away, nothing is wound back
    ev("()=>PlaybackApp.setPrefs({pauseOnLeave: false})"); play_from(total * 0.2)
    t_blur = ev("()=>{ const t = PlaybackApp.time; window.__focus = false; window.dispatchEvent(new Event('blur')); return t; }"); pg.wait_for_timeout(2300)
    assert away() and playing_now() and ev("()=>PlaybackApp.time") > t_blur + 10, ('goes on (the wait is played too), and is not set back', t_blur, ev("()=>PlaybackApp.time"))
    ev(focus); pg.wait_for_timeout(300); ev("()=>{ PlaybackApp.setPlaying(false); PlaybackApp.setPrefs({pauseOnLeave: true}); }")
    print('with "pause when I leave" off: nothing is paused or set back: ok')

    # ---- a slow frame
    def stall(with_input):
        play_from(total * 0.2); before = len(stops())
        ev("()=>{ window.__focus = false; }")                                       # (focus is elsewhere but the page never heard of it)
        ev("w=>{ if (w) document.dispatchEvent(new Event('pointermove')); const t = performance.now(); while (performance.now() - t < 1800); }", with_input)
        pg.wait_for_timeout(400); return stops()[before:]
    got = stall(True); assert not away() and playing_now() and got == [], ('a slow frame in a page that was used: nothing happens', got, away())
    ev("()=>{ window.__focus = true; }")
    got = stall(False); assert not away() and not playing_now() and got == ['you left the tab (stalled)'], ('a slow frame with no sign of use: a tab that was hidden (it is back now, paused)', got)
    ev(focus); pg.wait_for_timeout(300)
    print('slow frame: ignored when the page was in use, a hidden tab when there was no sign of it: ok')

    # ---- the other reasons are listed too, and the transport's own stops are not
    ev("()=>PlaybackApp.setPlaying(false)"); before = len(stops())
    ev("t=>PlaybackApp.seek(t)", total - 0.2); ev("()=>PlaybackApp.setPlaying(true)")
    # (waits for the play symbol to come back, not a fixed time: on a busy computer one frame of this test's software-drawn scene can take
    #  longer than half a second, and the last 0.2 s of the print can need two frames. If playback never stops at the end, this times out.)
    pg.wait_for_function("()=>!document.getElementById('playIco').innerHTML.includes('rect')", timeout=15000)
    assert not playing_now() and stops()[before:] == ['reached the end of the print'], stops()[before:]
    play_from(total * 0.3); before = len(stops())
    ev("()=>PlaybackApp.setPlaying(false)"); pg.wait_for_timeout(100); assert stops()[before:] == [], 'the pause button says nothing'
    play_from(total * 0.3); before = len(stops())
    ev("t=>PlaybackApp.loadText(t,{name:'Next.gcode'})", GCODE); pg.wait_for_timeout(700)
    assert stops()[before:] == ['a print was loaded (Next.gcode)'], ('loading a print while playing', stops()[before:])
    print('end of the print, a print loaded: listed; the pause button: not: ok')

    assert not errs, errs
    print('play stop page: all ok')
    b.close()
