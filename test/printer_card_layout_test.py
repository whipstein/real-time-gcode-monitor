"""The printer card has a fixed place and size, whatever the layer details do. Static checks on the page and the script
(no browser): its CSS pins it to the top right with a fixed width, and the script never positions or measures anything."""
import re, pathlib
here = pathlib.Path(__file__).resolve().parent
html = (here.parent / 'src' / 'page.html').read_text(encoding='utf-8')
js = (here.parent / 'src' / 'app.js').read_text(encoding='utf-8')

rule = re.search(r'#prn \{(.*?)\}', html, re.S).group(1)
for need in ('top:', 'right:', 'width:', 'box-sizing: border-box'):
    assert need in rule, f'#prn needs {need}'
assert 'left:' not in rule and 'bottom:' not in rule, '#prn is pinned by top and right only'
assert re.search(r'#prn \{[^}]*width: \d+px', html, re.S), 'a fixed width in pixels, so its size cannot follow its text'
assert 'min-width' not in rule and 'max-width' not in rule
assert re.search(r'#prn table \{[^}]*table-layout: fixed', html, re.S), 'fixed table layout: a long value cannot widen the card'
assert re.search(r'#prn \.ps \{[^}]*white-space: nowrap[^}]*text-overflow: ellipsis', html, re.S), 'a long status is cut, not wrapped (its height would change)'
assert re.search(r'#prn td \{[^}]*white-space: nowrap[^}]*text-overflow: ellipsis', html, re.S), 'rows stay one line'
# the boxes of view buttons are --vbw wide; the card's right is in pixels or a sum of pixels and that width (calc)
vbw = int(re.search(r'--vbw: (\d+)px', html).group(1))
px = lambda e: sum(int(n) for n in re.findall(r'(\d+)px', e.replace('var(--vbw)', f'{vbw}px')))
right = px(re.search(r'right: ([^;]+);', rule).group(1))
vrule = re.search(r'#viewbtns \{([^}]*)\}', html).group(1)
view = px(re.search(r'right: ([^;]+);', vrule).group(1))
assert 'width: var(--vbw)' in vrule, 'the boxes are --vbw wide'
assert right >= view + vbw + 4, ('the card clears the boxes of view buttons on its right', right, view, vbw)
for fan_id in ('pFanPart', 'pFanAux', 'pFanChamber'):
    assert f'id="{fan_id}"' in html, f'each fan has its own row ({fan_id})'
assert 'id="pFans"' not in html, 'the fans are not squeezed onto one line'
assert re.search(r'<tr><td id="pFanChamberL">Chamber fan</td><td class="v" id="pFanChamber">', html) and 'hidden><td id="pFanChamberL"' not in html, 'all three fan rows are always there: the card never changes shape'
assert re.search(r'<tr><td id="pFanRightL">2nd aux fan</td><td class="v" id="pFanRight">', html), 'and a fourth, for a second aux fan (the X2D\'s right one)'
# the replay speed part: the same rows whatever the printer says, and a trace of a fixed size that cannot push anything around
for rid in ('rMode', 'rLearn', 'rEff', 'rErr', 'rLine'):
    assert re.search(r'<tr[^>]*><td>[^<]+</td><td class="v" id="%s">' % rid, html), f'replay speed row {rid} is always there (a row of the table, a value cell)'
assert not re.search(r'<tr[^>]*hidden', html[html.index('id="prn"'):html.index('id="rSpark"')]), 'no row of the card is ever hidden: it never changes shape'
assert re.search(r'<svg id="rSpark" viewBox="0 0 216 30"', html), 'the trace has its own drawing box'
assert re.search(r'#rSpark \{[^}]*display: block[^}]*width: 100%[^}]*height: 30px', html), 'and a fixed height, so what is drawn in it cannot change the card\'s size'
assert re.search(r'#rSpark polyline \{[^}]*vector-effect: non-scaling-stroke', html)
print('card CSS: pinned top right, fixed width, one-line rows: ok')

body = js[js.index('function renderReplay('):js.index('function renderLiveBadge()')]          # the replay speed part is scanned too
for banned in ('.style.left', '.style.top', '.style.right', '.style.width', 'offsetWidth', 'offsetLeft', 'offsetTop', 'offsetHeight', 'getBoundingClientRect', "$('hud')"):
    assert banned not in body, f'renderPrinter and renderReplay must not use {banned}: the card is placed by CSS alone'
for m in re.finditer(r"ResizeObserver\(([^;]*?)\)\.observe\(\$\('hud'\)\)", js):                # anything that watches the layer details
    assert 'renderPrinter' not in m.group(1) and 'prn' not in m.group(1), 'nothing watches the layer details to move the card'
print('card script: never positions or measures: ok')
