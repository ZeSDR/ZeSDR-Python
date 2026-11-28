#
# test_build.py: build.py's checks of the computer, its download refusal and
# its unpacking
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
# build.py: a system that is not Ubuntu refused with a sentence; without
# mksquashfs the apt-get line printed and exit status 1 (on a PATH without
# it); a download whose SHA-256 differs refused and not kept, one that
# matches kept and not fetched again; an .apk (gzip tar segments one after
# another) unpacked whole, its metadata files left out, an absolute
# symbolic link kept, a file replacing a link already there; config.json's
# mount points found; lib/'s packages in the root's site-packages; qemu's
# absence refused with the apt line; a wheel installed as pip would (its
# .data's libraries beside it, nothing outside site-packages); the chroot's
# command line (sudo, a mount namespace, /dev, /dev/shm, /proc, binds, this user, a
# clean environment); the compiler flags for the Cortex-A9.

import gzip
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build  # noqa: E402


def segment(files, links=()):
    """One gzip-compressed tar segment, its end blocks included."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in links:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
    return gzip.compress(raw.getvalue())


class System(unittest.TestCase):
    def test_not_ubuntu(self):
        with tempfile.TemporaryDirectory() as d:
            release = Path(d) / "os-release"
            release.write_text('ID=fedora\nPRETTY_NAME="Fedora Linux 44"\n')
            problems = build.check_system(release)
        self.assertEqual(len(problems), 1)
        self.assertIn("Fedora Linux 44 is not Ubuntu", problems[0])

    @unittest.skipUnless(Path("/etc/os-release").exists() and "ID=ubuntu" in Path("/etc/os-release").read_text(),
                         "not Ubuntu")
    def test_no_mksquashfs(self):
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "build.py")], capture_output=True, text=True,
                           env={**os.environ, "PATH": "/nonexistent"}, cwd=ROOT, timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertIn("mksquashfs is missing: sudo apt-get install squashfs-tools qemu-user "
                      "qemu-user-binfmt", r.stderr)

    def test_no_qemu(self):
        with tempfile.TemporaryDirectory() as d:
            release = Path(d) / "os-release"
            release.write_text("ID=ubuntu\n")
            problems = build.check_system(release, binfmt=Path(d) / "qemu-arm")
            self.assertTrue(any("qemu does not run ARM programs here" in p and "qemu-user-binfmt" in p
                                for p in problems), problems)
            (Path(d) / "qemu-arm").write_text("disabled\n")
            self.assertTrue(any("qemu does not run" in p for p in build.check_system(release, Path(d) / "qemu-arm")))


class Fetch(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.dir / "a.apk"
        self.source.write_bytes(b"package")
        self.sha = hashlib.sha256(b"package").hexdigest()
        self.downloads = self.dir / "downloads"

    def test_matching_kept(self):
        path, fetched = build.fetch("a.apk", self.source.as_uri(), self.sha, self.downloads)
        self.assertTrue(fetched)
        path, fetched = build.fetch("a.apk", "file:///nonexistent", self.sha, self.downloads)
        self.assertFalse(fetched)                       # Not fetched again.
        self.assertEqual(path.read_bytes(), b"package")

    def test_mismatch_refused(self):
        with self.assertRaisesRegex(build.BuildError, "refused"):
            build.fetch("a.apk", self.source.as_uri(), "0" * 64, self.downloads)
        self.assertEqual(list(self.downloads.iterdir()), [])


class Unpack(unittest.TestCase):
    def test_apk_segments(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            apk = d / "x.apk"
            apk.write_bytes(segment({".SIGN.RSA.key.rsa.pub": b"sig"})
                            + segment({".PKGINFO": b"pkgname = x", ".pre-install": b"#!/bin/sh"})
                            + segment({"usr/bin/x": b"binary", "etc/.hidden": b"kept"},
                                      links=[("bin/sh", "/bin/busybox")]))
            root = d / "root"
            root.mkdir()
            build.unpack(apk, root)
            self.assertEqual((root / "usr/bin/x").read_bytes(), b"binary")
            self.assertEqual((root / "etc/.hidden").read_bytes(), b"kept")
            self.assertEqual(os.readlink(root / "bin/sh"), "/bin/busybox")
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["bin", "etc", "usr"])

    def test_mount_points(self):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "config.json"
            config.write_text('{"mounts": [{"destination": "/proc"}, {"destination": "/dev/pts"}, '
                              '{"destination": "/led"}, {"destination": "/media/temp"}, '
                              '{"destination": "/srv/data"}]}')
            self.assertEqual(build.mount_points(config), ["/led", "/srv/data"])


class Library(unittest.TestCase):
    def test_into_site_packages(self):
        # lib/zesdr into the root's Python, without compiled files; a root
        # without Python refused.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "root"
            site = root / "usr/lib/python3.14/site-packages"
            site.mkdir(parents=True)
            (ROOT / "lib/zesdr/__pycache__").mkdir(exist_ok=True)
            build.install_library(ROOT / "lib", root)
            self.assertEqual(sorted(p.name for p in (site / "zesdr").iterdir()),
                             ["__init__.py", "iq.py", "radio.py", "spectrum_engine.py"])
            with self.assertRaises(build.BuildError):
                build.install_library(ROOT / "lib", Path(d) / "empty")


class Wheels(unittest.TestCase):
    def test_install(self):
        # The package and its dist-info into site-packages, .data's purelib and
        # platlib beside them, its scripts and headers left out.
        import zipfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "root"
            site = root / "usr/lib/python3.14/site-packages"
            site.mkdir(parents=True)
            wheel = Path(d) / "x-1.0-py3-none-any.whl"
            with zipfile.ZipFile(wheel, "w") as z:
                z.writestr("x/__init__.py", "X = 1\n")
                z.writestr("x-1.0.dist-info/METADATA", "Name: x\n")
                z.writestr("x-1.0.data/purelib/y.py", "Y = 2\n")
                z.writestr("x-1.0.data/scripts/x", "#!python\n")
                z.writestr("x-1.0.data/headers/x.h", "")
                z.writestr("../evil", "")
            build.install_wheel(wheel, root)
            self.assertEqual(sorted(p.relative_to(site).as_posix() for p in site.rglob("*") if p.is_file()),
                             ["x-1.0.dist-info/METADATA", "x/__init__.py", "y.py"])
            self.assertFalse((Path(d) / "evil").exists())


class Chroot(unittest.TestCase):
    def test_command(self):
        # sudo, a mount namespace of its own, /dev and /proc, the binds, then
        # chroot as this user with a clean environment.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "builder"
            argv = build.chroot_command(root, ["python3", "-c", "print(1)"], env=("A=b c",),
                                        binds=((Path(d) / "root", "mnt/target"),))
            self.assertTrue((root / "mnt/target").is_dir())
        self.assertEqual(argv[:6], ["sudo", "unshare", "--mount", "--", "sh", "-ec"])
        script = argv[6].splitlines()
        self.assertEqual(script[0], f"mount --bind /dev {root}/dev")
        self.assertEqual(script[1], f"mount -t tmpfs -o mode=1777,size=64m tmpfs {root}/dev/shm")
        self.assertEqual(script[2], f"mount -t proc proc {root}/proc")
        self.assertEqual(script[3], f"mount --bind {Path(d) / 'root'} {root}/mnt/target")
        self.assertTrue(script[4].startswith(f"exec chroot --userspec={os.getuid()}:{os.getgid()} {root} "
                                             "/usr/bin/env -i "))
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", script[4])
        self.assertIn("'A=b c'", script[4])
        self.assertTrue(script[4].endswith("python3 -c 'print(1)'"))

    def test_flags_for_the_board(self):
        self.assertEqual(build.CFLAGS, "-O2 -mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard")


class UnpackOverLink(unittest.TestCase):
    def test_file_replaces_link(self):
        # binutils' strings over BusyBox's link of the same name.
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            root = d / "root"
            (root / "usr/bin").mkdir(parents=True)
            (root / "usr/bin/strings").symlink_to("/bin/busybox")
            apk = d / "b.apk"
            apk.write_bytes(segment({"usr/bin/strings": b"ELF"}))
            build.unpack(apk, root)
            self.assertFalse((root / "usr/bin/strings").is_symlink())
            self.assertEqual((root / "usr/bin/strings").read_bytes(), b"ELF")


if __name__ == "__main__":
    unittest.main()
