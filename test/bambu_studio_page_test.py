"""The tab's side of a print sent from Bambu Studio or Bambu's cloud: when the plugin says the printer did not have the job's file yet (it
writes it some seconds into the print), the tab asks again when told to, a few times at most, and its badge and problem report say so.
Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import json
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
GCODE = open('bambu.gcode').read()
INIT = "window.orca = {postMessage: d => window.__toPy(JSON.stringify(d)), onMessage: () => {}};"

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    sent = []; pg.expose_function('__toPy', lambda s: sent.append(json.loads(s)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
    ev("t=>PlaybackApp.loadText(t,{name:'Some OrcaSlicer slice'})", GCODE); pg.wait_for_timeout(600)
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(200)
    layers = ev("()=>PlaybackApp.job.layers.length")
    st = dict(cmd='live_status', link='online', state='running', layer=2, total=layers + 7, percent=3, remaining_min=50, job='Cube Box',
              file='/data/Metadata/plate_1.gcode', task='', origin='cloud', stage=0, error=0, error_text='', hms=[], fault='', speed_pct=100,
              speed_name='Standard', speed_level=2, speed_mag=100)
    status = lambda: (ev("s=>PlaybackApp.onHostMessage(s)", st), pg.wait_for_timeout(120))
    picks = lambda: [m for m in sent if m.get('cmd') == 'live_pick']
    badge = lambda: ev("()=>document.getElementById('liveBadge').textContent")

    status()
    assert len(picks()) == 1 and picks()[0]['origin'] == 'cloud' and picks()[0]['file'] == '/data/Metadata/plate_1.gcode', picks()
    assert picks()[0]['started'] == 0, 'the printer said no start time, and nothing was recorded'
    no = dict(cmd='live_pick_result', found=False, job='Cube Box', total=st['total'], retry=0.6,
              reason="none of the 3 saved slice(s) has %d layers" % st['total'])
    ev("m=>PlaybackApp.onHostMessage(m)", no); pg.wait_for_timeout(100)
    assert 'this print’s G-code is not here: looking again shortly' in badge(), badge()
    vis = lambda i: ev("i=>!document.getElementById(i).hidden", i)
    assert vis('unknown') and not vis('hud') and 'Cube Box' in ev("()=>document.getElementById('unknownWhy').textContent"), 'nothing is shown rather than another print'
    rep = ev("()=>PlaybackApp.reportText()")
    assert 'printer’s job: “Cube Box”, file “/data/Metadata/plate_1.gcode”, a cloud print; no slice found: none of the' in rep \
        and '(looking again, try 1 of 6)' in rep, rep[:2500]
    status(); assert len(picks()) == 1, 'not before the time the plugin gave'
    pg.wait_for_timeout(700); status()
    assert len(picks()) == 2, ('asked again when told to', len(picks()))
    print('the printer did not have the file yet: the tab asks again when the plugin says, and says so: ok')

    for _ in range(10):                                  # it keeps not finding it: a few times only
        ev("m=>PlaybackApp.onHostMessage(m)", no); pg.wait_for_timeout(700); status()
    assert len(picks()) == 1 + 6, ('six times at most', len(picks()))
    assert 'nothing is shown' in badge(), badge()
    rep = ev("()=>PlaybackApp.reportText()")
    assert '(looked again 6 time(s)); nothing is shown' in rep, rep[:2500]
    ev("m=>PlaybackApp.onHostMessage(m)", dict(no, retry=0)); pg.wait_for_timeout(700); status()
    assert len(picks()) == 7
    print('and gives up after six looks, back to "open the file you sent": ok')

    # a new print (another job) starts the count again; a result without `retry` does not ask again. It says when it started: the printer's
    # time, else when the plugin's recording of it began
    st.update(job='Other', total=layers + 9, rec_at=1764800123000); status()
    assert len(picks()) == 8 and picks()[-1]['started'] == 1764800123, picks()[-1]
    ev("m=>PlaybackApp.onHostMessage(m)", dict(no, retry=0, job='Other')); pg.wait_for_timeout(700); status(); status()
    assert len(picks()) == 8 and 'nothing is shown' in badge(), (len(picks()), badge())
    st.update(started=1764800000)
    ev("m=>PlaybackApp.onHostMessage(m)", dict(no, job='Other')); pg.wait_for_timeout(700); status()
    assert len(picks()) == 9 and picks()[-1]['started'] == 1764800000, ('a new job may be looked for again; the printer\'s start time first', picks()[-1])
    print('a new job starts the count again; no retry asked, none made: ok')
    # found: the print is shown again; a file opened by hand also ends it; Live off too
    ev("m=>PlaybackApp.onHostMessage(m)", dict(cmd='live_pick_result', found=True, same=True, stamp='kX', name='Other', layers=layers)); pg.wait_for_timeout(150)
    assert not vis('unknown') and vis('hud'), 'found: shown'
    ev("m=>PlaybackApp.onHostMessage(m)", dict(no, job='Other')); pg.wait_for_timeout(150); assert vis('unknown')
    ev("t=>PlaybackApp.loadText(t,{name:'Opened by hand'})", GCODE); pg.wait_for_timeout(800); assert not vis('unknown') and vis('hud'), 'a file opened by hand'
    ev("m=>PlaybackApp.onHostMessage(m)", dict(no, job='Other')); pg.wait_for_timeout(150); assert vis('unknown')
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(150); assert not vis('unknown'), 'Live off'
    print('nothing shown until a print is found, a file is opened or Live goes off: ok')

    # ---- following live, a print is shown only once the plugin has said which G-code it is (Matt, 6 Dec: the plugin was still reading the
    # printer's file, minutes, and the tab went on showing another plate meanwhile)
    def gcode(nm, stamp):
        ev("m=>PlaybackApp.onHostMessage(m)", dict(cmd='gcode_begin', id='g' + stamp, name=nm, size=len(GCODE), when='now', stamp=stamp, chunks=1, pid=''))
        ev("m=>PlaybackApp.onHostMessage(m)", dict(cmd='gcode_chunk', id='g' + stamp, i=0, data=GCODE))
        ev("m=>PlaybackApp.onHostMessage(m)", dict(cmd='gcode_end', id='g' + stamp)); pg.wait_for_timeout(900)
    head = lambda: ev("()=>document.getElementById('unknownHead').textContent")
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(150)
    st.update(job='Big print', total=layers, started=0, rec_at=0); status()
    assert vis('unknown') and not vis('hud') and head().startswith('Looking for'), ('a new print: nothing until it is known', head())
    assert 'looking for the printer’s print' in badge(), badge()
    ev("m=>PlaybackApp.onHostMessage(m)", dict(cmd='live_pick_result', found=False, searching=True, reason='looking', job='Big print', total=layers)); pg.wait_for_timeout(150)
    assert vis('unknown') and head().startswith('Looking for'), 'still looking (reading the printer\'s file)'
    ev("m=>PlaybackApp.onHostMessage(m)", dict(cmd='live_pick_result', found=True, same=False, stamp='kBIG', name='Big print', layers=layers)); pg.wait_for_timeout(150)
    assert vis('unknown') and head().startswith('Loading') and 'loading the printer’s print' in badge(), (head(), badge())
    gcode('Another print', 'kOTHER')
    assert vis('unknown'), 'another G-code that arrives meanwhile is not shown as the print'
    gcode('Big print', 'kBIG')
    assert not vis('unknown') and vis('hud') and ev("()=>document.getElementById('fileName').textContent") == 'Big print', 'the one found: shown'
    # Live off and on again (or this printer picked again): the print found is still on screen, so it is shown while the plugin checks it
    ev("()=>PlaybackApp.liveSet(false)"); ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(150); status()
    assert picks()[-1]['have'] == 'kBIG' and not vis('unknown'), 'a print already found stays on screen'
    st.update(job='Next print', total=layers + 2); status()
    assert vis('unknown') and head().startswith('Looking for'), 'the next print: nothing until it is known'
    print('following live, a print is shown only once the plugin has said which G-code it is: ok')
    b.close()
assert not errs, errs
print('Bambu Studio print, the tab: all ok')
