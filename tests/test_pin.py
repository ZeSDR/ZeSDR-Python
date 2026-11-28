#
# test_pin.py: pin.py's resolution of dependencies, offline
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
# pin.py's resolve() on a stand-in package index: dependencies by name and
# by what packages provide (so:, cmd:), conflicts (!) ignored, what is
# installed already left out, install_if packages added when all their
# conditions are present (the *-pyc ones), a package left out never taken,
# an unknown dependency refused.

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import pin  # noqa: E402

INDEX = pin.parse_index("""P:python3
V:3.14.10-r2
D:so:libc.musl-armhf.so.1 so:libffi.so.8 !python2

P:libffi
V:3.8.2-r0
p:so:libffi.so.8=8.1.4

P:musl
V:1.2.6-r0
p:so:libc.musl-armhf.so.1=1

P:pyc
V:3.14.10-r2

P:python3-pyc
V:3.14.10-r2
i:python3=3.14.10-r2 pyc
D:python3-pycache-pyc0

P:python3-pycache-pyc0
V:3.14.10-r2

P:py3-numpy
V:2.4.6-r0
D:python3 so:libopenblas.so.3

P:openblas
V:0.3.30-r2
p:so:libopenblas.so.3=3
""", "main")


class Resolve(unittest.TestCase):
    def test_dependencies_and_install_if(self):
        chosen = pin.resolve(INDEX, ["py3-numpy", "pyc"], installed={"musl"})
        self.assertEqual(chosen, {"py3-numpy", "python3", "libffi", "openblas", "pyc",
                                  "python3-pyc", "python3-pycache-pyc0"})

    def test_no_install_if_without_its_conditions(self):
        chosen = pin.resolve(INDEX, ["python3"], installed={"musl"})
        self.assertEqual(chosen, {"python3", "libffi"})

    def test_left_out(self):
        # Never taken, though python3 needs it; nor an install_if package.
        chosen = pin.resolve(INDEX, ["py3-numpy", "pyc"], installed={"musl"},
                             leave_out={"libffi", "python3-pyc"})
        self.assertEqual(chosen, {"py3-numpy", "python3", "openblas", "pyc"})

    def test_unknown(self):
        with self.assertRaises(KeyError):
            pin.resolve(INDEX, ["py3-nonexistent"], installed=set())


if __name__ == "__main__":
    unittest.main()
