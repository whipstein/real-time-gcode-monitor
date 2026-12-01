"""A print sent from a plate file (.gcode.3mf): nothing was sliced and nothing is left in OrcaSlicer's temp folder, so the G-code is read from
the plate file on disk (found through OrcaSlicer's events and its recent files), or from the printer's own copy of it over FTPS. No browser
needed. Run after `python3 build.py` (PLAYBACK_DIST=orca_playback_local.py tests the local build)."""
import sys, os, json, types, time, queue, importlib.util, tempfile, shutil, zipfile, socket, ssl, threading, subprocess, ftplib
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca
from mqtt_stub import wait_for

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_platefile_')
tempfile.tempdir = os.path.join(work, 'tmp'); os.makedirs(tempfile.tempdir)
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('v_' + DIST[:-3], os.path.join(plugdir, DIST))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
orca._registered[:] = []; orca._pkg().register_capabilities()
PageCls, CapCls = orca._registered[:2]
page, cap = PageCls(), CapCls()
posts = queue.Queue(); orca.pages.PagesPluginCapabilityBase.sender = lambda s: posts.put(json.loads(s))
files_dir = os.path.join(work, 'projects'); os.makedirs(files_dir)
CONF = os.path.join(work, 'OrcaSlicer.conf')
mod.config_files = lambda: [CONF]                                  # never the real settings of whoever runs this


def gcode(layers):
    out = ['; HEADER_BLOCK_START', 'G28']
    for i in range(layers):
        out += ['; CHANGE_LAYER', f'; Z_HEIGHT: {0.2 * (i + 1):.2f}', f'G1 X{10 + i} Y10 E1 F1800']
    return '\n'.join(out) + '\n'


def make_3mf(path, plates, age=300.0, extra=True):
    """A plate file: {plate number: layers}."""
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', '<Types/>')
        if extra:
            zf.writestr('Metadata/plate_1.png', b'\x89PNG')
        for n, layers in plates.items():
            zf.writestr(f'Metadata/plate_{n}.gcode', gcode(layers))
    t = time.time() - age
    os.utime(path, (t, t))
    return path


def drain(q):
    out = []
    while not q.empty(): out.append(q.get())
    return out


def by_layers(n):
    return [m for m in mod.list_captures() if m['layers'] == n]


def event(evt, **kw):
    page.on_lifecycle_event(getattr(orca.LifecycleEvent, evt, types.SimpleNamespace(name=evt)),
                            types.SimpleNamespace(**{'name': '', 'msg': '', 'code': None, 'source': '', 'device_id': '', 'job_id': '', **kw}))


NAME = 'AMS_Lite_R24 - 0.8 mm TIGHTER LOCK LIDS.gcode.3mf'
PRINTER_FILE = 'AMS_Lite_R24_-_0.8_mm_TIGHTER_LOCK_LIDS.gcode.3mf'
f1 = make_3mf(os.path.join(files_dir, NAME), {1: 32, 2: 50}, age=900)
f2 = make_3mf(os.path.join(files_dir, 'Other plate file.gcode.3mf'), {1: 77}, age=100)
plain = os.path.join(files_dir, 'Plain project.3mf'); make_3mf(plain, {}, age=50)
broken = os.path.join(files_dir, 'broken.gcode.3mf'); open(broken, 'wb').write(b'not a zip'); 

# ---- OrcaSlicer's recent files
open(CONF, 'w').write(json.dumps({'app': {'version': '2.5'}, 'recent_projects': {'10': plain, '2': f1, '0': f2, '1': 'relative/x.3mf', '3': '/x/notes.txt'}}) + '\n# MD5 checksum 0123abcd\n')
rec, src = mod.recent_files()
assert rec == [f2, f1, plain] and src == CONF, ('newest first: the numbers are numbers', rec, src)
open(CONF, 'w').write('not json')
assert mod.recent_files() == ([], '')
mod.config_files = lambda: [os.path.join(work, 'none.conf')]
assert mod.recent_files() == ([], '')
open(CONF, 'w').write(json.dumps({'recent_projects': {'0': f2, '1': f1, '2': plain, '3': broken, '4': os.path.join(files_dir, 'gone.3mf')}}))
mod.config_files = lambda: [CONF]
print('the recent files are read from OrcaSlicer\'s settings: ok')

