#
# test_card.py: the card's files: AUTOEXEC.BAT, config.json, the app beside
# them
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
# The card in sdcard/: AUTOEXEC.BAT starts with #!, starts HELLO with
# zesdr-launch, and has no carriage returns; config.json is JSON whose
# program is in the card's HELLO/www (at the board's path /media/sd/HELLO),
# with a PID namespace (so that the container stops whole) and HOME and
# TMPDIR in zesdr-launch's /media/temp; registers.json names the register's
# offset.

import json
import unittest
from pathlib import Path

CARD = Path(__file__).resolve().parent.parent / "sdcard"


class Card(unittest.TestCase):
    def test_autoexec(self):
        text = (CARD / "AUTOEXEC.BAT").read_bytes()
        self.assertTrue(text.startswith(b"#!/bin/sh\n"))
        self.assertNotIn(b"\r", text)
        self.assertIn(b'sudo zesdr-launch start "$AUTOEXEC_DIR/HELLO"', text)

    def test_config(self):
        config = json.loads((CARD / "HELLO" / "config.json").read_text())
        program = config["process"]["args"][-1]
        self.assertTrue(program.startswith("/media/sd/HELLO/"))
        self.assertTrue((CARD / "HELLO" / program.removeprefix("/media/sd/HELLO/")).is_file())
        self.assertEqual(config["root"], {"path": "rootfs", "readonly": True})
        self.assertIn({"type": "pid"}, config["linux"]["namespaces"])
        self.assertIn("HOME=/media/temp", config["process"]["env"])
        self.assertIn("TMPDIR=/media/temp", config["process"]["env"])

    def test_registers(self):
        self.assertEqual(json.loads((CARD / "HELLO" / "www" / "registers.json").read_text()),
                         {"data_clk_hz": 0x20})


if __name__ == "__main__":
    unittest.main()
