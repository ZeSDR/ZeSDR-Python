#
# server.py: the hello-world application's web server: its page, numpy, and
# the FPGA's and the AD9361's state from the radio server, once a second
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
# It runs in the radio server's container, which the card's start script
# starts before the server (installer.py), and listens on the board's
# loopback alone, 127.0.0.1:8080: the radio server passes it what arrives
# below /hello on https://zesdr-XXXX.local/, after the board's web password
# (app.json's proxy), the path as it came. GET /hello/ is the page, the .html
# and .png files beside it the same; GET /hello/ws is a WebSocket (RFC 6455,
# text frames): the server sends the state as JSON when a client connects
# and every second. The state is the radio server's status, read with
# zesdr_client over the board's Unix socket, which needs no login: the
# FPGA's temperature and supplies, the AD9361's state and, once a client
# has set it up, its temperature. Python's standard library, numpy and
# zesdr_client alone.

import asyncio
import base64
import hashlib
import json
import signal
import socket
import sys
from pathlib import Path

import numpy as np
from zesdr_client import Board

HELLO_WWW = Path(__file__).resolve().parent
HELLO_PREFIX = "/hello"                         # app.json's proxy prefix.
HELLO_ADDRESS = ("127.0.0.1", 8080)             # app.json's proxy port, the loopback alone.
HELLO_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
HELLO_TYPES = {".html": "text/html; charset=utf-8", ".png": "image/png"}
HELLO_FRAME_SIZE = 4096                         # The most a client's frame may hold.
HELLO_TICK_S = 1


def numpy_tone():
    """numpy finds a 1 kHz tone in noise: 4800 samples at 48 kHz (bins of
    10 Hz), a windowed FFT, the strongest bin. Its frequency in Hz."""
    rate, n = 48000, 4800
    t = np.arange(n) / rate
    rng = np.random.default_rng(1)
    tone = np.sin(2 * np.pi * 1000 * t) + 0.5 * rng.standard_normal(n)
    spectrum = np.abs(np.fft.rfft(tone * np.hanning(n)))
    return float(np.fft.rfftfreq(n, 1 / rate)[np.argmax(spectrum)])


class Radio:
    """The radio server's status, over one connection kept open and made
    again after it fails."""

    def __init__(self):
        """No connection yet: the first read makes it."""
        self.board = None

    def status(self):
        """The status as a dict for the page: the FPGA's readings, whether
        the chip is set up, its temperature, and an error, None when the
        read worked."""
        # A connection, made when there is none; any failure shown and the
        # connection made again at the next read.
        try:
            if self.board is None:
                self.board = Board.connect()
            reply = self.board.request("status")
        except Exception as e:
            if self.board is not None:
                self.board.close()
                self.board = None
            return {"fpga": None, "initialized": False, "temperature_c": None, "error": f"no radio server: {e}"}

        # The readings, the chip's temperature only once it has one.
        fpga = {"temperature_mc": reply.fpga.temperature_mc, "vccint_mv": reply.fpga.vccint_mv} \
            if reply.HasField("fpga") else None
        temperature = reply.temperature_mc / 1000 if reply.HasField("temperature_mc") else None
        return {"fpga": fpga, "initialized": reply.initialized, "temperature_c": temperature, "error": None}