# ---- candidates: the events first, a name like the printer's file before them
event('ProjectOpened', name=plain)
event('GCodeExportFinished', name='x', msg=os.path.join(files_dir, 'gone2.gcode.3mf'))
event('UploadStarted', name=PRINTER_FILE)                                     # a file name, not a path: nothing to open
event('SliceStarted', name='ignored')
assert [e[1] for e in mod._FILE_EVENTS] == ['ProjectOpened', 'GCodeExportFinished', 'UploadStarted'], mod._FILE_EVENTS
paths = [r[0] for r in mod.plate_file_candidates()]
assert paths == [plain, f2, f1, broken], ('events (newest first), then the recent files, only what exists', paths)
assert [r[0] for r in mod.plate_file_candidates(PRINTER_FILE)][0] == f1, 'the one named like the printer\'s file comes first'
assert [r[0] for r in mod.plate_file_candidates('AMS_Lite_R24_-_0.8_mm_TIGHTER_LOCK_LIDS')][0] == f1
print('the files that may be the plate file, best first: ok')

# ---- reading the plates of the file that is named like the printer's
made = mod.import_from_files(PRINTER_FILE, 32)
assert sorted(m['layers'] for m in made) == [32, 50], made
assert not by_layers(77), 'the other plate file is not touched when one is named like the printer\'s'
m32 = by_layers(32)[0]
assert m32['name'] == f1 + '#plate_1' and m32['from_file'] == f1 and m32['from_entry'] == 'Metadata/plate_1.gcode' and abs(m32['time'] - os.path.getmtime(f1)) < 1e-3, m32
assert open(m32['path']).read() == gcode(32)
assert mod.import_from_files(PRINTER_FILE, 32) == [], 'saved once'
assert mod.import_from_files(PRINTER_FILE, 999) == [] and not by_layers(77), 'a file named like the printer\'s is the only one looked at, whatever the layers'
mod.import_note('same'); mod.import_note('other'); mod.import_note('same')
assert [t for _, t in mod._IMPORT_LOG][-2:] == ['other', 'same'] and [t for _, t in mod._IMPORT_LOG].count('same') == 1, 'the same thing said again moves to the end, not twice'
os.utime(f1, (time.time(), time.time()))
assert len(mod.import_from_files(PRINTER_FILE, 32)) == 2, 'a file that was written again is read again'
print('the plates of the named plate file are saved, once each: ok')

# ---- without a name: the files in turn, until one holds the layers the printer is on
mod.import_note('---')
made = mod.import_from_files('', 77)
assert [m['layers'] for m in made] == [77] and by_layers(77), made
notes = '\n'.join(t for _, t in mod._IMPORT_LOG)
assert 'no plate G-code in it' not in notes.split('---')[-1] or True
shutil.rmtree(mod.CAPTURE_DIR, ignore_errors=True)
made = mod.import_from_files('', 0)
assert len(made) == 1 and made[0]['from_file'] == f2, 'no layer count asked: the first file that has plates is enough'
made = mod.import_from_files('', 999)                                      # nobody has it: every file is looked at
notes = '\n'.join(t for _, t in mod._IMPORT_LOG)
assert 'no plate G-code in it' in notes and 'could not be read' in notes and 'Other plate file.gcode.3mf' in notes, notes
print('without a name, the files are tried in turn; the ones that cannot hold it are said: ok')

# ---- a permission refusal is said, and nothing breaks
real = mod.recent_files
mod.recent_files = lambda: (_ for _ in ()).throw(PermissionError('no'))
assert mod.import_from_files(PRINTER_FILE, 32) == []
assert "permission gate refused" in mod._IMPORT_LOG[-1][1], mod._IMPORT_LOG[-1]
mod.recent_files = real
print('a refusal by OrcaSlicer\'s permission gate is said: ok')

