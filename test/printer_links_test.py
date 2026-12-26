"""A printer that takes a connection and never answers (an A1 with its few places taken: Matt, 26 Dec, two OrcaSlicer windows held all
four of the A1's, and the A1 window's Live had none). The plugin closes such a connection at once, plain or TLS, so that it does not hold
one of the printer's places; and Live's badge says whose the connections open to the printer from this computer are, counted with lsof
(not counting Live's own, which is closed by then). No browser needed. Run after `python3 build.py`."""
import sys, os, socket, ssl, subprocess, tempfile, shutil, threading, time, importlib.util
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, 'mock')); sys.path.insert(0, here)
import orca

DIST = os.environ.get('PLAYBACK_DIST', 'orca_playback.py')
work = tempfile.mkdtemp(prefix='orca_links_')
plugdir = os.path.join(work, 'orca_plugins', 'p'); os.makedirs(plugdir)
shutil.copy(os.path.join(here, '..', 'dist', DIST), plugdir)
spec = importlib.util.spec_from_file_location('t_links', os.path.join(plugdir, DIST))
P = importlib.util.module_from_spec(spec); spec.loader.exec_module(P)
ME = os.getpid()


class Silent:
    """Takes connections and never says a word: the printer with no place left. With a certificate, it does the TLS handshake first
    (as the printer does) and is silent after it. `closed` counts the connections the other side closed."""
    def __init__(self, cert=None):
        self.srv = socket.socket(); self.srv.bind(('127.0.0.1', 0)); self.srv.listen(8); self.srv.settimeout(0.2)
        self.port = self.srv.getsockname()[1]
        self.ctx = None
        if cert:
            self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); self.ctx.load_cert_chain(*cert)
        self.accepted, self.closed, self.stop = 0, 0, False
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while not self.stop:
            try:
                c, _ = self.srv.accept()
            except socket.timeout:
                continue
            self.accepted += 1
            threading.Thread(target=self.hold, args=(c,), daemon=True).start()

    def hold(self, c):
        try:
            if self.ctx:
                c.settimeout(5); c = self.ctx.wrap_socket(c, server_side=True)
            c.settimeout(0.2)
            while not self.stop:
                try:
                    if not c.recv(65536):
                        break
                except socket.timeout:
                    continue
        except (OSError, ssl.SSLError):
            pass
        self.closed += 1


def wait(pred, timeout=5.0, what=''):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v: return v
        time.sleep(0.05)
    raise AssertionError('timed out: ' + what)


# ---- a connection the printer took and never answered is closed at once (plain)
s1 = Silent()
m = P.MiniMqtt('127.0.0.1', s1.port, 'bblp', 'x', 'test', tls=False)
try:
    m.connect(0.5); raise AssertionError('connected to a silent printer')
except P.MqttError as exc:
    assert 'did not answer' in str(exc), exc
assert m.sock is None, m.sock                         # (m is kept: nothing but the plugin itself can have closed it)
wait(lambda: s1.closed == 1, what='the unanswered plain connection closed (%d of %d)' % (s1.closed, s1.accepted))
print('an unanswered connection is closed at once: ok')

# ---- and over TLS, as the printer talks: the handshake done, then nothing
certdir = tempfile.mkdtemp(prefix='orca_links_cert_')
key, crt = os.path.join(certdir, 'k.pem'), os.path.join(certdir, 'c.pem')
subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', crt, '-days', '1', '-subj', '/CN=printer'],
               check=True, capture_output=True)
s2 = Silent(cert=(crt, key))
m2 = P.MiniMqtt('127.0.0.1', s2.port, 'bblp', 'x', 'test', tls=True)
try:
    m2.connect(0.8); raise AssertionError('connected to a silent printer')
except P.MqttError as exc:
    assert 'did not answer' in str(exc), exc
