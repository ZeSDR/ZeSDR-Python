#
# test_zesdr.py: the radio library (lib/zesdr) against a fake zesdr service
# and a fake SDR on the loopback interface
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
# Needs numpy (skipped without). Radio: the commands it sends for its
# attributes and methods, numbers as zesdr takes them, replies as dicts,
# log lines gathered, a failure raised as ZesdrError, a "status" on
# connect, a refused session (another holds the chip) raised at once and
# closed, the end of the session raised, a reconnect keeping the session,
# a dropped connection retried once, quit ending it. IQ: packing and unpacking 12-bit I and Q (signs, full
# scale, clipping, two channels), the slot bound and switched off, a
# packet in full duplex answered by a fake SDR that returns it delayed,
# two sent before their replies are read (the next out while the last is
# worked on),
# receive across packets skipping the header-only ones, transmit of any
# length split into packets at following counters, or all at once (0),
# packed in one go, more than the ring refused, timeouts. SpectrumEngine: a datagram's bins in dBFS (a full-scale tone at
# 0 dBFS, 8-bit and linear values), a frame put together from its blocks,
# the slots joined at the nearest LO.

import json
import socket
import struct
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

try:
    import numpy as np

    import zesdr
    from zesdr import iq as iqmod
    from zesdr import spectrum_engine as swmod
    HAVE_NUMPY = True
except ImportError:
    HAVE_NUMPY = False


class FakeService:
    """A zesdr listen server on 127.0.0.1: each line answered from `answers`
    (a function of the line: a list of reply dicts), a blank line with
    nothing, the lines logged. `first`: a power-up failure, one line on
    connect, then a close. `loop`: keep accepting after a connection ends (a
    reconnect to the continuous session), until quit/exit or close()."""

    def __init__(self, answers, first=None, loop=False):
        self.answers, self.first, self.loop = answers, first, loop
        self.lines, self.connections = [], 0
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        try:
            while True:
                conn, _ = self.server.accept()
                self.connections += 1
                if not self.handle(conn) or not self.loop:
                    return
        except OSError:
            return                              # close() woke accept().
        finally:
            self.server.close()                 # A later reconnect is refused at once.

    def handle(self, conn):
        """One connection; False once quit/exit stops the server."""
        with conn, conn.makefile("rw") as f:
            if self.first:                      # As zesdr does without a session.
                f.write(json.dumps(self.first) + "\n")
                f.flush()
                return True
            for line in f:
                line = line.strip()
                self.lines.append(line)
                if line in ("quit", "exit"):
                    f.write(json.dumps({"res": 0, "cmd": line}) + "\n")
                    f.flush()                   # The reply, then the server stops.
                    return False
                if not line:
                    continue
                replies = self.answers(line)
                if replies is None:
                    return True                 # The connection drops; the session stays.
                for r in replies:
                    f.write(json.dumps(r) + "\n")
                f.flush()
        return True

    def close(self):
        self.server.close()


def ok(line, **fields):
    return [{"res": 0, "cmd": line.split()[0], **fields}]


def answers(line):
    words = line.split()
    if words[1:2] == ["lo"]:
        return ok(line, setting="lo", lo_hz=int(words[2]) if len(words) > 2 else 2400000000)
    if words[1:2] == ["rate"]:
        return ok(line, setting="rate", rate_hz=61440000)
    if words[1:2] == ["gain"]:
        return ok(line, setting="gain", gain_mdb=[20000, 20000] if words[0] == "rx" else [-50000, -50000])
    if words[0] == "bad":
        return [{"res": -22, "cmd": "bad", "error": "unknown command 'bad' (help lists them)"}]
    if words[0] == "loopdelay":
        return [{"log": "loopdelay", "freq_hz": 2440000000}, *ok(line, tests=1)]
    if words[0] == "stream":
        return ok(line, counter=123456, duplex=0)
    if words[0] == "enable":
        return ok(line, enable=3)
    if words[0] == "spectrum":
        return ok(line, fft_size=13, points=8192)
    if words[0] == "end":
        return None
    return ok(line)


