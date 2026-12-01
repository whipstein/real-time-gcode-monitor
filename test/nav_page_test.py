# The mouse in the real page, set the way OrcaSlicer's Preferences -> Control has it: each button does what Options says (None,
# Pan or Rotate), the L<->R button swaps left and right, the rotate button pans with Shift, the wheel can be reversed, and a view
# saved by the older single "swap" switch still works. Needs playwright + chromium.
from playwright.sync_api import sync_playwright
html = open('../dist/playback.html').read(); g = open('bambu.gcode').read()
errs = []; bad = []


def check(name, ok, info=''):
    print(('ok  ' if ok else 'FAIL') + ' ' + name, info)
    if not ok: bad.append(name)


with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
    pg = b.new_page(viewport={'width': 1200, 'height': 760})
    pg.on('pageerror', lambda e: errs.append('pageerror: ' + str(e)))
    pg.set_content(html); pg.wait_for_timeout(300)
    pg.evaluate("t => PlaybackApp.loadText(t,{name:'a.gcode',when:'test'})", g); pg.wait_for_timeout(800)
    pg.evaluate("()=>{PlaybackApp.setPrefs({head:false,gantry:false}); PlaybackApp.seek(PlaybackApp.job.total)}"); pg.wait_for_timeout(200)
    cam = "()=>PlaybackApp._cam()"

    def dist(a, c): return sum((x - y) ** 2 for x, y in zip(a, c)) ** .5

    def drag(button, shift=False, dx=140, dy=40):
        """What a drag did to the view: 'rotate' (the direction changed), 'pan' (it moved, the direction did not) or 'nothing'."""
        pg.evaluate("()=>PlaybackApp.look(60,60,5, 60-90,60-110,5+90)"); pg.wait_for_timeout(60)
        c0 = pg.evaluate(cam)
        pg.mouse.move(600, 400)
        if shift: pg.keyboard.down('Shift')
        pg.mouse.down(button=button); pg.mouse.move(600 + dx // 2, 400 + dy // 2); pg.mouse.move(600 + dx, 400 + dy); pg.mouse.up(button=button)
        if shift: pg.keyboard.up('Shift')
        pg.wait_for_timeout(60)
        c1 = pg.evaluate(cam)
        if dist(c0['dir'], c1['dir']) > 0.02: return 'rotate'
        return 'pan' if dist(c0['pos'], c1['pos']) > 0.5 else 'nothing'

    def what(shift=False): return [drag(bt, shift) for bt in ('left', 'middle', 'right')]

    def panel(open_): 
        if pg.evaluate("()=>document.getElementById('optPanel').hidden") == open_: pg.click('#optBtn')

    def setting(): return pg.evaluate("()=>['dragLeft','dragMiddle','dragRight'].map(i=>document.getElementById(i).value)")

    def choose(left, middle, right):
        panel(True)
        pg.select_option('#dragLeft', left); pg.select_option('#dragMiddle', middle); pg.select_option('#dragRight', right)
        panel(False)

    # 1) OrcaSlicer's own defaults
    panel(True); check('the options start with OrcaSlicer\'s defaults', setting() == ['rotate', 'pan', 'pan'], setting()); panel(False)
    check('default: left rotates, middle and right pan', what() == ['rotate', 'pan', 'pan'], what())
    check('Shift with the rotate button pans, and changes nothing else', what(shift=True) == ['pan', 'pan', 'pan'], what(shift=True))
    check('the corner button is not lit while it is OrcaSlicer\'s default', not pg.evaluate("()=>document.getElementById('vMouse').classList.contains('on')"))

    # 2) each button can be anything, and None does nothing
    choose('none', 'rotate', 'pan')
    check('left None: nothing; middle Rotate; right Pan', what() == ['nothing', 'rotate', 'pan'], what())
    choose('pan', 'none', 'rotate')
    check('left Pan; middle None; right Rotate', what() == ['pan', 'nothing', 'rotate'], what())
    check('Shift with Rotate on the right pans', drag('right', shift=True) == 'pan')
    check('the corner button says it is not the default', pg.evaluate("()=>document.getElementById('vMouse').classList.contains('on')"))
    tip = pg.evaluate("()=>document.getElementById('vMouse').title")
    check('and its tooltip says what each button does', 'left button pans' in tip and 'middle button does nothing' in tip and 'right button rotates' in tip, tip)

    # 3) the L<->R button swaps left and right, and back
    choose('rotate', 'pan', 'pan')
    pg.click('#vMouse'); panel(True)
    check('L<->R swaps left and right in the options', setting() == ['pan', 'pan', 'rotate'], setting()); panel(False)
    check('and in the view: left pans, right rotates', what() == ['pan', 'pan', 'rotate'], what())
    pg.click('#vMouse'); panel(True)
    check('swapping again goes back', setting() == ['rotate', 'pan', 'pan'], setting()); panel(False)
    check('and the buttons are as they were', what() == ['rotate', 'pan', 'pan'], what())

    # 4) the wheel: forward zooms in, and the preference reverses it
    def wheel(dy):
        pg.evaluate("()=>PlaybackApp.look(60,60,5, 60-90,60-110,5+90)"); pg.wait_for_timeout(60)
        d0 = pg.evaluate(cam)['dist']; pg.mouse.move(600, 400); pg.mouse.wheel(0, dy); pg.wait_for_timeout(80)
        return pg.evaluate(cam)['dist'] - d0
    check('the wheel away from you zooms in, towards you zooms out', wheel(-120) < -0.5 and wheel(120) > 0.5)
    panel(True); pg.check('#wheelRevChk'); panel(False)
    check('reversed: away from you zooms out, towards you zooms in', wheel(-120) > 0.5 and wheel(120) < -0.5)
    panel(True); pg.uncheck('#wheelRevChk'); panel(False)
    check('unchecked: back to normal', wheel(-120) < -0.5)

    # 5) a view saved by the older single switch still works, and is kept when one button is changed
    pg.evaluate("()=>PlaybackApp.setPrefs({drag:{}, swapMouse:true})")
    panel(True); check('the old switch shows as Pan / Pan / Rotate', setting() == ['pan', 'pan', 'rotate'], setting()); panel(False)
    check('and drags that way', what() == ['pan', 'pan', 'rotate'], what())
    panel(True); pg.select_option('#dragMiddle', 'none'); panel(False)
    check('changing one button keeps the others', what() == ['pan', 'nothing', 'rotate'], what())
    pg.evaluate("()=>PlaybackApp.setPrefs({drag:{}, swapMouse:false})")
    check('neither set: OrcaSlicer\'s defaults again', what() == ['rotate', 'pan', 'pan'], what())

    check('no page errors', not errs, errs)
    b.close()
print('\n'.join(errs) or 'no page errors')
assert not bad and not errs, (bad, errs)
print('navigation page: all ok')
