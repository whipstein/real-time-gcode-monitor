"""tools/deploy_local.py: finds the installed local plugin by name, replaces it in place, and touches nothing else.
No OrcaSlicer needed: it works on a fake data folder."""
import os, sys, subprocess, tempfile, shutil, pathlib, stat, hashlib

here = pathlib.Path(__file__).resolve().parent
script = here.parent / 'tools' / 'deploy_local.py'
work = pathlib.Path(tempfile.mkdtemp(prefix='orca_deploy_'))


def plugin(path, name, version='1.6.0', build=5, body='# code\n'):
    path.parent.mkdir(parents=True, exist_ok=True)
    desc = f'A plugin. Build {build}.' if build else 'A plugin.'
    path.write_text(f'# /// script\n# requires-python = ">=3.12"\n#\n# [tool.orcaslicer.plugin]\n# name = "{name}"\n# description = "{desc}"\n'
                    f'# version = "{version}"\n# ///\n{body}', encoding='utf-8')
    return path


def run(*args):
    r = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def d_name(path):
    for line in pathlib.Path(path).read_text().splitlines():
        if line.startswith('# name = '):
            return line.split('"')[1]


def digest(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


data = work / 'OrcaSlicer'
installed = plugin(data / 'orca_plugins' / 'orca_playback_local' / 'orca_playback_local.py', 'Real G-code Playback Local', build=None, body='# OLD\n')      # made before there were build numbers, under the name it had before 2.0.0
published = plugin(data / 'orca_plugins' / 'real_gcode_playback' / 'orca_playback.py', 'Real-time G-code Monitor', body='# published\n')
published_old = plugin(data / 'orca_plugins' / 'real_gcode_playback_old' / 'orca_playback.py', 'Real G-code Playback', body='# published, old name\n')
other = plugin(data / 'orca_plugins' / 'sample' / 'sample.py', 'Sample Plugin')
cloud = plugin(data / 'orca_plugins' / '_subscribed' / 'u1' / 'x' / 'orca_local_copy.py', 'Real G-code Playback Local', body='# cloud\n')   # never touched: not a local install
storage = plugin(data / 'orca_plugins' / 'plugin_data' / 'k' / 'stray.py', 'Real G-code Playback Local', body='# data folder\n')            # plugin data, not code
(data / 'orca_plugins' / 'config.json').write_text('{"secret": "x"}')
src = plugin(work / 'dist' / 'orca_playback_local.py', 'Real-time G-code Monitor Local', build=14, body='# NEW\n')
before = {p: digest(p) for p in (published, published_old, other, cloud, storage, data / 'orca_plugins' / 'config.json')}
listing = sorted(str(p.relative_to(data)) for p in data.rglob('*'))
os.chmod(installed, 0o640)

# a dry run changes nothing and says what it found
code, out = run('--data-dir', str(data), '--source', str(src), '--dry-run')
assert code == 0 and 'no build number (an older copy)' in out and 'build 14' in out and 'Dry run' in out, out
assert digest(installed) != digest(src), 'a dry run must not write'
print('dry run: ok')

# the real thing: only the installed local plugin changes
code, out = run('--data-dir', str(data), '--source', str(src))
assert code == 0 and 'Updated' in out and 'Reload' in out, out
assert digest(installed) == digest(src), 'the installed file is the new build'
assert installed.read_text().endswith('# NEW\n')
assert {p: digest(p) for p in before} == before, 'nothing else was touched (the published plugin, other plugins, the cloud copy, plugin data, the config)'
assert sorted(str(p.relative_to(data)) for p in data.rglob('*')) == listing, 'no files were added or left behind (a plugin folder holds exactly one entry file)'
assert stat.S_IMODE(os.stat(installed).st_mode) == 0o640, 'the file keeps its permissions'
assert d_name(installed) == 'Real-time G-code Monitor Local', 'the copy installed under the old name now carries the new one'
print('update in place (an install under the old name included), nothing else touched, no stray files: ok')

# again: already current
code, out = run('--data-dir', str(data), '--source', str(src))
assert code == 0 and 'already this build' in out, out
print('already up to date: ok')

# a source that is not the local plugin is refused (it must never become the local plugin)
bad = plugin(work / 'dist' / 'orca_playback.py', 'Real-time G-code Monitor', body='# not local\n')
code, out = run('--data-dir', str(data), '--source', str(bad)); assert code == 3 and 'refusing' in out, out
stale = plugin(work / 'dist2' / 'orca_playback_local.py', 'Real G-code Playback Local', build=15, body='# built before the rename\n')
code, out = run('--data-dir', str(data), '--source', str(stale)); assert code == 3 and 'refusing' in out, 'a source is installed only under the current name: ' + out
assert installed.read_text().endswith('# NEW\n')
code, out = run('--data-dir', str(data), '--source', str(work / 'nope.py')); assert code == 3 and 'does not exist' in out, out
# the published plugin can never be a target, even when named explicitly
for pub in (published, published_old):
    code, out = run('--data-dir', str(data), '--source', str(src), '--target', str(pub)); assert code == 1 and 'refusing to overwrite' in out, out
    assert digest(pub) == before[pub]
print('refuses a source or a target that is not the local plugin: ok')

# nothing installed: say how to fix it
empty = work / 'Empty'; (empty / 'orca_plugins').mkdir(parents=True)
code, out = run('--data-dir', str(empty), '--source', str(src)); assert code == 1 and 'Install it once' in out and '--target' in out, out
code, out = run('--data-dir', str(work / 'missing'), '--source', str(src)); assert code == 1 and 'No installed' in out, out
print('nothing installed: explained: ok')

# two installed copies: ask which
second = plugin(data / 'orca_plugins' / 'copy2' / 'orca_playback_local.py', 'Real G-code Playback Local', build=9, body='# second\n')
code, out = run('--data-dir', str(data), '--source', str(src)); assert code == 2 and 'More than one' in out and 'copy2' in out, out
assert second.read_text().endswith('# second\n'), 'nothing is changed when it cannot tell which'
code, out = run('--data-dir', str(data), '--source', str(src), '--target', str(second)); assert code == 0 and digest(second) == digest(src), out
print('more than one copy: it asks, and --target decides: ok')

# the module's own helpers
sys.path.insert(0, str(script.parent)); import deploy_local as d
assert d.header(src) == ('Real-time G-code Monitor Local', '1.6.0', 'A plugin. Build 14.')
assert d.build_number(None) is None and d.build_number('A plugin.') is None and d.build_number('Local build. Build 12.') == 12 and d.build_number('Build 7') == 7
assert d.describe(src) == 'v1.6.0, build 14' and d.describe(installed) == 'v1.6.0, build 14', 'the installed copy is the new build now'
assert d.describe(other) == 'v1.6.0, build 5'
assert d.describe(plugin(work / 'old' / 'x.py', 'Real G-code Playback Local', build=None)) == 'v1.6.0, no build number (an older copy)'
assert d.header(work / 'missing.py') == (None, None, None)
print('deploy script: all ok')
