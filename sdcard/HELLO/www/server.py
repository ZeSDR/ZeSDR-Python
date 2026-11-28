#
# server.py: the hello-world container's web server: the page, the board's
# LED over a WebSocket, numpy at work and a gateware register read live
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
# It lives on the card beside the page, in HELLO/www, which the container
# sees at the board's path, /media/sd/HELLO/www (zesdr-launch maps the
# container's directory in): both can be changed on the card, without
# building the container's root again.
# Python's standard library and numpy alone, on port 80 of the board's address
# (the container shares the board's network; it may bind the port by its one
# capability, CAP_NET_BIND_SERVICE). GET / is the page, and the .html and .png
# files beside it; GET /ws is a WebSocket (RFC 6455, text frames) on the same
# port: the server sends the state as JSON when a client connects, whenever the
# LED changes and every second, and takes "toggle" to switch the LED. The LED
# is the board's red one, mounted at /led (its pattern trigger's files, which
# belong to zesdr). The register is the gateware's DATA_CLK measured in Hz, in
# the block rfic: its UIO device is /dev/zesdr/rfic (zesdr-launch maps it in),
# its offset in the map from /sys/class/uio, the register's offset in its
# block from registers.json (ZeSDR keeps every register's offset for good). It
# reads 0 while the AD9361 is held in reset, the data clock's rate during a
# zesdr session. The server is its container's first process (a PID namespace
# of its own): it ends on TERM, which such a process otherwise ignores.

import asyncio
import base64
import hashlib
import json
import mmap
import os
import signal
import socket
import sys
from pathlib import Path

import numpy as np

WWW = Path(__file__).resolve().parent
LED = Path("/led")
UIO = Path("/sys/class/uio")
DEV = Path("/dev/zesdr")
BLOCK = "rfic"                                  # Its device: /dev/zesdr/rfic.
PORT = 80
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
TYPES = {".html": "text/html; charset=utf-8", ".png": "image/png"}
LED_ON, LED_OFF = "1 1000 1 0", "0 1000 0 0"      # Steady patterns, as led(1) writes them.


class Register:
    """One 32-bit register of a gateware block, through its UIO mapping."""

    def __init__(self, block, offset):
        for entry in sorted(UIO.glob("uio*")):
            name = (entry / "name").read_text().strip()
            if name == block or name.startswith(block + "@"):
                base = int((entry / "maps" / "map0" / "offset").read_text(), 16)
                size = int((entry / "maps" / "map0" / "size").read_text(), 16)
                break
        else:
            raise OSError(f"no UIO device for {block}")
        fd = os.open(DEV / block, os.O_RDWR | os.O_SYNC)
        self.map = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ)
        os.close(fd)
        self.words = memoryview(self.map).cast("I")     # Whole 32-bit reads.
        self.index = (base + offset) // 4

    def read(self):
        return self.words[self.index]


def led_on():
    return int((LED / "brightness").read_text()) > 0


def set_led(on):
    (LED / "pattern").write_text(LED_ON if on else LED_OFF)
    (LED / "repeat").write_text("-1")


def numpy_tone():
    """numpy finds a 1 kHz tone in noise: 4800 samples at 48 kHz (bins of
    10 Hz), a windowed FFT, the strongest bin."""
    rate, n = 48000, 4800
    t = np.arange(n) / rate
    rng = np.random.default_rng(1)
    signal = np.sin(2 * np.pi * 1000 * t) + 0.5 * rng.standard_normal(n)
    spectrum = np.abs(np.fft.rfft(signal * np.hanning(n)))
    return float(np.fft.rfftfreq(n, 1 / rate)[np.argmax(spectrum)])


class Server:
    def __init__(self):
        registers = json.loads((WWW / "registers.json").read_text())
        try:
            self.register = Register(BLOCK, registers["data_clk_hz"])
        except OSError as e:
            print(f"no register: {e}")
            self.register = None
        self.clients = set()
        self.facts = {"numpy": np.__version__, "tone_hz": numpy_tone(), "host": socket.gethostname()}

    def state(self):
        try:
            led = led_on()
        except OSError:
            led = None
        clock = self.register.read() if self.register else None
        return json.dumps({**self.facts, "led": led, "data_clk_hz": clock})

    async def handle(self, reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            headers = {k.strip().lower(): v.strip() for k, v in
                       (line.split(":", 1) for line in lines[1:] if ":" in line)}
            if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                await self.websocket(reader, writer, headers)
                return
            name = "index.html" if path == "/" else path.lstrip("/")
            file = WWW / name
            if method == "GET" and "/" not in name and file.suffix in TYPES and file.is_file():
                self.respond(writer, "200 OK", TYPES[file.suffix], file.read_bytes())
            else:
                self.respond(writer, "404 Not Found", "text/plain", b"not found\n")
            await writer.drain()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError,
                ConnectionError):
            pass
        finally:
            writer.close()

    @staticmethod
    def respond(writer, status, kind, body):
        writer.write(f"HTTP/1.1 {status}\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\n"
                     f"Cache-Control: no-cache\r\nConnection: close\r\n\r\n".encode() + body)

    @staticmethod
    def frame(text):
        data = text.encode()
        n = len(data)
        head = bytes([0x81, n]) if n < 126 else bytes([0x81, 126]) + n.to_bytes(2, "big")
        return head + data

    async def send(self, writer, text):
        writer.write(self.frame(text))
        await writer.drain()

    async def broadcast(self):
        state = self.state()
        for writer in list(self.clients):
            try:
                await self.send(writer, state)
            except ConnectionError:
                self.clients.discard(writer)

    async def websocket(self, reader, writer, headers):
        accept = base64.b64encode(hashlib.sha1((headers["sec-websocket-key"] + WS_GUID).encode())
                                  .digest()).decode()
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        self.clients.add(writer)
        try:
            await self.send(writer, self.state())
            while True:
                b0, b1 = await reader.readexactly(2)
                n = b1 & 0x7F
                if n == 126:
                    n = int.from_bytes(await reader.readexactly(2), "big")
                elif n == 127:
                    n = int.from_bytes(await reader.readexactly(8), "big")
                if n > 4096:
                    break
                mask = await reader.readexactly(4) if b1 & 0x80 else bytes(4)
                data = bytes(c ^ mask[i % 4] for i, c in enumerate(await reader.readexactly(n)))
                opcode = b0 & 0x0F
                if opcode == 8:                         # Close.
                    break
                if opcode == 9:                         # Ping: pong.
                    writer.write(bytes([0x8A, len(data)]) + data)
                elif opcode == 1 and data.strip() == b"toggle":
                    try:
                        set_led(not led_on())
                    except OSError as e:
                        print(f"the LED: {e}")
                    await self.broadcast()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.clients.discard(writer)

    async def tick(self):
        while True:
            await asyncio.sleep(1)
            await self.broadcast()

    async def main(self):
        server = await asyncio.start_server(self.handle, port=PORT, reuse_address=True)
        print(f"serving http://{self.facts['host']}.local/ on port {PORT}, numpy {np.__version__}")
        async with server:
            await asyncio.gather(server.serve_forever(), self.tick())


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    asyncio.run(Server().main())
