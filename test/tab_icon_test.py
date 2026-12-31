"""The Playback tab shows the plugin's logo (Matt, 30 Dec). OrcaSlicer takes a tab icon by full path, so the plugin writes
src/tab_icon.svg next to itself and returns that path; if it can't write there, it falls back to an icon OrcaSlicer ships.
OrcaSlicer draws tab icons with nanosvg, which ignores blur, CSS and gradients, so the icon must use plain shapes only.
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
assert tags <= {'svg', 'rect', 'line', 'path', 'circle'}, f'shapes nanosvg may not draw: {tags}'
assert not re.search(r'url\(|class=|style', source), 'no gradients, filters or CSS'
print('the icon uses plain shapes only: ok')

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
    icon = page.get_icon()
    assert icon == os.path.join(work, 'tab_icon.svg') and os.path.isabs(icon), icon
    assert open(icon, encoding='utf-8').read() == source, 'the build carries src/tab_icon.svg as it is'
    open(icon, 'w').write('old')                                  # an older icon is replaced
    assert page.get_icon() == icon and open(icon, encoding='utf-8').read() == source
    assert not os.path.exists(icon + '.part')
    os.remove(icon)
    os.chmod(work, stat.S_IRUSR | stat.S_IXUSR)                     # a folder it can't write to: OrcaSlicer's own icon
    try:
        assert page.get_icon() == 'tab_preview_active', page.get_icon()
    finally:
        os.chmod(work, stat.S_IRWXU)
    shutil.rmtree(work)
    print(f'{name}: the tab icon is the logo, written next to the plugin: ok')
print('tab_icon_test: all ok')
