#
# test_server.py: the web server on this computer, against a stand-in LED and
# register block
#
# Copyright (c) 2026 Milosch Meriac <meriac@bitqan.ae>
#    developed at Bitqan Systems Design (bitqan.ae)
#         From Idea to Manufacturable Product
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# SPDX-License-Identifier: Apache-2.0
#
# server.py run here (it needs numpy: skipped without), its places replaced
# by stand-ins: the LED's sysfs files, a UIO class with the block rfic and a
# regular file as its device, holding 125 MHz in the register. Checked: GET
# / is the page, a logo is a PNG, a file not beside the page is not served;
# the WebSocket's first state (numpy's version and its tone at 1000 Hz, the
# LED off, the register's value), "toggle" switching the LED's pattern on
# and back.

import asyncio
import base64
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

WWW = Path(__file__).resolve().parent.parent / "sdcard" / "HELLO" / "www"
try:
    import numpy  # noqa: F401
    HAVE_NUMPY = True
except ImportError:
    HAVE_NUMPY = False


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(HAVE_NUMPY, "no numpy on this computer")
class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        led = cls.dir / "led"
        led.mkdir()
        (led / "brightness").write_text("0\n")
        (led / "pattern").write_text("0 1000 0 0\n")
        (led / "repeat").write_text("-1\n")
        uio = cls.dir / "uio" / "uio8"
        (uio / "maps" / "map0").mkdir(parents=True)
        (uio / "name").write_text("rfic@40004800\n")
        (uio / "maps" / "map0" / "offset").write_text("0x800\n")
        (uio / "maps" / "map0" / "size").write_text("0x1000\n")
        block = bytearray(4096)
        struct.pack_into("<I", block, 0x800 + 0x20, 125_000_000)
        (cls.dir / "dev").mkdir()
        (cls.dir / "dev" / "rfic").write_bytes(block)
        sys.path.insert(0, str(WWW))
        import server
        cls.server = server
        server.LED, server.UIO, server.DEV = led, cls.dir / "uio", cls.dir / "dev"
        server.PORT = cls.port = free_port()
        cls.loop = asyncio.new_event_loop()
        instance = server.Server()
        threading.Thread(target=cls.loop.run_until_complete, args=(instance.main(),), daemon=True).start()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", cls.port), timeout=1).close()
                break
            except OSError:
                threading.Event().wait(0.05)

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return r.status, r.headers["Content-Type"], r.read()

    def test_page_and_files(self):
        status, kind, body = self.get("/")
        self.assertEqual((status, kind), (200, "text/html; charset=utf-8"))
        self.assertIn(b"<title>ZeSDR Python Container: Hello World</title>", body)
        status, kind, body = self.get("/zesdr-logo.png")
        self.assertTrue(body.startswith(b"\x89PNG"))
        for path in ("/server.py", "/registers.json", "/../config.json"):
            with self.assertRaises(urllib.error.HTTPError):
                self.get(path)

    def test_websocket_led(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall(f"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += s.recv(4096)
        head, buf = buf.split(b"\r\n\r\n", 1)
        self.assertTrue(head.startswith(b"HTTP/1.1 101"))

        def receive():
            nonlocal buf
            while len(buf) < 2 or len(buf) < 2 + (buf[1] & 0x7F):
                buf += s.recv(4096)
            n = buf[1] & 0x7F
            data, buf = buf[2:2 + n], buf[2 + n:]
            return json.loads(data)

        def send(text):
            mask = os.urandom(4)
            s.sendall(bytes([0x81, 0x80 | len(text)]) + mask +
                      bytes(c ^ mask[i % 4] for i, c in enumerate(text.encode())))

        with s:
            state = receive()
            self.assertEqual(state["tone_hz"], 1000.0)
            self.assertEqual(state["data_clk_hz"], 125_000_000)
            self.assertFalse(state["led"])
            send("toggle")
            receive()
            self.assertEqual((self.dir / "led" / "pattern").read_text(), "1 1000 1 0")
            (self.dir / "led" / "brightness").write_text("1\n")     # The kernel's part.
            send("toggle")
            receive()
            self.assertEqual((self.dir / "led" / "pattern").read_text(), "0 1000 0 0")


if __name__ == "__main__":
    unittest.main()
