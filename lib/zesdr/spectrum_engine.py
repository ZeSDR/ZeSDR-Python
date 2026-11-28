#
# spectrum_engine.py: the gateware's spectrum engine, its spectra in dBFS as
# numpy arrays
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
# The spectrum engine hops the receive LO through up to eight fast-lock
# profiles (frequency slots) and sends each slot's FFT of 2^N points, made in
# the gateware, as datagrams on slot 3 (ZeSDR's spectrum engine,
# https://github.com/bitqan-ae/ZeSDR/blob/main/docs/contributor/gateware/spectrum_engine.md:
# the datagram, the scales). It needs the chip in 1R1T, usually at
# 61.44 MSPS, all in the same session. A datagram is a 22-byte header and a
# block of bins; bin b of a frame lies at LO + (b - M/2) * rate / M. The
# log scale's value v (16 bits) is Mitchell's log2 |X|^2 in 1/1024:
# |X|^2 = 2^e * (1 + f), e = v >> 10, f = (v & 1023) / 1024. dBFS here is
# against a full-scale tone in its bin, (2^(4-h) * 2047 * M * 0.35875)^2,
# h = max(0, N - 8), the window's coherent gain 0.35875.

import socket
import struct

import numpy as np

from .iq import LINUX, RECEIVE_BUFFER, SDR

PORT = 6003
HEADER = struct.Struct(">HBBBBBxQBBHH")
TYPE_SPECTRUM = 3
WINDOW_GAIN = 0.35875                   # The four-term Blackman-Harris window's.


def full_scale_power(fft_size):
    """|X|^2 of a full-scale tone in its bin, at N = fft_size."""
    h = max(0, fft_size - 8)
    return (2.0 ** (4 - h) * 2047 * 2**fft_size * WINDOW_GAIN) ** 2


def parse(datagram):
    """A spectrum block as a dict (its header's fields, "power": |X|^2 per
    bin); None for anything else."""
    if len(datagram) < HEADER.size:
        return None
    (kind, width, fft_size, slot, scale, shift, counter, index, count,
     start, size) = HEADER.unpack_from(datagram)
    if kind != TYPE_SPECTRUM or width not in (8, 16):
        return None
    data = datagram[HEADER.size:HEADER.size + size * width // 8]
    v = np.frombuffer(data, dtype=">u2" if width == 16 else np.uint8).astype(np.int64)
    if scale == 0:                      # log2 |X|^2 in 1/1024.
        v = v if width == 16 else v << 8
        power = np.ldexp(1 + (v & 1023) / 1024, v >> 10)
    else:                               # |X| shifted right.
        power = (v.astype(float) * 2.0 ** (shift + (0 if width == 16 else 8))) ** 2
    return {"fft_size": fft_size, "slot": slot, "counter": counter, "index": index, "count": count,
            "start": start, "size": size, "power": power}


class SpectrumEngine:
    """The spectrum engine's spectra on slot 3, bound to Linux on `port`."""

    def __init__(self, radio, port=PORT, *, slot=3, local=LINUX, peer=SDR):
        self.radio, self.slot_number = radio, slot
        self.los, self.fft_size, self.rate = [], None, None
        radio.slot(slot, port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RECEIVE_BUFFER)
        self.sock.bind((local, port))
        self.sock.connect((peer, port))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def start(self, los, dwell=10240, delay=2048, scan_wait=6144000, blocks=None):
        """The scan of the LOs in Hz (1 to 8), each stored as a fast-lock
        profile first: `dwell` samples a slot, `delay` of them left out
        after each hop, `scan_wait` after each series (100 ms at
        61.44 MSPS); blocks (start, size, count) of 16-bit bins, or the
        whole spectrum."""
        self.los = [float(lo) for lo in los]
        for n, lo in enumerate(self.los):
            self.radio.command(f"fastlock {n} {int(lo)}")
        line = f"spectrum {len(self.los)} {dwell} {delay} scan_wait {scan_wait}"
        if blocks:
            line += " blocks {} {} {} 16".format(*blocks)
        reply = self.radio.command(line)
        self.fft_size = reply["fft_size"]
        self.rate = self.radio.rx.rate
        return reply

    def stop(self):
        return self.radio.command("spectrum off")

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None
            try:
                self.stop()
                self.radio.slot(self.slot_number)
            except Exception:
                pass

    def frequencies(self, slot, bins):
        """The frequencies in Hz of a slot's centred bins."""
        m = 2**self.fft_size
        return self.los[slot] + (np.asarray(bins) - m / 2) * self.rate / m

    def scan(self, timeout=2.0):
        """One whole frame of every slot, the first to come complete:
        a list per slot of (frequencies, dBFS)."""
        frames, done = {}, {}
        self.sock.settimeout(timeout)
        try:
            while len(done) < len(self.los):
                block = parse(self.sock.recv(65536))
                if block is None or block["slot"] in done or block["slot"] >= len(self.los):
                    continue
                key = (block["counter"], block["slot"])
                frames.setdefault(key, {})[block["index"]] = block
                if len(frames[key]) == block["count"]:
                    whole = frames.pop(key)
                    done[block["slot"]] = [whole[i] for i in range(block["count"])]
        except socket.timeout:
            raise TimeoutError(f"{len(done)} of {len(self.los)} slots' frames received") from None
        finally:
            self.sock.settimeout(None)
        full = full_scale_power(self.fft_size)
        out = []
        for slot in range(len(self.los)):
            blocks = done[slot]
            bins = np.concatenate([b["start"] + b["index"] * b["size"] + np.arange(b["size"])
                                   for b in blocks])
            power = np.concatenate([b["power"] for b in blocks])
            out.append((self.frequencies(slot, bins), 10 * np.log10(np.maximum(power, 1) / full)))
        return out

    def spectrum(self, timeout=2.0):
        """One scan joined into one spectrum, (frequencies, dBFS) in order:
        where slots overlap, each frequency from the slot whose LO is
        nearest, so the bands meet halfway between their LOs."""
        parts = []
        los = np.array(self.los)
        for slot, (f, db) in enumerate(self.scan(timeout)):
            nearest = np.argmin(np.abs(f[:, None] - los[None, :]), axis=1) == slot
            parts.append((f[nearest], db[nearest]))
        f = np.concatenate([p[0] for p in parts])
        db = np.concatenate([p[1] for p in parts])
        order = np.argsort(f)
        return f[order], db[order]