class Server:
    """The page's HTTP server and its WebSocket clients."""

    def __init__(self):
        """The facts that do not change, the radio, no client yet."""
        self.clients = set()
        self.radio = Radio()
        self.facts = {"numpy": np.__version__, "tone_hz": numpy_tone(), "host": socket.gethostname()}

    async def state(self):
        """The state as JSON: the facts and the radio's status, read in a
        thread of its own, as zesdr_client blocks."""
        return json.dumps({**self.facts, **await asyncio.to_thread(self.radio.status)})

    async def handle(self, reader, writer):
        """One connection: a request below HELLO_PREFIX, a file or the
        WebSocket; anything else not found."""
        try:
            # The request's line and headers.
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            headers = {k.strip().lower(): v.strip() for k, v in
                       (line.split(":", 1) for line in lines[1:] if ":" in line)}

            # The prefix alone, to the page; the WebSocket; a file beside the page.
            path = path.split("?", 1)[0]
            if path == HELLO_PREFIX:
                writer.write(f"HTTP/1.1 301 Moved Permanently\r\nLocation: {HELLO_PREFIX}/\r\n"
                             "Content-Length: 0\r\nConnection: close\r\n\r\n".encode())
            elif path == f"{HELLO_PREFIX}/ws" and headers.get("upgrade", "").lower() == "websocket":
                await self.websocket(reader, writer, headers)
                return
            else:
                name = path.removeprefix(f"{HELLO_PREFIX}/") if path.startswith(f"{HELLO_PREFIX}/") else None
                name = "index.html" if name == "" else name
                file = HELLO_WWW / name if name and "/" not in name else None
                if method in ("GET", "HEAD") and file and file.suffix in HELLO_TYPES and file.is_file():
                    self.respond(writer, "200 OK", HELLO_TYPES[file.suffix], file.read_bytes(), method == "HEAD")
                else:
                    self.respond(writer, "404 Not Found", "text/plain", b"not found\n", method == "HEAD")
            await writer.drain()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError, ConnectionError):
            pass
        finally:
            writer.close()

    @staticmethod
    def respond(writer, status, kind, body, head_only):
        """A whole response, the connection closed after it; its body left
        out for HEAD."""
        writer.write(f"HTTP/1.1 {status}\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\n"
                     f"Cache-Control: no-cache\r\nConnection: close\r\n\r\n".encode() + (b"" if head_only else body))

    @staticmethod
    def frame(text):
        """`text` as one WebSocket text frame, unmasked, as a server sends."""
        data = text.encode()
        n = len(data)
        head = bytes([0x81, n]) if n < 126 else bytes([0x81, 126]) + n.to_bytes(2, "big")
        return head + data

    async def broadcast(self):
        """The state to every client; one that has gone is forgotten."""
        if not self.clients:
            return
        state = self.frame(await self.state())
        for writer in list(self.clients):
            try:
                writer.write(state)
                await writer.drain()
            except ConnectionError:
                self.clients.discard(writer)

    async def websocket(self, reader, writer, headers):
        """The WebSocket's handshake, the state at once, then the client's
        frames read until it closes: a ping answered, the rest ignored."""
        # The handshake, and the state at once.
        accept = base64.b64encode(hashlib.sha1((headers["sec-websocket-key"] + HELLO_WS_GUID).encode())
                                  .digest()).decode()
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        self.clients.add(writer)
        try:
            writer.write(self.frame(await self.state()))
            await writer.drain()

            # The client's frames, each unmasked: close ends it, ping is answered.
            while True:
                b0, b1 = await reader.readexactly(2)
                n = b1 & 0x7F
                if n == 126:
                    n = int.from_bytes(await reader.readexactly(2), "big")
                elif n == 127:
                    n = int.from_bytes(await reader.readexactly(8), "big")
                if n > HELLO_FRAME_SIZE:
                    break
                mask = await reader.readexactly(4) if b1 & 0x80 else bytes(4)
                data = bytes(c ^ mask[i % 4] for i, c in enumerate(await reader.readexactly(n)))
                opcode = b0 & 0x0F
                if opcode == 8:                         # Close.
                    break
                if opcode == 9:                         # Ping: pong.
                    writer.write(bytes([0x8A, len(data)]) + data)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.clients.discard(writer)

    async def tick(self):
        """The state to every client, once a second."""
        while True:
            await asyncio.sleep(HELLO_TICK_S)
            await self.broadcast()

    async def main(self):
        """Serves on HELLO_ADDRESS until the process ends."""
        server = await asyncio.start_server(self.handle, *HELLO_ADDRESS, reuse_address=True)
        print(f"serving https://{self.facts['host']}.local{HELLO_PREFIX}/ through the radio server, "
              f"numpy {np.__version__}", flush=True)
        async with server:
            await asyncio.gather(server.serve_forever(), self.tick())


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    asyncio.run(Server().main())