@unittest.skipUnless(HAVE_NUMPY, "no numpy on this computer")
class TestRadio(unittest.TestCase):
    def radio(self, first=None):
        self.service = FakeService(answers, first)
        self.addCleanup(self.service.close)
        return zesdr.Radio(port=self.service.port, timeout=5)

    def test_settings(self):
        with self.radio() as r:
            r.rx.lo = 2.44e9
            r.tx.lo = 2440000000
            self.assertEqual(r.rx.lo, 2400000000)
            r.rx.rate = 61.44e6
            r.tx.bandwidth = 0.6 * 61.44e6
            r.tx.gain = -50
            r.tx.gain = -50.25
            self.assertEqual(r.rx.gain, [20.0, 20.0])
            r.init("1r1t", 1, 1)
            r.init()
            self.assertEqual(r.enable("both"), 3)
            r.slot(1, 6001)
            r.slot(1)
            r.tone(1, 18, 1)
            r.tone()
            self.assertEqual(r.stream("duplex", "on")["counter"], 123456)
        self.service.thread.join(5)
        self.assertEqual(self.service.lines, [
            "status", "rx lo 2440000000", "tx lo 2440000000", "rx lo", "rx rate 61440000",
            "tx bandwidth 36864000", "tx gain -50", "tx gain -50.25", "rx gain",
            "init 1r1t 1 1", "tune", "init", "tune", "enable both", "slot 1 linux 6001", "slot 1 off",
            "tone tx 1 18 1", "tone off", "stream duplex on"])

    def test_whole_numbers_without_exponent(self):
        self.assertEqual(zesdr.radio.number(36864000.0), "36864000")
        self.assertEqual(zesdr.radio.number(-89.75), "-89.75")
        self.assertEqual(zesdr.radio.number(0.6 * 61.44e6), "36864000")     # Not exactly whole.
        self.assertEqual(zesdr.radio.number(2.4e9 + 0.5), "2400000000.5")

    def test_failure_and_logs(self):
        with self.radio() as r:
            with self.assertRaises(zesdr.ZesdrError) as e:
                r.command("bad")
            self.assertEqual((e.exception.res, e.exception.cmd), (-22, "bad"))
            reply = r.command("loopdelay 20 -50 2.44G")
            self.assertEqual(reply["logs"], [{"log": "loopdelay", "freq_hz": 2440000000}])
            with self.assertRaises(ValueError):
                r.command("status\nreset")

    def test_busy(self):
        with self.assertRaises(zesdr.ZesdrError) as e:
            self.radio({"res": -16, "cmd": "zesdr",
                        "error": "another zesdr session drives the chip; no commands run"})
        self.assertEqual(e.exception.res, -16)
        self.assertIn("another zesdr session", str(e.exception))

    def test_session_ends(self):
        r = self.radio()
        with self.assertRaises(zesdr.ZesdrError) as e:
            r.command("end")
        self.assertIn("the session ended", str(e.exception))
        with self.assertRaises(zesdr.ZesdrError):
            r.command("status")

    def test_status_on_connect(self):
        # Radio() sends "status" on connect, so it returns once the chip is
        # powered up, the caller's lines after it.
        with self.radio() as r:
            r.command("info")
        self.service.thread.join(5)
        self.assertEqual(self.service.lines, ["status", "info"])

    def test_reconnect_keeps_the_session(self):
        # A continuous session: a setting made on one connection is read back
        # after a reconnect (the server keeps the chip's state).
        store = {}

        def stateful(line):
            words = line.split()
            if words[0] == "slot" and len(words) >= 4:
                store["port"] = int(words[3])
                return ok(line, slot=int(words[1]), port=store["port"])
            if words[0] == "slot":
                return ok(line, slot=int(words[1]), port=store.get("port", 0))
            return ok(line)

        service = FakeService(stateful, loop=True)
        self.addCleanup(service.close)
        r = zesdr.Radio(port=service.port, timeout=5)
        self.addCleanup(r.close)
        r.slot(1, 6001)
        r.reconnect()
        self.assertEqual(r.command("slot 1")["port"], 6001)
        self.assertGreaterEqual(service.connections, 2)

    def test_dropped_connection_retried(self):
        # A command that meets a dropped connection reconnects once and
        # retries on the continuous session; the retry succeeds.
        state = {"drops": 1}

        def flaky(line):
            if line == "ping":
                if state["drops"]:
                    state["drops"] -= 1
                    return None             # Drop the connection this once.
                return ok("ping", pong=1)
            return ok(line)

        service = FakeService(flaky, loop=True)
        self.addCleanup(service.close)
        with zesdr.Radio(port=service.port, timeout=5) as r:
            self.assertEqual(r.command("ping")["pong"], 1)
        self.assertEqual(service.connections, 2)

    def test_quit_stops_the_server(self):
        # quit gets its reply, then the server stops; the connection ends
        # and is not retried.
        with self.radio() as r:
            r.quit()
            self.assertIsNone(r._sock)
        self.service.thread.join(5)
        self.assertEqual(self.service.lines, ["status", "quit"])


