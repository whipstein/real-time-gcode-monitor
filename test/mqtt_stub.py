"""A stub MQTT 3.1.1 broker (plain TCP) for the live tests: checks the user name and access code, answers
SUBSCRIBE and PINGREQ, records what the client publishes and sends what the test pushes."""
import json, socket, struct, threading, time, queue

SERIAL, CODE = '01P00A000000001', '12345678'


def mqtt_len(n):
    out = bytearray()
    while True:
        d, n = n % 128, n // 128
        out.append(d | (0x80 if n else 0))
        if not n:
            return bytes(out)


class Broker:
    """One client at a time. Checks the user name and access code, answers SUBSCRIBE and PINGREQ,
    records what the client publishes, and sends whatever the test pushes."""
    def __init__(self, code=CODE):
        self.code = code
        self.srv = socket.socket(); self.srv.bind(('127.0.0.1', 0)); self.srv.listen(4); self.srv.settimeout(0.2)
        self.port = self.srv.getsockname()[1]
        self.client = None; self.published = []; self.subscribed = []; self.connects = 0; self.pings = 0
        self.stop = False
        self.t = threading.Thread(target=self.serve, daemon=True); self.t.start()

    def read_packet(self, c, buf):
        while True:
            if len(buf) >= 2:
                n, mult, i = 0, 1, 1
                ok = True
                while True:
                    if i >= len(buf): ok = False; break
                    d = buf[i]; i += 1; n += (d & 0x7F) * mult
                    if not d & 0x80: break
                    mult *= 128
                if ok and len(buf) >= i + n:
                    first, body = buf[0], bytes(buf[i:i + n]); del buf[:i + n]
                    return first, body
            try:
                data = c.recv(65536)
            except socket.timeout:
                if self.stop: return None
                continue
            except OSError:                       # the test closed this connection under us
                return None
            if not data: return None
            buf += data

    def serve(self):
        while not self.stop:
            try:
                c, _ = self.srv.accept()
            except socket.timeout:
                continue
            c.settimeout(0.2); buf = bytearray()
            pkt = self.read_packet(c, buf)
            if not pkt: continue
            first, body = pkt
            assert first == 0x10, 'first packet must be CONNECT'
            # protocol name, level, flags, keepalive, then client id / user / password
            i = 2 + struct.unpack('>H', body[:2])[0]
            level, flags = body[i], body[i + 1]; i += 4
            fields = []
            for _ in range(3):
                (ln,) = struct.unpack('>H', body[i:i + 2]); fields.append(body[i + 2:i + 2 + ln].decode()); i += 2 + ln
            assert level == 4 and flags == 0xC2, (level, flags)
            self.connects += 1
            if fields[1] != 'bblp' or fields[2] != self.code:
                c.sendall(bytes([0x20, 2, 0, 5])); c.close(); continue
            self.client = c; c.sendall(bytes([0x20, 2, 0, 0]))
            while not self.stop:
                pkt = self.read_packet(c, buf)
                if not pkt: break
                first, body = pkt
                kind = first >> 4
                if kind == 8:
                    pid = body[:2]; (ln,) = struct.unpack('>H', body[2:4]); self.subscribed.append(body[4:4 + ln].decode())
                    c.sendall(bytes([0x90, 3]) + pid + b'\x00')
                elif kind == 3:
                    (ln,) = struct.unpack('>H', body[:2]); self.published.append((body[2:2 + ln].decode(), json.loads(body[2 + ln:])))
                elif kind == 12:
                    self.pings += 1; c.sendall(bytes([0xD0, 0]))
            self.client = None
            try: c.close()
            except Exception: pass

    def push(self, obj, slow=False):
        topic = f'device/{SERIAL}/report'.encode()
        payload = json.dumps(obj).encode()
        body = struct.pack('>H', len(topic)) + topic + payload
        raw = bytes([0x30]) + mqtt_len(len(body)) + body
        if slow:                                  # arrives in pieces
            for k in range(0, len(raw), 4000):
                self.client.sendall(raw[k:k + 4000]); time.sleep(0.01)
        else:
            self.client.sendall(raw)

    def drop(self):
        c = self.client
        if c:
            try: c.shutdown(socket.SHUT_RDWR)
            except Exception: pass
            c.close()

    def close(self):
        self.stop = True


def wait_for(q, pred, timeout=8.0):
    end = time.time() + timeout; seen = []
    while time.time() < end:
        try: m = q.get(timeout=0.1)
        except queue.Empty: continue
        seen.append(m)
        if pred(m): return m
    raise AssertionError('timed out; saw ' + json.dumps(seen[-6:]))
