#
# iq.py: IQ samples to and from the radio over the board's own link, as
# complex numpy arrays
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
# The gateware's IQ stream is slot 1 of its network path. Bound to Linux
# (`slot 1 linux PORT`), its packets go between Linux's end of the board's
# own link, 192.0.2.1:PORT, and the SDR's, 192.0.2.2:PORT, and never reach
# the wire; a container shares the board's network, so it has them too.
# The packet (ZeSDR's IQ stream,
# https://github.com/bitqan-ae/ZeSDR/blob/main/docs/contributor/gateware/iq-stream.md):
# a 16-byte header, then per sample set I and Q of each channel, 12 bits
# each in 3 bytes. Here, and only here, the 12-bit integers become complex
# samples and back, unpacked in int16 vectors: complex64 (float32 holds 12
# bits exactly), full scale 1.0 (2047), a set of two channels a row of two.
#
# The stream's one sample counter serves both directions: a packet sent
# for counter N plays at instant N (0: at once), samples of any length go
# out as packets back to back (IQ.transmit), and in full duplex
# (`stream duplex on`) the radio returns, for every packet it plays, the
# samples received at the same instants: receive and transmit are coherent.

import socket
import struct

import numpy as np

LINUX, SDR = "192.0.2.1", "192.0.2.2"      # The board's own link.
PORT = 6001
FULL_SCALE = 2047                          # A 12-bit sample's largest.
PAYLOAD = 1472                             # A datagram's, at the MTU of 1500.
HEADER = struct.Struct(">HHHHQ")           # type, free_kb, sets, channels, counter
TYPE_SAMPLES = 1
FREE_MORE = 0xFFFF                         # "Keep sending": no flow control from here.
RECEIVE_BUFFER = 8 * 2**20
RING_SIZE = 64 * 2**20                     # The gateware's transmit ring (IQ-RING-001).


def channel_count(mask):
    return bin(mask).count("1")


def max_sets(mask):
    """Sets one packet holds: 485 of one channel, 242 of two."""
    return (PAYLOAD - HEADER.size) // (3 * channel_count(mask))


def pack(samples, mask=1):
    """Complex samples (full scale 1.0), a set a row, as the packet's bytes:
    rounded and clipped to 12 bits, in int16 vectors."""
    x = np.asarray(samples).astype(np.complex64, copy=False).reshape(-1) * np.float32(FULL_SCALE)
    i = np.clip(np.rint(x.real), -FULL_SCALE, FULL_SCALE).astype(np.int16)
    q = np.clip(np.rint(x.imag), -FULL_SCALE, FULL_SCALE).astype(np.int16)
    out = np.empty((len(x), 3), dtype=np.uint8)
    out[:, 0] = i                                   # I's bits 7-0,
    out[:, 1] = (i >> 8 & 0x0F) | (q << 4 & 0xF0)   # I's 11-8 and Q's 3-0,
    out[:, 2] = q >> 4                              # Q's 11-4.
    return out.tobytes()


