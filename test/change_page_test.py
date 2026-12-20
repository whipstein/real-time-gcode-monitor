"""Filament changes and Live in the page: the change card and the timeline band while the replay is inside an AMS filament change, the big
error overlay, and the replay clock following the printer's speed. Browser test; run after `python3 build.py`. Needs bambu.gcode."""
import json
import re
from playwright.sync_api import sync_playwright

html = open('../dist/playback.html').read()
CFG = '; machine_unload_filament_time = 29\n; machine_load_filament_time = 25\n'
GCODE = open('bambu.gcode').read() + CFG
INIT = "window.orca = {postMessage: d => window.__toPy(JSON.stringify(d)), onMessage: () => {}};"

with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]); errs = []
    pg = b.new_page(viewport={'width': 1300, 'height': 800}); pg.on('pageerror', lambda e: errs.append(str(e)))
    sent = []; pg.expose_function('__toPy', lambda s: sent.append(json.loads(s)))
    pg.add_init_script(INIT)
    pg.route('http://x.local/', lambda r: r.fulfill(body=html, content_type='text/html')); pg.goto('http://x.local/'); pg.wait_for_timeout(300)
    pg.evaluate("t=>PlaybackApp.loadText(t,{name:'b'})", GCODE); pg.wait_for_timeout(600)
    ev = lambda js, arg=None: pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)

    cols = [x.strip().lstrip('#') for x in ev("()=>String(PlaybackApp.job.config.filament_colour)").replace(',', ';').split(';')]
    rgb = lambda h: tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    FROM, TO = rgb(cols[0][:6]), rgb(cols[1][:6])
    assert FROM != TO and sum(abs(a - b) for a, b in zip(FROM, TO)) > 200, ('the test file has two clearly different filament colours', cols)
    css = lambda c: 'rgb(%d, %d, %d)' % c
    ch = ev("()=>{const c=PlaybackApp.job.changes; return c.map(c=>({t0:c.t0,t1:c.t1,segs:c.segs.map(s=>({ph:s.ph,t0:s.t0,t1:s.t1}))}))}")
    assert len(ch) == 1, ch
    c = ch[0]; seg = {s['ph']: s for s in c['segs']}
    NAMES = {2: 'Unloading the old filament', 3: 'Loading the new filament', 4: 'Flushing the old colour out', 5: 'Wiping the nozzle'}
    card = lambda: ev("()=>({hidden:document.getElementById('chg').hidden, phase:document.getElementById('cgPhase').textContent, title:document.getElementById('cgTitle').textContent, left:document.getElementById('cgLeft').textContent, fill:parseFloat(document.getElementById('cgFill').style.width), feat:document.getElementById('hFeat').textContent, from:getComputedStyle(document.getElementById('cgFrom')).backgroundColor, to:getComputedStyle(document.getElementById('cgTo')).backgroundColor, bar:document.getElementById('cgBar').children.length})")

    # ---- the card: hidden outside the change, and says what the printer is doing inside it
    for t in (0, c['t0'] - 5, c['t1'] + 5, ev("()=>PlaybackApp.job.total") - 1):
        ev("t=>PlaybackApp.seek(t)", t); pg.wait_for_timeout(250)
        assert card()['hidden'] is True, ('card shows outside a change', t)
    fills = []
    assert {2, 3, 4} <= set(seg), ('the file has an unload, a load and a flush', sorted(seg))
    for ph, name in NAMES.items():
        if ph not in seg: continue                    # this file never wipes: its block ends with the flush
        s = seg[ph]; ev("t=>PlaybackApp.seek(t)", (s['t0'] + s['t1']) / 2); pg.wait_for_timeout(250)
        k = card()
        assert not k['hidden'] and k['phase'] == name, (ph, k)
        assert k['feat'] == name, ('the line type row names the phase too', k)
        assert k['title'] == 'Changing filament · 1 → 2', k
        assert k['from'] == css(FROM) and k['to'] == css(TO), ('the swatches are the filament colours', k)
        assert k['bar'] == len(c['segs']), ('the bar has a piece for every phase', k)
        assert 'left' in k['left'], k
        fills.append(k['fill'])
    assert fills == sorted(fills) and fills[0] > 0 and fills[-1] < 100, ('the progress grows through the change', fills)
    ev("t=>PlaybackApp.seek(t)", c['t0'] + 0.01); pg.wait_for_timeout(250)
    assert card()['fill'] < 2, 'it starts at the beginning'
    print('change card: hidden outside, phase / colours / progress inside: ok')

    # ---- following a print live: the replay waits at the end of the change while the printer has gone on (cleaning the nozzle): no card
    at = c['t1'] - 0.05
    ev("t=>PlaybackApp.seek(t)", at); pg.wait_for_timeout(250)
    assert card()['hidden'] is False and card()['phase'], 'at the end of the change'
    lnum = ev("t=>{const L=PlaybackApp.job.layers, so=L[0]&&L[0].start?1:0; return L.findIndex(l=>l.t0<=t&&t<l.t1)-so+1}", at)
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    hold = dict(cmd='live_status', link='online', state='paused', layer=lnum, total=0, percent=-1, remaining_min=-1, job='Tubs', task='71', error=0,
                error_text='', hms=[], fault='', speed_pct=100, speed_name='Standard', speed_level=2, speed_mag=100)
    ev("()=>PlaybackApp._loadedStamp('kT')")                     # (as the plugin's G-code would have it)
    ev("s=>PlaybackApp.onHostMessage(s)", dict(hold, stage=0, stage_text='x')); pg.wait_for_timeout(100)
    ev("m=>PlaybackApp.onHostMessage(m)", dict(cmd='live_pick_result', found=True, same=True, stamp='kT', name='b', layers=0)); pg.wait_for_timeout(100)   # the plugin: this is the print
    def shown(stage):
        ev("s=>PlaybackApp.onHostMessage(s)", dict(hold, stage=stage, stage_text='x')); pg.wait_for_timeout(300)
        assert abs(ev("()=>PlaybackApp.time") - at) < 0.5 and ev("()=>PlaybackApp.live.on"), 'the replay holds where it was'
        return not card()['hidden']
    assert shown(4) and shown(24) and shown(22) and shown(0) and shown(-1), 'changing, loading or unloading filament (or no stage said): the card stays'
    assert not shown(14), 'cleaning the nozzle: the printer is not changing filament any more'
    assert not shown(13), 'nor while homing'
    assert shown(4), 'and back when it changes filament again'
    # Live looks for the print again (another job) and the plugin answers before the next frame: the card comes back. (It stayed hidden: the
    # look hid it without letting it go, so the frames that followed took it as still shown. Whether a frame came in between was luck.)
    ev("([s, r])=>{ PlaybackApp.onHostMessage(s); PlaybackApp.onHostMessage(r); }",
       [dict(hold, stage=4, stage_text='x', task='72'), dict(cmd='live_pick_result', found=True, same=True, stamp='kT', name='b', layers=0)])
    assert any(m.get('cmd') == 'live_pick' and m.get('have') == 'kT' for m in sent[-3:]), ('Live looked again', sent[-3:])
    pg.wait_for_timeout(300)
    assert card()['hidden'] is False and ev("()=>PlaybackApp.live.blank") is None, ('a look that ends at once: the card is back', card())
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(250)
    ev("t=>PlaybackApp.seek(t)", at); pg.wait_for_timeout(250)
    assert card()['hidden'] is False, 'Live off: the replay alone decides'
    print('following a print live, the card goes when the printer has moved on from the change: ok')

    # ---- the timeline band: from the old colour to the new one, along the lower half of the track
    ev("t=>PlaybackApp.seek(t)", 0); pg.wait_for_timeout(250)
    px = ev("""(c)=>{const cv=document.getElementById('tlc'), g=cv.getContext('2d'), w=cv.clientWidth, d=cv.width/w, tot=PlaybackApp.job.total;
        const at=(x,y)=>Array.from(g.getImageData(Math.round(x*d),Math.round(y*d),1,1).data);
        const x0=c.t0/tot*w, x1=Math.max(x0+4,c.t1/tot*w), y=14+12*0.75;
        return {w, x0, x1, left:at(x0+1.5,y), right:at(x1-1.5,y), before:at(x0-12,y), after:at(x1+12,y), upper:at((x0+x1)/2,14+12*0.2)}; }""", c)
    L, R_, B, A, U = px['left'], px['right'], px['before'], px['after'], px['upper']
    dist = lambda a, c: sum(abs(a[i] - c[i]) for i in range(3))
    assert dist(L, FROM) < dist(L, TO) and dist(R_, TO) < dist(R_, FROM), ('the band runs from the old colour to the new one', px, FROM, TO)
    assert dist(L, FROM) < 150 and dist(R_, TO) < 150, ('and is in those colours', px, FROM, TO)
    assert dist(B, A) < 30 and dist(B, FROM) > 120 and dist(B, TO) > 120, ('the track either side is plain', px)
    assert dist(U, L) > 60 and dist(U, R_) > 60, ('the upper half of the track is left alone', px)
    # hovering it names the phase
    tl = ev("()=>{const r=document.getElementById('tlc').getBoundingClientRect(); return {x:r.left, y:r.top, w:r.width}}")
    tot = ev("()=>PlaybackApp.job.total"); mid = (seg[3]['t0'] + seg[3]['t1']) / 2
    pg.mouse.move(tl['x'] + mid / tot * tl['w'], tl['y'] + 20); pg.wait_for_timeout(200)
    tip = ev("()=>document.getElementById('tip').textContent")
    assert 'Loading the new filament' in tip, tip
    print('timeline band and tooltip: ok')

    # ---- the big error overlay
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(200)
    base = dict(cmd='live_status', link='online', state='running', layer=12, total=50, percent=30, remaining_min=3, job='Tubs', task='77', stage=0, error=0,
                error_text='', hms=[], fault='', speed_pct=100, speed_name='Standard', speed_level=2, speed_mag=100)
    send = lambda **kw: (ev("s=>PlaybackApp.onHostMessage(s)", dict(base, **kw)), pg.wait_for_timeout(150))
    alarm = lambda: ev("()=>({hidden:document.getElementById('alarm').hidden, head:document.getElementById('aHead').textContent, lines:document.getElementById('aLines').textContent, codes:document.getElementById('aCodes').textContent, why:document.getElementById('aWhy').hidden ? '' : document.getElementById('aWhy').textContent, badge:document.getElementById('liveBadge').textContent, cls:document.getElementById('liveBadge').className})")
    send(); assert alarm()['hidden'] is True, 'a healthy print has no overlay'
    send(error=0x0300400C, error_text='0300-400C')
    a = alarm(); assert not a['hidden'] and a['head'] == 'The print was cancelled' and '0300-400C' in a['codes'] and 'Tubs' in a['lines'] and 'layer 12 of 50' in a['lines'], a
    assert 'ERROR 0300-400C' in a['badge'] and 'bad' in a['cls'], ('the badge says ERROR too', a)
    box = ev("()=>{const s=document.getElementById('stage').getBoundingClientRect(), a=document.getElementById('alarm').getBoundingClientRect(), c=document.querySelector('#alarm .aCard').getBoundingClientRect(); return {s:[s.left,s.top,s.width,s.height], a:[a.left,a.top,a.width,a.height], c:[c.left,c.top,c.width,c.height]}}")
    assert all(abs(x - y) < 1.5 for x, y in zip(box['s'], box['a'])), ('the overlay covers the whole view', box)
    assert box['c'][2] >= 380 and box['c'][3] >= 220, ('and its card is big', box)
    assert abs((box['c'][0] + box['c'][2] / 2) - (box['s'][0] + box['s'][2] / 2)) < 2 and abs((box['c'][1] + box['c'][3] / 2) - (box['s'][1] + box['s'][3] / 2)) < 2, ('in the middle', box)
    head_px = ev("()=>parseFloat(getComputedStyle(document.getElementById('aHead')).fontSize)"); assert head_px >= 30, ('a big headline', head_px)
    top = ev("()=>{const e=document.elementFromPoint(200,520); return e && (e.id || e.className || e.tagName)}")
    assert top == 'gl', ('the view behind it can still be turned: the overlay lets clicks through outside its card', top)
    pg.screenshot(path='shots/alarm_page.png')
    # in words: what the plugin found for the code is the big text, the code is small under it, and the badge has the start of it
    words = 'The cutter is stuck. Please make sure the cutter handle is out and check the filament sensor cable connection.'
    send(error=0x0300800B, error_text='0300-800B', explain={'0300-800B': words}); a = alarm()
    assert a['head'] == 'Printer error' and a['why'] == words and a['codes'] == 'Code 0300-800B' and 'ERROR: The cutter is stuck' in a['badge'], a
    card = ev("()=>{const e=document.getElementById('pState'); return [e.textContent, e.title]}")
    assert card[0] == 'Printing \u00b7 The cutter is stuck' and words in card[1] and '0x' not in card[0] + card[1], ('the printer card says it in words too', card)
    size = ev("()=>['aWhy','aLines','aCodes'].map(i=>parseFloat(getComputedStyle(document.getElementById(i)).fontSize))")
    assert size[0] > size[1] > size[2], ('the explanation is the biggest, the code the smallest', size)
    t = ev("()=>document.getElementById('liveBadge').title"); assert words in t and '0300-800B' in t, t
    assert words in ev("()=>PlaybackApp.reportText()"), 'and the problem report has it'
    pg.screenshot(path='shots/alarm_words_page.png')
    many = {f'0700-2000-0002-000{i}': f'Problem {i}: ' + 'a long explanation of it. ' * 12 for i in range(1, 8)}
    send(state='paused', hms=[{'code': c, 'level': 2} for c in many], explain=many)
    fit = ev("()=>{const s=document.getElementById('stage').getBoundingClientRect(), d=document.getElementById('aDismiss').getBoundingClientRect(), h=document.getElementById('aHead').getBoundingClientRect(); return [h.top >= s.top, d.bottom <= s.bottom]}")
    assert fit == [True, True], ('with many long ones the headline and Dismiss are still in view', fit)
    send(error=0x0700FFFE, error_text='0700-FFFE'); a = alarm(); assert 'No explanation found' in a['why'] and 'ERROR 0700-FFFE' in a['badge'], a
    send(error=0x0300400C, error_text='0300-400C')
    # same error again: stays up; Dismiss hides it for that error only
    send(error=0x0300400C, error_text='0300-400C', layer=13, percent=31); assert alarm()['hidden'] is False, 'it stays while the printer says so'
    pg.click('#aDismiss'); pg.wait_for_timeout(150); a = alarm(); assert a['hidden'] is True and 'ERROR' in a['badge'], ('dismissed, the badge still says ERROR', a)
    send(error=0x0300400C, error_text='0300-400C', layer=14, percent=32); assert alarm()['hidden'] is True, 'the same error stays dismissed as the print moves on'
    send(error=0x05004001, error_text='0500-4001'); assert alarm()['hidden'] is False, 'a different error comes up again'
    send(); a = alarm(); assert a['hidden'] is True and 'ERROR' not in a['badge'], ('it goes when the printer says it is fine', a)
    send(error=0x0300400C, error_text='0300-400C'); assert alarm()['hidden'] is False, 'after it cleared, the same error is news again'
    # the other kinds
    send(state='failed'); a = alarm(); assert not a['hidden'] and a['head'] == 'The print failed' and 'did not say why' in a['why'], a
    send(state='paused', stage=6, fault='Filament ran out'); a = alarm(); assert not a['hidden'] and a['head'] == 'Filament ran out' and 'waiting for you' in a['lines'], a
    send(state='paused', hms=[{'code': '0700-2000-0002-0001', 'level': 2}]); a = alarm(); assert not a['hidden'] and 'HMS 0700-2000-0002-0001' in a['codes'], a
    send(hms=[{'code': '0500-0100-0002-000B', 'level': 2}]); a = alarm()
    assert a['hidden'] is True and 'ERROR' not in a['badge'], ('a warning while the print goes on (the X2D) is no alarm', a)
    t = ev("()=>document.getElementById('liveBadge').title"); assert 'HMS 0500-0100-0002-000B (warning)' in t and 'not errors' in t, t
    rep = ev("()=>PlaybackApp.reportText()"); assert 'HMS 0500-0100-0002-000B (level 2)' in rep and 'print_error none' in rep, rep[:600]
    send(hms=[{'code': '0C00-0300-0001-0007', 'level': 1}]); assert alarm()['hidden'] is False, 'a fatal one while printing is'
    send(hms=[{'code': '0700-2000-0003-0001', 'level': 3}]); assert alarm()['hidden'] is True, 'a common-level HMS message is not an emergency'
    send(state='idle', error=5, error_text='0000-0005'); assert alarm()['hidden'] is True, 'a stale error in an idle printer is not news'
    send(state='finished', error=5, error_text='0000-0005'); assert alarm()['hidden'] is True
    send(error=0x0300400C, error_text='0300-400C'); assert alarm()['hidden'] is False
    ev("s=>PlaybackApp.onHostMessage(s)", dict(cmd='live_status', link='offline')); pg.wait_for_timeout(150); assert alarm()['hidden'] is True, 'no data, no alarm (the badge says the printer is unreachable)'
    send(error=0x0300400C, error_text='0300-400C'); assert alarm()['hidden'] is False
    ev("()=>{PlaybackApp.live.at = performance.now() - 60000}"); pg.wait_for_timeout(1300)
    assert alarm()['hidden'] is True, 'old data never raises an alarm'
    send(error=0x0300400C, error_text='0300-400C'); assert alarm()['hidden'] is False
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(150); assert alarm()['hidden'] is True, 'Live off: no overlay'
    print('error overlay: shows, covers the view, dismisses per error, clears, ignores stale and old news: ok')

    # ---- the replay clock follows the printer's speed
    layers = ev("()=>PlaybackApp.job.layers.map(l=>[l.t0,l.t1])")
    so = 1 if ev("()=>!!PlaybackApp.job.layers[0].start") else 0
    wide = max(range(so, len(layers) - 1), key=lambda i: layers[i][1] - layers[i][0]); layer_no = wide + 1 - so      # (not the last layer: the clock stops at its last printed line, the end G-code waits for the printer to finish)
    assert layers[wide][1] - layers[wide][0] > 40, ('there is a long layer to measure in', layers[wide])

    def measure(pct, k=1.0, state='running', secs=2.4):
        ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
        ev("k=>{PlaybackApp.live.trk.k=k}", k)
        st = dict(base, state=state, layer=layer_no, total=len(layers) - so, percent=-1, speed_pct=pct)
        ev("s=>PlaybackApp.onHostMessage(s)", st); pg.wait_for_timeout(500)
        # the slope of the clock against the wall clock, fitted through samples every 80 ms (a slow frame holds the clock back for a moment and the next
        # one catches it up to where the printer is, so two samples alone can land on either side of that)
        r = ev("""async (secs)=>{ const xs=[], ys=[]; const t0=performance.now(); while (performance.now()-t0 < secs*1000) { await new Promise(r=>setTimeout(r, 80)); xs.push((performance.now()-t0)/1000); ys.push(PlaybackApp.time); }
                   const n=xs.length, mx=xs.reduce((a,b)=>a+b,0)/n, my=ys.reduce((a,b)=>a+b,0)/n; let sxy=0, sxx=0; for (let i=0;i<n;i++){ sxy+=(xs[i]-mx)*(ys[i]-my); sxx+=(xs[i]-mx)**2; } return sxy/sxx; }""", secs)
        ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100)
        return r
    r100, r166, r50 = measure(100), measure(166), measure(50)
    assert 0.75 < r100 < 1.25, ('Standard: real time', r100)
    assert 1.35 < r166 < 2.0 and r166 / r100 > 1.45, ('Ludicrous runs the clock at about 1.66x', r166, r100)
    assert 0.35 < r50 < 0.7, ('Silent at about half', r50)
    rk = measure(100, k=0.5); assert 0.35 < rk < 0.7, ('the learned correction scales the rate', rk)
    rp = measure(166, state='paused'); assert abs(rp) < 0.05, ('paused: the clock stands still at any speed', rp)
    print('replay speed follows the printer: standard %.2f, ludicrous %.2f, silent %.2f, corrected %.2f, paused %.2f' % (r100, r166, r50, rk, rp))

    # ---- and learns the printer's real pace from the layers it reports. The page's clock is moved on by hand, so that minutes pass at once:
    # three layers about a minute of the plan apart, reported 1/1.5 of that apart in the page's time, so the printer is going 1.5x as fast as the plan
    ev("""()=>{ if (!window.__pn) { window.__pn = performance.now.bind(performance); window.__off = 0; performance.now = () => window.__pn() + window.__off; } }""")
    bump = lambda secs: ev("s=>{window.__off += s * 1000}", secs)
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100); ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    assert ev("()=>PlaybackApp.live.trk.k") == 1, 'a new Live session starts at k = 1'
    nxt = lambda after: next(i for i in range(so, len(layers)) if layers[i][0] >= after)
    l1 = so; l2 = nxt(layers[l1][0] + 45); l3 = nxt(layers[l2][0] + 45)
    stamp = lambda layer: ev("s=>{PlaybackApp.onHostMessage(s); return [performance.now()/1000, PlaybackApp.live.win && PlaybackApp.live.win.lo]}", dict(base, layer=layer - so + 1, total=len(layers) - so, percent=-1, speed_pct=100, line=-1))
    def hold(secs, layer):                                      # the printer reports every 2 s: the same layer again and again, while the page's time goes on
        for _ in range(int(secs // 2)): bump(2); stamp(layer)
        bump(secs % 2)
    stamp(l1); hold(20, l1); wa, loa = stamp(l2)
    assert ev("()=>PlaybackApp.live.trk.k") == 1, 'one step is not enough to say a pace'
    hold((layers[l3][0] - layers[l2][0]) / 1.5, l2); wb, lob = stamp(l3)
    r = (lob - loa) / (wb - wa); span = wb - wa
    conf = min(1, span / 120) * (1 / 4)                          # two anchors count for a quarter, and for as much of two minutes as they cover (build 53: they used to count in full)
    want = 1 + max(0.1, min(0.35, span / 200)) * conf * (r - 1)
    k = ev("()=>PlaybackApp.live.trk.k")
    assert abs(r - 1.5) < 0.05 and abs(k - want) < 0.01, ('k moves part of the way to the printer\'s measured pace', k, want, r)
    assert ev("()=>PlaybackApp.live.trk.anchors.length") == 2, 'the two layer changes are the anchors'
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100); ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    assert ev("()=>PlaybackApp.live.trk.k") == 1 and ev("()=>PlaybackApp.live.trk.anchors.length") == 0, 'k starts again at 1 when Live is switched off and on'
    print('the pace is learned from the layers: k = %.3f (the printer ran %.2fx the plan)' % (k, r))

    # ---- the printer's G-code line number: believed once it keeps agreeing with the layer, then followed; shown in the tooltip and the problem report
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100); ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    lidx = so + 2; lo_, hi_ = layers[lidx]; lno = lidx + 1 - so          # an ordinary layer, about 20 s of the plan with plenty of lines
    assert hi_ - lo_ > 15, ('a layer long enough to run in', layers[lidx])
    # nine different lines in the first fifth of the layer, so that where the line puts the printer is far from both the end of the layer
    # and where the window and the time passed alone would put it
    lines = ev("""a=>{ const j=PlaybackApp.job, ix=[]; for (let k=0;k<j.moves;k++) if (j.t0[k]>=a[0] && j.t0[k]<a[1] && (!ix.length || j.line[k]>j.line[ix[ix.length-1]])) ix.push(k);
                    const out=[]; for (let i=0;i<9;i++) out.push(j.line[ix[Math.floor((ix.length-1)*(0.02+0.18*i/8))]]); return out; }""", [lo_, hi_])
    assert lines == sorted(set(lines)) and len(lines) == 9 and lines[0] > 0, ('nine different lines in the layer', lines)
    sendL = lambda ln: (ev("s=>PlaybackApp.onHostMessage(s)", dict(base, layer=lno, total=len(layers) - so, percent=-1, speed_pct=100, line=ln)), bump(2), pg.wait_for_timeout(30))
    trusted = lambda: ev("()=>PlaybackApp.live.trk.line.trusted")
    sendL(lines[0]); assert trusted() is False, 'one report proves nothing'
    tip = lambda: ev("()=>document.getElementById('liveBadge').title")
    assert 'reported but not trusted' in tip() or 'not reported' not in tip(), tip()
    for ln in lines[1:]: sendL(ln)
    assert trusted() is True and 'G-code line trusted' in tip(), ('after a few reports that agree with the layer', tip())
    cardLine = lambda: ev("()=>document.getElementById('rLine').textContent")
    assert cardLine().startswith('trusted'), ('the card says the line number is followed', cardLine())
    ev("()=>PlaybackApp.openReport()"); pg.wait_for_timeout(200)
    text = ev("()=>document.getElementById('repText').value"); ev("()=>document.getElementById('repClose').click()")
    row = [x for x in text.split('\n') if x.startswith('live clock:')]
    assert row and 'G-code line trusted' in row[0] and 'printer line %d' % lines[-1] in row[0] and 'window' in row[0], ('the problem report says what the tracker knows', row)
    # the clock goes to where the line says the printer is, not to where the layer's start and the time passed would put it
    pg.wait_for_timeout(1500)
    got = ev("""()=>{ const L=PlaybackApp.live, l=L.trk.line, w=L.win, r=L.rate*L.trk.k, tgt=Math.max(w.lo, Math.min(w.hi, l.p + (performance.now()/1000 - l.wall + 0.3)*r));
                       return {t:PlaybackApp.time, tgt, lo:w.lo, hi:w.hi, p:l.p, floor: w.lo + (performance.now()/1000 - L.trk.winWall)*r}; }""")
    assert abs(got['t'] - got['tgt']) < 1.0 and abs(got['floor'] - got['tgt']) > 6, ('the clock is where the line puts the printer, not where the window alone would', got)
    sendL(-1); assert trusted() is False, 'a printer that stops sending its line number is not followed'
    assert cardLine() == 'not reported', ('and the card says it does not send one', cardLine())
    sendL(lines[-1] + 700000); sendL(lines[-1] + 700001); sendL(lines[-1] + 700002); assert trusted() is False
    assert cardLine() == 'not trusted', ('a line number that does not follow the file is said not to be trusted', cardLine())
    sendL(lines[0]); sendL(lines[1]); sendL(lines[2]); sendL(lines[3]); sendL(lines[4])
    assert trusted() is True, 'believed again'
    ev("t=>PlaybackApp.loadText(t,{name:'again'})", GCODE); pg.wait_for_timeout(600)
    assert trusted() is False and ev("()=>PlaybackApp.live.trk.reports") == 1, 'another print on screen: what was learned about the last one is gone (a new tracker has seen one report)'
    print('the printer\'s line number: believed after %d agreeing reports, shown in the badge tooltip and the problem report, dropped when it goes away' % len(lines))
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100)

    # ---- the replay speed card: the speed mode, what was learned, what the replay runs at, how far off it was, and a trace
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100); ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    prn = lambda: ev("""()=>{ const g=(i)=>document.getElementById(i), r=g('prn').getBoundingClientRect();
        return {hidden:g('prn').hidden, mode:g('rMode').textContent, modeTip:g('rMode').title, learn:g('rLearn').textContent, heat:g('rLearn').classList.contains('heat'),
                eff:g('rEff').textContent, err:g('rErr').textContent, errTip:g('rErr').title, warn:g('rErr').classList.contains('warn'), line:g('rLine').textContent,
                pts:g('rPoly').getAttribute('points'), base:+g('rBase').getAttribute('y1'), box:[r.left, r.top, r.width, r.height].map(Math.round)}; }""")
    boxes = []
    w1, lo1 = stamp(l1)
    p0 = prn(); boxes.append(p0['box'])
    assert not p0['hidden'] and p0['mode'] == '\u00d71.00 Standard' and p0['learn'] == '\u00d71.000' and not p0['heat'] and p0['eff'] == '\u00d71.000', p0
    assert p0['err'] == '\u2013' and p0['line'] == 'not reported' and p0['pts'] == '', ('before anything is learned: no error, no trace', p0)
    pg.wait_for_timeout(500)
    ck = ev("()=>({n:PlaybackApp.live.clk.length, last:PlaybackApp.live.clk[PlaybackApp.live.clk.length-1], t:PlaybackApp.time, now:performance.now()/1000})")
    assert ck['n'] >= 3 and abs(ck['last'][1] - ck['t']) < 0.5 and 0 <= ck['now'] - ck['last'][0] < 0.5, ('the page keeps where its clock was, about every tenth of a second', ck)
    # the page's clock history is replaced by an exact one: 0.6x the plan's speed (the replay is behind), then fast and waiting at the end of the layer (ahead)
    def stamp_clk(layer, t0, c0, slope, cap=1e9):
        return ev("""a=>{ const L=PlaybackApp.live, now=performance.now()/1000, f=(w)=>Math.min(a.cap, a.c0+(w-a.t0)*a.slope), h=[];
                        for (let w=a.t0; w<now; w+=0.1) h.push([w, f(w)]); h.push([now, f(now)]);
                        L.clk=h; PlaybackApp.onHostMessage(a.st); return {ev:L.trk.event, errs:L.errs.slice(), rate:L.rate*L.trk.k, k:L.trk.k, now}; }""",
                  dict(t0=t0, c0=c0, slope=slope, cap=cap, st=dict(base, layer=layer - so + 1, total=len(layers) - so, percent=-1, speed_pct=100, line=-1)))
    hold(18, l1); bump(2); r2 = stamp_clk(l2, w1, lo1, 0.6)         # (the printer reports every 2 s: a silence is not a crossing)
    e2 = r2['ev']; assert e2['seq'] == 1 and len(r2['errs']) == 1, r2
    want = lo1 + (e2['w'] - w1) * 0.6 - e2['p']
    assert want < -20 and abs(r2['errs'][0]['err'] - want) < 0.01, ('behind the printer by what the history says', want, r2['errs'])
    p1 = prn(); boxes.append(p1['box'])
    assert p1['err'].startswith('\u2212%.1f s' % abs(want)) and 'rms %.1f' % abs(want) in p1['err'] and p1['warn'] is True and 'behind' in p1['errTip'], ('shows how far behind, in red', p1)
    w2 = r2['now']; p3 = layers[l3][0]; lo2 = e2['p']
    hold((p3 - lo2) / 1.5 - 1, l2); bump(1); r3 = stamp_clk(l3, w2, lo2, 4.0, cap=p3)         # the printer took 1/1.5 of the plan's time: a pace that can be learned
    e3 = r3['ev']; assert e3['seq'] == 2 and len(r3['errs']) == 2, r3
    reached = w2 + (p3 - lo2) / 4.0
    want3 = (e3['w'] - reached) * r3['rate']
    assert want3 > 2 and abs(r3['errs'][1]['err'] - want3) < 0.5, ('ahead of the printer by how long it waited, in print seconds', want3, r3['errs'])
    p2 = prn(); boxes.append(p2['box'])
    assert p2['err'].startswith('+%.1f s' % r3['errs'][1]['err']) and 'ahead' in p2['errTip'], ('shows how far ahead', p2)
    k3 = r3['k']; assert 1.005 < k3 < 1.1, ('two places seen: a little pace learned, not all of it (build 53)', k3)
    assert p2['learn'] == '\u00d7%.3f' % k3 and p2['heat'] is (abs(k3 - 1) > 0.02), ('the learned pace is shown, and stands out once it is more than 2% from 1', p2)
    assert p2['eff'] == '\u00d7%.3f' % r3['rate'] and abs(r3['rate'] - k3) < 1e-9, ('and the speed the replay runs at is the mode times that', p2, r3)
    pts = [tuple(float(v) for v in q.split(',')) for q in p2['pts'].split(' ')]
    assert len(pts) >= 5, ('a point for the reports (a long stretch of them is thinned out)', p2['pts'])
    assert all(0 <= x <= 216 and 0 <= y <= 30 for x, y in pts) and pts[-1][0] == 216.0 and all(a[0] < b[0] for a, b in zip(pts, pts[1:])), ('the trace stays in its box, newest at the right', pts)
    assert len({y for _, y in pts}) >= 2 and 0 < p2['base'] < 30, ('and moves when the multiplier does', pts, p2['base'])
    ev("()=>PlaybackApp.openReport()"); pg.wait_for_timeout(200)
    text = ev("()=>document.getElementById('repText').value"); ev("()=>document.getElementById('repClose').click()")
    row = [x for x in text.split('\n') if x.startswith('replay speed:')]
    assert row and 'mode x1.00 (Standard)' in row[0] and 'learned x%.3f' % k3 in row[0] and 'running at x%.3f' % k3 in row[0] and ('-%.1f' % abs(want)) in row[0] and ('+%.1f' % r3['errs'][1]['err']) in row[0] and re.search(r'in \d+ reports', row[0]), ('the problem report has the monitor too', row)
    # a pace well away from 1 stands out (two places seen now learn only a little of it, so the pace is put there by hand)
    ev("()=>{ PlaybackApp.live.trk.k = 1.3; }"); ev("s=>PlaybackApp.onHostMessage(s)", dict(base, layer=l3 - so + 1, total=len(layers) - so, percent=-1, speed_pct=100, line=-1)); pg.wait_for_timeout(100)
    ph = prn(); assert ph['heat'] is True and float(ph['learn'][1:]) > 1.1, ('a pace that is not 1 stands out', ph)
    # other speed modes, none reported, a name that does not fit: the card keeps its shape
    ev("s=>PlaybackApp.onHostMessage(s)", dict(base, speed_pct=124, speed_name='Sport', layer=l3 - so + 1, total=len(layers) - so, percent=-1, line=-1)); pg.wait_for_timeout(100)
    p4 = prn(); boxes.append(p4['box']); assert p4['mode'] == '\u00d71.24 Sport', p4
    ev("s=>PlaybackApp.onHostMessage(s)", dict(base, speed_pct=0, speed_name='', layer=l3 - so + 1, total=len(layers) - so, percent=-1, line=-1)); pg.wait_for_timeout(100)
    p5 = prn(); boxes.append(p5['box']); assert p5['mode'] == 'not reported' and 'starts from' in p5['modeTip'], p5
    ev("s=>PlaybackApp.onHostMessage(s)", dict(base, speed_pct=100, speed_name='An extremely long name for a speed mode, longer than any card', stage_text='Printing with an equally long description of everything that is going on right now', layer=l3 - so + 1, total=len(layers) - so, percent=-1, line=-1)); pg.wait_for_timeout(100)
    p6 = prn(); boxes.append(p6['box'])
    ev("s=>PlaybackApp.onHostMessage(s)", dict(base, state='paused', stage=0, layer=l3 - so + 1, total=len(layers) - so, percent=-1, speed_pct=100, line=-1)); pg.wait_for_timeout(100)
    p7 = prn(); boxes.append(p7['box']); assert p7['eff'] == 'paused', ('paused: the replay is not running', p7)
    assert ev("()=>PlaybackApp.live.errs.length") == 2, 'reports that cross no layer or percent boundary add no error'
    assert all(b == boxes[0] for b in boxes), ('the card is the same size and in the same place whatever it says', boxes)
    # old data hides the whole card; a new session forgets the last one
    bump(10); pg.wait_for_timeout(1300); assert prn()['hidden'] is True, 'no data from the printer: no card'
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100); ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    stamp(l1); p8 = prn()
    assert p8['err'] == '\u2013' and p8['pts'] == '' and p8['learn'] == '\u00d71.000' and ev("()=>[PlaybackApp.live.errs.length, PlaybackApp.live.mult.length, PlaybackApp.live.clk.length < 40]") == [0, 1, True], ('a new Live session starts the monitor again', p8)
    print('replay speed card: speed mode, learned pace, replay speed, error (%.1f behind, %.1f ahead) and trace, in a card that never changes size' % (-want, want3))
    ev("()=>PlaybackApp.liveSet(false)"); pg.wait_for_timeout(100)

    # ---- the badge tells which speed it follows
    ev("()=>PlaybackApp.liveSet(true)"); pg.wait_for_timeout(100)
    ev("s=>PlaybackApp.onHostMessage(s)", dict(base, speed_pct=124, speed_name='Sport', layer=layer_no, total=len(layers) - so, percent=-1)); pg.wait_for_timeout(200)
    badge = ev("()=>document.getElementById('liveBadge').textContent"); assert 'Sport ×1.24' in badge, badge
    ev("s=>PlaybackApp.onHostMessage(s)", dict(base, speed_pct=0, speed_name='')); pg.wait_for_timeout(200)
    badge = ev("()=>document.getElementById('liveBadge').textContent"); assert '×' not in badge, ('no speed reported, none claimed', badge)
    print('badge: ok')
    assert not errs, errs
    b.close()
print('change page: all ok')
