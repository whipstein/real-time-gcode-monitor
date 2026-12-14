"""A small H.264 clip (made with ffmpeg when the test runs) and a camera that serves it the way X1/H2/P2/X2 printers do: RTSP with RTP
interleaved on the same connection (used by rtsp_camera_test.py and camera_video_page_test.py)."""
import base64, hashlib, os, re, socket, ssl, struct, subprocess, tempfile, threading, time

W, H = 320, 240


def clip(frames=30, gop=10):
    """[(is_key, [nal, ...])] of each picture of a W x H test clip, a key picture every `gop`."""
    path = os.path.join(tempfile.mkdtemp(prefix='h264_'), 'clip.h264')
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc=size={W}x{H}:rate=30', '-frames:v', str(frames), '-c:v', 'libx264',
                    '-profile:v', 'baseline', '-pix_fmt', 'yuv420p', '-g', str(gop), '-keyint_min', str(gop), '-sc_threshold', '0', '-bf', '0',
                    '-x264-params', 'aud=1:repeat-headers=1', '-f', 'h264', path], check=True)
    data = open(path, 'rb').read()
    nals = [n for n in re.split(b'\x00\x00\x00\x01|\x00\x00\x01', data) if n]
    aus, cur = [], []
    for n in nals:
        if n[0] & 0x1F == 9:                       # access unit delimiter: a new picture
            if cur: aus.append(cur)
            cur = []
            continue
        cur.append(n.rstrip(b'\x00') if n[0] & 0x1F not in (1, 5) else n)
    if cur: aus.append(cur)
    return [(any(n[0] & 0x1F == 5 for n in au), au) for au in aus]


def packets(aus, mtu=600, stap=True, ssrc=0x1234, seq0=1000, ext_every=0):
    """RTP packets (bytes) for the pictures: big NAL units in FU-A pieces, small ones together in STAP-A (or alone)."""
    out, seq = [], seq0
    for i, (_, au) in enumerate(aus):
        ts = 1000 + i * 3000
        payloads = []
        small = []
        for n in au:
            if len(n) + 2 <= mtu and stap and n[0] & 0x1F in (7, 8):
                small.append(n); continue
            if small:
                payloads.append(bytes([0x18]) + b''.join(struct.pack('>H', len(x)) + x for x in small)); small = []
            if len(n) <= mtu:
                payloads.append(n)
            else:
                hdr, body = n[0], n[1:]
                for k in range(0, len(body), mtu):
                    piece = body[k:k + mtu]
                    fu = (0x80 if k == 0 else 0) | (0x40 if k + mtu >= len(body) else 0) | (hdr & 0x1F)
                    payloads.append(bytes([(hdr & 0xE0) | 28, fu]) + piece)
        if small:
            payloads.append(bytes([0x18]) + b''.join(struct.pack('>H', len(x)) + x for x in small))
        for j, p in enumerate(payloads):
            last = j == len(payloads) - 1
            ext = ext_every and seq % ext_every == 0
            head = struct.pack('>BBHII', 0x80 | (0x10 if ext else 0), (0x80 if last else 0) | 96, seq & 0xFFFF, ts, ssrc)
            if ext: head += struct.pack('>HH', 0xBEDE, 1) + b'\x01\x02\x03\x04'
            out.append(head + p); seq += 1
    return out


