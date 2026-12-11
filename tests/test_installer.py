#
# test_installer.py: installer.py's parts, offline: the index, the card,
# the application, the root's packages, its stripping, its programs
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
# zesdr.org's index: its files taken with their URLs made absolute, every
# field refused out of its form, a name listed twice refused, other names
# passed over; the latest version by number (0.10 after 0.9), builds
# without features and debug images only when asked. The card: its name
# read as make sdcard writes it; a zip without the card's files or with a
# name that leaves the root refused; the new zip with the card's files as
# they were, config.json and the image replaced, the application's card
# files beside them and none over the card's. The application: app.json
# checked; the start script runs it in the background and the server by
# exec, with --proxy for a web page; config.json's start replaced and
# mounts added, nothing else changed, a card that does not start the
# server alone refused. A download kept when it matches, refused and
# removed when it does not. packages.yaml read and written as pin writes
# it. The root: an .apk unpacked, a wheel installed as pip would, the
# strip rules and the programs for other platforms. The programs'
# command lines: podman, the root last, a clean environment.

import gzip
import hashlib
import io
import json
import os
import struct
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import installer  # noqa: E402

INDEX_URL = "https://zesdr.org/sdcard.json"
SHA = "a" * 64


def entry(file_name, **fields):
    """An index's file named `file_name`, its fields valid but where given."""
    return {"name": file_name, "size": 100, "modified": "2026-12-10T12:44:07Z", "sha256": SHA,
            "url": f"/dl/sdcard/{file_name}", **fields}


def index(*entries):
    """An index of `entries`, as bytes."""
    return json.dumps({"files": list(entries)}).encode()


def cards(*entries):
    """The cards of an index of `entries`."""
    return installer.parse_index(index(*entries), INDEX_URL, installer.INDEX_CARD)


class Index(unittest.TestCase):
    def test_parsed(self):
        # The URL made absolute, the time aware, the name's parts read.
        r, = cards(entry("zesdr-sdcard-plutosky_r2-0.1.zip"), entry("SHA256SUMS"))
        self.assertEqual(r.url, "https://zesdr.org/dl/sdcard/zesdr-sdcard-plutosky_r2-0.1.zip")
        self.assertEqual((r.board, r.version, r.without, r.debug), ("plutosky_r2", "0.1", "", False))
        self.assertEqual(r.built.utcoffset().total_seconds(), 0)

    def test_variants(self):
        r, = cards(entry("zesdr-sdcard-antsdr_e200-without-iq_stream-net_test-debug-0.2.zip"))
        self.assertEqual((r.board, r.without, r.debug, r.version), ("antsdr_e200", "iq_stream net_test", True, "0.2"))

    def test_application(self):
        # A card this installer made, its application's name its zip's last word.
        r, = cards(entry("zesdr-sdcard-plutosky_r2-0.1-notebooks.zip"))
        self.assertEqual((r.board, r.version, r.app), ("plutosky_r2", "0.1", "notebooks"))
        r, = cards(entry("zesdr-sdcard-plutosky_r2-0.2-3-notebooks.zip"))   # Anything after the version.
        self.assertEqual((r.version, r.app), ("0.2", "3-notebooks"))

    def test_refused(self):
        bad = [dict(size=0), dict(size="1"), dict(size=True), dict(sha256="A" * 64), dict(sha256="a" * 63),
               dict(modified="2026-12-10T12:44:07"), dict(modified="yesterday"), dict(url="http://x/y.zip"),
               dict(name=7)]
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaises(installer.InstallerError):
                cards(entry("zesdr-sdcard-plutosky_r2-0.1.zip", **fields))
        for data in (b"[]", b"{}", b"{", json.dumps({"files": [1]}).encode()):
            with self.subTest(data=data), self.assertRaises(installer.InstallerError):
                installer.parse_index(data, INDEX_URL, installer.INDEX_CARD)
        with self.assertRaisesRegex(installer.InstallerError, "twice"):
            cards(entry("zesdr-sdcard-plutosky_r2-0.1.zip"), entry("zesdr-sdcard-plutosky_r2-0.1.zip"))

    def test_latest(self):
        releases = cards(*(entry(f"zesdr-sdcard-plutosky_r2-{v}.zip") for v in ("0.9", "0.10", "0.2")),
                         entry("zesdr-sdcard-plutosky_r2-debug-0.11.zip"),
                         entry("zesdr-sdcard-plutosky_r2-without-iq_stream-0.12.zip"),
                         entry("zesdr-sdcard-antsdr_e200-0.13.zip"),
                         entry("zesdr-sdcard-plutosky_r2-0.14-notebooks.zip"))
        # The latest plain card: never a debug one, one without a feature or one with an app.
        self.assertEqual(installer.choose(releases, "plutosky_r2").version, "0.10")
        self.assertEqual(installer.choose(releases, "plutosky_r2", "0.2").version, "0.2")
        for board, version in (("plutosky_r2", "0.3"), ("plutosky_r2", "0.11"), ("plutosky_r2", "0.12"),
                               ("plutosky_r2", "0.14"), ("pluto", None)):
            with self.subTest(board=board, version=version), self.assertRaises(installer.MissingCard):
                installer.choose(releases, board, version)
        lines = installer.table(releases).splitlines()
        self.assertIn("plutosky_r2 with notebooks", lines[3])
        self.assertIn("0.13", lines[4])                   # The newest first, under the headings.
        self.assertEqual(len(lines), 4 + len(releases))