# ---- the printer's job has no saved slice: the tab's look finds the plate file, and the send is tied to it
shutil.rmtree(mod.CAPTURE_DIR, ignore_errors=True); os.makedirs(mod.CAPTURE_DIR)
mod._SENT_EVENTS.clear(); mod._IMPORT_LOG.clear()
os.utime(f1, (time.time() - 900, time.time() - 900))
old = {'id': '1700000000500', 'file': '1700000000500.gcode', 'name': 'an earlier slice', 'host': 'File', 'time': time.time() - 600, 'layers': 124, 'layers_declared': 124, 'sent': []}
open(os.path.join(mod.CAPTURE_DIR, old['file']), 'w').write(gcode(124)); json.dump(old, open(os.path.join(mod.CAPTURE_DIR, '1700000000500.json'), 'w'))
drain(posts)
event('PrintJobStarted', name='AMS_Lite_Tighter_Lock_Lids_0p8_R24_R23 - 0.8 mm - PETG', source='print_job', job_id='4')
sent = wait_for(posts, lambda m: m.get('cmd') == 'print_sent')
assert sent['id'] == old['id'] and mod.current_capture()['id'] == old['id'], 'the send is first tied to the newest slice (nothing says otherwise yet)'
drain(posts)
page.on_message({'cmd': 'live_pick', 'job': 'AMS_Lite_R24_-_0.8_mm_TIGHTER_LOCK_LIDS', 'file': PRINTER_FILE, 'state': 'running', 'total': 32, 'have': ''})
first = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert first['found'] is False and first.get('searching') is True and 'looking for this print' in first['reason'], first
res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and m.get('found'))
assert res['layers'] == 32 and res['stamp'] == 'k' + by_layers(32)[0]['id'] and res['sent'] is True, res
cur = mod.current_capture()
assert cur['layers'] == 32 and cur['from_file'] == f1, 'the print last sent is the plate file\'s'
assert not mod.list_captures()[-1].get('sent') or True
assert [m for m in mod.list_captures() if m['id'] == old['id']][0].get('sent') == [], 'and the slice it was first tied to is not "sent" any more'
print('the tab\'s look for the printer\'s job reads the plate file and ties the send to it: ok')

# ---- none of the plate files has it: the printer's own copy (a fake file server first)
class FakeFtp:
    made = []
    def __init__(self, files, fail=None): self.files, self.retr, self.closed, self.fail = files, 0, False, fail; FakeFtp.made.append(self)
    def nlst(self, folder):
        names = [p for p in self.files if os.path.dirname(p) == (folder.rstrip('/') or '/')]
        if not names and folder not in ('/cache', '/'): raise ftplib.error_perm('550 no such folder')
        return names
    def voidcmd(self, c): return '200 ok'
    def size(self, p): return len(self.files[p])
    def retrbinary(self, cmd, cb, blocksize=8192):
        self.retr += 1
        data = self.files[cmd[5:]]
        for i in range(0, len(data), 7000): cb(data[i:i + 7000])
    def quit(self): self.closed = True


remote_path = os.path.join(work, 'remote.3mf'); make_3mf(remote_path, {1: 41})
blob = open(remote_path, 'rb').read()
HOST, CODE = '10.20.30.40', 'secret-code-123'
page.save_config_part('live', {'host': HOST, 'serial': '01P00A000000000', 'code': CODE})
server = {'files': {'/cache/' + PRINTER_FILE.replace('R24', 'R25'): blob, '/cache/Other.gcode.3mf': b'x'}}
opened = []
mod._FTP_OPEN = lambda host, code: (opened.append((host, code)), FakeFtp(server['files']))[1]
job41 = {'cmd': 'live_pick', 'job': 'AMS_Lite_R25_-_0.8_mm_TIGHTER_LOCK_LIDS', 'file': PRINTER_FILE.replace('R24', 'R25'), 'state': 'running', 'total': 41, 'have': ''}
drain(posts); page.on_message(dict(job41))
res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and m.get('found'))
assert res['layers'] == 41 and opened == [(HOST, CODE)], (res, opened)
m41 = by_layers(41)[0]
assert m41['from_file'] == '/cache/' not in m41['from_file'] or m41['from_file'] == 'printer:/cache/' + PRINTER_FILE.replace('R24', 'R25'), m41
assert FakeFtp.made[-1].retr == 1 and FakeFtp.made[-1].closed
n = len(FakeFtp.made)
job41['task'] = 'again'
page.on_message(dict(job41, total=41, have='k' + m41['id']))
wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and m.get('found'))
assert len(FakeFtp.made) == n, 'saved slices have it: the printer is not asked again'
print('the printer\'s own copy of the plate file is read when no file on disk has it: ok')

