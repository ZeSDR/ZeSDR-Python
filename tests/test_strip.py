#
# test_strip.py: strip.py's rules on a made-up root: what each removes, and
# what stays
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
# A root with one path for every rule and the paths that must stay (the
# bytecode and the sources beside it, jedi's type stubs, numpy.testing,
# the libraries, what a link points to outside a removed directory); after
# apply(): each rule's paths gone, counted with their bytes, the rest there,
# a link into a removed directory removed as a link, never followed;
# programs for other platforms told by their headers; packages.yaml's
# remove: list.

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import strip  # noqa: E402

SITE = "usr/lib/python3.14/site-packages"
GONE = [
    f"{SITE}/numpy/_core/tests/test_x.py", f"{SITE}/scipy/test/t.py",
    "usr/lib/python3.14/test/test_os.py", "usr/lib/python3.14/tkinter/__init__.py",
    "usr/lib/python3.14/ensurepip/__init__.py", "usr/lib/python3.14/pydoc_data/topics.py",
    "usr/lib/python3.14/config-3.14-arm-linux-musleabihf/libpython3.14.a",
    "usr/include/python3.14/Python.h", "usr/lib/pkgconfig/python3.pc",
    f"{SITE}/numpy/_core/include/numpy/ndarrayobject.h", "usr/lib/libz.a",
    "usr/share/doc/x/README", "usr/share/man/man1/x.1", "usr/share/locale/de/LC_MESSAGES/x.mo",
    f"{SITE}/scipy/x.c", f"{SITE}/scipy/y.pyx", f"{SITE}/scipy/y.pxd",
    f"{SITE}/numpy/__init__.pyi", f"{SITE}/marimo/_static/app.js.map",
    f"{SITE}/x/__pycache__/a.cpython-314.opt-1.pyc",
    f"{SITE}/matplotlib/mpl-data/sample_data/data.csv",
    "var/cache/apk/x", "tmp/scratch", "root/.cache/pip/x",
]
STAYS = [
    f"{SITE}/x/a.py", f"{SITE}/x/__pycache__/a.cpython-314.pyc",
    f"{SITE}/jedi/third_party/typeshed/stdlib/os.pyi", f"{SITE}/numpy/testing/__init__.py",
    f"{SITE}/matplotlib/mpl-data/fonts/ttf/DejaVuSans.ttf", f"{SITE}/marimo/_static/app.js",
    "usr/lib/libz.so.1", "usr/lib/python3.14/os.py", "usr/lib/python3.14/unittest/__init__.py",
    "usr/bin/python3",
]


class Rules(unittest.TestCase):
    def test_apply(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "root"
            for path in GONE + STAYS:
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_bytes(b"x" * 10)
            (root / "usr/lib/pythonlink").symlink_to(root / "usr/lib/python3.14/tkinter")
            outside = Path(d) / "outside"
            outside.mkdir()
            (outside / "keep").write_text("k")
            (root / "tmp/out").symlink_to(outside)
            report = {what: (removed, count) for what, removed, count in strip.apply(root)}
            for path in GONE:
                self.assertFalse((root / path).exists(), path)
            for path in STAYS:
                self.assertTrue((root / path).exists(), path)
            self.assertTrue((outside / "keep").exists())          # A link is not followed.
            self.assertFalse((root / "tmp/out").is_symlink())    # The link itself goes.
            self.assertEqual(report["source maps"], (10, 1))
            self.assertEqual(report["type stubs"], (10, 1))
            self.assertEqual({rule[0] for rule in strip.RULES} | {"programs for other platforms",
                             "the repository's own (packages.yaml's remove:)"}, set(report))

    def test_foreign_programs_and_own_removals(self):
        # Told by their headers: ELF for x86-64 and AArch64, Windows' PE, a
        # Mach-O go; ARM's ELF, an MZ text without a PE header, scripts stay.
        # packages.yaml's remove: takes directories and files alike.
        import struct

        def elf(machine):
            head = bytearray(64)
            head[:6] = b"\x7fELF\x01\x01"
            struct.pack_into("<H", head, 18, machine)
            return bytes(head)

        pe = bytearray(128)
        pe[:2] = b"MZ"
        struct.pack_into("<I", pe, 60, 64)
        pe[64:68] = b"PE\0\0"
        files = {"x/rg": elf(62), "x/rg-arm64": elf(183), "x/rg.exe": bytes(pe),
                 "x/rg-mac": b"\xcf\xfa\xed\xfe" + bytes(60), "x/lib.so": elf(40),
                 "x/notes.txt": b"MZ, the start of a text" + bytes(60), "x/run.sh": b"#!/bin/sh\n" + bytes(60),
                 "pkg/_lsp/index.cjs": b"js", "pkg/extra.bin": b"b"}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "root"
            for name, data in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(data)
            report = {what: (b, n) for what, b, n in strip.apply(root, ["pkg/_lsp", "pkg/*.bin"])}
            left = sorted(q.relative_to(root).as_posix() for q in root.rglob("*") if q.is_file())
        self.assertEqual(left, ["x/lib.so", "x/notes.txt", "x/run.sh"])
        self.assertEqual(report["programs for other platforms"][1], 4)
        self.assertEqual(report["the repository's own (packages.yaml's remove:)"], (3, 2))

    def test_size_of(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a").write_bytes(b"x" * 100)
            (Path(d) / "s").mkdir()
            (Path(d) / "s" / "b").write_bytes(b"y" * 50)
            self.assertEqual(strip.size_of(Path(d)), 150)


if __name__ == "__main__":
    unittest.main()
