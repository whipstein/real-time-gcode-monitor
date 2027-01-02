"""An update from Orca Cloud deletes the plugin's folder and installs the new version afresh (PluginManager: "Deleted plugin ... from
<its folder>"). What the plugin kept beside itself went with it: the G-code sent to each printer (so the print it was following), the
recordings, the kept prints. Build 130 keeps them in OrcaSlicer's storage folder for the plugin (orca.host.plugin.storage()), which an
update leaves alone, and moves what an earlier version kept beside itself there the first time. Run after `python3 build.py`."""
import sys, os, json, importlib.util, tempfile, shutil, types, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

USER, UUID = '6e51320a-0000-0000-0000-000000000000', '4c8001e8-0000-0000-0000-000000000000'
data = tempfile.mkdtemp(prefix='orca_storage_')
plugins = os.path.join(data, 'orca_plugins')
install_dir = os.path.join(plugins, '_subscribed', USER, UUID)
storage_dir = os.path.join(plugins, 'plugin_data', '_subscribed', USER, UUID)
asked = []


def storage():
    asked.append(1)
    os.makedirs(storage_dir, exist_ok=True)
    return storage_dir


def load(name, host=True):
    """The built plugin installed as Orca Cloud installs it (a fresh file name each time), imported and loaded; returns the module."""
    os.makedirs(install_dir, exist_ok=True)
    file = os.path.join(install_dir, name)
    shutil.copy(os.path.join(here, '..', 'dist', 'orca_playback.py'), file)
    if host is True:
        orca.host = types.SimpleNamespace(plugin=types.SimpleNamespace(storage=storage))
    elif host is None:
        if hasattr(orca, 'host'):
            del orca.host
    else:
        orca.host = types.SimpleNamespace(plugin=types.SimpleNamespace(storage=host))
    orca._registered[:] = []
    load.n = getattr(load, 'n', 0) + 1
    spec = importlib.util.spec_from_file_location('storage_%d' % load.n, file)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    orca._pkg().register_capabilities()
    return mod


def capture(folder, cid, name):
    os.makedirs(folder, exist_ok=True)
    open(os.path.join(folder, cid + '.gcode'), 'w').write('; ' + name + '\nG1 X1\n')
    meta = {'id': cid, 'file': cid + '.gcode', 'name': name, 'time': time.time()}
    json.dump(meta, open(os.path.join(folder, cid + '.json'), 'w'))
    json.dump(meta, open(os.path.join(folder, 'latest.json'), 'w'))


def update():
    """What OrcaSlicer does: the plugin's folder deleted, the new version installed in a new one."""
    shutil.rmtree(install_dir)


# ---- 2.1.1 (and earlier) kept its files beside the plugin; the first run of this build moves them to the storage folder
os.makedirs(install_dir)
capture(os.path.join(install_dir, '.captures'), '1798900000001', 'Benchy on the X2D')
os.makedirs(os.path.join(install_dir, '.recordings_kept', 'p2')); open(os.path.join(install_dir, '.recordings_kept', 'p2', '1.rec'), 'w').write('[]\n'); json.dump({'id': '1'}, open(os.path.join(install_dir, '.recordings_kept', 'p2', '1.json'), 'w'))
os.makedirs(os.path.join(install_dir, '.recordings', 'p1')); open(os.path.join(install_dir, '.recordings', 'p1', '2.rec'), 'w').write('[]\n')
os.makedirs(os.path.join(install_dir, 'exports')); open(os.path.join(install_dir, 'exports', 'a.mp4'), 'w').write('x')
mod = load('cloud_plugin-aaaa.py')
assert asked and mod.DATA_DIR == storage_dir and mod.CAPTURE_DIR == os.path.join(storage_dir, '.captures'), (mod.DATA_DIR, mod.CAPTURE_DIR)
assert mod.REC_DIR.startswith(storage_dir) and mod.REC_KEPT_DIR.startswith(storage_dir) and mod.FEED_DIR.startswith(storage_dir) and mod.EXPORT_DIR.startswith(storage_dir)
assert mod.REC_LOG == os.path.join(storage_dir, '.recordings', 'log.json') and mod.CAPTURE_META == os.path.join(storage_dir, '.captures', 'latest.json')
for name in ('.captures', '.recordings', '.recordings_kept', 'exports'):
    assert os.path.isdir(os.path.join(storage_dir, name)) and not os.path.exists(os.path.join(install_dir, name)), ('moved, not copied', name)