def card_zip(path, members=None):
    """A card's zip at `path` with the card's files, or `members`."""
    members = members if members is not None else {
        "BOOT.BIN": b"boot", "AUTOEXEC.BAT": b"#!/bin/sh\n", "zesdr-server/": b"",
        "zesdr-server/config.json": json.dumps({"process": {"args": ["/usr/bin/zesdr-server"]}}).encode(),
        "zesdr-server/rootfs.sqfs": b"old image"}
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data, compress_type=zipfile.ZIP_STORED if name.endswith(".BIN") else zipfile.ZIP_DEFLATED)
    return path


class Card(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_name(self):
        self.assertEqual(installer.card_of("x/zesdr-sdcard-plutosky_r2-0.1.zip")["board"], "plutosky_r2")
        for name in ("zesdr-sdcard-plutosky_r2-0.1-notebooks.zip", "zesdr-sdcard-plutosky_r2-debug-0.1.zip",
                     "zesdr-sdcard-plutosky_r2-without-iq_stream-0.1.zip"):
            with self.subTest(name=name), self.assertRaisesRegex(installer.InstallerError, "not a plain"):
                installer.card_of(f"x/{name}")
        for name in ("card.zip", "zesdr-sdcard-plutosky_r2.zip", "zesdr-gateware-plutosky_r2-0.1.tar.bz2"):
            with self.subTest(name=name), self.assertRaises(installer.InstallerError):
                installer.card_of(name)

    def test_refused(self):
        whole = {"BOOT.BIN": b"", "AUTOEXEC.BAT": b"", "zesdr-server/config.json": b"{}",
                 "zesdr-server/rootfs.sqfs": b""}
        for name, members in (("missing", {"BOOT.BIN": b""}), ("outside", {**whole, "../x": b""}),
                              ("absolute", {**whole, "/etc/x": b""})):
            with self.subTest(name=name), self.assertRaises(installer.InstallerError):
                installer.read_card(card_zip(self.dir / f"{name}.zip", members))
        (self.dir / "no.zip").write_bytes(b"no zip")
        with self.assertRaises(installer.InstallerError):
            installer.read_card(self.dir / "no.zip")

    def test_written(self):
        # The card's files as they were, config.json and the image new, the
        # application's card files beside them.
        image = self.dir / "rootfs.sqfs"
        image.write_bytes(b"new image")
        app_card = self.dir / "card"
        (app_card / "extra").mkdir(parents=True)
        (app_card / "extra/readme.txt").write_text("hi")
        out = self.dir / "out.zip"
        with installer.read_card(card_zip(self.dir / "card.zip")) as card:
            installer.write_card(card, {"process": {"args": ["/bin/sh"]}}, image, app_card, out)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.read("BOOT.BIN"), b"boot")
            self.assertEqual(z.getinfo("BOOT.BIN").compress_type, zipfile.ZIP_STORED)
            self.assertEqual(z.read("zesdr-server/rootfs.sqfs"), b"new image")
            self.assertEqual(json.loads(z.read("zesdr-server/config.json")), {"process": {"args": ["/bin/sh"]}})
            self.assertEqual(z.read("extra/readme.txt"), b"hi")
        self.assertFalse((self.dir / "out.zip.part").exists())

    def test_card_file_not_replaced(self):
        image = self.dir / "rootfs.sqfs"
        image.write_bytes(b"")
        app_card = self.dir / "card"
        app_card.mkdir()
        (app_card / "AUTOEXEC.BAT").write_text("mine")
        out = self.dir / "out.zip"
        with installer.read_card(card_zip(self.dir / "card.zip")) as card, \
                self.assertRaisesRegex(installer.InstallerError, "AUTOEXEC.BAT"):
            installer.write_card(card, {}, image, app_card, out)
        self.assertFalse(out.exists())
        self.assertFalse((self.dir / "out.zip.part").exists())


