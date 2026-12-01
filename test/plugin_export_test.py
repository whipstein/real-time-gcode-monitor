# The plugin side of exporting: a file sent in base64 parts lands in the plugin's exports folder,
# names are cleaned up, existing files are not overwritten, other file types are refused.
import sys, os, json, base64, shutil, tempfile, queue, importlib.util, time, threading
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'mock'))
import orca
work = tempfile.mkdtemp(prefix='orca_data_'); pdir = os.path.join(work, 'orca_plugins', 'playback'); os.makedirs(pdir)
shutil.copy('../dist/orca_playback.py', pdir)
spec = importlib.util.spec_from_file_location('orca_playback', os.path.join(pdir, 'orca_playback.py'))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._pkg().register_capabilities(); PageCls, _ = orca._registered; page = PageCls()
out = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = out.put
bad = []
seen = []                                                         # every message the plugin posted
def check(name, ok, info=''):
    print(('ok  ' if ok else 'FAIL') + ' ' + name, info)
    if not ok: bad.append(name)
def send_file(sid, name, data, chunk=1000, folder=None):
    parts = [data[i:i + chunk] for i in range(0, len(data), chunk)] or [b'']
    begin = {'cmd': 'save_begin', 'id': sid, 'name': name, 'size': len(data), 'chunks': len(parts)}
    if folder is not None: begin['dir'] = folder
    page.on_message(begin)
    for i, p in enumerate(parts): page.on_message({'cmd': 'save_chunk', 'id': sid, 'i': i, 'data': base64.b64encode(p).decode()})
    page.on_message({'cmd': 'save_end', 'id': sid})
    msgs, deadline = [], time.time() + 30
    while time.time() < deadline:                                   # a file for a chosen folder is finished on a thread of its own
        while not out.empty(): msgs.append(json.loads(out.get()))
        if any(m.get('cmd') == 'saved' and m.get('id') == sid for m in msgs): break
        time.sleep(0.02)
    seen.extend(msgs)
    return [m for m in msgs if m.get('cmd') == 'saved']
data = os.urandom(5000)
r = send_file('a', 'My print.mp4', data)
path = r[-1].get('path') if r else None
check('saved into the plugin exports folder', r and r[-1]['ok'] and path and os.path.dirname(path) == os.path.join(pdir, 'exports'), r)
check('content is intact', path and open(path, 'rb').read() == data)
r2 = send_file('b', 'My print.mp4', b'second')
check('an existing file is not overwritten', r2[-1]['ok'] and r2[-1]['path'].endswith('My print (2).mp4'), r2[-1].get('path'))
r3 = send_file('c', '../../evil.mp4', b'x')
check('no way out of the folder', r3[-1]['ok'] and os.path.dirname(r3[-1]['path']) == os.path.join(pdir, 'exports'), r3[-1].get('path'))
r4 = send_file('d', 'script.py', b'print(1)')
check('other file types are refused', not r4[-1]['ok'] and not os.path.exists(os.path.join(pdir, 'exports', 'script.py')), r4[-1])
# the Live debug recording can go in a folder the user chose (the Options field), and only it
mine = os.path.join(work, 'my logs', 'deeper')                       # not there yet: it is made
dbg = 'rgp-debug-test-20261103-170553.jsonl.gz'
r5 = send_file('e', dbg, data, folder=mine)
check('the debug recording goes in the chosen folder (made if missing)', r5[-1]['ok'] and r5[-1]['path'] == os.path.join(mine, dbg) and 'note' not in r5[-1], r5[-1])
check('...and arrives intact', open(os.path.join(mine, dbg), 'rb').read() == data)
r6 = send_file('f', dbg, b'again', folder=mine)
check('...without overwriting one that is there', r6[-1]['ok'] and r6[-1]['path'] == os.path.join(mine, dbg.replace('.jsonl.gz', ' (2).jsonl.gz')) and open(os.path.join(mine, dbg), 'rb').read() == data, r6[-1])
r7 = send_file('g', 'My print.mp4', b'video', folder=mine)
check('a video is never put in that folder', r7[-1]['ok'] and os.path.dirname(r7[-1]['path']) == os.path.join(pdir, 'exports') and not os.path.exists(os.path.join(mine, 'My print.mp4')), r7[-1])
r8 = send_file('h', 'notes.jsonl.gz', b'x', folder=mine)
check('nor is a file that is not a debug recording', r8[-1]['ok'] and os.path.dirname(r8[-1]['path']) == os.path.join(pdir, 'exports') and not os.path.exists(os.path.join(mine, 'notes.jsonl.gz')), r8[-1])
r9 = send_file('i', dbg, b'rel', folder='relative/place')
check('a folder that is not a full path: nothing lost, and it says why', r9[-1]['ok'] and os.path.dirname(r9[-1]['path']) == os.path.join(pdir, 'exports') and 'not a full folder path' in r9[-1].get('note', '') and not os.path.exists('relative'), r9[-1])
blocker = os.path.join(work, 'a file'); open(blocker, 'w').write('x')
r10 = send_file('j', dbg, b'blocked', folder=os.path.join(blocker, 'sub'))
check('a folder that cannot be made: nothing lost, and it says why', r10[-1]['ok'] and os.path.dirname(r10[-1]['path']) == os.path.join(pdir, 'exports') and 'could not use' in r10[-1].get('note', ''), r10[-1])
os.environ['HOME'] = work; home = os.path.expanduser('~')
r11 = send_file('k', dbg, b'home', folder='~/from home')
check('~ is the home folder', r11[-1]['ok'] and r11[-1]['path'] == os.path.join(home, 'from home', dbg) and 'note' not in r11[-1], r11[-1])
r12 = send_file('l', dbg, b'quoted', folder='"' + mine + '"')
check('a path pasted with quotes is still the path', r12[-1]['ok'] and os.path.dirname(r12[-1]['path']) == mine, r12[-1])
r13 = send_file('m', dbg, b'blank', folder='   ')
check('a blank folder means the exports folder, with no note', r13[-1]['ok'] and os.path.dirname(r13[-1]['path']) == os.path.join(pdir, 'exports') and 'note' not in r13[-1], r13[-1])
r14 = send_file('n', 'rgp-debug-video.mp4', b'v', folder=mine)
check('a debug name with another file type stays out of that folder too', r14[-1]['ok'] and os.path.dirname(r14[-1]['path']) == os.path.join(pdir, 'exports') and not os.path.exists(os.path.join(mine, 'rgp-debug-video.mp4')), r14[-1])
# ---- the first use of a folder makes OrcaSlicer ask for permission: that must never hold up the UI thread, and a refusal must lose nothing
waits_s = [mod.save_gate_wait(i) for i in range(mod.SAVE_GATE_TRIES - 1)]
check('the waits between tries grow, are capped, and add up to about a minute and a half', waits_s[0] == 2.0 and all(b >= a for a, b in zip(waits_s, waits_s[1:])) and max(waits_s) == 10.0
      and 80 <= sum(waits_s) <= 110 and mod.SAVE_GATE_TRIES <= 15, (waits_s, sum(waits_s), mod.SAVE_GATE_TRIES))
