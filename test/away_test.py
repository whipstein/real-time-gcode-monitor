"""The plugin does nothing for a tab that is out of view: the printer feeds (Live and the camera) are shut down, nothing is posted to
the page, and the page that has just loaded starts with nothing running. (Background learning, when it is on, keeps a feed to each printer
whether the tab is in view or not; it posts nothing to the page. Most of this test has it off.) Run after `python3 build.py`."""
import sys, os, json, time, importlib.util, tempfile, shutil, types, threading
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mock'))
import orca

here = os.path.dirname(os.path.abspath(__file__))
work = tempfile.mkdtemp(prefix='orca_away_')
pdir = os.path.join(work, 'plugin'); os.makedirs(pdir)
DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
shutil.copy(os.path.join(here, '..', 'dist', DIST), pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

cap = os.path.join(work, 'captures'); os.makedirs(cap)
mod.CAPTURE_DIR = cap; mod.CAPTURE_META = os.path.join(cap, 'latest.json'); mod.CAPTURE_FILE = os.path.join(cap, 'latest.gcode')
orca._pkg().register_capabilities(); PageCls = orca._registered[0]
posted = []
orca.pages.PagesPluginCapabilityBase.sender = lambda s: posted.append(json.loads(s))
page = PageCls()
cfg = {'live': {'host': '192.168.1.50', 'serial': '01P00A000000000', 'code': '12345678'}, 'prefs': {'learnBackground': False}}
page.get_config = lambda: json.dumps(cfg)


class Feed(threading.Thread):
    """A stand-in for the printer feeds: a real thread that runs until it is stopped."""
    made = []
    def __init__(self, conf, post, *a, **k):
        super().__init__(daemon=True, name=f'fake-{len(Feed.made)}'); self.stop_event = threading.Event(); self.paused = False
        Feed.made.append(self)
    def run(self): self.stop_event.wait(30)
    def stop(self): self.stop_event.set()


mod.LiveFeed = Feed; mod.CameraFeed = Feed
keys = {k for k in cfg['live']}


def running(): return [f for f in Feed.made if f.is_alive()]
def settle(): time.sleep(0.1)


# ---- 1. in view: Live and the camera start when asked
page.on_message({'cmd': 'hello'})
assert not page.tab['away'] and page.tab['why'] == 'hello'
page.on_message({'cmd': 'live_start'}); page.on_message({'cmd': 'camera_start'}); settle()
assert len(running()) == 2 and page.feed is not None and page.camera is not None
print('in view: Live and the camera run when asked: ok')

# ---- 2. the tab goes out of view: both are shut down at once
page.on_message({'cmd': 'tab_away', 'why': 'hidden'}); settle()
assert page.tab['away'] and page.tab['why'] == 'hidden'
assert running() == [] and page.feed is None and page.camera is None, 'nothing keeps running for a tab nobody is looking at'
text = '\n'.join(page.activity())
assert 'OUT of view' in text and 'Live feed (printer status): not running' in text and 'camera feed: not running' in text and 'away (hidden)' in text, text
print('out of view: the printer feeds are shut down: ok')

# ---- 3. out of view the plugin posts nothing of its own accord
posted.clear()
page.slice_done_at = time.time()
page.announce_slice()
assert posted == [], 'no slice_ready for a tab that is not looking'
page.on_message({'cmd': 'tab_away', 'why': 'again'}); page.on_message({'cmd': 'tab_away'})        # repeats are harmless
assert page.tab['away']
print('out of view: nothing is posted to the page: ok')

# ---- 3b. background learning on: out of view, its own feed to the printer runs (and posts nothing to the page); off again: none
cfg['prefs']['learnBackground'] = True; posted.clear()
page.bg_sync(); settle()
assert [f.name for f in running()] == ['playback-rec-p1'] and page.feed is None and page.camera is None, [f.name for f in running()]
assert posted == [], 'the recorder says nothing to the page'
assert 'background learning: on, 1 printer(s)' in '\n'.join(page.activity())
cfg['prefs']['learnBackground'] = False
page.bg_sync(); settle()
assert running() == [] and not page.recorders
print('out of view: only background learning\'s own feed, while it is on: ok')

# ---- 4. back: the plugin does not start anything by itself; the page asks for what it wants
page.on_message({'cmd': 'tab_back', 'why': 'pointer'}); settle()
assert not page.tab['away'] and running() == [], 'the page restarts Live and the camera itself'
page.on_message({'cmd': 'live_start'}); settle()
assert len(running()) == 1
posted.clear(); page.slice_done_at = time.time() - 40
meta = {'id': '1700000000001', 'file': 'x.gcode', 'name': 'N', 'time': time.time(), 'mtime': time.time(), 'layers': 1, 'layers_declared': 1, 'sent': []}
json.dump(meta, open(mod.CAPTURE_META, 'w'))
page.slice_done_at = time.time()
page.announce_slice()
assert [p['cmd'] for p in posted] == ['slice_ready'], posted
print('back in view: the page starts what it needs, slices are announced again: ok')

# ---- 5. a page that has just loaded has nothing running (it was reloaded with Live on, say)
page.on_message({'cmd': 'camera_start'}); settle()
assert len(running()) == 2
page.on_message({'cmd': 'hello'}); settle()
assert running() == [], 'a fresh page starts with Live and the camera off, so nothing is left running for it'
print('a reloaded page starts with nothing running: ok')

# ---- 6. the tab is unloaded
page.on_message({'cmd': 'live_start'}); page.on_message({'cmd': 'camera_start'}); settle()
page.on_unload(); settle()
assert running() == [] and page.tab['away'], 'unloading stops everything'
print('unloaded: everything stops: ok')

# ---- 7. the diagnostics say what runs and what the UI thread was asked to do
page2 = PageCls(); page2.get_config = lambda: json.dumps(cfg); page2.on_load()
page2.on_message({'cmd': 'live_start'}); settle()
orca.host = types.SimpleNamespace(model=lambda: types.SimpleNamespace(objects=lambda: []), plater=lambda: object(), preset_bundle=lambda: None,
                                  app_language=lambda: 'en', plugin=types.SimpleNamespace(storage=lambda: work))
text, _, _ = mod.diag_snapshot()
assert '== What is running for the tab' in text and 'Live feed (printer status): running' in text and 'fake-' in text, text[:2500]
assert 'live_start' in text and 'avg' in text and 'max' in text, 'the time each message took is listed'
page2.on_message({'cmd': 'tab_away', 'why': 'focus lost'}); settle()
text, _, _ = mod.diag_snapshot()
assert 'OUT of view' in text and 'Live feed (printer status): not running' in text and 'away (focus lost)' in text, text[:2500]
print('diagnostics show what runs and how long the UI thread was kept: ok')

# ---- 8. a message that takes long is noted
mod._SLOW.clear(); mod._note_time('get_model', 450.0)
assert mod._SLOW and mod._SLOW[-1][1] == 'get_model' and mod._TIMES['get_model'][2] >= 450.0
print('a slow message is noted: ok')
page2.on_unload()
print('away: all ok')
