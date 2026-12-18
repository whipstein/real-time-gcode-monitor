"""The mouse settings (what each button drags, which way the wheel zooms) are kept with the plugin's other preferences, and
whatever is wrong with what comes back is ignored. No browser needed. Run after `python3 build.py`
(PLAYBACK_DIST=orca_playback_local.py tests the local build)."""
import sys, os, json, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_prefs_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('v_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
page = orca._registered[0]()
orca.pages.PagesPluginCapabilityBase.sender = lambda s: None

# nothing saved: the tab gets neutral values and falls back to OrcaSlicer's own defaults
p = page.prefs()
assert p['drag'] == {} and p['reverseWheel'] is False and p['swapMouse'] is False, p
assert json.loads(json.dumps(page.get_default_config()))['prefs']['drag'] == {}

# saved from the tab, kept, and handed back
mouse = {'left': 'pan', 'middle': 'none', 'right': 'rotate'}
page.on_message({'cmd': 'save_prefs', 'prefs': {'drag': mouse, 'reverseWheel': True, 'speed': 25, 'junk': 1}})
saved = json.loads(page.get_config())['prefs']
assert saved['drag'] == mouse and saved['reverseWheel'] is True and saved['speed'] == 25 and 'junk' not in saved, saved
assert page.prefs()['drag'] == mouse and page.prefs()['reverseWheel'] is True
payload = []
orca.pages.PagesPluginCapabilityBase.sender = lambda s: payload.append(json.loads(s))
page.on_message({'cmd': 'hello'})                                  # the tab asks when it opens
sent = [m for m in payload if m.get('cmd') == 'status']
assert sent and sent[-1]['prefs']['drag'] == mouse and sent[-1]['prefs']['reverseWheel'] is True, [m.get('cmd') for m in payload]

# the older single switch is still carried (the tab turns it into the three buttons until they are set)
page.on_message({'cmd': 'save_prefs', 'prefs': {'swapMouse': True}})
assert page.prefs()['swapMouse'] is True and page.prefs()['drag'] == {}

# wrong types are ignored, not stored as they came
page.on_message({'cmd': 'save_prefs', 'prefs': {'drag': 'rotate', 'reverseWheel': 'yes'}})
q = page.prefs()
assert q['drag'] == {} and q['reverseWheel'] is False, q
print('mouse settings are kept with the preferences, and bad values are ignored: ok')

# the anti-aliasing choice and the soften switch are kept; a wrong type falls back to the defaults
assert q['aa'] == 'browser' and q['soften'] is False, q
page.on_message({'cmd': 'save_prefs', 'prefs': {'aa': 'ss2', 'soften': True}})
r = page.prefs(); assert r['aa'] == 'ss2' and r['soften'] is True, r
page.on_message({'cmd': 'save_prefs', 'prefs': {'aa': 3, 'soften': 'yes'}})
r = page.prefs(); assert r['aa'] == 'browser' and r['soften'] is False, r
assert r['softenMode'] == 'off', r
page.on_message({'cmd': 'save_prefs', 'prefs': {'softenMode': 'view', 'soften': True}})
r = page.prefs(); assert r['softenMode'] == 'view' and r['soften'] is True, r
page.on_message({'cmd': 'save_prefs', 'prefs': {'softenMode': 7, 'soften': False}})
r = page.prefs(); assert r['softenMode'] == 'off', r
print('the anti-aliasing choice is kept with the preferences, and bad values are ignored: ok')

# the folder the debug recording is saved in is kept with the preferences: empty by default, a wrong type falls back to empty
assert page.prefs()['dbgDir'] == '', page.prefs()
page.on_message({'cmd': 'save_prefs', 'prefs': {'dbgDir': '/Users/x/logs'}})
assert page.prefs()['dbgDir'] == '/Users/x/logs' and json.loads(page.get_config())['prefs']['dbgDir'] == '/Users/x/logs'
page.on_message({'cmd': 'save_prefs', 'prefs': {'dbgDir': 5}})
assert page.prefs()['dbgDir'] == '', page.prefs()
print('the debug recording folder is kept with the preferences, and a bad value is ignored: ok')

# what the tab learned of the printer's timing is kept with the preferences (on by default); a wrong type falls back
assert page.prefs()['learn'] is True and page.prefs()['timeModel'] == {}, page.prefs()
tm = {'v': 1, 'models': {'a|2': {'f': 1, 'n': 120.5, 'prints': 3, 'rows': 300, 'A': [0.5] * 169, 'b': [1.25] * 13, 'e0': 0.2, 'e1': 0.02, 'at': 1700000000000, 'eps': {'change': 2, 'start': 3}}}}
page.on_message({'cmd': 'save_prefs', 'prefs': {'learn': False, 'timeModel': tm}})
r = page.prefs(); assert r['learn'] is False and r['timeModel'] == tm, r
assert json.loads(page.get_config())['prefs']['timeModel'] == tm
payload.clear(); page.on_message({'cmd': 'hello'})
sent = [m for m in payload if m.get('cmd') == 'status']
assert sent and sent[-1]['prefs']['timeModel'] == tm and sent[-1]['prefs']['learn'] is False, 'handed back to the tab'
page.on_message({'cmd': 'save_prefs', 'prefs': {'learn': 'yes', 'timeModel': [1, 2]}})
r = page.prefs(); assert r['learn'] is True and r['timeModel'] == {}, r
print('the learned timing is kept with the preferences, and bad values are ignored: ok')

# what the printed layers look like under Layer only (with the shadow): ghosted lines by default; a wrong type falls back
assert page.prefs()['pastLook'] == 'ghost', page.prefs()
page.on_message({'cmd': 'save_prefs', 'prefs': {'pastLook': 'colour'}})
assert page.prefs()['pastLook'] == 'colour' and json.loads(page.get_config())['prefs']['pastLook'] == 'colour'
page.on_message({'cmd': 'save_prefs', 'prefs': {'pastLook': 3}})
assert page.prefs()['pastLook'] == 'ghost', page.prefs()
print('the look of the printed layers is kept with the preferences, and a bad value is ignored: ok')

# the big timer shows the time passed by default, and my own view is kept with the preferences; a wrong type falls back
assert page.prefs()['timeShow'] == 'elapsed' and page.prefs()['view'] == {} and page.prefs()['viewDefault'] == 'iso', page.prefs()
vw = {'dir': [0.5, -0.6, 0.62], 'k': 1.3, 'off': [0.1, -0.05, 0.0]}
page.on_message({'cmd': 'save_prefs', 'prefs': {'timeShow': 'remaining', 'view': vw, 'viewDefault': 'custom'}})
r = page.prefs(); assert r['timeShow'] == 'remaining' and r['view'] == vw and r['viewDefault'] == 'custom', r
cfg = json.loads(page.get_config())['prefs']; assert cfg['timeShow'] == 'remaining' and cfg['view'] == vw and cfg['viewDefault'] == 'custom', cfg
payload.clear(); page.on_message({'cmd': 'hello'})
sent = [m for m in payload if m.get('cmd') == 'status']
assert sent and sent[-1]['prefs']['view'] == vw and sent[-1]['prefs']['timeShow'] == 'remaining', 'handed back to the tab'
page.on_message({'cmd': 'save_prefs', 'prefs': {'timeShow': 4, 'view': 'x', 'viewDefault': None}})
r = page.prefs(); assert r['timeShow'] == 'elapsed' and r['view'] == {} and r['viewDefault'] == 'iso', r
print('the timer choice and my own view are kept with the preferences, and bad values are ignored: ok')

# the Cam view's settings (where the lens is, its field of view) are kept with the preferences; a wrong type falls back
assert page.prefs()['camView'] == {}, page.prefs()
cv = {'fov': 80, 'pitch': 50.5, 'aspect': 1.7777777777777777}
page.on_message({'cmd': 'save_prefs', 'prefs': {'camView': cv}})
assert page.prefs()['camView'] == cv, page.prefs()
cfg = json.loads(page.get_config())['prefs']; assert cfg['camView'] == cv, cfg
payload.clear(); page.on_message({'cmd': 'hello'})
sent = [m for m in payload if m.get('cmd') == 'status']
assert sent and sent[-1]['prefs']['camView'] == cv, 'handed back to the tab'
page.on_message({'cmd': 'save_prefs', 'prefs': {'camView': 'x'}})
assert page.prefs()['camView'] == {}, page.prefs()
page.on_message({'cmd': 'save_prefs', 'prefs': {'camView': cv}}); page.on_message({'cmd': 'save_prefs', 'prefs': {'camView': {}}})
assert page.prefs()['camView'] == {}, 'reset to the mount as designed is kept too'
print('the Cam view settings are kept with the preferences, and a bad value is ignored: ok')
page.on_message({'cmd': 'save_prefs', 'prefs': {'camViewBy': {'p2': {'fov': 90}}}})
assert page.prefs()['camViewBy'] == {'p2': {'fov': 90}} and json.loads(page.get_config())['prefs']['camViewBy'] == {'p2': {'fov': 90}}
page.on_message({'cmd': 'save_prefs', 'prefs': {'camViewBy': 7}}); assert page.prefs()['camViewBy'] == {}
print('the Cam view settings of each printer are kept with the preferences: ok')

# the two Opacity sliders (the ghost's, and the layers' under All Layers) and the folded boxes are kept too; nothing is handed back for them
# until they are kept (a default would overwrite what the tab holds), and a wrong type is not kept
page.on_message({'cmd': 'save_prefs', 'prefs': {}})
q = page.prefs(); assert not any(k in q for k in ('ghostOpacity', 'layersOpacity', 'boxClosed')), q
page.on_message({'cmd': 'save_prefs', 'prefs': {'ghostOpacity': 0.45, 'layersOpacity': 1, 'boxClosed': {'gMouse': True}}})
q = page.prefs(); assert q['ghostOpacity'] == 0.45 and q['layersOpacity'] == 1 and q['boxClosed'] == {'gMouse': True}, q
cfg = json.loads(page.get_config())['prefs']; assert cfg['layersOpacity'] == 1 and cfg['ghostOpacity'] == 0.45, cfg
payload.clear(); page.on_message({'cmd': 'hello'})
sent = [m for m in payload if m.get('cmd') == 'status']
assert sent and sent[-1]['prefs']['layersOpacity'] == 1 and sent[-1]['prefs']['ghostOpacity'] == 0.45, 'handed back to the tab'
page.on_message({'cmd': 'save_prefs', 'prefs': {'ghostOpacity': 'x', 'layersOpacity': True, 'boxClosed': [1]}})
q = page.prefs(); assert not any(k in q for k in ('ghostOpacity', 'layersOpacity', 'boxClosed')), q
print('the Opacity sliders and the folded boxes are kept with the preferences: ok')