mod.SAVE_GATE_WAIT = 0.05; mod.SAVE_GATE_MAX = 0.1
exp = os.path.join(pdir, 'exports')
left = lambda: sorted(f for f in os.listdir(exp) if f.startswith('rgp-debug-gate'))
real_copy = mod.copy_into_folder
slow = os.path.join(work, 'slow folder')
def slow_copy(src, folder, stem, ext):
    time.sleep(1.5)                                                 # the prompt is open
    return real_copy(src, folder, stem, ext)
mod.copy_into_folder = slow_copy
t0 = time.time(); page.on_message({'cmd': 'save_begin', 'id': 's1', 'name': 'rgp-debug-gate1.jsonl.gz', 'size': 4, 'chunks': 1, 'dir': slow})
page.on_message({'cmd': 'save_chunk', 'id': 's1', 'i': 0, 'data': base64.b64encode(b'data').decode()})
page.on_message({'cmd': 'save_end', 'id': 's1'}); took = time.time() - t0
check('begin, parts and end do not wait for the folder (the UI thread is free)', took < 0.5, round(took, 2))
check('the file is complete in the exports folder meanwhile', left() == ['rgp-debug-gate1.jsonl.gz'] and open(os.path.join(exp, left()[0]), 'rb').read() == b'data', left())
msgs, end = [], time.time() + 10
while time.time() < end and not any(m.get('cmd') == 'saved' for m in msgs):
    while not out.empty(): msgs.append(json.loads(out.get()))
    time.sleep(0.05)
m = [m for m in msgs if m.get('cmd') == 'saved']
check('then it is in the folder and the first copy is gone', m and m[-1]['ok'] and m[-1]['path'] == os.path.join(slow, 'rgp-debug-gate1.jsonl.gz') and 'note' not in m[-1]
      and open(m[-1]['path'], 'rb').read() == b'data' and left() == [], m)
calls = []
def prompt_open(src, folder, stem, ext):                            # refused while the prompt is open, then allowed
    calls.append(1)
    if len(calls) < 4: raise PermissionError(1, 'Operation not permitted')
    return real_copy(src, folder, stem, ext)
