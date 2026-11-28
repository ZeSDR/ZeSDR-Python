#
# strip.py: what build.py removes from the container's root before it
# becomes a squashfs, rule by rule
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
# RULES is the one list: each rule a sentence, the glob patterns below the
# root it removes (directories whole, files, or what a directory holds) and
# the paths it keeps. Besides them: programs and libraries for other
# platforms, told by their headers (Windows' MZ, macOS' Mach-O, ELF for
# another machine than ARM), which packages ship for every platform at
# once; and the paths packages.yaml's remove: names, the repository's own
# (a part of a package nothing on the board can use). Nothing a program on the board runs is in it: build.py
# imports the modules packages.yaml's check: names in the stripped root
# under qemu, and refuses the card if that fails. Symbolic links are never
# followed. What stays on purpose: the bytecode Alpine compiled (*.pyc, a
# fast start on the board) and the sources beside it (tracebacks, jedi's
# completion), jedi's type stubs (its completion of the standard library),
# numpy.testing and matplotlib.testing (imported by other packages).
#
# The ELF files' symbols are not this file's: build.py runs the board's own
# strip over them, under qemu, in the builder root.

import fnmatch
import os
import shutil
import struct
from pathlib import Path

SITE = "usr/lib/python3*/site-packages"
STDLIB = "usr/lib/python3*"

# (what, kind, patterns, kept): kind "dir" removes matching directories
# whole, "file" matching files, "content" what matching directories hold.
RULES = (
    ("tests of the installed packages", "dir",
     [f"{SITE}/**/tests", f"{SITE}/**/test"], []),
    ("standard library modules nothing on the board uses", "dir",
     [f"{STDLIB}/{name}" for name in ("test", "idlelib", "tkinter", "turtledemo", "ensurepip",
                                       "lib2to3", "pydoc_data")] + [f"{STDLIB}/config-3.*"], []),
    ("headers and static libraries", "dir",
     ["usr/include", "usr/lib/pkgconfig", "usr/share/pkgconfig"], []),
    ("headers and static libraries", "file", ["**/*.h", "**/*.hpp", "**/*.a", "**/*.la"], []),
    ("documentation", "dir",
     ["usr/share/doc", "usr/share/man", "usr/share/info", "usr/share/gtk-doc"], []),
    ("translations", "dir", ["usr/share/locale"], []),
    ("sources of compiled modules", "file",
     ["**/*.c", "**/*.cc", "**/*.cpp", "**/*.pyx", "**/*.pxd", "**/*.pxi"], []),
    ("type stubs", "file", ["**/*.pyi"], [f"{SITE}/jedi/**"]),
    ("source maps", "file", ["**/*.js.map", "**/*.css.map", "**/*.mjs.map"], []),
    ("optimised bytecode", "file", ["**/*.opt-1.pyc", "**/*.opt-2.pyc"], []),
    ("sample data", "dir", [f"{SITE}/matplotlib/mpl-data/sample_data"], []),
    ("caches and scratch space", "content", ["var/cache", "tmp", "root"], []),
)


def size_of(path):
    """The bytes below path (or of it), links not followed."""
    if path.is_symlink() or not path.is_dir():
        return path.lstat().st_size
    total = 0
    for top, dirs, files in os.walk(path):
        total += sum(os.lstat(os.path.join(top, f)).st_size for f in files)
    return total


def matches(root, kind, patterns, kept):
    """The paths a rule removes, outermost only, none below another; kind
    "any" takes directories and files alike."""
    found = set()
    for pattern in patterns:
        for path in root.glob(pattern):
            if kind == "dir" and (path.is_symlink() or not path.is_dir()):
                continue
            if kind == "file" and (path.is_dir() and not path.is_symlink()):
                continue
            if kind == "content":
                if path.is_symlink() or not path.is_dir():
                    continue
                found.update(path.iterdir())
                continue
            found.add(path)
    relative = {p: p.relative_to(root).as_posix() for p in found}
    found = {p for p in found if not any(fnmatch.fnmatch(relative[p], k) for k in kept)}
    return sorted(p for p in found if not any(q in p.parents for q in found))


ELF_ARM = 40                            # e_machine of 32-bit ARM.
MACH_O = (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
          b"\xca\xfe\xba\xbe")


def foreign(path):
    """Whether a file is a program or library for another platform: PE
    (MZ and a PE header), Mach-O, or ELF for another machine than ARM."""
    with open(path, "rb") as f:
        head = f.read(64)
        if head[:4] in MACH_O and not path.suffix == ".class":
            return True
        if head[:4] == b"\x7fELF" and len(head) >= 20:
            machine, = struct.unpack_from("<H" if head[5] == 1 else ">H", head, 18)
            return machine != ELF_ARM
        if head[:2] == b"MZ" and len(head) >= 64:
            pe, = struct.unpack_from("<I", head, 60)
            f.seek(pe)
            return f.read(4) == b"PE\0\0"
    return False


def foreign_files(root):
    found = []
    for top, dirs, files in os.walk(root):
        for name in files:
            path = Path(top) / name
            if not path.is_symlink() and path.stat().st_size >= 64 and foreign(path):
                found.append(path)
    return found


def apply(root, remove=()):
    """The rules applied below root, then the programs for other platforms
    and the globs of remove: [(what, bytes, paths)], one line per sentence."""
    report = {}
    rules = list(RULES) + [("the repository's own (packages.yaml's remove:)", "any", list(remove), [])]
    for what, kind, patterns, kept in rules:
        removed, count = 0, 0
        for path in matches(root, kind, patterns, kept):
            if not path.exists() and not path.is_symlink():
                continue                    # Under a path removed before.
            removed += size_of(path)
            count += 1
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        bytes_before, count_before = report.get(what, (0, 0))
        report[what] = (bytes_before + removed, count_before + count)
    found = foreign_files(root)
    report["programs for other platforms"] = (sum(p.stat().st_size for p in found), len(found))
    for path in found:
        path.unlink()
    return [(what, b, n) for what, (b, n) in report.items()]
