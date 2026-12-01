"""The local build's number is an explicit value written by hand in src/local_build.txt. Building only READS it: compiling
never changes it (no counter, no clock), so the number always says which state of the code a build is.
Runs real builds in a throw-away copy of the repo, so it needs node_modules/ (npm install); the repo itself is not touched."""
import sys, os, re, shutil, subprocess, tempfile, hashlib

here = os.path.dirname(os.path.abspath(__file__))
root = os.path.abspath(os.path.join(here, '..'))
NUMBER_FILE = os.path.join('src', 'local_build.txt')
BUILD_LINE = r'^BUILD = "(\d*)"(?:\s+#.*)?$'           # BUILD = "10"   # comment
EMPTY_BUILD_LINE = r'^BUILD = ""(?:\s+#.*)?$'


def first_number(text):
    for ln in text.splitlines():
        ln = ln.strip()
        if ln and not ln.startswith('#'):
            return ln
    return None


# 1. the repository carries an explicit number: a whole number above 0
tracked = open(os.path.join(root, NUMBER_FILE), encoding='utf-8').read()
number = first_number(tracked)
assert number and re.fullmatch(r'[1-9]\d*', number), f'{NUMBER_FILE} must hold the build number on a line of its own, got {number!r}'
print('explicit build number in', NUMBER_FILE + ':', number)

# 2. nothing in the build can count or stamp: no counter file, no write to the number file, no clock in the number
src = open(os.path.join(root, 'build.py'), encoding='utf-8').read()
assert '.build-number' not in src, 'the old counter file is gone'
assert not os.path.exists(os.path.join(root, '.build-number')), 'a leftover counter file'
assert 'BUILD_FILE.write' not in src and 'BUILD_FILE.open' not in src, 'build.py must only read the build number'
assert 'time.' not in src and 'datetime' not in src, 'the build number does not come from a clock'
if os.path.isfile(os.path.join(root, '.gitignore')):                  # (a copy of the tree without it has nothing to check)
    gi = open(os.path.join(root, '.gitignore'), encoding='utf-8').read().split()
    assert 'src/local_build.txt' not in gi and '.build-number' not in gi, 'the number file is tracked, like the version'
print('build.py reads the number and never writes it')

# 3. the local plugin in dist/ is the one the number file describes (a stale dist means: rebuild)
dist_local = os.path.join(root, 'dist', 'orca_playback_local.py')
if os.path.isfile(dist_local):
    text = open(dist_local, encoding='utf-8').read()
    m = re.search(BUILD_LINE, text, re.M)
    assert m and m.group(1) == number, f'dist/orca_playback_local.py is build {m and m.group(1)!r}, {NUMBER_FILE} says {number}: run python3 build.py --local'
    assert text.rstrip().count('Build ' + number + '.') >= 1
    print('dist/orca_playback_local.py is build', number)
dist_pub = os.path.join(root, 'dist', 'orca_playback.py')
if os.path.isfile(dist_pub):
    assert re.search(EMPTY_BUILD_LINE, open(dist_pub, encoding='utf-8').read(), re.M), 'the published plugin carries no build number'

# 4. real builds in a copy
if not os.path.isdir(os.path.join(root, 'node_modules', 'three')):
    print('skipped the build runs: node_modules/ is missing (npm install)'); sys.exit(0)

work = tempfile.mkdtemp(prefix='orca_buildno_')


def run(*args):
    return subprocess.run([sys.executable, 'build.py', *args], cwd=work, capture_output=True, text=True)


def digest(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def listing():
    out = []
    for d, dirs, files in os.walk(work):
        dirs[:] = [x for x in dirs if x not in ('node_modules', '__pycache__')]
        out += [os.path.relpath(os.path.join(d, f), work) for f in files]
    return sorted(out)


def set_number(text):
    open(os.path.join(work, NUMBER_FILE), 'w', encoding='utf-8').write(text)


def built_number():
    text = open(os.path.join(work, 'dist', 'orca_playback_local.py'), encoding='utf-8').read()
    return re.search(BUILD_LINE, text, re.M).group(1)


try:
    shutil.copy(os.path.join(root, 'build.py'), work)
    shutil.copytree(os.path.join(root, 'src'), os.path.join(work, 'src'))
    for f in ('package.json',):
        if os.path.isfile(os.path.join(root, f)):
            shutil.copy(os.path.join(root, f), work)
    os.symlink(os.path.join(root, 'node_modules'), os.path.join(work, 'node_modules'))

    # building again and again gives the same number and the same file; nothing is written next to it
    set_number(tracked)
    r = run('--local'); assert r.returncode == 0, r.stdout + r.stderr
    assert built_number() == number, (built_number(), number)
    first = digest(os.path.join(work, 'dist', 'orca_playback_local.py'))
    files, before = listing(), open(os.path.join(work, NUMBER_FILE), 'rb').read()
    for _ in range(3):
        r = run('--local'); assert r.returncode == 0, r.stdout + r.stderr
        assert digest(os.path.join(work, 'dist', 'orca_playback_local.py')) == first, 'two builds of the same code differ'
    assert open(os.path.join(work, NUMBER_FILE), 'rb').read() == before, 'building changed the number file'
    assert listing() == files, ('building left files behind', sorted(set(listing()) - set(files)))
    assert 'build number ' + number in r.stdout
    print('four builds of build', number, ': identical file, number file untouched, nothing added')

    # the number is exactly what was written, whatever it is
    for text, want in (('4711\n', '4711'), ('# note\n\n  12  \n', '12'), ('007\n', '7'), ('1', '1')):
        set_number(text)
        r = run('--local'); assert r.returncode == 0, (text, r.stdout + r.stderr)
        assert built_number() == want, (text, built_number())
        d = open(os.path.join(work, 'dist', 'orca_playback_local.py'), encoding='utf-8').read()
        assert d.count('Build ' + want + '.') >= 1 and ('local build number ' + want) in r.stdout
        assert open(os.path.join(work, NUMBER_FILE), encoding='utf-8').read() == text, 'building rewrote the number file'
    print('the built number is the written number')

    # a missing or unusable number stops the local build with a message, and leaves the file alone
    for text in ('', '# only a note\n', 'abc\n', '0\n', '-3\n', '1.5\n', '12 13\n', '# note\nabc\n10\n'):
        set_number(text)
        r = run('--local')
        assert r.returncode != 0 and 'local_build.txt' in (r.stdout + r.stderr), (text, r.returncode, r.stdout + r.stderr)
        assert open(os.path.join(work, NUMBER_FILE), encoding='utf-8').read() == text
    os.remove(os.path.join(work, NUMBER_FILE))
    r = run('--local'); assert r.returncode != 0 and 'local_build.txt' in (r.stdout + r.stderr), r.stdout + r.stderr
    assert not os.path.exists(os.path.join(work, NUMBER_FILE)), 'building made up a number file'
    print('an unusable or missing number stops the local build and nothing is invented')

    # the published build has no number and does not look at the file
    r = run(); assert r.returncode == 0, r.stdout + r.stderr
    pub = open(os.path.join(work, 'dist', 'orca_playback.py'), encoding='utf-8').read()
    assert re.search(EMPTY_BUILD_LINE, pub, re.M) and 'Build ' not in re.search(r'^# description = "(.*)"$', pub, re.M).group(1)
    assert not os.path.exists(os.path.join(work, NUMBER_FILE)), 'the published build wrote a number file'
    print('the published build carries no number')
finally:
    shutil.rmtree(work, ignore_errors=True)
print('OK')
