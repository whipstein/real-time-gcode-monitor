"""A stub A1 / P1 series camera (plain TCP): reads the 80-byte sign-in, checks the access code, then sends the pictures the
test gives it, each as a 16-byte header (size in the first three bytes, little endian) followed by the JPEG."""
import os, socket, struct, threading, time

CODE = '12345678'


def jpeg(width=640, height=360, filler=200):
    """A JPEG-shaped blob: the start-of-image and the size marker are real, the data is not."""
    return (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\xff\xc0\x00\x11\x08" + height.to_bytes(2, 'big')
            + width.to_bytes(2, 'big') + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01" + os.urandom(filler) + b"\xff\xd9")


def framed(payload):
    return len(payload).to_bytes(3, 'little') + b"\0" * 13 + payload


class CameraStub:
    def __init__(self, code=CODE, accept=True):
        self.code, self.accept = code, accept
        self.srv = socket.socket(); self.srv.bind(('127.0.0.1', 0)); self.srv.listen(4); self.srv.settimeout(0.2)
        self.port = self.srv.getsockname()[1]
        self.client, self.auth, self.connects, self.stop_flag = None, [], 0, False
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while not self.stop_flag:
            try:
                c, _ = self.srv.accept()
            except socket.timeout:
                continue
            c.settimeout(0.2)
            data = b''
            while len(data) < 80 and not self.stop_flag:
                try:
                    chunk = c.recv(80 - len(data))
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk: break
                data += chunk
            self.connects += 1; self.auth.append(data)
            code = data[48:80].rstrip(b'\0').decode('ascii', 'replace')
            if not self.accept or code != self.code or data[:16] != struct.pack('<IIII', 0x40, 0x3000, 0, 0):
                c.close(); continue
            self.client = c                              # now the test sends pictures
            while not self.stop_flag and self.client is c:
                try:
                    if c.recv(4096) == b'': break
                except socket.timeout:
                    continue
                except OSError:
                    break
            self.client = None

    def wait_client(self, timeout=5.0):
        end = time.time() + timeout
        while self.client is None and time.time() < end: time.sleep(0.02)
        assert self.client is not None, 'no client signed in'

    def send(self, payload, pieces=1, raw=False):
        data = payload if raw else framed(payload)
        step = max(1, len(data) // pieces)
        for i in range(0, len(data), step):
            self.client.sendall(data[i:i + step]); time.sleep(0.005 if pieces > 1 else 0)

    def drop(self):
        c, self.client = self.client, None
        if c:
            try: c.shutdown(socket.SHUT_RDWR)
            except Exception: pass
            c.close()

    def close(self):
        self.stop_flag = True
