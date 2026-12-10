#
# test_app.py: the hello-world application on this computer, its radio a
# stand-in for zesdr_client, and its app.json against its server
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
# server.py run here (it needs numpy: skipped without), zesdr_client a
# stand-in whose status is set by each test. Checked: app.json's proxy is
# the server's prefix and port; /hello/ is the page, /hello leads to it, a
# logo is a PNG, a file not beside the page and a path outside the prefix
# are not served; the WebSocket's first state: numpy's tone at 1000 Hz,
# the FPGA's readings, the chip held in reset, then set up with its
# temperature; a radio server that cannot be reached shown as such, and
# reached again at the next read.

import asyncio
import base64
import importlib.util
import json
import os
import socket
import sys
import threading
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "app" / "root" / "usr" / "share" / "hello" / "server.py"
try:
    import numpy  # noqa: F401
    HAVE_NUMPY = True
except ImportError:
    HAVE_NUMPY = False


class Reply:
    """A stand-in of the server's StatusReply: its fields, and HasField for
    the optional ones."""

    def __init__(self, initialized, temperature_mc=None):
        """The chip's state; the FPGA's readings fixed."""
        self.initialized, self.temperature_mc = initialized, temperature_mc
        self.fpga = types.SimpleNamespace(temperature_mc=49462, vccint_mv=997)

    def HasField(self, name):
        """Whether an optional field is set."""
        return name == "fpga" or (name == "temperature_mc" and self.temperature_mc is not None)


class Board:
    """A stand-in of zesdr_client.Board: connect() fails while `down`, a
    status request answers `reply`."""

    down = False
    reply = Reply(False)

    @classmethod
    def connect(cls):
        """A connection, or ConnectionError while the server is down."""
        if cls.down:
            raise ConnectionError("cannot reach the radio server")
        return cls()

    def request(self, name):
        """The status, or ConnectionError once the server has gone."""
        if Board.down:
            raise ConnectionError("the server closed the connection")
        return Board.reply

    def close(self):
        """Nothing to close."""


def free_port():
    """A TCP port of this computer's loopback that nothing listens on."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class App(unittest.TestCase):
    def test_proxy_is_the_server(self):
        app = json.loads((ROOT / "app" / "app.json").read_text())
        text = SERVER.read_text()
        self.assertIn(f'HELLO_PREFIX = "{app["proxy"]["prefix"]}"', text)
        self.assertIn(f'HELLO_ADDRESS = ("127.0.0.1", {app["proxy"]["port"]})', text)
        self.assertEqual(app["start"][-1], "/" + SERVER.relative_to(ROOT / "app" / "root").as_posix())


@unittest.skipUnless(HAVE_NUMPY, "no numpy on this computer")
class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The stand-in in zesdr_client's place, then server.py on a free port.
        sys.modules["zesdr_client"] = types.SimpleNamespace(Board=Board)
        spec = importlib.util.spec_from_file_location("hello_server", SERVER)
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
        cls.port = free_port()
        server.HELLO_ADDRESS = ("127.0.0.1", cls.port)
        cls.loop = asyncio.new_event_loop()
        threading.Thread(target=cls.loop.run_until_complete, args=(server.Server().main(),), daemon=True).start()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", cls.port), timeout=1).close()
                break
            except OSError:
                threading.Event().wait(0.05)

    @classmethod
    def tearDownClass(cls):
        del sys.modules["zesdr_client"]

    def setUp(self):
        Board.down, Board.reply = False, Reply(False)

    def get(self, path):
        """GET `path`: its status, content type and body."""
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return r.status, r.headers["Content-Type"], r.read()

    def test_page_and_files(self):
        status, kind, body = self.get("/hello/")
        self.assertEqual((status, kind), (200, "text/html; charset=utf-8"))
        self.assertIn(b"<title>ZeSDR Python Container: Hello World</title>", body)
        self.assertEqual(self.get("/hello")[2], body)                     # Led to the page.
        self.assertTrue(self.get("/hello/zesdr-logo.png")[2].startswith(b"\x89PNG"))
        for path in ("/", "/zesdr-logo.png", "/hello/server.py", "/hello/../app.json", "/hello/x/index.html"):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError):
                self.get(path)

    def states(self):
        """The WebSocket's states, as they come."""
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(s.close)
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall(f"GET /hello/ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += s.recv(4096)
        head, buf = buf.split(b"\r\n\r\n", 1)
        self.assertTrue(head.startswith(b"HTTP/1.1 101"))
        while True:
            while len(buf) < 4 or len(buf) < 4 + int.from_bytes(buf[2:4], "big"):
                buf += s.recv(4096)
            n = buf[1] & 0x7F
            start, n = (4, int.from_bytes(buf[2:4], "big")) if n == 126 else (2, n)
            data, buf = buf[start:start + n], buf[start + n:]
            yield json.loads(data)

    def test_states(self):
        states = self.states()
        state = next(states)
        self.assertEqual(state["tone_hz"], 1000.0)
        self.assertEqual(state["fpga"], {"temperature_mc": 49462, "vccint_mv": 997})
        self.assertEqual((state["initialized"], state["temperature_c"], state["error"]), (False, None, None))
        Board.reply = Reply(True, 42125)
        state = next(states)
        self.assertEqual((state["initialized"], state["temperature_c"]), (True, 42.125))

    def test_radio_server_away(self):
        Board.down = True
        states = self.states()
        state = next(states)
        self.assertIn("no radio server", state["error"])
        self.assertIsNone(state["fpga"])
        Board.down = False
        self.assertIsNone(next(states)["error"])                          # Reached again.


if __name__ == "__main__":
    unittest.main()
