"""Claude is credited as a main contributor, so that it is plain the plugin is vibe coded (Matt, 30 Dec): in the plugin's header (the author
and description OrcaSlicer and Orca Cloud show), in the Options panel of the tab, and at the top of the README. Run after `python3 build.py`."""
import os, re
here = os.path.dirname(os.path.abspath(__file__))
root = os.path.join(here, '..')
for name in ('orca_playback.py', 'orca_playback_local.py'):
    path = os.path.join(root, 'dist', name)
    if not os.path.exists(path):
        continue
    head = open(path, encoding='utf-8').read(4000)
    author = re.search(r'^# author = "(.*)"$', head, re.M)
    desc = re.search(r'^# description = "(.*)"$', head, re.M)
    assert author and 'whipstein' in author.group(1) and 'Claude' in author.group(1), (name, author and author.group(1))
    assert desc and 'Vibe coded' in desc.group(1) and 'Claude' in desc.group(1), (name, desc and desc.group(1))
    print(name + ': author and description credit Claude: ok')
page = open(os.path.join(root, 'dist', 'playback.html'), encoding='utf-8').read()
assert re.search(r'id="madeBy">Vibe coded: written by Claude', page), 'the Options panel says it'
print('the Options panel says it: ok')
readme = open(os.path.join(root, 'README.md'), encoding='utf-8').read()
assert 'Vibe coded' in readme[:2500] and 'Claude' in readme[:2500], 'near the top of the README'
print('the README says it near the top: ok')
print('credit_test: all ok')
