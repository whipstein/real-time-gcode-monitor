"""The local build (python3 build.py --local) is a separate plugin: its own file, plugin name, tab label and
capture step, so it can sit next to the published one in OrcaSlicer. Needs both builds in dist/."""
import sys, os, re, types, importlib.util, tempfile, shutil
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

DEFAULT, LOCAL = 'orca_playback.py', 'orca_playback_local.py'
if not os.path.isfile(os.path.join(here, '..', 'dist', LOCAL)):
    print('skipped: dist/orca_playback_local.py is not built (python3 build.py --local)'); sys.exit(0)


def load(name):
    work = tempfile.mkdtemp(prefix='orca_variant_')
    shutil.copy(os.path.join(here, '..', 'dist', name), work)
    text = open(os.path.join(work, name), encoding='utf-8').read()
    left = set(re.findall(r'@@([A-Z_]+)@@', text)) - {'VENDOR'}      # @@VENDOR@@ is a runtime marker inside page_html()
    assert not left, f'{name}: unreplaced placeholders {left}'
    meta = dict(re.findall(r'^# (name|version|description) = "(.*)"$', text, re.M))
    orca._registered[:] = []
    spec = importlib.util.spec_from_file_location('v_' + name[:-3], os.path.join(work, name))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    orca._pkg().register_capabilities()
    page_cls, cap_cls = orca._registered[:2]
    return meta, mod, page_cls(), cap_cls(), text, [c().get_name() for c in orca._registered]


dmeta, dmod, dpage, dcap, dtext, dall = load(DEFAULT)
lmeta, lmod, lpage, lcap, ltext, lall = load(LOCAL)

assert dmeta['name'] == 'Real-time G-code Monitor', dmeta
assert lmeta['name'] == 'Real-time G-code Monitor Local', lmeta
assert lmeta['version'] == dmeta['version'], 'same source, same version'
assert lmeta['description'].startswith(dmeta['description']) and 'Local build' in lmeta['description'] and 'Local build' not in dmeta['description']
print('plugin names:', repr(dmeta['name']), 'vs', repr(lmeta['name']))

assert (dpage.get_name(), dcap.get_name()) == ('G-code Monitor', 'Playback capture')
assert (lpage.get_name(), lcap.get_name()) == ('G-code Monitor Local', 'Playback Local capture')
assert ';' not in lpage.get_name() + lcap.get_name(), 'capability names may not contain ;'
print('tab and capture names:', (dpage.get_name(), dcap.get_name()), 'vs', (lpage.get_name(), lcap.get_name()))

# a local build carries its build number (so a reload can be checked); the published build carries none
import re as _re
assert _re.search(r'Build \d+\.$', lmeta['description']) and 'Build ' not in dmeta['description'], (lmeta['description'][-60:], dmeta['description'][-60:])
assert _re.fullmatch(r'[1-9]\d*', lmod.BUILD) and dmod.BUILD == '', (lmod.BUILD, dmod.BUILD)
assert lmeta['description'].endswith('Build ' + lmod.BUILD + '.'), 'the description and the plugin agree on the number'
assert 'id="buildTag"' in lpage.get_ui() and 'id="buildTag"' in dpage.get_ui()
assert 'window.PLAYBACK_BUILD = "' + lmod.BUILD + '"' in lpage.get_ui() and 'window.PLAYBACK_BUILD = ""' in dpage.get_ui()

# the diagnostics script exists in the local build only
assert dall == ['G-code Monitor', 'Playback capture'], dall
assert lall == ['G-code Monitor Local', 'Playback Local capture', 'Playback Local diagnostics'], lall

# the setup hint tells the user which capture step to pick
assert 'Playback Local capture' in ' '.join(lmod.SETUP_HINT['steps']) and 'Playback Local' not in ' '.join(dmod.SETUP_HINT['steps'])
assert lmod.CAPTURE_NAME == lcap.get_name() and dmod.CAPTURE_NAME == dcap.get_name()

# the page knows which build it is (its saved preferences are kept apart)
assert 'window.PLAYBACK_VARIANT = "local"' in lpage.get_ui() and 'window.PLAYBACK_VARIANT = ""' in dpage.get_ui()
assert "orca-playback-prefs" not in lpage.get_ui().replace("'orca-playback' + (VARIANT", ''), 'no hard-coded shared preferences key'

# the two builds are the same code apart from the names
strip = lambda t: re.sub(r'(Real-time G-code Monitor|Playback)( Local)?', 'P', t)
assert strip(dtext).count('\n') == strip(ltext).count('\n')
print('variant test: ok')
