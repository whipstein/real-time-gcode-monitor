"""Reads the plugin's camera stream (CameraHub) the way the tab does: an HTTP GET, then records (kind, size, header size, JSON header, data)."""
import json, queue, socket, struct, threading, time
from urllib.parse import urlparse


def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


class StreamReader(threading.Thread):
    def __init__(self, url, delay=0.0):
        super().__init__(daemon=True)
        u = urlparse(url); self.host, self.port, self.path = u.hostname, u.port, u.path
        self.q, self.status, self.headers, self.delay, self.closed, self.count = queue.Queue(), None, '', delay, False, 0
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.sendall(f'GET {self.path} HTTP/1.1\r\nHost: {self.host}\r\nOrigin: null\r\n\r\n'.encode())
        self.start()

    def run(self):
        buf = b''
        try:
            while b'\r\n\r\n' not in buf:
                d = self.sock.recv(65536)
                if not d: raise OSError('closed before headers')
                buf += d
            head, buf = buf.split(b'\r\n\r\n', 1)
            self.headers = head.decode('latin-1'); self.status = int(self.headers.split(' ')[1])
            while True:
                while len(buf) >= 7:
                    size, hsize = struct.unpack('>IH', buf[1:7])
                    if len(buf) < 7 + hsize + size: break
                    kind = buf[:1].decode(); h = json.loads(buf[7:7 + hsize] or b'{}'); data = buf[7 + hsize:7 + hsize + size]
                    buf = buf[7 + hsize + size:]
                    self.q.put((kind, h, data)); self.count += 1
                if self.delay: time.sleep(self.delay)
                d = self.sock.recv(4096 if self.delay else 65536)
                if not d: break
                buf += d
        except OSError:
            pass
        self.closed = True

    def next(self, timeout=5.0):
        return self.q.get(timeout=timeout)

    def drain(self):
        out = []
        while not self.q.empty(): out.append(self.q.get())
        return out

    def close(self):
        try: self.sock.close()
        except OSError: pass