assert m2.sock is None
wait(lambda: s2.closed == 1, what='the unanswered TLS connection closed (%d of %d)' % (s2.closed, s2.accepted))
print('an unanswered TLS connection is closed at once: ok')

# ---- reading what lsof and PowerShell say
lsof_out = '\n'.join(['p26740', 'cOrcaSlicer', 'f8', 'n10.0.0.128:62173->10.0.0.5:8883', 'f26', 'n10.0.0.128:62183->10.0.0.5:8883',
                      'p33519', 'cOrcaSlicer', 'f25', 'n10.0.0.128:62172->10.0.0.5:8883', 'f30', 'n10.0.0.5:8883->10.0.0.9:5000',
                      'p400', 'cBambuStudio', 'f3', 'n10.0.0.128:50000->10.0.0.5:8883', ''])
links = P.parse_lsof_links(lsof_out, 8883)
assert links == [(26740, 'OrcaSlicer'), (26740, 'OrcaSlicer'), (33519, 'OrcaSlicer'), (400, 'BambuStudio')], links
assert P.parse_ps_links('26740 orca-slicer\r\n26740 orca-slicer\r\n  33519 orca-slicer\r\n\r\nWARNING: x\r\n') == \
    [(26740, 'orca-slicer'), (26740, 'orca-slicer'), (33519, 'orca-slicer')]
assert P.parse_lsof_links('') == [] and P.parse_ps_links('') == []
t = P.links_text(links, 'A1', me=33519)
assert t.startswith('From this computer, 4 connections to A1 are open: 1 in this OrcaSlicer window (OrcaSlicer\'s own, not Live\'s), '
                    '2 in another OrcaSlicer window, 1 in Bambu Studio. An A1 or P1 answers only about 4 at once'), t
assert P.links_text([(9, 'OrcaSlicer')], 'X2D', me=9).startswith('From this computer, 1 connection to X2D is open: 1 in this OrcaSlicer window'), P.links_text([(9, 'OrcaSlicer')], 'X2D', me=9)
assert P.links_text([], 'A1') == '' and P.links_text(None, 'A1') == ''
assert P.printer_links('10.0.0.5; rm -rf x') is None, 'not an address: nothing is run'
print('what lsof and PowerShell say, in words: ok')

if os.name != 'nt':
    # ---- counted for real: two connections from here to the "printer" (its own ends of them are not counted)
    s3 = Silent()
    held = [socket.create_connection(('127.0.0.1', s3.port)) for _ in range(2)]
    wait(lambda: s3.accepted == 2)
    got = P.printer_links('127.0.0.1', s3.port)
    assert got is not None and sorted(p for p, _ in got) == [ME, ME], got

    # ---- Live, against it: the badge's reason says whose they are, and Live's own unanswered connection is not one of them
    RealMqtt = P.MiniMqtt
    class Quick(RealMqtt):
        def connect(self, timeout=10.0):
            return RealMqtt.connect(self, 0.5)
    P.MiniMqtt = Quick
    posts = []
    feed = P.LiveFeed({'host': '127.0.0.1', 'serial': '03900A000000001', 'code': 'x', 'name': 'A1'}, posts.append, tls=False, port=s3.port)
    feed.RETRY_START = 0.2
    feed.start()
    off = wait(lambda: next((p for p in posts if p.get('link') == 'offline'), None), what='offline')
    feed.stop_event.set(); feed.join(3)
    P.MiniMqtt = RealMqtt
    assert off['detail'] == 'the printer did not answer', off
    assert off.get('crowd', '').startswith('From this computer, 2 connections to A1 are open: 2 in this OrcaSlicer window'), off
    assert s3.accepted >= 3, s3.accepted
    print('Live that gets no answer says whose the printer\'s connections are (not its own): ok')
    for c in held: c.close()
    s3.stop = True

s1.stop = s2.stop = True
shutil.rmtree(work, ignore_errors=True); shutil.rmtree(certdir, ignore_errors=True)
print('printer_links_test: all ok')
