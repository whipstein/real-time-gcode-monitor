"""A print sent from Bambu Studio (or Bambu Handy, or Bambu's cloud) never reaches OrcaSlicer: no slice, no send event. Its G-code is read
from the printer's own copy of the job's file: named like the job but spelt the printer's way, in /cache (a cloud print) or the top folder (a
LAN send), written by an X1-class printer only some seconds after the print has started, and on an X1 or X2D the printer's "file" is the plate
inside it (/data/Metadata/plate_1.gcode). Also: a saved slice that only shares the layer count is not taken for it, background learning reads
the printer's copy for a print recorded while the tab was closed, and the report says what happened. No browser needed. Run after
`python3 build.py` (PLAYBACK_DIST=orca_playback_local.py tests the local build)."""
import sys, os, json, types, time, queue, importlib.util, tempfile, shutil, zipfile, io, threading
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import wait_for
from hub_reader import free_port

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_bambustudio_')
tempfile.tempdir = os.path.join(work, 'tmp'); os.makedirs(tempfile.tempdir)
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('bs_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
mod._CAMERA_HUB['hub'] = mod.CameraHub(ports=(free_port(),))      # its own local server: OrcaSlicer, if it is running, holds the plugin's ports
PageCls, CapCls = orca._registered[:2]
page, cap = PageCls(), CapCls()
posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
mod.config_files = lambda: [os.path.join(work, 'none.conf')]           # never the real OrcaSlicer settings of whoever runs this
HOST, CODE, SERIAL = '10.9.8.7', 'bs-code-4711', '01P00A000000777'
page.save_config_part('live', {'host': HOST, 'serial': SERIAL, 'code': CODE})


def gcode(layers, tag=''):
    out = ['; HEADER_BLOCK_START', '; BambuStudio 02.04.00.70', f'; total layer number: {layers}', '; HEADER_BLOCK_END', 'G28', f'; {tag}']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'G1 X{10 + i} Y10 E1 F1800']
    return '\n'.join(out) + '\n'


def threemf(plates, tag=''):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', '<Types/>')
        for n, layers in plates.items():
            zf.writestr(f'Metadata/plate_{n}.gcode', gcode(layers, tag))
    return buf.getvalue()


class Printer:
    """A stand-in for the printer's file server: {path: (bytes, time)}. It lists folders the way the printer does (LIST, `ls -l`)."""
    opened = []

    def __init__(self, files, list_ok=True):
        self.files, self.list_ok, self.retr = files, list_ok, []
        Printer.opened.append(self)

    def _in(self, folder):
        folder = folder.rstrip('/') or '/'
        return [p for p in self.files if (os.path.dirname(p) or '/') == folder]

    def retrlines(self, cmd, cb):
        if not self.list_ok:
            raise mod.ftplib.error_perm('502 no')
        for p in self._in(cmd[5:]):
            data, t = self.files[p]
            lt = time.localtime(t)
            cb(f"-rw-r--r--    1 root     root     {len(data):>9} {time.strftime('%b', lt)} {lt.tm_mday:>2} {lt.tm_hour:02d}:{lt.tm_min:02d} {os.path.basename(p)}")
        return '226 done'

    def nlst(self, folder):
        return self._in(folder)

    def voidcmd(self, c): return '200 ok'
    def size(self, p): return len(self.files[p][0])

    def retrbinary(self, cmd, cb, blocksize=8192):
        self.retr.append(cmd[5:])
        data = self.files[cmd[5:]][0]
        for i in range(0, len(data), 5000): cb(data[i:i + 5000])

    def quit(self): pass


server = {'files': {}, 'list_ok': True}
mod._FTP_OPEN = lambda host, code: Printer(server['files'], server['list_ok'])


def drain():
    while not posts.empty(): posts.get()


def picks_done():
    """A pick answers first and then sends the G-code it found, which takes a moment (it waits for the file to settle). Wait for that, so
    that the next step's reset() does not take the file away underneath it (its error then came in as the next pick's answer)."""
    for t in threading.enumerate():
        if t.name == 'playback-pick' and t is not threading.current_thread():
            t.join(15)
            assert not t.is_alive(), 'a pick still running after 15 s'