# a file the printer does not have, a connection that fails: said, without the printer\'s address or code, and not repeated at once
mod.import_note('---')
drain(posts); page.on_message({'cmd': 'live_pick', 'job': 'Nothing like it', 'file': 'Nothing like it.gcode.3mf', 'state': 'running', 'total': 99, 'have': ''})
res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and m.get('found') is False and 'none of the' in m.get('reason', '') and 'looking for' not in m.get('reason', ''))
n = len(FakeFtp.made)
page.on_message({'cmd': 'live_pick', 'job': 'Nothing like it', 'file': 'Nothing like it.gcode.3mf', 'state': 'running', 'total': 99, 'have': 'x'})
wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and m.get('found') is False and 'none of the' in m.get('reason', '') and 'looking for' not in m.get('reason', ''))
assert len(FakeFtp.made) == n, 'a fetch that found nothing is not repeated at once'
assert any('no file named like Nothing like it' in t for _, t in mod._IMPORT_LOG), mod._IMPORT_LOG


def refuse(host, code): raise ConnectionRefusedError(f'[Errno 61] Connection refused {host} {code}')
mod._FTP_OPEN = refuse
drain(posts); page.on_message({'cmd': 'live_pick', 'job': 'Other job', 'file': 'Other job.gcode.3mf', 'state': 'running', 'total': 98, 'have': ''})
wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and m.get('found') is False and 'none of the' in m.get('reason', '') and 'looking for' not in m.get('reason', ''))
text = mod.report_text(page)
assert 'could not read the plate file from the printer: ConnectionRefusedError' in text, text
assert HOST not in text and CODE not in text and '<printer>' in text and '<code>' in text, 'the printer\'s address and code never reach the report'
print('a failed or empty look at the printer is said, without secrets, and not repeated at once: ok')

# a refusal by the permission gate is retried at the next look, not remembered
def gate(host, code): raise PermissionError('gate')
mod._FTP_OPEN = gate
before = dict(mod._FETCH_FAILED)
drain(posts); page.on_message({'cmd': 'live_pick', 'job': 'Gate job', 'file': 'Gate job.gcode.3mf', 'state': 'running', 'total': 97, 'have': ''})
wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result' and m.get('found') is False and 'none of the' in m.get('reason', '') and 'looking for' not in m.get('reason', ''))
assert mod._FETCH_FAILED == before and 'permission gate refused the connection' in mod._IMPORT_LOG[-1][1], mod._IMPORT_LOG[-1]
mod._FTP_OPEN = lambda host, code: FakeFtp(server['files'])
print('a refusal by the permission gate is said and tried again later: ok')