@unittest.skipUnless(HAVE_NUMPY, "no numpy on this computer")
class TestPacking(unittest.TestCase):
    def test_round_trip(self):
        x = np.array([0, 1, -1, 1j, -1j, 0.5 - 0.25j, 1 / 2047 + 2j / 2047])
        y = iqmod.unpack(iqmod.pack(x))
        self.assertTrue(np.allclose(y, x, atol=0.71 / 2047))    # Half a step each way.

    def test_layout(self):
        # I in bits 11-0, Q in bits 23-12, the lowest byte first.
        self.assertEqual(iqmod.pack([(1 - 2j) / 2047]), bytes([0x01, 0xE0, 0xFF]))
        self.assertEqual(iqmod.pack([1 + 1j]), bytes([0xFF, 0xF7, 0x7F]))

    def test_clipped(self):
        self.assertTrue(np.allclose(iqmod.unpack(iqmod.pack([3 - 3j])), [1 - 1j]))

    def test_two_channels(self):
        x = np.array([[0.1, -0.2j], [0.3, 0.4j]])
        y = iqmod.unpack(iqmod.pack(x, 3), 3)
        self.assertEqual(y.shape, (2, 2))
        self.assertTrue(np.allclose(y, x, atol=1 / 2047))

    def test_packet_limit(self):
        self.assertEqual((iqmod.max_sets(1), iqmod.max_sets(3)), (485, 242))
        with self.assertRaises(ValueError):
            iqmod.packet(np.zeros(486))


class FakeSdr:
    """The SDR's end of the link on 127.0.0.2: answers each sample packet
    for counter 0 in full duplex with its samples delayed by `delay` sets;
    sends `extra` datagrams first."""

    def __init__(self, port, delay=3):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.2", port))
        self.delay, self.got = delay, []
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while True:
            try:
                data, peer = self.sock.recvfrom(65536)
            except OSError:
                return
            self.got.append(data)
            kind, _, sets, mask, counter = iqmod.HEADER.unpack_from(data)
            if counter == 0:
                x = iqmod.unpack(data[16:], mask)
                y = np.concatenate([np.zeros(self.delay), x[:-self.delay]])
                self.sock.sendto(iqmod.HEADER.pack(1, 0xFFFF, 0, 1, 99), peer)      # Idle.
                self.sock.sendto(iqmod.HEADER.pack(1, 0, sets, 1, 777) + iqmod.pack(y), peer)

    def close(self):
        self.sock.close()