def pick(job, file, total, **kw):
    picks_done(); drain()
    page.on_message(dict({'cmd': 'live_pick', 'job': job, 'file': file, 'state': 'running', 'total': total, 'have': ''}, **kw))
    res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and not m.get('searching'))
    picks_done()
    return res


def capture(name, text):
    src = os.path.join(work, 'src.gcode'); open(src, 'w').write(text)
    ctx = types.SimpleNamespace(step=orca.Step.psGCodePostProcess, gcode_path=src, host='File', output_name=name + '.gcode')
    assert cap.execute(ctx).status == 'Success'
    time.sleep(0.003)
    return mod.read_capture_meta()


def reset():
    picks_done()
    shutil.rmtree(mod.CAPTURE_DIR, ignore_errors=True); os.makedirs(mod.CAPTURE_DIR)
    mod._FETCH_FAILED.clear(); mod._FETCH_SEEN.clear(); mod._SENT_EVENTS.clear(); mod._IMPORT_LOG.clear()
    server['files'].clear(); server['list_ok'] = True; Printer.opened.clear()


now = time.time()

# ---- the printer's listing and the names it gives
assert mod.parse_list_line('-rw-r--r--    1 root     root       123456 Dec  3 14:22 Cube Box.3mf', now)[:2] == ('Cube Box.3mf', 123456)
t = mod.parse_list_line('-rw-r--r-- 1 root root 9 Jan 05 2025 old one.gcode.3mf', now)
assert t[0] == 'old one.gcode.3mf' and time.localtime(t[2]).tm_year == 2025, t
future = time.localtime(now + 40 * 86400)
t = mod.parse_list_line(f"-rw-r--r-- 1 root root 9 {time.strftime('%b', future)} {future.tm_mday} 10:00 x.3mf", now)
assert t[2] <= now + 2 * 86400, 'a date without a year that would be in the future is last year\'s'
assert mod.parse_list_line('total 12', now) is None and mod.parse_list_line('drwxr-xr-x 2 root root 4096 Dec 3 14:22 cache', now)[0] == 'cache'
assert mod._file_key('/cache/Cube Box.gcode.3mf') == mod._file_key('Cube_Box') == 'cubebox'
assert mod.job_keys('/data/Metadata/plate_1.gcode', 'Cube Box') == ['cubebox'], 'the plate inside the file names no file on the printer'
assert mod.job_keys('Metadata/plate_2.gcode', '') == [] and mod.job_keys('36mm.gcode.3mf', '36mm') == ['36mm']
assert mod._file_key('模型.3mf') == '模型', 'a name with no latin letters still has a key'
print('the printer\'s listing, and its names compared the way it spells them: ok')

# ---- 1) a cloud print from Bambu Studio on an X1-class printer: the file is in /cache, named like the job; the printer names the plate
reset()
server['files'].update({'/cache/Cube Box.3mf': (threemf({1: 37}), now - 60),
                        '/Old thing.gcode.3mf': (threemf({1: 37}, 'old'), now - 86400)})
res = pick('Cube Box', '/data/Metadata/plate_1.gcode', 37, origin='cloud')
assert res['found'] and res['layers'] == 37 and 'printer:/cache/Cube Box.3mf#plate_1' in res['name'], res
assert Printer.opened[-1].retr == ['/cache/Cube Box.3mf'], ('only the job\'s file is read', Printer.opened[-1].retr)
begin = wait_for(posts, lambda m: m.get('cmd') == 'gcode_begin')
assert begin['stamp'] == res['stamp'], begin
print('a cloud print: the job\'s file in /cache is read, though the printer names the plate inside it: ok')

# ---- 2) the file is not on the printer yet: said, the tab is told when to look again, and then it is found
reset()
res = pick('Late Part', '/data/Metadata/plate_1.gcode', 22)
assert not res['found'] and 0 < res['retry'] <= mod.FETCH_SOON + 5, ('the tab is told to look again soon', res)
assert mod._FETCH_LAST['what'] == 'missing' and any('no file named like' in t and 'asked again' in t for _, t in mod._IMPORT_LOG), mod._IMPORT_LOG
n = len(Printer.opened)
res = pick('Late Part', '/data/Metadata/plate_1.gcode', 22, task='2')
assert not res['found'] and len(Printer.opened) == n, 'not asked again at once'
server['files']['/cache/Late_Part.3mf'] = (threemf({1: 22}), now)
mod._FETCH_FAILED.clear()                                                # (the FETCH_SOON wait is over)
res = pick('Late Part', '/data/Metadata/plate_1.gcode', 22, task='3')
assert res['found'] and res['layers'] == 22 and not res.get('retry'), res
print('a file the printer writes late: the tab looks again, and finds it: ok')

