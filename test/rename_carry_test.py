"""The tab was renamed "G-code Monitor" (build 125). OrcaSlicer files a tab's saved settings in orca_plugins/config.json under
its name and the plugin's key, so under the new name the printers seemed gone (build 123). The tab now copies, once, the
settings saved under its earlier name by the same plugin: local installs (key = file name) and Orca Cloud installs (key =
the listing's UUID). It never copies another plugin's settings, never overwrites printers it already has, and never
writes to config.json. Run after `python3 build.py && python3 build.py --local`."""
import sys, os, json, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

UUID, OTHER = '1b2c3d4e-606b-466b-a412-0123456789ab', '9f8e7d6c-85a8-4c9b-bb73-0123456789ab'
PRINTERS = {'printers': [{'id': 'p1', 'name': 'A1'}, {'id': 'p2', 'name': 'X2D'}], 'active': 'p2'}
PREFS = {'speed': 4, 'theme': 'dark'}


def install(layout, dist, entries):
    """A fake OrcaSlicer data folder with config.json, and the built plugin installed in it; returns (page, module, config.json path)."""
    data = tempfile.mkdtemp(prefix='orca_carry_')
    plugins = os.path.join(data, 'orca_plugins')
    folder = os.path.join(plugins, *layout)
    os.makedirs(folder)
    shutil.copy(os.path.join(here, '..', 'dist', dist), os.path.join(folder, layout[-1] if layout[-1].endswith('.py') else dist))
    cfg = os.path.join(plugins, 'config.json')
    json.dump({'config': entries}, open(cfg, 'w'))
    orca._registered[:] = []
    orca._Base._configs.clear()
    file = os.path.join(folder, layout[-1] if layout[-1].endswith('.py') else dist)
    install.n = getattr(install, 'n', 0) + 1
    spec = importlib.util.spec_from_file_location('carry_%d' % install.n, file)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    orca._pkg().register_capabilities()
    return orca._registered[0](), mod, cfg, data


def entry(name, key, cfg):
    return {'capability': name, 'capability_type': 'pages', 'plugin_key': key, 'plugin_version': '2.0.0', 'cap_config': cfg}


old = {'live': PRINTERS, 'prefs': PREFS}

# a local install (key = file name): the printers and preferences come across, once, marked
page, mod, cfg, data = install(['orca_playback_local.py', 'orca_playback_local.py'], 'orca_playback_local.py',
                               [entry('Playback Local', 'orca_playback_local', old), entry('Playback Local', 'someone_else', {'live': {'x': 1}})])
assert page.get_name() == 'G-code Monitor Local'
before = open(cfg).read()
got = page.config_dict()
assert got['live'] == PRINTERS and got['prefs'] == PREFS and got['carried_from'] == 'Playback Local', got
assert page.prefs()['speed'] == 4
assert orca._Base._configs['G-code Monitor Local']['live'] == PRINTERS, 'saved under the new name'
assert open(cfg).read() == before, 'config.json is only read'
print('local install: printers and preferences carried over from "Playback Local": ok')

# once only: later changes under the old name are not copied again, even by a new tab object (a Reload)
json.dump({'config': [entry('Playback Local', 'orca_playback_local', {'live': {'printers': []}})]}, open(cfg, 'w'))
page.save_config_part('prefs', {'speed': 2})
again = orca._registered[0]()
assert again.config_dict()['live'] == PRINTERS and again.prefs()['speed'] == 2, again.config_dict()
print('carried over once; later settings are kept: ok')
shutil.rmtree(data)

# a tab that already has printers under its name is left alone
page, mod, cfg, data = install(['orca_playback_local.py', 'orca_playback_local.py'], 'orca_playback_local.py',
                               [entry('Playback Local', 'orca_playback_local', old)])
orca._Base._configs['G-code Monitor Local'] = {'live': {'printers': [{'id': 'p9'}]}}
assert page.config_dict()['live'] == {'printers': [{'id': 'p9'}]} and 'carried_from' not in page.config_dict()
print('printers already saved under the new name are kept: ok')
shutil.rmtree(data)

# another plugin's settings under the old name (the original Real G-code Playback's "Playback") are never taken
page, mod, cfg, data = install(['orca_playback.py', 'orca_playback.py'], 'orca_playback.py',
                               [entry('Playback', OTHER, old), entry('Playback Local', 'orca_playback', old)])
assert page.get_name() == 'G-code Monitor'
assert 'live' not in page.config_dict() and 'G-code Monitor' not in orca._Base._configs, page.config_dict()
print("another plugin's settings, or another build's name, are not taken: ok")
shutil.rmtree(data)

# installed from Orca Cloud: the key is the listing's UUID, a folder above the plugin
page, mod, cfg, data = install(['_subscribed', 'user7', UUID, 'real_time_gcode_monitor_any.py'], 'orca_playback.py',
                               [entry('Playback', OTHER, {'live': {'wrong': 1}}), entry('Playback', UUID, old)])
assert UUID in mod.own_plugin_keys(), mod.own_plugin_keys()
got = page.config_dict()
assert got['live'] == PRINTERS and got['carried_from'] == 'Playback', got
print('Orca Cloud install: carried over under its listing UUID: ok')
shutil.rmtree(data)

# installed from Orca Cloud on a machine that also has the local build (Matt's): it takes the local build's settings,
# under its new name first, then its old one; its own earlier settings come first
LOCAL_NOW = {'live': PRINTERS, 'prefs': PREFS, 'carried_from': 'Playback Local'}
page, mod, cfg, data = install(['_subscribed', 'user7', UUID, 'real_time_gcode_monitor_any.py'], 'orca_playback.py',
                               [entry('Playback Local', 'orca_playback_local', {'live': {'stale': 1}}), entry('G-code Monitor Local', 'orca_playback_local', LOCAL_NOW)])
got = page.config_dict()
assert got['live'] == PRINTERS and got['prefs'] == PREFS and got['carried_from'] == 'G-code Monitor Local', got
shutil.rmtree(data)
page, mod, cfg, data = install(['_subscribed', 'user7', UUID, 'real_time_gcode_monitor_any.py'], 'orca_playback.py',
                               [entry('G-code Monitor Local', 'orca_playback_local', {'live': {'local': 1}}), entry('Playback', UUID, old)])
assert page.config_dict()['live'] == PRINTERS, 'its own earlier settings first'
shutil.rmtree(data)
print("released plugin from Orca Cloud: the local build's settings, the first time: ok")

# the local build never takes the released plugin's settings
page, mod, cfg, data = install(['orca_playback_local.py', 'orca_playback_local.py'], 'orca_playback_local.py',
                               [entry('G-code Monitor', UUID, old), entry('Playback', UUID, old)])
assert 'live' not in page.config_dict()
shutil.rmtree(data)
print("the local build keeps to its own: ok")

# nothing saved under the old name, or config.json unreadable: nothing is written, nothing breaks
page, mod, cfg, data = install(['orca_playback_local.py', 'orca_playback_local.py'], 'orca_playback_local.py', [])
assert page.prefs() and 'G-code Monitor Local' not in orca._Base._configs
open(cfg, 'w').write('{not json')
fresh = orca._registered[0]()
assert fresh.prefs() and 'G-code Monitor Local' not in orca._Base._configs
print('nothing to carry over: nothing written: ok')
shutil.rmtree(data)
print('rename_carry_test: all ok')
