"""Live, the tab away and back: while the tab is out of view nothing runs, and the printer goes on printing. On return the clock moves on by the time
away at the pace of the last minutes, and the first report says which layer and percent the printer is in, which keeps the clock inside that window.
(It used to restart at the start of the printer's window, behind by however far into it the printer already was.) Browser test; run after
`python3 build.py`. Needs bambu.gcode."""
import json
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
CFG = '; machine_unload_filament_time = 29\n; machine_load_filament_time = 25\n'
GCODE = open('bambu.gcode').read() + CFG
INIT = """
delete window.showSaveFilePicker;
window.__got = []; window.__handlers = [];
window.orca = { postMessage: (m) => { window.__got.push(m); }, onMessage: (cb) => window.__handlers.push(cb) };
window.__off = 0;                                              // the page's time is moved on by hand: its frames see the same time as performance.now()
{ const raf = window.requestAnimationFrame.bind(window); window.requestAnimationFrame = (cb) => raf((t) => cb(t + window.__off)); }
"""

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("t=>PlaybackApp.loadText(t,{name:'Cyl test.gcode'})", GCODE); pg.wait_for_timeout(800)
    ev("""()=>{ window.__pn = performance.now.bind(performance); performance.now = () => window.__pn() + window.__off; }""")
    bump = lambda secs: ev("s=>{window.__off += s * 1000}", secs)
    layers = ev("()=>PlaybackApp.job.layers.map(l=>[l.t0,l.t1])"); so = 1 if ev("()=>!!PlaybackApp.job.layers[0].start") else 0
    win = lambda n: layers[n - 1 + so]                                    # the window of the printer's layer n
    base = dict(cmd='live_status', link='online', state='running', layer=2, total=len(layers) - so, percent=-1, remaining_min=3, job='Tubs', task='77', stage=0, error=0,
                error_text='', hms=[], fault='', speed_pct=100, speed_name='Standard', speed_level=2, speed_mag=100, nozzle=220, nozzle_target=220, bed=60, bed_target=60, line=-1)
    st = lambda **kw: ev("s=>PlaybackApp.onHostMessage(s)", dict(base, **kw))
    T = lambda: ev("()=>PlaybackApp.time")
    nl = len(layers) - so
    N = max(range(2, nl - 4), key=lambda n: win(n)[1] - win(n)[0]); LEN = win(N)[1] - win(N)[0]     # the longest layer that has others after it
    assert LEN > 12, ('a layer long enough to run these in', N, win(N))

    def come_and_go(secs, slow=None):
        """leave, let `secs` of the page's time go by, come back; returns (where the clock stood, what it was set to)"""
        if slow is not None: ev("s=>{PlaybackApp.live.trk.slow = s}", slow)
        ev("()=>PlaybackApp.onLeave('test')"); c = ev("()=>PlaybackApp.live.coast")
        bump(secs); ev("()=>PlaybackApp.onReturn('test')")
        return c, T()

    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    st(layer=N); pg.wait_for_timeout(500); st(layer=N)
    lo2, hi2 = win(N)
    assert lo2 - 1e-6 <= T() <= hi2 + 1e-6, ('Live follows the printer\'s layer', T(), lo2, hi2)

    # ---- printing normally: the clock moves on by the time away at the pace of the last minutes, and waits for the first report
    S1 = 0.3 * LEN
    c, t = come_and_go(S1, slow=1.05)
    assert c and c['rate'] == 1 and abs(c['t'] - (lo2 + (c['t'] - lo2))) < 1e-9, ('the clock when it left', c)
    assert abs(t - (c['t'] + S1 * 1.05)) < 0.05, ('moved on by the time away at the pace of the last minutes', c, t)
    assert ev("()=>PlaybackApp.live.win") is None and ev("()=>PlaybackApp.live.coast") is None, 'no window until the printer has said where it is'
    pred = t; assert pred < hi2 - 1, ('inside the layer', pred, hi2); st(layer=N); pg.wait_for_timeout(400)
    assert lo2 - 1e-6 <= T() <= hi2 + 1e-6 and abs(T() - pred) < 1.5, ('the first report keeps it inside the layer', T(), pred)
    print('away', round(S1, 1), 's: the clock moved on by', round(pred - c['t'], 2), 's and stayed where the report put it')

    # ---- away again before the printer has reported since coming back: the clock goes on from where it was put, at the same pace
    st(layer=N); pg.wait_for_timeout(300)
    c1, t1 = come_and_go(0.2 * LEN, slow=1.05)
    assert ev("()=>PlaybackApp.live.win") is None and ev("()=>PlaybackApp.live.coasted") is True and ev("()=>PlaybackApp.live.link") == 'connecting', 'back, and no report yet'
    ev("()=>PlaybackApp.onLeave('test')"); c2 = ev("()=>PlaybackApp.live.coast")
    assert c2 and abs(c2['t'] - t1) < 1e-9 and abs(c2['rate'] - c1['rate']) < 1e-9, ('goes on from where the clock was put, at the pace it had', c2, t1)
    bump(0.15 * LEN); ev("()=>PlaybackApp.onReturn('test')"); t2 = T()
    assert abs(t2 - (t1 + 0.15 * LEN * 1.05)) < 0.05, ('moved on by the second absence too', t1, t2)
    ev("()=>PlaybackApp.onLeave('test')"); bump(0.1 * LEN); ev("()=>PlaybackApp.onReturn('test')"); t3 = T()
    assert abs(t3 - (t2 + 0.1 * LEN * 1.05)) < 0.05, ('and a third time', t2, t3)
    assert abs(ev("()=>PlaybackApp.live.coastedS") - 0.45 * LEN) < 0.1, ('the time without a report is added up', ev("()=>PlaybackApp.live.coastedS"))
    st(layer=N); pg.wait_for_timeout(400)
    assert lo2 - 1e-6 <= T() <= hi2 + 1e-6 and ev("()=>PlaybackApp.live.coastedS") == 0 and ev("()=>PlaybackApp.live.coastRate") == 0 and ev("()=>PlaybackApp.live.coasted") is False, ('the report puts it inside the layer and starts the count afresh', T())
    ev("()=>PlaybackApp.onLeave('test')"); ev("()=>PlaybackApp.onReturn('test')"); ev("()=>PlaybackApp.onLeave('test')")
    assert ev("()=>PlaybackApp.live.coast") is not None, 'after a report the ordinary case: back and gone again, the window was known'
    ev("()=>PlaybackApp.onReturn('test')"); st(layer=N); pg.wait_for_timeout(300)
    # no more than half an hour without a report
    c1, t1 = come_and_go(0.1 * LEN, slow=1.0); ev("()=>{PlaybackApp.live.coastedS = 1800}"); ev("()=>PlaybackApp.onLeave('test')")
    assert ev("()=>PlaybackApp.live.coast") is None, 'a limit: after half an hour with nothing from the printer the clock is no longer carried on'
    bump(5); ev("()=>PlaybackApp.onReturn('test')"); assert abs(T() - t1) < 0.6, ('so it stays where it was', t1, T())
    # Live switched off and on in the middle of it: nothing is carried over
    st(layer=N); pg.wait_for_timeout(300); come_and_go(0.1 * LEN, slow=1.0)
    assert ev("()=>PlaybackApp.live.coastedS") > 0
    ev("()=>PlaybackApp.liveSet(false)"); ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    assert ev("()=>[PlaybackApp.live.coastedS, PlaybackApp.live.coastRate, PlaybackApp.live.coasted]") == [0, 0, False], 'starting Live again starts the count afresh'
    st(layer=N); pg.wait_for_timeout(300); st(layer=N); pg.wait_for_timeout(300)
    # not when the last thing heard was that the printer was not running
    st(layer=N); pg.wait_for_timeout(300); come_and_go(0.1 * LEN, slow=1.0); ev("()=>{PlaybackApp.live.st.state = 'paused'}")
    ev("()=>PlaybackApp.onLeave('test')"); assert ev("()=>PlaybackApp.live.coast") is None, 'the last report said paused: not carried on'
    ev("()=>PlaybackApp.onReturn('test')"); st(layer=N); pg.wait_for_timeout(300)
    # not when the printer was not running (paused) when the clock was last put
    st(layer=N); pg.wait_for_timeout(300); come_and_go(0.1 * LEN, slow=1.0); st(layer=N, state='paused'); pg.wait_for_timeout(300)
    ev("()=>PlaybackApp.onLeave('test')"); assert ev("()=>PlaybackApp.live.coast") is None, 'paused: not carried on'
    ev("()=>PlaybackApp.onReturn('test')"); st(layer=N); pg.wait_for_timeout(300)
    print('away again before a report: the clock goes on from where it was put, up to half an hour, then stays')

    # ---- more than the layer: it waits at the end of the printer's layer (the report says the printer is still in it)
    c, t = come_and_go(2 * LEN, slow=1.0)
    assert t > hi2 + 3, ('moved on past the end of the layer', t, hi2)
    pg.wait_for_timeout(250); assert abs(T() - t) < 0.3, ('until the printer says where it is, the clock stays where it was put (not pulled to the old layer)', T(), t)
    st(layer=N); pg.wait_for_timeout(300)
    assert abs(T() - hi2) < 0.05, ('held at the end of the printer\'s layer', T(), hi2)
    # ---- a little past it (less than the distance at which the clock jumps rather than eases): not past it either
    c, t = come_and_go(1.5, slow=1.0)
    assert hi2 + 1 < t < hi2 + 3, ('a little past the end of the layer', t, hi2)
    st(layer=N); pg.wait_for_timeout(300)
    assert abs(T() - hi2) < 0.05, ('put back at the end of the printer\'s layer', T(), hi2)
    # ---- the printer was further than that: the report puts the clock in the layer it is in
    lo3, hi3 = win(N + 1); c, t = come_and_go(0.4 * (hi3 - lo3), slow=1.0)
    st(layer=N + 1); pg.wait_for_timeout(400)
    assert lo3 - 1e-6 <= T() <= hi3 + 1e-6, ('in the printer\'s next layer', T(), lo3, hi3)
    # ---- the clock was behind the window the report names: it goes to the start of it (the old behaviour is the floor)
    c, t = come_and_go(0.5, slow=1.0)
    st(layer=N + 3); pg.wait_for_timeout(300); lo5, hi5 = win(N + 3)
    assert lo5 - 1e-6 <= T() <= hi5 + 1e-6, ('in a layer further on', T(), lo5, hi5)
    print('past the layer, into the next, far ahead of the clock: always inside the layer the printer is in')

    # ---- not printing (paused): the printer did not go on, nor does the clock
    st(layer=N + 3, state='paused'); pg.wait_for_timeout(300)
    t0 = T(); c, t = come_and_go(30, slow=1.0)
    assert c is None and abs(t - t0) < 0.6, ('paused: the clock stays where it was', c, t0, t)
    # ---- preparing (heating, levelling) or the link down: not printing normally, nothing to go on
    for kw in (dict(state='prepare'), dict(link='offline')):
        st(layer=N + 3); pg.wait_for_timeout(200)                  # (printing normally just before, so that it is the one thing that differs)
        st(layer=N + 3, **kw); pg.wait_for_timeout(300)
        t0 = T(); c, t = come_and_go(30, slow=1.0)
        assert c is None and abs(t - t0) < 0.6, ('not printing normally: the clock stays where it was', kw, c, t0, t)
    st(layer=N + 3); pg.wait_for_timeout(300)
    # ---- near the end of the print: not past the end of it
    last = len(layers) - so; lo_l, hi_l = win(last)
    st(layer=last); pg.wait_for_timeout(300)
    c, t = come_and_go(2 * ev("()=>PlaybackApp.job.total"), slow=1.0)
    assert t <= ev("()=>PlaybackApp.job.total") + 1e-9, ('not past the end of the print', t)
    st(layer=last); pg.wait_for_timeout(300)
    assert lo_l - 1e-6 <= T() <= hi_l + 1e-6, ('and inside the last layer', T(), lo_l, hi_l)
    st(layer=N + 3); pg.wait_for_timeout(300)
    # ---- the speed mode counts: Sport runs the clock at 1.24 of the plan, and so does the clock on return
    st(layer=N, speed_pct=124); pg.wait_for_timeout(300)
    c, t = come_and_go(0.2 * LEN, slow=1.0)
    assert c and abs(c['rate'] - 1.24) < 1e-9 and abs(t - (c['t'] + 0.2 * LEN * 1.24)) < 0.05, ('at the printer\'s speed mode', c, t)
    st(layer=N, speed_pct=100); pg.wait_for_timeout(300)
    # ---- a printer that has not been heard from for a while: nothing to go on
    st(layer=N + 3); pg.wait_for_timeout(200)
    t0 = T(); ev("()=>{window.__off += 20000; PlaybackApp.onLeave('test')}"); c = ev("()=>PlaybackApp.live.coast"); bump(30); ev("()=>PlaybackApp.onReturn('test')"); t = T()
    assert c is None and abs(t - t0) < 0.6, ('not heard from: the clock stays where it was', c, t0, t)
    # ---- Live off: nothing to do with it
    ev("()=>PlaybackApp.liveSet(false)"); t0 = T(); c, t = come_and_go(30)
    assert abs(t - t0) < 0.6 and ev("()=>PlaybackApp.live.coast") is None, ('Live is off: not touched', t0, t)
    print('paused, not heard from, Live off: the clock stays where it was')

    # ---- the recording says what the clock was moved to
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100); st(layer=N); pg.wait_for_timeout(300)
    ev("()=>document.getElementById('dbgChk').click()"); pg.wait_for_timeout(200); st(layer=N); pg.wait_for_timeout(300)
    c, t = come_and_go(2.0, slow=1.1)
    recs = [json.loads(x) for x in ev("()=>PlaybackApp.dbg.lines")]
    back = [r for r in recs if r['k'] == 'ev' and r['what'] == 'back']
    assert back and abs(back[-1]['coast'] - t) < 0.002 and abs(back[-1]['coast'] - (c['t'] + 2.0 * 1.1)) < 0.05, (back, t, c)
    away = [r for r in recs if r['k'] == 'ev' and r['what'] == 'away']; assert away
    # a return that moved nothing carries no coast
    ev("()=>PlaybackApp.liveSet(false)"); ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    ev("()=>PlaybackApp.onLeave('test')"); bump(1); ev("()=>PlaybackApp.onReturn('test')")
    recs = [json.loads(x) for x in ev("()=>PlaybackApp.dbg.lines")]
    back = [r for r in recs if r['k'] == 'ev' and r['what'] == 'back']; assert 'coast' not in back[-1], back[-1]
    print('the recording carries the clock it was moved to')
    assert not errs, errs
    b.close()
print('coast page: ok')
