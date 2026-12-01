"""The layer readout is large and easy to pick out: a big accent-coloured number with the total beside it, not a table row.
Static checks on the page and the script (no browser)."""
import re, pathlib
here = pathlib.Path(__file__).resolve().parent
html = (here.parent / 'src' / 'page.html').read_text(encoding='utf-8')
js = (here.parent / 'src' / 'app.js').read_text(encoding='utf-8')

hud = html[html.index('<div id="hud"'):html.index('<div id="prn"')]
assert re.search(r'<div class="layerBox"><span class="lk">Layer</span><span class="lv" id="hLayer">', hud), 'the layer readout sits under the time, as its own block'
assert '<tr><td>Layer</td>' not in hud, 'it is no longer a row of the small table'
assert hud.index('id="hTime"') < hud.index('id="hLayer"') < hud.index('<table>'), 'time, then the layer, then the details'
assert re.search(r'<div class="layerBar"><i id="hLayerBar"></i></div>', hud), 'with its progress bar under it'

num = int(re.search(r'#hud \.layerBox \.lv b \{[^}]*font-size: (\d+)px', html).group(1))
tot = int(re.search(r'#hud \.layerBox \.lv \.of \{[^}]*font-size: (\d+)px', html).group(1))
time_px = int(re.search(r'#hud \.t \{ font: \d+ (\d+)px', html).group(1))
assert num >= 26 and num >= time_px + 4, f'the layer number ({num}px) is the biggest thing in the box (time is {time_px}px)'
assert tot < num and re.search(r'\.lv \.of \{[^}]*color: var\(--muted\)', html), 'the total is smaller and muted, so the current layer stands out'
assert re.search(r'\.lv b \{[^}]*font-weight: 700[^}]*color: var\(--accent\)', html), 'bold, in the accent colour'
assert re.search(r'#hud \.layerBar \{ height: (\d+)px', html) and int(re.search(r'#hud \.layerBar \{ height: (\d+)px', html).group(1)) >= 5, 'a bar you can see'

# the script writes the number and the total as separate pieces that still read "N / M" as plain text
assert "'<b>' + (L + 1 - startOffset) + '</b><span class=\"of\"> / ' + layerCount + '</span>'" in js
assert "'<span class=\"of\">start G-code</span>'" in js, 'before the first layer it says so, quietly'
assert re.sub(r'<[^>]+>', '', '<b>5</b><span class="of"> / 65</span>') == '5 / 65', 'as plain text it is still "5 / 65"'
print('layer readout: ok')