# ---- 3) named files in two folders: the newest first (a LAN send's in the top folder, an older cloud print's of the same name in /cache)
reset()
server['files'].update({'/cache/Hook.3mf': (threemf({1: 15}), now - 7200), '/Hook.gcode.3mf': (threemf({1: 44}), now - 30)})
res = pick('Hook', 'Hook.gcode.3mf', 44)
assert res['found'] and res['layers'] == 44 and Printer.opened[-1].retr == ['/Hook.gcode.3mf'], (res, Printer.opened[-1].retr)
# no listing from this printer (NLST only): /cache first, then the next named file when that one is not the print
reset()
server['list_ok'] = False
server['files'].update({'/cache/Hook.3mf': (threemf({1: 15}), 0), '/Hook.gcode.3mf': (threemf({1: 44}), 0)})
res = pick('Hook', 'Hook.gcode.3mf', 44)
assert res['found'] and res['layers'] == 44 and Printer.opened[-1].retr == ['/cache/Hook.3mf', '/Hook.gcode.3mf'], (res, Printer.opened[-1].retr)
print('files named like the job: newest first, every folder, until one has the job\'s layers: ok')

# ---- 4) nothing named like the job (renamed by the cloud, started on the printer's screen): its newest files, a plate with the layers only
reset()
mine = capture('My own slice', gcode(20, 'mine'))                 # what OrcaSlicer sliced last: the Latest slice, whatever the printer has
server['files'].update({'/cache/Untitled.3mf': (threemf({1: 31, 2: 12}), now - 600), '/cache/Newest.3mf': (threemf({1: 9}), now - 120),
                        '/cache/Ancient.3mf': (threemf({1: 31}), now - 9 * 86400)})
res = pick('Some job', '', 31)
assert res['found'] and res['layers'] == 31 and 'Untitled.3mf#plate_1' in res['name'], res
assert Printer.opened[-1].retr == ['/cache/Newest.3mf', '/cache/Untitled.3mf'], Printer.opened[-1].retr
kept = mod.list_captures()
assert sorted(m['layers'] for m in kept) == [20, 31], ('the plates that are not the print are not kept', [(m['name'], m['layers']) for m in kept])
left = sorted(f for f in os.listdir(mod.CAPTURE_DIR) if f.endswith('.gcode'))
assert left == sorted(m['file'] for m in kept), ('nor is their G-code (Matt\'s A1: 28 MB left behind on every look)', left)
assert mod.read_capture_meta()['id'] == mine['id'], ('the Latest slice is still OrcaSlicer\'s, not a copy read from the printer', mod.read_capture_meta()['name'])
n = len(Printer.opened)
mod._FETCH_FAILED.clear()
res = pick('Some job', '', 31, task='again', have=res['stamp'])
assert res['found'], 'saved now: found among the slices'
print('no file named like the job: the printer\'s newest files, and only a plate with its layers is kept: ok')

# ---- 4b) what earlier builds left: G-code no slice points to, and latest.json pointing at a dropped copy or at a printer's copy
gone = os.path.join(mod.CAPTURE_DIR, '1700000000001.gcode'); open(gone, 'w').write('G1\n'); os.utime(gone, (now - 3600, now - 3600))
young = os.path.join(mod.CAPTURE_DIR, '1700000000002.gcode'); open(young, 'w').write('G1\n')          # (being saved: its facts come next)
copy = next(m for m in mod.list_captures() if m['layers'] == 31)
mod.write_json(mod.CAPTURE_META, dict(mod._bare(copy)))
open(os.path.join(mod.CAPTURE_DIR, 'x.gcode'), 'w').write('G1\n'); os.utime(os.path.join(mod.CAPTURE_DIR, 'x.gcode'), (now - 3600, now - 3600))
PageCls()                                                                # the plugin starting (OrcaSlicer opening) tidies up
for _ in range(50):
    if not os.path.exists(gone): break
    time.sleep(0.05)
