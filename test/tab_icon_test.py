"""The Playback tab shows the plugin's logo (Matt, 30 Dec). OrcaSlicer takes a tab icon by full path, so the plugin writes
src/tab_icon.svg next to itself and returns that path; if it can't write there, it falls back to an icon OrcaSlicer ships.
OrcaSlicer draws tab icons with nanosvg, which ignores blur, CSS and gradients, so the icon uses plain lines only; the nozzle and live dot
were dropped as a mess at that size (Matt, 30 Dec).
Run after `python3 build.py && python3 build.py --local`."""
import sys, os, re, stat, importlib.util, tempfile, shutil
import xml.etree.ElementTree as ET
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock'))
import orca

source = open(os.path.join(here, '..', 'src', 'tab_icon.svg'), encoding='utf-8').read().strip()
root = ET.fromstring(source)
assert root.tag.endswith('svg') and root.get('viewBox') == '0 0 64 64', root.attrib
tags = {el.tag.split('}')[-1] for el in root.iter()}
assert tags == {'svg', 'line'}, f'just the lines: no nozzle, dot or background, a mess at 20 px (Matt, 30 Dec): {tags}'
assert not re.search(r'url\(|class=|style', source), 'no gradients, filters or CSS'
print('the icon is just the lines, in plain colours: ok')

for name in ('orca_playback.py', 'orca_playback_local.py'):
    dist = os.path.join(here, '..', 'dist', name)
    if not os.path.isfile(dist):
        print(f'skipped {name}: not built'); continue
    work = tempfile.mkdtemp(prefix='orca_icon_')
    shutil.copy(dist, work)
    orca._registered[:] = []
    spec = importlib.util.spec_from_file_location('icon_' + name[:-3], os.path.join(work, name))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    orca._pkg().register_capabilities()
    page = orca._registered[0]()
    assert page.get_name() == 'G-code Monitor' + (' Local' if 'local' in name else ''), page.get_name()
    open(os.path.join(work, 'tab_icon.svg'), 'w').write('build 121')             # icons of earlier builds are cleared away
    open(os.path.join(work, 'tab_icon_0badf00d.svg'), 'w').write('build 122')
    icon = page.get_icon()
    assert os.path.dirname(icon) == work and os.path.isabs(icon), icon
    assert re.fullmatch(r'tab_icon_[0-9a-f]{8}\.svg', os.path.basename(icon)), icon   # a fingerprinted name: OrcaSlicer keeps icons by path until it quits
    assert open(icon, encoding='utf-8').read() == source, 'the build carries src/tab_icon.svg as it is'
    assert sorted(f for f in os.listdir(work) if f.startswith('tab_icon')) == [os.path.basename(icon)], os.listdir(work)
    import hashlib
    other = mod.TAB_ICON_SVG
    mod.TAB_ICON_SVG = source.replace('#ffd166', '#ffffff')                       # a changed drawing gets a new path
    changed = page.get_icon()
    assert changed != icon and os.path.exists(changed) and not os.path.exists(icon), (icon, changed)
    mod.TAB_ICON_SVG = other
    icon = page.get_icon()
    open(icon, 'w').write('old')                                                   # a damaged copy is rewritten
    assert page.get_icon() == icon and open(icon, encoding='utf-8').read() == source
    assert not os.path.exists(icon + '.part')
    os.remove(icon)
    os.chmod(work, stat.S_IRUSR | stat.S_IXUSR)                     # a folder it can't write to: OrcaSlicer's own icon
    try:
        assert page.get_icon() == 'tab_preview_active', page.get_icon()
    finally:
        os.chmod(work, stat.S_IRWXU)
    shutil.rmtree(work)
    print(f'{name}: the tab is named G-code Monitor, its icon the logo, written next to the plugin: ok')
print('tab_icon_test: all ok')