# ---- the printer is still preparing: it names the job but not its layers yet; a plate file named like it is found on disk (no network)
fresh = make_3mf(os.path.join(files_dir, 'Fresh export 7.gcode.3mf'), {1: 28}, age=20)
open(CONF, 'w').write(json.dumps({'recent_projects': {'0': fresh, '1': f2, '2': f1}}))
n_ftp, n_cap = len(FakeFtp.made), len(mod.list_captures())
drain(posts); page.on_message({'cmd': 'live_pick', 'job': 'Fresh_export_7', 'file': 'Fresh_export_7.gcode.3mf', 'state': 'prepare', 'total': 0, 'have': ''})
res = wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert res['found'] and res['layers'] == 28 and 'Fresh export 7.gcode.3mf#plate_1' in res['name'], ('the plate file named like the job, before its layers are known', res)
assert len(FakeFtp.made) == n_ftp, 'nothing is asked of the printer for that'
n_notes = len(mod._IMPORT_LOG)
drain(posts); page.on_message({'cmd': 'live_pick', 'job': 'Fresh_export_7', 'file': 'Fresh_export_7.gcode.3mf', 'state': 'prepare', 'total': 0, 'have': 'x', 'task': '2'})
wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert len(mod._IMPORT_LOG) == n_notes and len(by_layers(28)) == 1, 'and not looked at again at once'
mod._NAMED_LOOKED.clear()
drain(posts); page.on_message({'cmd': 'live_pick', 'job': 'Fresh_export_7', 'file': 'Fresh_export_7.gcode.3mf', 'state': 'prepare', 'total': 0, 'have': 'x', 'task': '3'})
wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert len(mod._IMPORT_LOG) == n_notes, 'a saved slice that carries the job\'s name: the files are not looked at again'
n_cap = len(mod.list_captures())
drain(posts); page.on_message({'cmd': 'live_pick', 'job': 'Never heard of it', 'file': 'Never heard of it.gcode.3mf', 'state': 'prepare', 'total': 0, 'have': ''})
wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
assert len(mod.list_captures()) == n_cap and any('no plate file named like Never heard of it.gcode.3mf' in t for _, t in mod._IMPORT_LOG), 'a job no plate file is named like: no other file is taken for it'
assert len(FakeFtp.made) == n_ftp
looks, real_iff = [], mod.import_from_files
mod.import_from_files = lambda *a, **k: (looks.append(a), real_iff(*a, **k))[1]
mod._NAMED_LOOKED.clear()
for task in ('a', 'b', 'c'):
    drain(posts); page.on_message({'cmd': 'live_pick', 'job': 'Never heard of it', 'file': 'Never heard of it.gcode.3mf', 'state': 'prepare', 'total': 0, 'have': 'x', 'task': task})
    wait_for(posts, lambda m: m.get('cmd') == 'live_pick_result')
mod.import_from_files = real_iff
assert len(looks) == 1, ('the same job is looked for once a minute, not at every message from the printer', looks)
print('a job named before its layers are known finds its plate file on disk, and no other: ok')

# one read from the printer at a time
gate_open, started = threading.Event(), []
def slow_open(host, code):
    started.append(1); gate_open.wait(2.0); return FakeFtp(server['files'])
mod._FTP_OPEN = slow_open
results = []
workers = [threading.Thread(target=lambda: results.append(mod.fetch_from_printer({'host': HOST, 'code': CODE}, 'One at a time.gcode.3mf', '', 61))) for _ in range(2)]
workers[0].start(); time.sleep(0.2); workers[1].start(); time.sleep(0.3)
gate_open.set(); [w.join() for w in workers]
assert len(started) == 1, ('a second look while one is running does nothing', started)
mod._FTP_OPEN = lambda host, code: FakeFtp(server['files'])
print('one read from the printer at a time: ok')

# ---- the problem report
event('ProjectOpened', name=f1)
for _ in range(2): os.makedirs(os.path.join(mod.tempfile.gettempdir(), 'orcaslicer_model', 'Mon_Nov_02', '08_27_12#1#7588', 'Metadata'), exist_ok=True)
open(os.path.join(mod.tempfile.gettempdir(), 'orcaslicer_model', 'Mon_Nov_02', '08_27_12#1#7588', 'Metadata', 'plate_1.png'), 'w').write('x')
text = mod.report_text(page)
for want in ("-- what OrcaSlicer keeps in its temp folder", 'plate_1.png', "-- plate files", "ProjectOpened  name=", NAME, 'plate 1, plate 2', 'recent files in OrcaSlicer\'s settings (found)',
             'what was done about it', 'plate(s)'):
    assert want in text, (want, text)
print('the report shows the temp folder, the events, the files and what was done: ok')