APP = {"name": "hello", "start": ["/usr/bin/python3", "-u", "/usr/share/hello/server.py"],
       "environment": ["HOME=/media/temp"], "proxy": {"prefix": "/hello", "port": 8080},
       "mounts": [{"destination": "/led", "type": "bind", "source": "/sys/class/leds/red:status"}]}


class App(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def read(self, app):
        """`app` written as app.json and read back."""
        (self.dir / "app.json").write_text(json.dumps(app))
        return installer.read_app(self.dir)

    def test_the_repository_app(self):
        app = installer.read_app(ROOT / "app")
        self.assertTrue(app["start"])

    def test_read(self):
        self.assertEqual(self.read(APP), APP)
        self.assertEqual(self.read({"name": "x", "start": ["/x"]}),
                         {"name": "x", "start": ["/x"], "environment": [], "proxy": None, "mounts": []})

    def test_refused(self):
        bad = [dict(name="Hello"), dict(name="a-b"), dict(start=[]), dict(start="/x"), dict(environment=["home=x"]),
               dict(proxy={"prefix": "/", "port": 8080}), dict(proxy={"prefix": "/api", "port": 8080}),
               dict(proxy={"prefix": "/api/x", "port": 8080}), dict(proxy={"prefix": "hello", "port": 8080}),
               dict(proxy={"prefix": "/hello", "port": 0}), dict(proxy={"prefix": "/hello", "port": "80"}),
               dict(mounts=[{"type": "bind"}]), dict(mounts=[{"destination": "led"}])]
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaises(installer.InstallerError):
                self.read({**APP, **fields})

    def test_start_script(self):
        script = installer.start_script(APP)
        lines = script.splitlines()
        self.assertEqual(lines[0], "#!/bin/sh")
        self.assertEqual(lines[-1], "exec /usr/bin/zesdr-server --proxy /hello=127.0.0.1:8080")
        self.assertIn("\t\t/usr/bin/python3 -u /usr/share/hello/server.py", lines)
        self.assertIn(") &", lines)
        self.assertIn("HOME=/media/temp", script)
        self.assertEqual(installer.start_script({**APP, "proxy": None}).splitlines()[-1],
                         "exec /usr/bin/zesdr-server")

    def test_config(self):
        config = {"ociVersion": "1.0.2", "process": {"args": ["/usr/bin/zesdr-server"], "env": ["PATH=/usr/bin"]},
                  "mounts": [{"destination": "/proc"}], "annotations": {"a": "rw"}}
        patched = installer.patched_config(config, APP)
        self.assertEqual(patched["process"]["args"], ["/bin/sh", "/usr/libexec/zesdr-card/start"])
        self.assertEqual(patched["mounts"], [{"destination": "/proc"}] + APP["mounts"])
        self.assertEqual({k: v for k, v in patched.items() if k not in ("process", "mounts")},
                         {k: v for k, v in config.items() if k not in ("process", "mounts")})
        self.assertEqual(patched["process"]["env"], ["PATH=/usr/bin"])
        self.assertEqual(config["process"]["args"], ["/usr/bin/zesdr-server"])        # Not changed in place.
        for bad in ({"process": {"args": ["/bin/sh", "-c", "x"]}}, {}, []):
            with self.subTest(config=bad), self.assertRaises(installer.InstallerError):
                installer.patched_config(bad, APP)
        with self.assertRaisesRegex(installer.InstallerError, "/proc"):
            installer.patched_config(config, {**APP, "mounts": [{"destination": "/proc"}]})

    def test_mount_points(self):
        config = {"mounts": [{"destination": d} for d in ("/proc", "/dev/pts", "/led", "/media/temp", "/srv/data")]}
        self.assertEqual(installer.mount_points(config), ["/led", "/srv/data"])


class Download(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.dir / "a.apk"
        self.source.write_bytes(b"package")
        self.sha = hashlib.sha256(b"package").hexdigest()
        self.path = self.dir / "downloads" / "a.apk"

    def test_matching_kept(self):
        self.assertTrue(installer.download(self.source.as_uri(), self.path, self.sha))
        self.assertFalse(installer.download("file:///nonexistent", self.path, self.sha))   # Not fetched again.
        self.assertEqual(self.path.read_bytes(), b"package")

    def test_refused(self):
        for sha, size in (("0" * 64, None), (self.sha, 6), (self.sha, 8)):
            with self.subTest(sha=sha, size=size), self.assertRaises(installer.InstallerError):
                installer.download(self.source.as_uri(), self.path, sha, size)
            self.assertEqual(list(self.path.parent.iterdir()), [])
        with self.assertRaises(installer.InstallerError):
            installer.download("file:///nonexistent", self.path, self.sha)


DATA = {"release": "v3.24", "arch": "armv7", "want": ["python3", "pyc"],
        "minirootfs": {"file": "m.tar.gz", "url": "https://x/m.tar.gz", "sha256": "aa"},
        "packages": [{"name": "a", "version": "1-r0", "file": "a-1-r0.apk", "url": "https://x/a", "sha256": "bb"},
                     {"name": "libstdc++", "version": "2-r1", "file": "libstdc++-2-r1.apk",
                      "url": "https://x/libstdc%2B%2B-2-r1.apk", "sha256": "cc"}]}


class Packages(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "packages.yaml"

    def test_round_trip(self):
        installer.write_packages(self.path, DATA)
        self.assertEqual(installer.parse_packages(self.path.read_text()), DATA)

    def test_leave_out_builder_pypi_and_check(self):
        msgspec = {"name": "msgspec", "version": "0.22.0", "file": "msgspec-0.22.0.tar.gz",
                   "url": "https://x/msgspec-0.22.0.tar.gz", "sha256": "dd"}
        data = dict(DATA, leave_out=["py3-qt5", "x"], check=["numpy"], build_want=["binutils"],
                    remove=["usr/x"], build_packages=[dict(msgspec, name="binutils", file="b.apk")], pypi=[msgspec])
        installer.write_packages(self.path, data)
        self.assertIn("leave_out: [py3-qt5, x]\n", self.path.read_text())
        self.assertEqual(installer.parse_packages(self.path.read_text()), data)
        self.assertEqual(installer.package_files(data, "pypi"), [("msgspec-0.22.0.tar.gz", msgspec["url"], "dd")])
        self.assertEqual(installer.package_files(data, "build_packages"), [("b.apk", msgspec["url"], "dd")])
        self.assertEqual(installer.package_files(DATA)[0], ("m.tar.gz", "https://x/m.tar.gz", "aa"))

    def test_the_repository_list(self):
        data = installer.parse_packages((ROOT / "packages.yaml").read_text())
        self.assertIn("python3", data["want"])
        self.assertTrue(all(len(p["sha256"]) == 64 for p in data["packages"]))
        self.assertTrue({"py3-protobuf", "py3-websockets", "py3-cryptography", "py3-bcrypt"} <= set(data["want"]))

    def test_refused(self):
        with self.assertRaises(installer.InstallerError):
            installer.parse_packages("  indented: first\n")


APKINDEX = installer.parse_apkindex("""P:python3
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


def release(*files):
    """A PyPI release's JSON with `files`, (packagetype, filename) each."""
    return {"urls": [{"packagetype": t, "filename": f} for t, f in files]}


class Pin(unittest.TestCase):
    def test_dependencies_and_install_if(self):
        self.assertEqual(installer.resolve(APKINDEX, ["py3-numpy", "pyc"], installed={"musl"}),
                         {"py3-numpy", "python3", "libffi", "openblas", "pyc", "python3-pyc", "python3-pycache-pyc0"})
        self.assertEqual(installer.resolve(APKINDEX, ["python3"], installed={"musl"}), {"python3", "libffi"})

    def test_left_out(self):
        # Never taken, though python3 needs it; nor an install_if package.
        self.assertEqual(installer.resolve(APKINDEX, ["py3-numpy", "pyc"], installed={"musl"},
                                           leave_out={"libffi", "python3-pyc"}),
                         {"py3-numpy", "python3", "openblas", "pyc"})
        with self.assertRaises(KeyError):
            installer.resolve(APKINDEX, ["py3-nonexistent"], installed=set())

    def test_pure_wheel_else_source(self):
        # A py3-none-any wheel is taken; a compiled one never; else the source.
        self.assertEqual(installer.pypi_file(release(("sdist", "m-1.tar.gz"),
                                                     ("bdist_wheel", "m-1-py3-none-any.whl")))["filename"],
                         "m-1-py3-none-any.whl")
        self.assertEqual(installer.pypi_file(release(("bdist_wheel", "x-1-cp314-cp314-musllinux_1_2_armv7l.whl"),
                                                     ("sdist", "x-1.tar.gz")))["filename"], "x-1.tar.gz")
        self.assertIsNone(installer.pypi_file(release(("bdist_wheel", "z-1-cp314-cp314-win_amd64.whl"))))

    def test_unmet(self):
        # Requirements no Alpine package (py3-NAME or NAME) nor pin covers;
        # extras and emscripten-only ones are not needed.
        covered = installer.covered_by({"py3-click", "uvicorn", "py3-python-multipart"}, ["Narwhals"])
        requires = ["click<9,>=8.0; sys_platform != \"emscripten\"", "uvicorn>=0.23.0",
                    "python_multipart>=0.0.18", "narwhals>=2.0.0", "msgspec>=0.22.0",
                    "duckdb>=1.0.0; extra == \"sql\"", "pyodide; sys_platform == \"emscripten\""]
        self.assertEqual(installer.unmet(requires, covered), ["msgspec>=0.22.0"])
        covered = installer.covered_by({"py3-yaml", "py3-dateutil"}, [])
        self.assertEqual(installer.unmet(["pyyaml>=6", "python-dateutil", "PyYAML"], covered), [])
        self.assertEqual(installer.normalized("Python_Multipart.X"), "python-multipart-x")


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


class Root(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.dir / "root"
        self.root.mkdir()

    def test_apk_segments(self):
        apk = self.dir / "x.apk"
        apk.write_bytes(segment({".SIGN.RSA.key.rsa.pub": b"sig"})
                        + segment({".PKGINFO": b"pkgname = x", ".pre-install": b"#!/bin/sh"})
                        + segment({"usr/bin/x": b"binary", "etc/.hidden": b"kept"}, links=[("bin/sh", "/bin/busybox")]))
        installer.unpack(apk, self.root)
        self.assertEqual((self.root / "usr/bin/x").read_bytes(), b"binary")
        self.assertEqual((self.root / "etc/.hidden").read_bytes(), b"kept")
        self.assertEqual(os.readlink(self.root / "bin/sh"), "/bin/busybox")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["bin", "etc", "usr"])

    def test_file_replaces_link(self):
        # binutils' strings over BusyBox's link of the same name.
        (self.root / "usr/bin").mkdir(parents=True)
        (self.root / "usr/bin/strings").symlink_to("/bin/busybox")
        apk = self.dir / "b.apk"
        apk.write_bytes(segment({"usr/bin/strings": b"ELF"}))
        installer.unpack(apk, self.root)
        self.assertFalse((self.root / "usr/bin/strings").is_symlink())
        self.assertEqual((self.root / "usr/bin/strings").read_bytes(), b"ELF")

    def test_wheel(self):
        # The package and its dist-info into site-packages, .data's purelib
        # and platlib beside them, its scripts and headers left out.
        site = self.root / "usr/lib/python3.14/site-packages"
        site.mkdir(parents=True)
        wheel = self.dir / "x-1.0-py3-none-any.whl"
        with zipfile.ZipFile(wheel, "w") as z:
            z.writestr("x/__init__.py", "X = 1\n")
            z.writestr("x-1.0.dist-info/METADATA", "Name: x\n")
            z.writestr("x-1.0.data/purelib/y.py", "Y = 2\n")
            z.writestr("x-1.0.data/scripts/x", "#!python\n")
            z.writestr("x-1.0.data/headers/x.h", "")
            z.writestr("../evil", "")
        installer.install_wheel(wheel, self.root)
        self.assertEqual(sorted(p.relative_to(site).as_posix() for p in site.rglob("*") if p.is_file()),
                         ["x-1.0.dist-info/METADATA", "x/__init__.py", "y.py"])
        self.assertFalse((self.dir / "evil").exists())
        with self.assertRaises(installer.InstallerError):
            installer.install_wheel(wheel, self.dir / "no-python")

    def test_copy_tree(self):
        # Files over files, a link kept as a link, a file over a link.
        source = self.dir / "source"
        (source / "usr/bin").mkdir(parents=True)
        (source / "usr/bin/zesdr-server").write_bytes(b"server")
        (source / "usr/bin/zesdr").symlink_to("zesdr-server")
        (self.root / "usr/bin").mkdir(parents=True)
        (self.root / "usr/bin/zesdr-server").symlink_to("/bin/busybox")
        (self.root / "usr/bin/python3").write_bytes(b"python")
        installer.copy_tree(source, self.root)
        self.assertEqual((self.root / "usr/bin/zesdr-server").read_bytes(), b"server")
        self.assertFalse((self.root / "usr/bin/zesdr-server").is_symlink())
        self.assertEqual(os.readlink(self.root / "usr/bin/zesdr"), "zesdr-server")
        self.assertEqual((self.root / "usr/bin/python3").read_bytes(), b"python")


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


def elf(machine):
    """The start of an ELF file for `machine`."""
    head = bytearray(64)
    head[:6] = b"\x7fELF\x01\x01"
    struct.pack_into("<H", head, 18, machine)
    return bytes(head)


class Strip(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.dir / "root"

    def test_rules(self):
        for path in GONE + STAYS:
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_bytes(b"x" * 10)
        (self.root / "usr/lib/pythonlink").symlink_to(self.root / "usr/lib/python3.14/tkinter")
        outside = self.dir / "outside"
        outside.mkdir()
        (outside / "keep").write_text("k")
        (self.root / "tmp/out").symlink_to(outside)
        report = {what: (removed, count) for what, removed, count in installer.strip_root(self.root)}
        for path in GONE:
            self.assertFalse((self.root / path).exists(), path)
        for path in STAYS:
            self.assertTrue((self.root / path).exists(), path)
        self.assertTrue((outside / "keep").exists())           # A link is not followed.
        self.assertFalse((self.root / "tmp/out").is_symlink())  # The link itself goes.
        self.assertEqual(report["source maps"], (10, 1))
        self.assertEqual({rule[0] for rule in installer.STRIP_RULES} | {"programs for other platforms",
                         "packages.yaml's remove:"}, set(report))

    def test_foreign_programs_and_removals(self):
        # Told by their headers: ELF for x86-64 and AArch64, Windows' PE, a
        # Mach-O go; ARM's ELF, an MZ text without a PE header, scripts stay.
        # remove: takes directories and files alike.
        pe = bytearray(128)
        pe[:2] = b"MZ"
        struct.pack_into("<I", pe, 60, 64)
        pe[64:68] = b"PE\0\0"
        files = {"x/rg": elf(62), "x/rg-arm64": elf(183), "x/rg.exe": bytes(pe),
                 "x/rg-mac": b"\xcf\xfa\xed\xfe" + bytes(60), "x/lib.so": elf(40),
                 "x/notes.txt": b"MZ, the start of a text" + bytes(60), "x/run.sh": b"#!/bin/sh\n" + bytes(60),
                 "pkg/_lsp/index.cjs": b"js", "pkg/extra.bin": b"b"}
        for name, data in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(data)
        report = {what: (b, n) for what, b, n in installer.strip_root(self.root, ["pkg/_lsp", "pkg/*.bin"])}
        left = sorted(q.relative_to(self.root).as_posix() for q in self.root.rglob("*") if q.is_file())
        self.assertEqual(left, ["x/lib.so", "x/notes.txt", "x/run.sh"])
        self.assertEqual(report["programs for other platforms"][1], 4)
        self.assertEqual(report["packages.yaml's remove:"], (3, 2))

    def test_size_of(self):
        self.root.mkdir()
        (self.root / "a").write_bytes(b"x" * 100)
        (self.root / "s").mkdir()
        (self.root / "s" / "b").write_bytes(b"y" * 50)
        self.assertEqual(installer.size_of(self.root), 150)


class Programs(unittest.TestCase):
    def test_on_the_board(self):
        # podman, without the network, the root last, then a clean environment.
        argv = installer.board_command(Path("/x/root"), ["python3", "-c", "1"], env=("A=b c",),
                                       binds=((Path("/x/alpine"), "/mnt/target"),))
        self.assertEqual(argv[:5], ["podman", "run", "--rm", "--network", "none"])
        self.assertIn("/x/alpine:/mnt/target", argv)
        at = argv.index("--rootfs")
        self.assertEqual(argv[at + 1:at + 4], ["/x/root", "/usr/bin/env", "-i"])
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", argv)
        self.assertEqual(argv[-4:], ["A=b c", "python3", "-c", "1"])

    def test_in_the_builder(self):
        argv = installer.builder_command(["mksquashfs", "a", "b"], [Path("/x/work")])
        self.assertIn("--userns=keep-id", argv)
        self.assertIn("/x/work:/x/work", argv)
        self.assertEqual(argv[-4:], [installer.BUILDER_IMAGE, "mksquashfs", "a", "b"])
        self.assertIn("@sha256:", installer.BUILDER_IMAGE)

    def test_paths_podman_cannot_bind(self):
        for path in ("/x/a:b", "/x/a,b", "/x/a b"):
            with self.subTest(path=path), self.assertRaises(installer.InstallerError):
                installer.bind_path(path)

    def test_no_qemu(self):
        with tempfile.TemporaryDirectory() as d:
            problems = installer.check_computer(binfmt=Path(d) / "qemu-arm", zesdr=Path(d))
            self.assertTrue(any("qemu does not run ARM programs here" in p for p in problems), problems)
            self.assertTrue(any("git submodule update --init" in p for p in problems), problems)
            (Path(d) / "qemu-arm").write_text("disabled\n")
            self.assertTrue(any("qemu does not run" in p for p in installer.check_computer(Path(d) / "qemu-arm")))

    def test_proxy_in_the_binary(self):
        # The usage --proxy has in the server's binary, read without running it.
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "zesdr-server"
            binary.write_bytes(b"\x7fELF..pass PREFIX of port 443 ... as PREFIX=HOST:PORT; repeatable..")
            self.assertTrue(installer.has_proxy(binary))
            binary.write_bytes(b"\x7fELF..bind ADDRESS, httputil.ReverseProxy, no_proxy..")
            self.assertFalse(installer.has_proxy(binary))

    def test_flags_for_the_board(self):
        self.assertEqual(installer.ROOT_CFLAGS, "-O2 -mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard")


if __name__ == "__main__":
    unittest.main()