assert not os.path.exists(gone) and os.path.exists(young), 'an old G-code no slice points to goes; one being saved stays'
assert mod.read_capture_meta()['id'] == mine['id'], ('a printer\'s copy as the Latest slice: put back to OrcaSlicer\'s', mod.read_capture_meta()['name'])
mod.write_json(mod.CAPTURE_META, {'id': '1700000000009', 'file': '1700000000002.gcode', 'name': 'dropped', 'time': now})
mod.tidy_captures(); assert mod.read_capture_meta()['id'] == mine['id'], 'one whose facts are gone: put back too'
os.remove(young)
mod.drop_capture(mod._bare(next(m for m in mod.list_captures() if m['id'] == mine['id'])))
assert mod.read_capture_meta() is None and not os.path.exists(mod.CAPTURE_META), 'only printer copies left: no Latest slice rather than one of them'
print('leftovers of earlier builds: stray G-code removed, the Latest slice put back to OrcaSlicer\'s: ok')
assert mod.FETCH_MAX_BYTES >= 1 << 30 and mod.IMPORT_MAX_BYTES >= 1 << 30, 'a day-long print (hundreds of MB) can be read from the printer and saved'

# ---- 5) a slice of another model with as many layers, never sent to this printer, is not taken for the job: the printer's file is
reset()
bracket = capture('Bracket_PLA_1h2m', gcode(40))
server['files']['/cache/Hook v2.3mf'] = (threemf({1: 40}), now - 10)
res = pick('Hook v2', '/data/Metadata/plate_1.gcode', 40)
assert res['found'] and res['stamp'] != 'k' + bracket['id'] and 'Hook v2.3mf#plate_1' in res['name'], res
n = len(Printer.opened)
res2 = pick('Hook v2', '/data/Metadata/plate_1.gcode', 40, task='later', have=res['stamp'])
assert res2['found'] and res2['stamp'] == res['stamp'] and len(Printer.opened) == n, 'the printer\'s copy is saved: no need to ask it again'
# the printer's file is not named like the job (its newest is the print) and the other slice is newer: what the look read is the print
reset()
bracket = capture('Bracket_PLA_1h2m', gcode(40))
newer = dict(bracket); newer['time'] = time.time() + 3600
json.dump({k: v for k, v in newer.items() if k not in ('path', 'mtime', 'size')}, open(os.path.join(mod.CAPTURE_DIR, bracket['id'] + '.json'), 'w'))
server['files']['/cache/Renamed by the cloud.3mf'] = (threemf({1: 40}), now - 10)
res = pick('Hook v3', '/data/Metadata/plate_1.gcode', 40)
assert res['found'] and res['stamp'] != 'k' + bracket['id'] and 'Renamed by the cloud.3mf#plate_1' in res['name'], res
# the printer has not written the job's file yet: the other slice stays for now, and the tab is asked to look again
reset()
bracket = capture('Bracket_PLA_1h2m', gcode(40))
res = pick('Hook v4', '/data/Metadata/plate_1.gcode', 40)
assert res['found'] and res['stamp'] == 'k' + bracket['id'] and res['recheck'] is True, res
# the same, but OrcaSlicer sent a print a moment ago: that is the job, as before (the printer is not asked)
reset()
bracket = capture('Bracket_PLA_1h2m', gcode(40))
page.on_lifecycle_event(orca.LifecycleEvent.PrintJobStarted, types.SimpleNamespace(name='Bracket', source='print_job', code=None, device_id=SERIAL, job_id='1', msg=''))
res = pick('Renamed in the send dialog', '/data/Metadata/plate_1.gcode', 40)
assert res['found'] and res['stamp'] == 'k' + bracket['id'] and not Printer.opened, (res, len(Printer.opened))
# and a slice that was sent to this printer before is not doubted either
mod._SENT_EVENTS.clear()
res = pick('Another name', '/data/Metadata/plate_1.gcode', 40, task='x')
assert res['found'] and res['stamp'] == 'k' + bracket['id'] and not Printer.opened, (res, len(Printer.opened))
print('a namesake by layer count only is checked against the printer\'s file; OrcaSlicer\'s own sends are not: ok')