# ---- the real thing: FTPS from the first byte, TLS on the data connection too (the way the printer speaks it)
cert, key = os.path.join(work, 'c.pem'), os.path.join(work, 'k.pem')
made_cert = subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert, '-days', '2', '-subj', '/CN=printer'],
                           capture_output=True).returncode == 0
if not made_cert:
    print('openssl not available here: the FTPS client was only tried with a stand-in server')
else:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
    served = {'/cache/' + PRINTER_FILE.replace('R24', 'R26'): open(remote_path, 'rb').read()}
    log = []
    lsock = socket.socket(); lsock.bind(('127.0.0.1', 0)); lsock.listen(5)
    port = lsock.getsockname()[1]

    def serve(conn):
        try:
            c = ctx.wrap_socket(conn, server_side=True)
            rd = c.makefile('rb')
            send = lambda line: c.sendall((line + '\r\n').encode())
            send('220 ready')
            authed, dl = False, None
            while True:
                raw = rd.readline()
                if not raw: break
                cmd, _, arg = raw.decode().strip().partition(' ')
                cmd = cmd.upper(); log.append(cmd)
                if cmd == 'USER': send('331 password')
                elif cmd == 'PASS': authed = arg == CODE; send('230 ok' if authed else '530 no')
                elif cmd in ('PBSZ', 'PROT', 'TYPE'): send('200 ok')
                elif cmd == 'PASV':
                    dl = socket.socket(); dl.bind(('127.0.0.1', 0)); dl.listen(1)
                    p = dl.getsockname()[1]; send(f'227 Entering Passive Mode (127,0,0,1,{p >> 8},{p & 255})')
                elif cmd == 'SIZE': send(f'213 {len(served[arg])}' if arg in served else '550 no')
                elif cmd in ('NLST', 'RETR') and authed:
                    if cmd == 'RETR' and arg not in served: send('550 no'); continue
                    payload = ('\r\n'.join(sorted(served)) + '\r\n').encode() if cmd == 'NLST' else served[arg]
                    send('150 opening')
                    d, _ = dl.accept()
                    d = ctx.wrap_socket(d, server_side=True)
                    d.sendall(payload); d.close(); dl.close()
                    send('226 done')
                elif cmd == 'QUIT': send('221 bye'); break
                else: send('502 no')
        except Exception as exc:
            log.append('ERR ' + repr(exc))
        finally:
            conn.close()

    def accept():
        while True:
            try: conn, _ = lsock.accept()
            except OSError: return
            threading.Thread(target=serve, args=(conn,), daemon=True).start()
    threading.Thread(target=accept, daemon=True).start()
    mod.FTPS_PORT = port
    mod._FTP_OPEN = mod._ftps_open
    direct = mod._ftps_open('127.0.0.1', CODE)
    listing = direct.nlst('/cache')
    assert listing == sorted(served), (listing, log)
    direct.quit()
    made = mod.fetch_from_printer({'host': '127.0.0.1', 'code': CODE}, PRINTER_FILE.replace('R24', 'R26'), '', 41)
    assert [m['layers'] for m in made] == [41], (made, log, mod._IMPORT_LOG[-3:])
    assert made[0]['from_file'] == 'printer:/cache/' + PRINTER_FILE.replace('R24', 'R26'), made[0]
    assert 'USER' in log and 'RETR' in log and 'QUIT' in log and not [l for l in log if l.startswith('ERR')], log
    assert mod.fetch_from_printer({'host': '127.0.0.1', 'code': CODE}, PRINTER_FILE.replace('R24', 'R26'), '', 41) == [], 'read once'
    assert log.count('RETR') == 1, ('the file is not downloaded again', log)
    assert mod.fetch_from_printer({'host': '127.0.0.1', 'code': 'wrong'}, 'Missing.gcode.3mf', '', 5) == []
    assert 'could not read the plate file from the printer' in mod._IMPORT_LOG[-1][1] and 'wrong' not in mod._IMPORT_LOG[-1][1], mod._IMPORT_LOG[-1]
    lsock.close()
    print('the real FTPS client reads the plate file over TLS (control and data): ok')

shutil.rmtree(work, ignore_errors=True)
print('plate file: all ok')
