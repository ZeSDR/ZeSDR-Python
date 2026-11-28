#
# radio.py: the session with the board's zesdr service, the radio's
# settings as Python attributes and methods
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
# The board runs a zesdr TCP listen server on 127.0.0.1:9361 (zesdr
# --listen, started on demand by the notebooks card). It owns the AD9361
# and serves one client at a time: one command a line in, one JSON line a
# reply out, each followed by a prompt "> " (two bytes, no newline), so a
# client reads until it sees the prompt and is then in sync (ZeSDR's zesdr
# page, https://github.com/bitqan-ae/ZeSDR/blob/main/docs/user/zesdr.md, has
# the commands and their fields). The chip is powered up on the first
# client's connect (reset, init in 2R2T, the data port tuned) and the
# session is continuous: it keeps the chip's state across a disconnect and
# reconnect, so a new Radio() after a crashed kernel finds the radio as it
# was. A fresh connection takes over the previous one, so a stale session is
# reclaimed at once. The chip is held in reset only by quit/exit or the
# server stopping. If a command finds the connection gone (a take-over, the
# server restarted), the session reconnects once and retries it.

import json
import socket

HOST, PORT = "127.0.0.1", 9361
TIMEOUT_S = 60                          # The power-up and loopdelay take seconds.
PROMPT = b"> "                          # The server's prompt: no newline.


class ZesdrError(Exception):
    """A command zesdr refused or that failed: `res` (a negative errno),
    `cmd` and zesdr's `error` sentence."""

    def __init__(self, reply):
        self.reply = reply
        self.res, self.cmd = reply.get("res"), reply.get("cmd")
        super().__init__(f"{self.cmd}: {reply.get('error')} ({self.res})")


class _Disconnected(Exception):
    """The connection closed under us (a take-over, or the server stopped);
    command() reconnects to the continuous session and retries once."""


def number(value):
    """A number as zesdr takes it: plain decimals, no exponent; whole within
    a millionth without a fraction."""
    value = float(value)
    if abs(value - round(value)) < 1e-6:
        return str(round(value))
    return f"{value:.6f}".rstrip("0")


class _Setting:
    """One of rx/tx lo, rate, bandwidth: read and set as an attribute."""

    def __init__(self, name, field):
        self.name, self.field = name, field

    def __get__(self, path, owner=None):
        return path.radio.command(f"{path.name} {self.name}")[self.field]

    def __set__(self, path, value):
        path.radio.command(f"{path.name} {self.name} {number(value)}")


class _Path:
    """Receive (radio.rx) or transmit (radio.tx): frequencies in Hz."""

    lo = _Setting("lo", "lo_hz")
    rate = _Setting("rate", "rate_hz")
    bandwidth = _Setting("bandwidth", "bandwidth_hz")

    def __init__(self, radio, name):
        self.radio, self.name = radio, name

    @property
    def gain(self):
        """Both channels' gain in dB: receive whole dB, transmit 0 to
        -89.75 in steps of 0.25 (its attenuation, negative)."""
        return [mdb / 1000 for mdb in self.radio.command(f"{self.name} gain")["gain_mdb"]]

    @gain.setter
    def gain(self, db):
        self.radio.command(f"{self.name} gain {number(db)}")


