#
# test_packages.py: the packages.yaml subset: written and read back, the files'
# order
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
# packages.py writes what it reads: release, arch, want, the mini root
# filesystem and the packages survive a round trip; files() lists the mini
# root filesystem first; the repository's own packages.yaml reads.

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import packages  # noqa: E402

DATA = {"release": "v3.24", "arch": "armhf", "want": ["python3", "pyc"],
        "minirootfs": {"file": "m.tar.gz", "url": "https://x/m.tar.gz", "sha256": "aa"},
        "packages": [{"name": "a", "version": "1-r0", "file": "a-1-r0.apk", "url": "https://x/a", "sha256": "bb"},
                     {"name": "libstdc++", "version": "2-r1", "file": "libstdc++-2-r1.apk",
                      "url": "https://x/libstdc%2B%2B-2-r1.apk", "sha256": "cc"}]}


class Packages(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "packages.yaml"
            packages.write(path, DATA)
            self.assertEqual(packages.read(path), DATA)

    def test_leave_out_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "packages.yaml"
            packages.write(path, dict(DATA, leave_out=["py3-qt5", "x"]))
            self.assertIn("leave_out: [py3-qt5, x]\n", path.read_text())
            self.assertEqual(packages.read(path)["leave_out"], ["py3-qt5", "x"])

    def test_builder_pypi_and_check(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "packages.yaml"
            entry = {"name": "msgspec", "version": "0.22.0", "file": "msgspec-0.22.0.tar.gz",
                     "url": "https://x/msgspec-0.22.0.tar.gz", "sha256": "dd"}
            data = dict(DATA, check=["numpy", "zesdr"], build_want=["binutils"],
                        build_packages=[dict(entry, name="binutils", file="b.apk")], pypi=[entry])
            packages.write(path, data)
            self.assertEqual(packages.read(path), data)
            self.assertEqual(packages.files(data, "pypi"), [("msgspec-0.22.0.tar.gz", entry["url"], "dd")])
            self.assertEqual(packages.files(data, "build_packages"), [("b.apk", entry["url"], "dd")])

    def test_files_minirootfs_first(self):
        self.assertEqual(packages.files(DATA)[0], ("m.tar.gz", "https://x/m.tar.gz", "aa"))
        self.assertEqual(len(packages.files(DATA)), 3)

    def test_the_repository_list(self):
        data = packages.read(ROOT / "packages.yaml")
        self.assertIn("python3", data["want"])
        self.assertTrue(all(len(p["sha256"]) == 64 for p in data["packages"]))

    def test_refused(self):
        with self.assertRaises(packages.FormatError):
            packages.parse("  indented: first\n")


if __name__ == "__main__":
    unittest.main()