def sent_mark(meta, t, job):
    m = {k: v for k, v in meta.items() if k not in ('path', 'mtime', 'size')}
    m['sent'] = [{'t': t, 'source': 'print_job', 'job': job, 'dev': SERIAL}]
    json.dump(m, open(os.path.join(mod.CAPTURE_DIR, meta['id'] + '.json'), 'w'))


# ---- 5b) the printer says when its print started: a slice OrcaSlicer sent to it hours before is not the print (it was the one before)
reset()
last = capture('Bracket_PLA_1h2m', gcode(40)); sent_mark(last, now - 4 * 3600, 'Bracket')
server['files']['/cache/Planter.3mf'] = (threemf({1: 40}), now - 60)
res = pick('Planter', '/data/Metadata/plate_1.gcode', 40, started=now - 90)
assert res['found'] and res['stamp'] != 'k' + last['id'] and 'Planter.3mf#plate_1' in res['name'], ('the last OrcaSlicer send is not taken for it', res)
# ... nor one of the same name: the same project, sliced and sent from Bambu Studio this time
reset()
last = capture('Planter_PLA_1h2m', gcode(40)); sent_mark(last, now - 4 * 3600, 'Planter')
server['files']['/cache/Planter.3mf'] = (threemf({1: 40}, 'bambu studio'), now - 60)
res = pick('Planter', '/data/Metadata/plate_1.gcode', 40, started=now - 90, task='bs')
assert res['found'] and res['stamp'] == 'k' + last['id'] and not Printer.opened, ('sent to this printer and named like the job: trusted (a clock that is off cannot undo it)', res)
# a slice sent to it just before the print started is the print, whatever its name; the printer is not asked
reset()
just = capture('Bracket_PLA_1h2m', gcode(40)); sent_mark(just, now - 300, 'Renamed in the dialog')
res = pick('Something else', '/data/Metadata/plate_1.gcode', 40, started=now - 200)
assert res['found'] and res['stamp'] == 'k' + just['id'] and not Printer.opened, (res, len(Printer.opened))
# ... nor when OrcaSlicer sent another slice to it then (a send the plugin could not tie to a slice: retie_sent decides)
reset()
older = capture('Bracket_PLA_1h2m', gcode(40)); other = capture('Lid_PLA', gcode(12)); sent_mark(other, now - 300, 'Lid')
res = pick('Lid', '/data/Metadata/plate_1.gcode', 40, started=now - 200, task='y')
assert res['found'] and res['stamp'] == 'k' + older['id'] and not Printer.opened, (res, len(Printer.opened))
assert mod.print_started('1764800000') == 1764800000 and mod.print_started('0') == 0 and mod.print_started(None) == 0 and mod.print_started(str(now + 9e6)) == 0
print('when the printer says when its print started, a slice OrcaSlicer sent before that is not taken for it: ok')

# ---- 6) background learning: a print recorded while the tab was closed, sent from Bambu Studio
reset()
orca_slice = capture('Hook_PLA', gcode(26))
meta = dict(orca_slice); meta['sent'] = [{'t': now - 300, 'source': 'print_job', 'job': 'Hook', 'dev': SERIAL}]
json.dump({k: v for k, v in meta.items() if k not in ('path', 'mtime', 'size')}, open(os.path.join(mod.CAPTURE_DIR, meta['id'] + '.json'), 'w'))
server['files']['/cache/Planter.3mf'] = (threemf({1: 26}), now - 100)
printers, _ = mod.printers_of(page.config_dict().get(mod.LIVE_KEY))
pid = printers[0]['id']
recdir = os.path.join(mod.REC_DIR, pid); os.makedirs(recdir, exist_ok=True)
rec = {'v': 1, 'id': '1', 'printer': pid, 'name': 'A1', 'serial': SERIAL, 'start': now - 200, 'last': now - 10, 'end': now - 10, 'state': 'finished',
       'job': 'Planter', 'file': '/data/Metadata/plate_1.gcode', 'task': '', 'total': 26, 'rows': 60, 'fg_rows': 0, 'bytes': 100,
       'cid': None, 'why': '', 'probe': {'pct': 10, 'remain': 20, 'speed': 1.0, 'at': now - 150}}