class Radio:
    """A zesdr session. As a context manager it closes the socket with the
    block (the chip stays powered: the session is continuous, ended only by
    the server)."""

    def __init__(self, host=HOST, port=PORT, timeout=TIMEOUT_S):
        self._host, self._port, self._timeout = host, port, timeout
        self._sock, self._buf = None, b""
        self.rx, self.tx = _Path(self, "rx"), _Path(self, "tx")
        self._sock = socket.create_connection((host, port), timeout=timeout)
        try:
            self._sync()        # The power-up's failure, or a busy chip, shows here.
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _recv(self):
        """More bytes into the buffer; _Disconnected at the end of the
        stream."""
        try:
            data = self._sock.recv(4096)
        except OSError as exc:
            raise _Disconnected() from exc
        if not data:
            raise _Disconnected()
        self._buf += data

    def _read_line(self):
        """One newline-terminated line from the buffer (the newline dropped),
        reading more as needed."""
        while b"\n" not in self._buf:
            self._recv()
        line, self._buf = self._buf.split(b"\n", 1)
        return line.decode("utf-8")

    def _read_prompt(self):
        """Read until the buffer ends with the prompt, then clear it: the
        session is in sync, ready for the next command."""
        while not self._buf.endswith(PROMPT):
            self._recv()
        self._buf = b""

    def _sync(self):
        """Read the server's prompt (sent on connect, after the lazy
        power-up). A power-up failure or a busy chip arrives instead as one
        JSON line, then the server closes: raise it."""
        try:
            while not self._buf.endswith(PROMPT):
                if b"\n" in self._buf:
                    line, self._buf = self._buf.split(b"\n", 1)
                    raise ZesdrError(json.loads(line))
                self._recv()
            self._buf = b""
        except _Disconnected:
            raise ZesdrError({"res": -104, "cmd": "zesdr",
                              "error": "the session ended before the prompt"})

    def reconnect(self):
        """Re-open the connection to the continuous session (a new kernel, or
        after a take-over); the chip keeps its state. Takes over whoever
        held it."""
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock, self._buf = None, b""
        self._sock = socket.create_connection((self._host, self._port),
                                              timeout=self._timeout)
        self._sync()

    def command(self, line):
        """Any zesdr command; its reply as a dict, the log lines a command
        writes before it (loopdelay's) in "logs". ZesdrError on a failure.
        A dropped connection is reconnected once and the line retried."""
        if "\n" in line or "\r" in line:
            raise ValueError("one command, one line")
        cmd = (line.split() or [""])[0]
        if self._sock is None:
            raise ZesdrError({"res": -107, "cmd": cmd,
                              "error": "the session is closed"})
        try:
            return self._exchange(line)
        except _Disconnected:
            pass                        # Reconnect to the continuous session and retry.
        try:
            self.reconnect()
        except Exception:
            self.close()
            raise ZesdrError({"res": -104, "cmd": cmd,
                              "error": "the session ended and could not be reopened"})
        try:
            return self._exchange(line)
        except _Disconnected:
            self.close()
            raise ZesdrError({"res": -104, "cmd": cmd, "error": "the session ended"})

    def _exchange(self, line):
        """Write the line, read its reply (log lines first, then the res
        line), then consume the prompt. _Disconnected if the socket closes."""
        try:
            self._sock.sendall((line + "\n").encode("utf-8"))
        except OSError as exc:
            raise _Disconnected() from exc
        logs = []
        while True:
            reply = json.loads(self._read_line())
            if "log" in reply and "res" not in reply:
                logs.append(reply)
                continue
            break
        if reply.get("cmd") not in ("quit", "exit"):
            self._read_prompt()         # quit/exit stop the server: no prompt follows.
        if logs:
            reply["logs"] = logs
        if reply["res"] != 0:
            # A command's error does not end the continuous session (the chip
            # stays powered); only a no-session reply (busy, no power-up) does.
            if reply.get("cmd") == "zesdr":
                self.close()
            raise ZesdrError(reply)
        return reply

    def close(self):
        """The connection is closed. The chip stays powered: the session is
        continuous, ended by quit/exit or the server, not by a disconnect."""
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock, self._buf = None, b""

    # The commands most programs use; command() reaches every other.

    def init(self, mode="2r2t", rx=1, tx=1, tune=True):
        """The chip set up anew (it is reset): "2r2t", or "1r1t" with one
        receive and one transmit channel (1 or 2, any pairing, up to
        61.44 MSPS); then the data port tuned, as every set-up needs."""
        reply = self.command("init" if mode == "2r2t" else f"init {mode} {rx} {tx}")
        if tune:
            self.command("tune")
        return reply

    def enable(self, what=None):
        """Which directions are on (1 rx, 2 tx, 4 reset), or switch: "rx",
        "tx", "both", "off"."""
        return self.command("enable" if what is None else f"enable {what}")["enable"]

    def stream(self, *words):
        """The IQ stream's state, after `stream WORDS...` when given."""
        return self.command(" ".join(("stream",) + tuple(str(w) for w in words)))

    def slot(self, n, port=None):
        """Slot n bound to Linux on the board at port, or off (None)."""
        return self.command(f"slot {n} linux {port}" if port else f"slot {n} off")

    def status(self):
        return self.command("status")

    def quit(self):
        """The server stops: the chip is held in reset. The connection ends
        with it."""
        try:
            self.command("quit")
        except ZesdrError:
            pass                        # The server may close before the reply.
        self.close()

    def tone(self, fraction=None, level_db=0, channels=None):
        """The chip's test tone into its transmit path at fraction/32 of
        the rate, level_db (0, 6, 12, 18) below full scale; None: off."""
        if fraction is None:
            return self.command("tone off")
        return self.command(f"tone tx {fraction} {level_db}" + (f" {channels}" if channels else ""))