mod.copy_into_folder = prompt_open
r = send_file('s2', 'rgp-debug-gate2.jsonl.gz', b'allowed', folder=os.path.join(work, 'allowed'))
check('refused while the prompt is open, then allowed: tried again until it works', r[-1]['ok'] and r[-1]['path'] == os.path.join(work, 'allowed', 'rgp-debug-gate2.jsonl.gz') and 'note' not in r[-1] and len(calls) == 4 and left() == [], (r[-1], len(calls)))
def always_refused(src, folder, stem, ext): raise PermissionError(1, 'Operation not permitted')
mod.copy_into_folder = always_refused
seen.clear(); t_refused = time.time()
r = send_file('s3', 'rgp-debug-gate3.jsonl.gz', b'refused', folder=os.path.join(work, 'refused'))
waits = [m for m in seen if m.get('cmd') == 'save_wait']; t_refused = time.time() - t_refused
check('refused for good: nothing lost (kept in exports), and the reason says what to do', r[-1]['ok'] and r[-1]['path'] == os.path.join(exp, 'rgp-debug-gate3.jsonl.gz') and 'permission prompt' in r[-1].get('note', '')
      and open(r[-1]['path'], 'rb').read() == b'refused' and left() == ['rgp-debug-gate3.jsonl.gz'], r[-1])
check('the page is told once that it is waiting for the answer to the prompt, and for which folder', len(waits) == 1 and waits[0]['id'] == 's3' and waits[0]['folder'] == os.path.join(work, 'refused'), waits)
check('...and it was tried for the whole time allowed', 'after' in r[-1]['note'] and f'{mod.SAVE_GATE_TRIES} tries over' in mod._SAVES[-1][1] and 'first refusal: PermissionError errno 1' in mod._SAVES[-1][1], mod._SAVES[-1][1])
check('it really waited between the tries (it does not spin through them)', t_refused >= 1.0, round(t_refused, 2))
def odd_failure(src, folder, stem, ext): raise RuntimeError('something else')
mod.copy_into_folder = odd_failure
r = send_file('s4', 'rgp-debug-gate4.jsonl.gz', b'odd', folder=os.path.join(work, 'odd'))
check('any other failure: nothing lost, and it says so', r[-1]['ok'] and r[-1]['path'] == os.path.join(exp, 'rgp-debug-gate4.jsonl.gz') and 'could not use' in r[-1].get('note', ''), r[-1])
mod.copy_into_folder = real_copy
made = []; real_makedirs = os.makedirs
def spy_makedirs(path, *a, **k): made.append(str(path)); return real_makedirs(path, *a, **k)
os.makedirs = spy_makedirs
there = os.path.join(work, 'already there'); os.makedirs(there); made.clear()
r = send_file('s7', 'rgp-debug-open1.jsonl.gz', b'in', folder=there)
check('a folder that is there is only opened into: nothing else is done in it', r[-1]['ok'] and r[-1]['path'] == os.path.join(there, 'rgp-debug-open1.jsonl.gz') and there not in made, made)
nothere = os.path.join(work, 'not there yet'); made.clear()
r = send_file('s8', 'rgp-debug-open2.jsonl.gz', b'in', folder=nothere)
check('a folder that is missing is made, then opened into', r[-1]['ok'] and r[-1]['path'] == os.path.join(nothere, 'rgp-debug-open2.jsonl.gz') and nothere in made, made)
os.makedirs = real_makedirs
part = os.path.join(work, 'partial'); 
try: real_copy(os.path.join(work, 'no such file'), part, 'rgp-debug-part', '.jsonl.gz'); raised = False
except OSError: raised = True
check('a copy that fails leaves no half-written file behind', raised and os.listdir(part) == [], os.listdir(part))
r = send_file('s5', 'My print.mp4', b'plain')
check('a file with no chosen folder is answered at once, from the exports folder', r[-1]['ok'] and os.path.dirname(r[-1]['path']) == exp, r[-1])
orig_open_new = mod.open_new
mod.open_new = lambda folder, stem, ext: (_ for _ in ()).throw(OSError(28, 'No space left on device'))
r = send_file('s6', 'My print.mp4', b'x')
check('a failure while starting is answered with its reason, not left to "Unknown export"', not r[0]['ok'] and 'No space left' in r[0]['error'], r[0])
mod.open_new = orig_open_new
report = mod.report_text(page) if hasattr(mod, 'report_text') else ''
check('the problem report lists what happened to the files', 'files saved through the plugin' in report and 'rgp-debug-gate3' in report)
shutil.rmtree(work)
if bad: raise SystemExit('FAIL plugin_export_test: ' + ', '.join(bad))