def unpack(data, mask=1):
    """The packet's sample bytes as complex64 samples (full scale 1.0): one
    channel a vector, two a row of two per set. The 12-bit fields in int16,
    sign-extended by a shift up and back."""
    b = np.frombuffer(data, dtype=np.uint8, count=len(data) // 3 * 3).reshape(-1, 3).astype(np.int16)
    i = ((b[:, 0] | b[:, 1] << 8) << 4) >> 4
    q = ((b[:, 1] >> 4 | b[:, 2] << 4) << 4) >> 4
    x = np.empty(len(b), dtype=np.complex64)
    x.real, x.imag = i, q
    x *= np.float32(1 / FULL_SCALE)
    n = channel_count(mask)
    return x if n == 1 else x.reshape(-1, n)


def packet(samples, counter=0, mask=1):
    data = pack(samples, mask)
    sets = len(data) // (3 * channel_count(mask))
    if sets > max_sets(mask):
        raise ValueError(f"{sets} sets: a packet holds {max_sets(mask)} of these channels")
    return HEADER.pack(TYPE_SAMPLES, FREE_MORE, sets, mask, counter) + data


def parse(datagram):
    """(counter, mask, samples) of a sample packet; None for anything else
    (the header alone the radio sends while idle, another type)."""
    if len(datagram) < HEADER.size:
        return None
    kind, _, sets, mask, counter = HEADER.unpack_from(datagram)
    if kind != TYPE_SAMPLES or not sets or not mask:
        return None
    data = datagram[HEADER.size:HEADER.size + 3 * sets * channel_count(mask)]
    return counter, mask, unpack(data, mask)


class IQ:
    """The IQ stream bound to this program: slot 1 to Linux on `port`.
    Channels are masks: 1 channel 1, 2 channel 2, 3 both."""

    def __init__(self, radio, port=PORT, *, slot=1, local=LINUX, peer=SDR):
        self.radio, self.slot_number = radio, slot
        radio.slot(slot, port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RECEIVE_BUFFER)
        self.sock.bind((local, port))
        self.sock.connect((peer, port))     # Only the slot's packets arrive.

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        """The socket closed and the slot switched off."""
        if self.sock is not None:
            self.sock.close()
            self.sock = None
            try:
                self.radio.slot(self.slot_number)
            except Exception:           # The session may have ended first.
                pass

    def counter(self):
        """The sample counter now."""
        return self.radio.stream()["counter"]

    def drain(self):
        """Drops what has arrived and not been read."""
        self.sock.setblocking(False)
        try:
            while True:
                self.sock.recv(65536)
        except BlockingIOError:
            pass
        finally:
            self.sock.setblocking(True)

    def transmit(self, samples, at=0, mask=1):
        """Sends samples of any length to play from counter `at` on, or at
        once (0). They are packed in one go, split into as many packets as
        they need (each for the counter of its first set, or 0), and the
        packets then sent in one tight loop, so they play back to back: the
        gateware follows a packet waiting at once on without a pause.

        At once holds while the loop sends faster than the samples play,
        about 31 µs a packet on the board: at 4 MSPS a packet of one channel
        plays 121 µs, at 61.44 MSPS 8 µs, where only a counter (a few ms
        ahead) keeps them together. Refused: more than the ring holds."""
        x = np.asarray(samples, dtype=np.complex64).reshape(-1, channel_count(mask))
        step, size = max_sets(mask), 3 * channel_count(mask)
        data = pack(x, mask)
        if len(data) + HEADER.size * -(-len(x) // step) > RING_SIZE:
            raise ValueError(f"{len(x)} sets: more than the transmit ring's {RING_SIZE >> 20} MiB")
        datagrams = [HEADER.pack(TYPE_SAMPLES, FREE_MORE, min(step, len(x) - first), mask,
                                 at + first if at else 0) + data[first * size:(first + step) * size]
                     for first in range(0, len(x), step)]
        for d in datagrams:
            self.sock.send(d)

    def receive(self, sets, timeout=1.0):
        """The next `sets` sets that arrive, packet after packet, and the
        counter of the first: (samples, counter). The stream sends them
        while `stream rx CHANNELS` is on; a gap shows as a jump of the
        counters, which this does not fill. TimeoutError if they do not
        all come in time."""
        parts, have, first = [], 0, None
        self.sock.settimeout(timeout)
        try:
            while have < sets:
                got = parse(self.sock.recv(65536))
                if got is None:
                    continue
                counter, mask, x = got
                first = counter if first is None else first
                parts.append(x)
                have += len(x)
        except socket.timeout:
            raise TimeoutError(f"{have} of {sets} sets received") from None
        finally:
            self.sock.settimeout(None)
        return np.concatenate(parts)[:sets], first

    def duplex(self, samples, mask=1, timeout=0.1):
        """One packet sent at once and its reply in full duplex: the samples
        received at the same instants, as many sets, on the receive channels
        `stream rx` set. TimeoutError when none comes (a lost datagram, or
        the packet expired)."""
        self.send(samples, mask)
        return self.reply(len(samples), timeout)

    def send(self, samples, mask=1):
        """One packet sent at once, its reply left for reply(): so that the
        next goes out while the last reply is worked on."""
        self.sock.send(packet(np.asarray(samples, dtype=np.complex64), 0, mask))

    def reply(self, sets, timeout=0.1):
        """The next reply of `sets` sets in full duplex (duplex's second half);
        TimeoutError when none comes."""
        self.sock.settimeout(timeout)
        try:
            while True:
                got = parse(self.sock.recv(65536))
                if got is not None and len(got[2]) == sets:
                    return got[2]
        except socket.timeout:
            raise TimeoutError("no reply in full duplex") from None
        finally:
            self.sock.settimeout(None)