@unittest.skipUnless(HAVE_NUMPY, "no numpy on this computer")
class TestIQ(unittest.TestCase):
    def setUp(self):
        self.service = FakeService(answers)
        self.addCleanup(self.service.close)
        self.radio = zesdr.Radio(port=self.service.port, timeout=5)
        self.addCleanup(self.radio.close)
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.sdr = FakeSdr(self.port)
        self.addCleanup(self.sdr.close)
        self.iq = zesdr.IQ(self.radio, self.port, local="127.0.0.1", peer="127.0.0.2")

    def test_slot_bound_and_off(self):
        self.assertEqual(self.iq.counter(), 123456)
        self.iq.close()
        self.radio.close()
        self.service.thread.join(5)
        self.assertEqual(self.service.lines,
                         ["status", f"slot 1 linux {self.port}", "stream", "slot 1 off"])

    def test_duplex(self):
        pulse = np.exp(2j * np.pi * 0.05 * np.arange(64)) * 0.5
        rx = self.iq.duplex(pulse)
        self.assertEqual(len(rx), 64)
        self.assertTrue(np.allclose(rx[3:], pulse[:-3], atol=1 / 2047))
        self.assertTrue(np.allclose(rx[:3], 0))
        self.iq.close()

    def test_pipelined(self):
        # The next packet out before the last reply is read: each reply in
        # its turn, delayed as sent.
        a, b = np.full(20, 0.25, np.complex64), np.full(20, -0.5j, np.complex64)
        self.iq.send(a)
        self.iq.send(b)
        self.assertTrue(np.allclose(self.iq.reply(20)[3:], a[3:], atol=1 / 2047))
        self.assertTrue(np.allclose(self.iq.reply(20)[3:], b[3:], atol=1 / 2047))
        with self.assertRaises(TimeoutError):
            self.iq.reply(20, timeout=0.1)
        self.iq.close()

    def test_receive_across_packets(self):
        for level in (0.25, 0.5):               # Two of 10 sets each come back.
            self.iq.sock.send(iqmod.packet(np.full(10, level)))
        x, counter = self.iq.receive(15, timeout=2)
        self.assertEqual((len(x), counter), (15, 777))
        self.iq.close()

    def test_receive_times_out(self):
        with self.assertRaises(TimeoutError):
            self.iq.receive(10, timeout=0.2)
        self.iq.close()

    def test_transmit_at_a_counter(self):
        self.iq.transmit(np.zeros(1000), at=5000)
        self.iq.close()
        self.sdr.thread.join(0.5)
        heads = [iqmod.HEADER.unpack_from(p) for p in self.sdr.got]
        self.assertEqual([(h[2], h[4]) for h in heads], [(485, 5000), (485, 5485), (30, 5970)])

    def test_transmit_at_once(self):
        # Any length at once: every packet for counter 0, the samples in
        # order across them.
        x = (np.arange(1000) % 2000 / 2047).astype(np.complex64)
        self.iq.transmit(x)
        self.iq.close()
        self.sdr.thread.join(0.5)
        heads = [iqmod.HEADER.unpack_from(p) for p in self.sdr.got]
        self.assertEqual([(h[2], h[4]) for h in heads], [(485, 0), (485, 0), (30, 0)])
        y = np.concatenate([iqmod.unpack(p[16:]) for p in self.sdr.got])
        self.assertTrue(np.allclose(y, x, atol=0.6 / 2047))

    def test_transmit_packs_once(self):
        # A long burst is packed in one go, before the first packet leaves;
        # for a counter, so that the fake SDR (which packs its replies to
        # packets at once) packs nothing meanwhile.
        calls = []
        real = iqmod.pack
        iqmod.pack = lambda *a: calls.append(1) or real(*a)
        self.addCleanup(setattr, iqmod, "pack", real)
        self.iq.transmit(np.zeros(10000), at=5000)
        self.assertEqual(len(calls), 1)

    def test_transmit_beyond_the_ring(self):
        with self.assertRaises(ValueError):
            self.iq.transmit(np.zeros(iqmod.RING_SIZE // 3))


def datagram(slot, counter, index, count, start, size, values, width=16, scale=0, shift=0, n=13):
    head = swmod.HEADER.pack(3, width, n, slot, scale, shift, counter, index, count, start, size)
    return head + np.asarray(values, dtype=">u2" if width == 16 else np.uint8).tobytes()


@unittest.skipUnless(HAVE_NUMPY, "no numpy on this computer")
class TestSpectrumEngine(unittest.TestCase):
    def test_full_scale_tone_at_0_dbfs(self):
        # 44061 is a full-scale tone at N = 13 (ZeSDR's SPE-VAL-002).
        block = swmod.parse(datagram(0, 1, 0, 1, 4096, 1, [44061]))
        db = 10 * np.log10(block["power"][0] / swmod.full_scale_power(13))
        self.assertAlmostEqual(db, 0, delta=0.3)

    def test_8_bit_and_linear(self):
        b8 = swmod.parse(datagram(0, 1, 0, 1, 0, 1, [172], width=8))
        b16 = swmod.parse(datagram(0, 1, 0, 1, 0, 1, [172 << 8]))
        self.assertEqual(b8["power"][0], b16["power"][0])
        lin = swmod.parse(datagram(0, 1, 0, 1, 0, 2, [3, 0xFFFF], scale=1, shift=2))
        self.assertEqual(list(lin["power"]), [12.0**2, (0xFFFF * 4.0) ** 2])

    def test_scan_and_spectrum(self):
        service = FakeService(answers)
        self.addCleanup(service.close)
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.2", 0))
        port = probe.getsockname()[1]
        with zesdr.Radio(port=service.port, timeout=5) as radio:
            sw = zesdr.SpectrumEngine(radio, port, local="127.0.0.1", peer="127.0.0.2")
            sw.start([2.42e9, 2.465e9], blocks=(1024, 3072, 2))
            self.assertEqual(sw.fft_size, 13)
            send = lambda d: probe.sendto(d, ("127.0.0.1", port))   # noqa: E731
            send(datagram(1, 50, 1, 2, 1024, 3072, np.full(3072, 30000)))   # Slot 1, half a frame.
            send(datagram(0, 40, 0, 2, 1024, 3072, np.full(3072, 20000)))
            send(datagram(0, 40, 1, 2, 1024, 3072, np.full(3072, 20000)))
            send(datagram(1, 50, 0, 2, 1024, 3072, np.full(3072, 30000)))
            f, db = sw.spectrum(timeout=2)
            sw.close()
        probe.close()
        service.thread.join(5)
        self.assertEqual(service.lines[0:6], ["status", f"slot 3 linux {port}", "fastlock 0 2420000000", "fastlock 1 2465000000",
                                              "spectrum 2 10240 2048 scan_wait 6144000 blocks 1024 3072 2 16",
                                              "rx rate"])
        self.assertEqual(service.lines[-2:], ["spectrum off", "slot 3 off"])
        self.assertTrue(np.all(np.diff(f) > 0))
        step = 61.44e6 / 8192
        self.assertAlmostEqual(f[0], 2.42e9 + (1024 - 4096) * step)
        self.assertAlmostEqual(f[-1], 2.465e9 + (7167 - 4096) * step)
        low, high = db[f < 2.4425e9], db[f > 2.4425e9]
        self.assertLess(low.max(), high.min())   # Each band from its own slot.


if __name__ == "__main__":
    unittest.main()
