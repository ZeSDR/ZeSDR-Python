#
# test_board.py: the card on a ZeSDR board: the page, the WebSocket, the LED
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
# On a board running ZeSDR with this template's card in its slot and the
# container started (ZESDR_BOARD names it, such as zesdr-XXXX.local; skipped
# without; waits up to 30 s for the page). Checked: the page on port 80, a
# logo; the WebSocket's state (numpy's version and its tone at 1000 Hz, the
# board's name, the data clock 0 Hz while the AD9361 is in reset); "toggle"
# switching the LED and back.

import base64
import json
import os
import socket
import time
import unittest
import urllib.request

BOARD = os.environ.get("ZESDR_BOARD", "")


@unittest.skipUnless(BOARD, "no board: set ZESDR_BOARD=zesdr-XXXX.local")
class Board(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Wait up to 30 s for the page: a container just started needs a
        few seconds for Python and numpy."""
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://{BOARD}/", timeout=2).close()
                return
            except OSError:
                time.sleep(0.5)

    def test_page(self):
        with urllib.request.urlopen(f"http://{BOARD}/", timeout=10) as r:
            self.assertIn(b"<title>ZeSDR Python Container: Hello World</title>", r.read())
        with urllib.request.urlopen(f"http://{BOARD}/litex-sdr-logo.png", timeout=10) as r:
            self.assertTrue(r.read().startswith(b"\x89PNG"))

    def test_state_and_led(self):
        s = socket.create_connection((BOARD, 80), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall(f"GET /ws HTTP/1.1\r\nHost: {BOARD}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += s.recv(4096)
        buf = buf.split(b"\r\n\r\n", 1)[1]

        def receive():
            nonlocal buf
            while len(buf) < 2 or len(buf) < 2 + (buf[1] & 0x7F):
                buf += s.recv(4096)
            n = buf[1] & 0x7F
            data, buf = buf[2:2 + n], buf[2 + n:]
            return json.loads(data)

        def toggle():
            mask = os.urandom(4)
            s.sendall(bytes([0x81, 0x86]) + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(b"toggle")))

        with s:
            state = receive()
            self.assertEqual(state["tone_hz"], 1000.0)
            self.assertEqual(f"{state['host']}.local".lower(), BOARD.lower())
            self.assertEqual(state["data_clk_hz"], 0)
            before = state["led"]
            toggle()
            self.assertEqual(receive()["led"], not before)
            toggle()
            self.assertEqual(receive()["led"], before)


if __name__ == "__main__":
    unittest.main()