class Camera(threading.Thread):
    """An RTSP camera on 127.0.0.1: digest sign-in as bblp with `code`, then the packets, interleaved, over and over (gap: seconds between
    pictures). `drop`: packet numbers never sent. Answers a keep-alive with a reply in between the packets. `go`: cleared, it plays but sends no
    packets until it is set (a reader of the plugin's stream that comes after the first key picture waits for the next one, as it should)."""

    def __init__(self, code, pkts, sps, pps, tls=False, digest=True, gap=0.01, drop=(), loops=1, sdp_sets=True):
        super().__init__(daemon=True)
        self.code, self.pkts, self.sps, self.pps, self.digest, self.gap, self.drop, self.loops, self.sdp_sets = code, pkts, sps, pps, digest, gap, set(drop), loops, sdp_sets
        self.srv = socket.socket(); self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); self.srv.bind(('127.0.0.1', 0)); self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.ctx = None
        if tls:
            d = tempfile.mkdtemp(prefix='rtsps_')
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', d + '/k.pem', '-out', d + '/c.pem', '-days', '2',
                            '-subj', '/CN=printer'], check=True, capture_output=True)
            self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); self.ctx.load_cert_chain(d + '/c.pem', d + '/k.pem')
        self.log, self.keepalives, self.stop_flag, self.sent = [], 0, False, 0
        self.go = threading.Event(); self.go.set()

    def run(self):
        while not self.stop_flag:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            if self.ctx: conn = self.ctx.wrap_socket(conn, server_side=True)
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    def stop(self):
        self.stop_flag = True
        try: self.srv.close()
        except OSError: pass

    def serve(self, conn):
        buf, nonce = b'', 'abc123'
        playing = False
        conn.settimeout(0.05)
        def reply(cseq, status='200 OK', headers=None, body=b''):
            h = [f'RTSP/1.0 {status}', f'CSeq: {cseq}'] + [f'{k}: {v}' for k, v in (headers or {}).items()]
            if body: h.append(f'Content-Length: {len(body)}')
            conn.sendall(('\r\n'.join(h) + '\r\n\r\n').encode() + body)
        def handle(req):
            lines = req.split('\r\n'); method, uri, _ = lines[0].split(' ')
            hdr = {l.split(':', 1)[0].lower(): l.split(':', 1)[1].strip() for l in lines[1:] if ':' in l}
            self.log.append((method, uri, hdr.get('session', '')))
            cseq, auth = hdr.get('cseq', '0'), hdr.get('authorization', '')
            if self.digest:
                ha1 = hashlib.md5(f'bblp:cam:{self.code}'.encode()).hexdigest(); ha2 = hashlib.md5(f'{method}:{uri}'.encode()).hexdigest()
                good = f'response="{hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()}"' in auth
            else:
                good = auth == 'Basic ' + base64.b64encode(f'bblp:{self.code}'.encode()).decode()
            if not good:
                return reply(cseq, '401 Unauthorized', {'WWW-Authenticate': f'Digest realm="cam", nonce="{nonce}"'} if self.digest else {'WWW-Authenticate': 'Basic realm="cam"'})
            if method == 'DESCRIBE':
                sets = (f';sprop-parameter-sets={base64.b64encode(self.sps).decode()},{base64.b64encode(self.pps).decode()}' if self.sdp_sets else '')
                sdp = f'v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=live\r\nm=audio 0 RTP/AVP 97\r\na=control:trackID=9\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=fmtp:96 packetization-mode=1{sets}\r\na=control:trackID=0\r\n'
                return reply(cseq, '200 OK', {'Content-Type': 'application/sdp', 'Content-Base': uri + '/'}, sdp.encode())
            if method == 'SETUP':
                assert uri.endswith('/streaming/live/1/trackID=0'), uri
                return reply(cseq, '200 OK', {'Session': 'S77;timeout=20', 'Transport': 'RTP/AVP/TCP;unicast;interleaved=0-1'})
            if method == 'PLAY':
                assert hdr.get('session') == 'S77'
                reply(cseq); return 'play'
            if method in ('GET_PARAMETER', 'OPTIONS'):
                self.keepalives += 1; return reply(cseq)
            return reply(cseq, '405 Method Not Allowed')
        try:
            n = 0
            while not self.stop_flag:
                import select
                sending = playing and self.go.is_set() and n < len(self.pkts) * self.loops
                ready = (self.ctx and conn.pending()) or select.select([conn], [], [], 0 if sending else 0.01)[0]
                if ready:
                    try:
                        data = conn.recv(65536)
                        if not data: return
                        buf += data
                    except (socket.timeout, ssl.SSLWantReadError):
                        pass
                while b'\r\n\r\n' in buf:
                    req, buf = buf.split(b'\r\n\r\n', 1)
                    if handle(req.decode()) == 'play': playing = True
                if playing and self.go.is_set() and n < len(self.pkts) * self.loops:
                    i = n % len(self.pkts)
                    if i not in self.drop:
                        p = self.pkts[i]
                        if n % 50 == 7: conn.sendall(b'$\x01' + struct.pack('>H', 8) + b'\x80\xc8\x00\x01RTCP')        # an RTCP packet on channel 1
                        conn.sendall(b'$\x00' + struct.pack('>H', len(p)) + p); self.sent += 1
                    if i + 1 < len(self.pkts) and self.pkts[i + 1][1] & 0x80 == 0 and self.pkts[i][1] & 0x80: time.sleep(self.gap)
                    elif self.pkts[i][1] & 0x80: time.sleep(self.gap)
                    n += 1
        except (OSError, ssl.SSLError):
            pass
        finally:
            try: conn.close()
            except OSError: pass