json.dump(rec, open(os.path.join(recdir, '1.json'), 'w')); open(os.path.join(recdir, '1.rec'), 'w').write('{}\n' * 60)
cid, why = mod.match_recording(SERIAL, 'Planter', 26, 10, 20, 1.0, now - 200)
assert cid == orca_slice['id'], 'saved slices only: the slice sent before it (the printer\'s copy is not known yet)'
drain(); page.rec_next()
item = wait_for(posts, lambda m: m.get('cmd') in ('rec_item', 'rec_none'))
assert item['cmd'] == 'rec_item' and item['cid'] == orca_slice['id'], item       # (a recording already tied keeps its slice)
rec['id'] = '2'; json.dump(rec, open(os.path.join(recdir, '2.json'), 'w')); open(os.path.join(recdir, '2.rec'), 'w').write('{}\n' * 60)
os.remove(os.path.join(recdir, '1.json'))
os.remove(os.path.join(mod.CAPTURE_DIR, meta['id'] + '.json'))               # the OrcaSlicer slice is gone: nothing saved fits it
drain(); page.rec_next()
item = wait_for(posts, lambda m: m.get('cmd') in ('rec_item', 'rec_none'))
copy = [m for m in mod.list_captures() if str(m.get('from_file', '')).startswith('printer:/cache/Planter.3mf')]
assert item['cmd'] == 'rec_item' and copy and item['cid'] == copy[0]['id'], (item, mod._IMPORT_LOG[-3:])
json.dump({k: v for k, v in meta.items() if k not in ('path', 'mtime', 'size')}, open(os.path.join(mod.CAPTURE_DIR, meta['id'] + '.json'), 'w'))
assert any(m['id'] == orca_slice['id'] for m in mod.list_captures())
cid, why = mod.match_recording(SERIAL, 'Planter', 26, 10, 20, 1.0, now - 200)
assert cid == copy[0]['id'], 'the printer\'s own copy wins over a slice sent before it'
# another read from the printer is running: the recording waits (it is not dropped)
rec['id'] = '3'; rec['job'] = 'Elsewhere'; rec['total'] = 77; json.dump(rec, open(os.path.join(recdir, '3.json'), 'w')); open(os.path.join(recdir, '3.rec'), 'w').write('{}\n' * 60)
os.remove(os.path.join(recdir, '2.json'))
real = mod.fetch_from_printer
mod.fetch_from_printer = lambda *a, **k: (mod._FETCH_LAST.update(what='busy'), [])[1]
drain(); page.rec_next()
item = wait_for(posts, lambda m: m.get('cmd') in ('rec_item', 'rec_none'))
mod.fetch_from_printer = real
assert item['cmd'] == 'rec_none' and item.get('waiting') and os.path.exists(os.path.join(recdir, '3.json')), item
print('background learning reads the printer\'s copy of a print OrcaSlicer never had; a busy printer read leaves it waiting: ok')

# ---- 7) the report: where the print came from and how the last look on the printer went, never the address or the code
reset()
pick('Nope', '/data/Metadata/plate_1.gcode', 5, origin='cloud')
text = mod.report_text(page)
assert 'the printer calls it a cloud print' in text and '-- the last look on the printer for a print\'s file' in text and 'missing' in text, text[-3000:]
assert HOST not in text and CODE not in text
feed = mod.LiveFeed({'host': HOST, 'serial': SERIAL, 'code': CODE}, lambda m: None)
feed.report = {'gcode_state': 'RUNNING', 'print_type': 'cloud', 'subtask_name': 'Cube', 'gcode_file': '/data/Metadata/plate_1.gcode'}
assert feed.status()['origin'] == 'cloud' and feed.status()['started'] == 0
feed.report['gcode_start_time'] = '1764800000'
assert feed.status()['started'] == 1764800000
print('the report says where the print came from and what the printer had: ok')

shutil.rmtree(work, ignore_errors=True)
print('prints sent from Bambu Studio: all ok')
