"""Bounded localhost-only read-only Steam CDP transport."""
import base64
import hashlib
import json
import os
import socket
import struct
import time
from urllib.parse import urlsplit

LIMIT = 1024 * 1024


class Page:
    def __init__(self, port=8080, timeout=.5):
        self.port, self.timeout = port, timeout
        self.sock = None
        self.buf = b''

    def remaining(self):
        left = self.deadline-time.monotonic()
        if left <= 0:
            raise TimeoutError('Steam query deadline exceeded')
        return left

    def connect(self, port):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=self.remaining())

    def send(self, data):
        self.sock.settimeout(self.remaining())
        self.sock.sendall(data)

    def receive(self):
        self.sock.settimeout(self.remaining())
        data = self.sock.recv(65536)
        if not data:
            raise EOFError('Steam closed connection')
        self.buf += data
        if len(self.buf) > LIMIT:
            raise ValueError('Steam response too large')

    def take(self, count):
        if count > LIMIT:
            raise ValueError('Steam frame too large')
        while len(self.buf) < count:
            self.receive()
        value, self.buf = self.buf[:count], self.buf[count:]
        return value

    def headers(self):
        while b'\r\n\r\n' not in self.buf:
            self.receive()
        head, self.buf = self.buf.split(b'\r\n\r\n', 1)
        lines = head.split(b'\r\n')
        fields = {}
        for line in lines[1:]:
            key, value = line.split(b':', 1)
            fields[key.strip().lower()] = value.strip()
        return lines[0], fields

    def eval(self, expression):
        self.deadline = time.monotonic()+self.timeout
        self.buf = b''
        try:
            self.connect(self.port)
            host = ('127.0.0.1:'+str(self.port)).encode('ascii')
            self.send(b'GET /json HTTP/1.1\r\nHost: '+host+b'\r\nConnection: close\r\n\r\n')
            status, fields = self.headers()
            if not status.startswith(b'HTTP/1.1 200 ') and not status.startswith(b'HTTP/1.0 200 '):
                raise ValueError('Steam discovery failed')
            length = int(fields[b'content-length'])
            if length < 0 or length > LIMIT:
                raise ValueError('Steam discovery response too large')
            pages = json.loads(self.take(length))
            matches = [p for p in pages if p.get('title') == 'SharedJSContext']
            if len(matches) != 1:
                raise ValueError('Steam context unavailable or ambiguous')
            url = urlsplit(matches[0]['webSocketDebuggerUrl'])
            if url.scheme != 'ws' or url.hostname not in ('127.0.0.1', 'localhost') or url.port != self.port or not url.path.startswith('/devtools/') or url.query or url.fragment:
                raise ValueError('Untrusted Steam debugger URL')
            self.sock.close()
            self.sock, self.buf = None, b''
            self.connect(self.port)
            key = base64.b64encode(os.urandom(16))
            self.send(b'GET '+url.path.encode('ascii')+b' HTTP/1.1\r\nHost: '+host+b'\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: '+key+b'\r\nSec-WebSocket-Version: 13\r\n\r\n')
            status, fields = self.headers()
            expected = base64.b64encode(hashlib.sha1(key+b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
            if b' 101 ' not in status or fields.get(b'sec-websocket-accept') != expected:
                raise ValueError('Invalid Steam websocket handshake')
            payload = json.dumps(dict(id=1, method='Runtime.evaluate', params=dict(expression=expression, awaitPromise=True, returnByValue=True))).encode()
            mask = os.urandom(4)
            length = len(payload)
            header = bytes([0x81, 0x80 | length]) if length < 126 else bytes([0x81, 0xfe])+struct.pack('>H', length)
            self.send(header+mask+bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
            while True:
                self.remaining()
                b0, b1 = self.take(2)
                if b0 != 0x81 or b1 & 0x80:
                    raise ValueError('Unsupported Steam websocket frame')
                n = b1 & 127
                if n == 126:
                    n = struct.unpack('>H', self.take(2))[0]
                elif n == 127:
                    n = struct.unpack('>Q', self.take(8))[0]
                msg = json.loads(self.take(n))
                if msg.get('id') != 1:
                    continue
                result = msg.get('result', {})
                if 'error' in msg or 'exceptionDetails' in result or 'value' not in result.get('result', {}):
                    raise ValueError('Steam evaluation failed')
                self.remaining()
                return result['result']['value']
        finally:
            if self.sock is not None:
                self.sock.close()
                self.sock = None
