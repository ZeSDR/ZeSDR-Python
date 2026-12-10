#
# test_board.py: the card installer.py made, on a board: the application
# through the radio server, behind the board's web password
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
# On a board running ZeSDR with this repository's card in its slot
# (ZESDR_BOARD names it, such as zesdr-XXXX.local, ZESDR_WEB_PASSWORD its
# web password; skipped without; waits up to 60 s for the page). The board's
# certificate is its own, and is not checked here. Checked: the page asks
# for the password, and with it is the application's at /hello/, a logo
# beside it; the WebSocket from the board's own origin gives the state, the
# FPGA's readings from the radio server among it; from another site's page
# it is refused.

import base64
import json
import os
import socket
import ssl
import time
import unittest
import urllib.error
import urllib.request

BOARD = os.environ.get("ZESDR_BOARD", "")
PASSWORD = os.environ.get("ZESDR_WEB_PASSWORD", "")
CONTEXT = ssl.create_default_context()
CONTEXT.check_hostname, CONTEXT.verify_mode = False, ssl.CERT_NONE        # The board's own certificate.


def get(path, password=PASSWORD):
    """GET https://BOARD`path`, with the web password unless it is empty:
    its status and body."""
    request = urllib.request.Request(f"https://{BOARD}{path}")
    if password:
        request.add_header("Authorization", "Basic " + base64.b64encode(f"zesdr:{password}".encode()).decode())
    with urllib.request.urlopen(request, timeout=10, context=CONTEXT) as r:
        return r.status, r.read()


@unittest.skipUnless(BOARD and PASSWORD, "no board: set ZESDR_BOARD=zesdr-XXXX.local and ZESDR_WEB_PASSWORD")
class Board(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Waits up to 60 s for the page: the card's container starts the
        application, then Python and numpy load."""
        for _ in range(120):
            try:
                get("/hello/")
                return
            except (OSError, urllib.error.HTTPError):
                time.sleep(0.5)

    def test_password_then_page(self):
        with self.assertRaises(urllib.error.HTTPError) as refused:
            get("/hello/", password="")
        self.assertEqual(refused.exception.code, 401)
        status, body = get("/hello/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>ZeSDR Python Container: Hello World</title>", body)
        self.assertTrue(get("/hello/litex-sdr-logo.png")[1].startswith(b"\x89PNG"))

    def handshake(self, origin):
        """The WebSocket's handshake on /hello/ws from `origin`: the
        socket, kept open, the response's head and what followed it."""
        s = CONTEXT.wrap_socket(socket.create_connection((BOARD, 443), timeout=10), server_hostname=BOARD)
        self.addCleanup(s.close)
        key = base64.b64encode(os.urandom(16)).decode()
        auth = base64.b64encode(f"zesdr:{PASSWORD}".encode()).decode()
        s.sendall(f"GET /hello/ws HTTP/1.1\r\nHost: {BOARD}\r\nOrigin: {origin}\r\nAuthorization: Basic {auth}\r\n"
                  f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                  "Sec-WebSocket-Version: 13\r\n\r\n".encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += s.recv(4096)
        head, rest = buf.split(b"\r\n\r\n", 1)
        return s, head, rest

    def test_state(self):
        s, head, buf = self.handshake(f"https://{BOARD}")
        self.assertTrue(head.startswith(b"HTTP/1.1 101"), head)
        while len(buf) < 4 or len(buf) < 4 + int.from_bytes(buf[2:4], "big"):
            buf += s.recv(4096)
        n = buf[1] & 0x7F
        start, n = (4, int.from_bytes(buf[2:4], "big")) if n == 126 else (2, n)
        state = json.loads(buf[start:start + n])
        self.assertEqual(state["tone_hz"], 1000.0)
        self.assertEqual(f"{state['host']}.local".lower(), BOARD.lower())
        self.assertIsNone(state["error"])
        self.assertGreater(state["fpga"]["vccint_mv"], 0)

    def test_another_site_refused(self):
        _, head, _ = self.handshake("https://example.com")
        self.assertTrue(head.startswith(b"HTTP/1.1 403"), head)


if __name__ == "__main__":
    unittest.main()