got = mod.read_capture_meta()
assert got and got['name'] == 'Benchy on the X2D' and got['path'].startswith(storage_dir), got
assert [m['name'] for m in mod.list_captures()] == ['Benchy on the X2D']
assert mod.rec_kept() == {'p2': 1}, mod.rec_kept()
assert sorted(mod._STORAGE['moved']) == ['.captures', '.recordings', '.recordings_kept', 'exports'], mod._STORAGE
print('first run: the captures, recordings, kept prints and exports moved to the storage folder: ok')

# ---- what it saves from now on goes there too
mod.feed_claim('A1-xx', 'live')
assert os.listdir(os.path.join(storage_dir, '.feeds')), 'the windows\' claims on the printers'
capture(mod.CAPTURE_DIR, '1798900000002', 'Cube on the A1')
assert mod.read_capture_meta()['name'] == 'Cube on the A1'

# ---- an update mid-print: the folder goes, the new version comes up with the print it was following
update()
mod2 = load('cloud_plugin-bbbb.py')
got = mod2.read_capture_meta()
assert got and got['name'] == 'Cube on the A1', ('the print sent last is still there after the update', got)
assert sorted(m['name'] for m in mod2.list_captures()) == ['Benchy on the X2D', 'Cube on the A1']
assert mod2.rec_kept() == {'p2': 1} and os.path.isfile(os.path.join(mod2.REC_DIR, 'p1', '2.rec')), 'and the recordings'
assert mod2._STORAGE['moved'] == [], ('nothing beside the new plugin to move', mod2._STORAGE)
print('an update (the plugin\'s folder deleted, the new version installed): the sent G-code and recordings are all still there: ok')

# ---- both places have some: the storage folder's copy is kept, the rest comes across
capture(os.path.join(install_dir, '.captures'), '1798900000002', 'an older copy')
capture(os.path.join(install_dir, '.captures'), '1798900000003', 'only beside the plugin')
mod3 = load('cloud_plugin-cccc.py')
names = sorted(m['name'] for m in mod3.list_captures())
assert names == ['Benchy on the X2D', 'Cube on the A1', 'only beside the plugin'], names
assert not os.path.exists(os.path.join(install_dir, '.captures')), 'nothing left beside the plugin'
assert '.captures/1798900000003.gcode' in mod3._STORAGE['moved'] and '.captures/1798900000002.gcode' not in mod3._STORAGE['moved'], mod3._STORAGE['moved']
print('files in both places: the storage folder\'s kept, the others moved: ok')

# ---- no storage folder to be had: beside the plugin, as before
def refuse():
    raise RuntimeError('Cloud plugin storage is unavailable without a logged-in user')
mod4 = load('cloud_plugin-dddd.py', host=refuse)
assert mod4.DATA_DIR == mod4.PLUGIN_DIR == install_dir and mod4.CAPTURE_DIR == os.path.join(install_dir, '.captures'), mod4.DATA_DIR
assert 'logged-in user' in mod4._STORAGE['how'], mod4._STORAGE
mod5 = load('cloud_plugin-eeee.py', host=None)
assert mod5.DATA_DIR == install_dir and 'no storage folder' in mod5._STORAGE['how'], mod5._STORAGE
print('no storage folder (signed out, an older OrcaSlicer): kept beside the plugin: ok')

# ---- once known, the page's on_load does not ask again
n = len(asked); mod2.use_storage(); assert len(asked) == n, 'asked once'
orca.host = None; del orca.host
shutil.rmtree(data)
print('storage_update_test: all ok')
