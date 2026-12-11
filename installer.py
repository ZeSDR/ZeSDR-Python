#!/usr/bin/env python3
#
# installer.py: a released ZeSDR card with this repository's application
# installed into its radio server's container, as a new card's zip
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
# What it does, given a board (or a card's zip):
#   1. checks the computer: Python 3.11 or later, podman, ZeSDR's builder
#      image, qemu's user-mode emulation registered for ARM, the ZeSDR
#      submodule; for what is missing it prints the line that mends it;
#   2. reads zesdr.org's index of the cards, sdcard.json, every field
#      checked, takes the board's highest version, and downloads its zip,
#      checked against its size and SHA-256; the gateware's release of the
#      same board and version the same way, from bitstreams.json, for its
#      Python files (the formats' readers, the shared constants);
#   3. builds the Alpine Linux root of packages.yaml, every file checked
#      against its SHA-256: the packages unpacked, PyPI's wheels put in, its
#      sources compiled for the board's Cortex-A9 by the board's own pip,
#      the root stripped (STRIP_RULES, then the board's strip);
#   4. lays the card's own server root over it, unchanged, from the zip's
#      zesdr-server/rootfs.sqfs; then ZeSDR's Python client and command line
#      from the submodule, its protocol's messages made by protoc; then the
#      application's files (app/root) and the start script;
#   5. compiles the bytecode, imports packages.yaml's check: modules and
#      ZeSDR's, runs zesdr --help, and app/warm.py when there is one, all
#      with the board's Python under qemu;
#   6. packs the root as a squashfs and writes the new card's zip: the
#      card's files as they were, config.json starting the application
#      before the server, the new root.
# The board's own programs run in podman with the root as theirs (qemu runs
# them), ZeSDR's tools in its builder image: nothing runs as root, nothing
# is compiled of ZeSDR, and nothing downloaded runs on this computer.
#
# The radio server stays its container's first process (ARCH-141): the
# start script starts the application in the background, then runs the
# server by exec, with --proxy when the application serves a web page
# (ARCH-140). A card whose config.json starts anything but the server
# alone is refused, as is a server without --proxy for an application
# with a web page.
#
# Inputs: packages.yaml, app/ (app.json, root/, card/, warm.py), the ZeSDR
# submodule, zesdr.org. Outputs: build/ (downloads, the roots), and
# build/<card>-<app>.zip, its path on standard output. Exit status: 0
# written; 1 a refusal (the computer, the index, a download, a card, a
# compile, the check); 2 a wrong command line; 130 after Ctrl-C.
#
# Run it from the repository's root:
#   ./installer.py                      the released cards, as a table
#   ./installer.py plutosky_r2          the board's latest card, installed
#   ./installer.py zesdr-sdcard-plutosky_r2-0.2.zip   a card's zip at hand
#   ./installer.py pin py3-scipy        a package added to packages.yaml

import argparse
import fnmatch
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

INSTALLER_PYTHON = (3, 11)
INSTALLER_INTERRUPTED = 130                    # The exit status after Ctrl-C, a shell's.
INSTALLER_BINFMT = Path("/proc/sys/fs/binfmt_misc/qemu-arm")
INSTALLER_APT = "sudo apt-get install podman qemu-user qemu-user-binfmt"
INSTALLER_UMASK = 0o022                        # What the root's new files and directories lose.

# zesdr.org's indexes and what they list (ARCH-139): the cards, named as
# ZeSDR's make sdcard names them, and the gateware's releases.
INDEX_CARDS_URL = "https://zesdr.org/sdcard.json"
INDEX_GATEWARE_URL = "https://zesdr.org/bitstreams.json"
INDEX_SIZE = 1 << 20                           # The most an index may hold.
INDEX_FILE_SIZE = 1 << 30                      # The most a file may claim.
INDEX_CHUNK_SIZE = 1 << 16                     # A read of a download.
INDEX_TIMEOUT = 60                             # Seconds a connection may stand still.
INDEX_SHA256 = re.compile(r"[0-9a-f]{64}")
INDEX_CARD = re.compile(r"zesdr-sdcard-(?P<board>[a-z0-9_]+)"
                        r"(?:-without(?P<without>(?:-[a-z][a-z0-9_]*)+?))?(?P<debug>-debug)?"
                        r"-(?P<version>[0-9][0-9A-Za-z.+~]*)(?:-(?P<app>[0-9A-Za-z][0-9A-Za-z._+~-]*))?\.zip")
INDEX_GATEWARE = re.compile(r"zesdr-gateware-(?P<board>[a-z0-9_]+)"
                            r"(?:-without(?P<without>(?:-[a-z][a-z0-9_]*)+?))?"
                            r"-(?P<version>[0-9][0-9A-Za-z.+~-]*)\.tar\.bz2")
INDEX_HEADINGS = ("Version", "Board", "Built (UTC)", "Size", "SHA-256")
INDEX_SHORT_SHA256 = 12                        # The digits of a SHA-256 the table shows.

# ZeSDR's builder image, as ZeSDR's Makefile pins it (ARCH-138): its
# mksquashfs, unsquashfs and protoc.
BUILDER_IMAGE = ("ghcr.io/zesdr/zesdr-builder:0.4"
                 "@sha256:5cff6e088a385afae22d17cf77225261f287cb33e23b7896e6a29abd3c587b61")

# The builder image's strip for the board's ARM, run natively.
BUILDER_STRIP = "/opt/zesdr/sdk/bin/arm-buildroot-linux-musleabihf-strip"

# The card: its server's directory and files, and what the start script is.
CARD_SERVER = "zesdr-server"
CARD_CONFIG = f"{CARD_SERVER}/config.json"
CARD_ROOTFS = f"{CARD_SERVER}/rootfs.sqfs"
CARD_FILES = ("BOOT.BIN", "AUTOEXEC.BAT", CARD_CONFIG, CARD_ROOTFS)
CARD_SERVER_ARGS = ["/usr/bin/zesdr-server"]
CARD_SERVER_BINARY = "usr/bin/zesdr-server"
CARD_PROXY_USAGE = b"as PREFIX=HOST:PORT"      # --proxy's usage in the server's binary (ARCH-140).
CARD_START = "usr/libexec/zesdr-card/start"
CARD_RESTART_S = 5                             # Seconds before the application starts again.
CARD_APP_NAME = re.compile(r"[a-z][a-z0-9_]*")
CARD_PREFIX = re.compile(r"/[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*")
CARD_OWN_MOUNTS = ("/media", "/dev", "/proc", "/sys")   # Alpine's root has them.

# Where ZeSDR's Python goes in the root, laid out as its checkout is, so
# that zesdr_cli finds its pages beside it (zesdr_cli/manpage.py).
ZESDR_PREFIX = "opt/zesdr"
ZESDR_PACKAGES = ("host/zesdr_client", "host/zesdr_cli")
ZESDR_LAUNCHER = "host/zesdr"
ZESDR_SHARE = "host/share"
ZESDR_PAGES = "target/zesdr-server/api/help"
ZESDR_PROTO = "target/zesdr-server/api"
ZESDR_GATEWARE = "gateware/python"             # The gateware release's python/, in ZESDR_PREFIX.
ZESDR_CHECK = ("zesdr_client", "zesdr_cli")

# The root: the board's compiler flags, its Python's site, and the scratch
# directory of a run in it, emptied after.
ROOT_CFLAGS = "-O2 -mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard"
ROOT_SITE = "usr/lib/python3*/site-packages"
ROOT_STDLIB = "usr/lib/python3*"
ROOT_SCRATCH = "tmp/installer"
ROOT_PATH = "PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
ROOT_SQUASHFS = ("-comp", "lz4", "-all-root", "-mkfs-time", "0", "-no-xattrs", "-noappend",
                 "-quiet", "-no-progress")

# packages.yaml: written by pin, read by the build, in a small subset of
# YAML that needs no YAML library.
PACKAGES_HEADER = """\
# packages.yaml: the container's root file system, Alpine Linux's packages
# pinned by their SHA-256. Written by ./installer.py pin (do not edit by
# hand: run ./installer.py pin PACKAGE to add one, ./installer.py pin to pin
# them again when Alpine has moved one on); read by ./installer.py.
"""
PACKAGES_FIELDS = ("name", "version", "file", "url", "sha256")
PACKAGES_DEFAULTS = {"release": "v3.24", "arch": "armv7", "want": ["python3", "py3-numpy", "pyc"]}
PIN_MIRROR = "https://dl-cdn.alpinelinux.org/alpine"
PIN_REPOSITORIES = ("main", "community")
PIN_PYPI = "https://pypi.org/pypi"

# What the root loses before it is packed, rule by rule: (what, kind,
# patterns, kept). kind "dir" removes matching directories whole, "file"
# matching files, "content" what matching directories hold. Nothing a
# program on the board runs is in it: the check imports the modules in
# the stripped root and refuses the card if that fails. What stays on
# purpose: Alpine's bytecode and the sources beside it (tracebacks,
# jedi's completion), jedi's type stubs, numpy.testing and
# matplotlib.testing (imported by other packages).
STRIP_RULES = (
    ("tests of the installed packages", "dir", [f"{ROOT_SITE}/**/tests", f"{ROOT_SITE}/**/test"], []),
    ("standard library modules nothing on the board uses", "dir",
     [f"{ROOT_STDLIB}/{name}" for name in ("test", "idlelib", "tkinter", "turtledemo", "ensurepip",
                                           "lib2to3", "pydoc_data")] + [f"{ROOT_STDLIB}/config-3.*"], []),
    ("headers and static libraries", "dir", ["usr/include", "usr/lib/pkgconfig", "usr/share/pkgconfig"], []),
    ("headers and static libraries", "file", ["**/*.h", "**/*.hpp", "**/*.a", "**/*.la"], []),
    ("documentation", "dir", ["usr/share/doc", "usr/share/man", "usr/share/info", "usr/share/gtk-doc"], []),
    ("translations", "dir", ["usr/share/locale"], []),
    ("sources of compiled modules", "file",
     ["**/*.c", "**/*.cc", "**/*.cpp", "**/*.pyx", "**/*.pxd", "**/*.pxi"], []),
    ("type stubs", "file", ["**/*.pyi"], [f"{ROOT_SITE}/jedi/**"]),
    ("source maps", "file", ["**/*.js.map", "**/*.css.map", "**/*.mjs.map"], []),
    ("optimised bytecode", "file", ["**/*.opt-1.pyc", "**/*.opt-2.pyc"], []),
    ("sample data", "dir", [f"{ROOT_SITE}/matplotlib/mpl-data/sample_data"], []),
    ("caches and scratch space", "content", ["var/cache", "tmp", "root"], []),
)
STRIP_ELF_ARM = 40                             # e_machine of 32-bit ARM.
STRIP_MACH_O = (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
                b"\xca\xfe\xba\xbe")
STRIP_HEAD_SIZE = 64                           # The bytes a file's kind is told by.


class InstallerError(Exception):
    """A refusal: something the installer cannot go on without, said in a
    sentence for a person."""


class MissingCard(InstallerError):
    """A board or a version the index does not have: the table of what it
    has follows it."""


# ---------------------------------------------------------------------------
# packages.yaml


def _scalar(text):
    """A value of packages.yaml: a flow list ([a, b]) as a list, else the
    text without its surrounding blanks."""
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        return [item.strip() for item in text[1:-1].split(",") if item.strip()]
    return text


def parse_packages(text):
    """packages.yaml's `text`: a dict with release, arch, want, leave_out,
    check, build_want and remove (when there are any), minirootfs (a dict),
    packages, build_packages and pypi (lists of dicts). InstallerError for
    a line outside the subset."""
    data, key, item = {}, None, None
    for number, line in enumerate(text.splitlines(), 1):
        # Blank lines and comments.
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()

        # A key at the top; a list's item; a field of an item or a mapping.
        if indent == 0:
            if ":" not in content:
                raise InstallerError(f"packages.yaml line {number}: no key")
            key, _, value = content.partition(":")
            key = key.strip()
            data[key] = _scalar(value) if value.strip() else None
            item = None
        elif key is None:
            raise InstallerError(f"packages.yaml line {number}: indented without a key")
        elif content.startswith("- "):
            if data[key] is None:
                data[key] = []
            if not isinstance(data[key], list):
                raise InstallerError(f"packages.yaml line {number}: a list item in {key}")
            item = {}
            data[key].append(item)
            k, _, v = content[2:].partition(":")
            item[k.strip()] = _scalar(v)
        else:
            k, _, v = content.partition(":")
            if item is not None:
                item[k.strip()] = _scalar(v)
            else:
                if data[key] is None:
                    data[key] = {}
                data[key][k.strip()] = _scalar(v)
    return data


def write_packages(path, data):
    """`data` (as parse_packages returns it) written to `path`, in the
    subset parse_packages reads."""
    lines = [PACKAGES_HEADER.rstrip("\n"), ""]
    for key in ("release", "arch"):
        lines.append(f"{key}: {data[key]}")
    lines.append(f"want: [{', '.join(data['want'])}]")
    for key in ("leave_out", "check", "build_want", "remove"):
        if data.get(key):
            lines.append(f"{key}: [{', '.join(data[key])}]")
    lines.append("minirootfs:")
    for field in ("file", "url", "sha256"):
        lines.append(f"  {field}: {data['minirootfs'][field]}")
    for key in ("packages", "build_packages", "pypi"):
        if key == "packages" or data.get(key):
            lines.append(f"{key}:")
        for package in data.get(key) or []:
            for n, field in enumerate(PACKAGES_FIELDS):
                lines.append(f"  {'- ' if n == 0 else '  '}{field}: {package[field]}")
    Path(path).write_text("\n".join(lines) + "\n")


def package_files(data, key="packages"):
    """Every file of a list of packages.yaml (packages, build_packages,
    pypi): (file, url, sha256), for packages the mini root filesystem
    first."""
    entries = ([data["minirootfs"]] if key == "packages" else []) + list(data.get(key) or [])
    return [(e["file"], e["url"], e["sha256"]) for e in entries]


# ---------------------------------------------------------------------------
# Downloads


def sha256_of(path):
    """The SHA-256 of the file at `path`, as lower-case hex."""
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def key_of(*parts):
    """A cache's key: the SHA-256 of `parts` (bytes, or text) one after
    another, each ended by a zero byte."""
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part if isinstance(part, bytes) else str(part).encode())
        digest.update(b"\0")
    return digest.hexdigest()


def key_of_tree(top):
    """A cache's key of the files below `top`: their paths, link targets
    and contents, bytecode left out (its bytes change with its sources'
    times)."""
    parts = []
    for path in sorted(p for p in top.rglob("*") if (p.is_symlink() or p.is_file()) and p.suffix != ".pyc"):
        parts += [path.relative_to(top).as_posix(), os.readlink(path) if path.is_symlink() else path.read_bytes()]
    return key_of(*parts)


def download(url, path, sha256, size=None):
    """The file at `url` into `path`, through a part file beside it that is
    moved into place only when it holds `sha256` (and `size`, when given)
    and is removed otherwise, Ctrl-C among the causes. A file already at
    `path` that matches is kept. Returns whether it was fetched."""
    # Kept when there already.
    if path.exists() and sha256_of(path) == sha256:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        # Read in chunks, bounded by the size it should have.
        digest, got = hashlib.sha256(), 0
        try:
            with urllib.request.urlopen(url, timeout=INDEX_TIMEOUT) as response, open(part, "wb") as out:
                while chunk := response.read(INDEX_CHUNK_SIZE):
                    got += len(chunk)
                    if size is not None and got > size:
                        raise InstallerError(f"{url}: more than the index's {size} bytes")
                    digest.update(chunk)
                    out.write(chunk)
        except OSError as e:
            raise InstallerError(f"{url}: {getattr(e, 'reason', e)}") from e

        # Moved into place only when whole and matching.
        if digest.hexdigest() != sha256 or (size is not None and got != size):
            raise InstallerError(f"{url}: {got} bytes of SHA-256 {digest.hexdigest()}, not the "
                                 f"{f'{size} bytes of ' if size is not None else ''}{sha256} it should be: refused")
        path.unlink(missing_ok=True)
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)
    return True


def fetch_packages(data, downloads):
    """Every file of packages.yaml in `downloads`, each checked against its
    SHA-256: {key: [path]} for packages, build_packages and pypi."""
    paths = {}
    for key in ("packages", "build_packages", "pypi"):
        paths[key] = []
        for file, url, sha256 in package_files(data, key):
            fetched = download(url, downloads / file, sha256)
            say("fetched" if fetched else "kept", file)
            paths[key].append(downloads / file)
    return paths


# ---------------------------------------------------------------------------
# zesdr.org's indexes (ARCH-139)


class Release:
    """One file of an index: `name`, `board`, `without` (the features left
    out, space-separated, or ""), `debug` (a debug image's card),
    `version`, `app` (whatever follows the version, as in the
    <card>-<app>.zip this installer makes, or ""; a card with one is
    never a released card to build on), `size` in bytes, `built` (an aware
    datetime), `sha256` (lower-case hex) and `url` (absolute, https)."""

    def __init__(self, name, match, size, built, sha256, url):
        """Takes the fields; `match` is the index's name pattern's match of
        `name`."""
        self.name, self.size, self.built, self.sha256, self.url = name, size, built, sha256, url
        self.board, self.version = match["board"], match["version"]
        self.without = " ".join((match["without"] or "").split("-")).strip()
        self.debug = bool(match.groupdict().get("debug"))
        self.app = match.groupdict().get("app") or ""
        self.plain = not (self.without or self.debug or self.app)


def fetch_index(url):
    """The index at `url`, as bytes; refused above INDEX_SIZE."""
    try:
        with urllib.request.urlopen(url, timeout=INDEX_TIMEOUT) as response:
            data = response.read(INDEX_SIZE + 1)
    except OSError as e:
        raise InstallerError(f"{url}: {getattr(e, 'reason', e)}") from e
    if len(data) > INDEX_SIZE:
        raise InstallerError(f"{url}: the index is larger than {INDEX_SIZE} bytes")
    return data


def parse_index(data, url, pattern):
    """The releases of the index `data`, fetched from `url`, which its
    files' URLs are relative to, whose names `pattern` matches; a file of
    another name is passed over. Anything else not as the index's form
    says refuses the whole index."""
    # The index's form: an object whose files are a list.
    try:
        index = json.loads(data)
    except ValueError as e:
        raise InstallerError(f"{url}: not JSON ({e})") from e
    files = index.get("files") if isinstance(index, dict) else None
    if not isinstance(files, list):
        raise InstallerError(f"{url}: no list of files")

    # Each file, its fields checked, every name once.
    releases, names = [], set()
    for entry in files:
        release = parse_file(entry, url, pattern)
        if release is None:
            continue
        if release.name in names:
            raise InstallerError(f"{url}: {release.name} is listed twice")
        names.add(release.name)
        releases.append(release)
    return releases


def parse_file(entry, url, pattern):
    """The release that the index's `entry` describes, None where
    `pattern` does not match its name; refused where a field is missing
    or out of its type or range."""
    # The fields' types.
    if not isinstance(entry, dict):
        raise InstallerError(f"{url}: a file that is no object")
    name, size, built = entry.get("name"), entry.get("size"), entry.get("modified")
    sha256, where = entry.get("sha256"), entry.get("url")
    if not all(isinstance(v, str) for v in (name, built, sha256, where)):
        raise InstallerError(f"{url}: a file without its name, modified, sha256 or url")
    match = pattern.fullmatch(name)
    if match is None:
        return None

    # Their ranges: the size, the SHA-256, the time and the URL.
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= INDEX_FILE_SIZE:
        raise InstallerError(f"{url}: {name}: a size of {size!r} bytes")
    if not INDEX_SHA256.fullmatch(sha256):
        raise InstallerError(f"{url}: {name}: a SHA-256 of {sha256!r}")
    try:
        built = datetime.fromisoformat(built)
    except ValueError as e:
        raise InstallerError(f"{url}: {name}: a time of {built!r}") from e
    if built.tzinfo is None:
        raise InstallerError(f"{url}: {name}: a time without its zone, {entry['modified']!r}")
    where = urllib.parse.urljoin(url, where)
    if urllib.parse.urlsplit(where).scheme != "https":
        raise InstallerError(f"{url}: {name}: a URL that is not https, {where}")
    return Release(name, match, size, built.astimezone(timezone.utc), sha256, where)


def version_key(version):
    """A key that orders versions as their numbers do: 0.10 after 0.9."""
    return [(int(part), "") if part.isdigit() else (-1, part) for part in re.findall(r"\d+|\D+", version)]


def table(releases):
    """The releases as a table of ASCII rules, the newest version first,
    then by board."""
    # The rows, each a card's.
    releases = sorted(releases, key=lambda r: (r.board, r.without, r.debug))
    releases.sort(key=lambda r: version_key(r.version), reverse=True)
    rows = [(r.version, r.board + (f" without {r.without}" if r.without else "") + (" debug" if r.debug else "")
             + (f" with {r.app}" if r.app else ""),
             r.built.strftime("%Y-%m-%d %H:%M"), f"{r.size / 2**20:.1f} MiB",
             r.sha256[:INDEX_SHORT_SHA256]) for r in releases]
    widths = [max(len(row[i]) for row in [INDEX_HEADINGS] + rows) for i in range(len(INDEX_HEADINGS))]

    # The rules, the headings and the rows.
    def line(cells):
        """One row, each cell padded to its column."""
        return "| " + " | ".join(c.ljust(w) for c, w in zip(cells, widths)) + " |\n"
    rule = "+" + "+".join("-" * (w + 2) for w in widths) + "+\n"
    return rule + line(INDEX_HEADINGS) + rule + "".join(line(row) for row in rows) + (rule if rows else "")


def choose(releases, board, version=None):
    """The plain release of `board` (every feature, no debug image,
    nothing after its version: zesdr-sdcard-<board>-<version>.zip) at
    `version`, or its highest version; MissingCard when the index has
    none."""
    found = [r for r in releases if r.board == board and r.plain and (version is None or r.version == version)]
    if not found:
        raise MissingCard(f"no plain card of {board}{f' at version {version}' if version else ''}")
    return max(found, key=lambda r: version_key(r.version))


# ---------------------------------------------------------------------------
# Programs: ZeSDR's builder image, and the board's own programs under qemu


def check_computer(binfmt=INSTALLER_BINFMT, zesdr=None):
    """Python 3.11 or later, podman, the builder image, qemu for ARM and
    the ZeSDR submodule: the sentences for what is missing (an empty list
    when all is there)."""
    problems = []
    if sys.version_info < INSTALLER_PYTHON:
        problems.append(f"Python {sys.version.split()[0]} is older than 3.11: {INSTALLER_APT} python3")
    if not shutil.which("podman"):
        problems.append(f"podman is missing: {INSTALLER_APT}")
    elif subprocess.run(["podman", "image", "exists", BUILDER_IMAGE]).returncode != 0:
        problems.append(f"ZeSDR's builder image is missing: podman pull {BUILDER_IMAGE} (make builder)")
    try:
        enabled = binfmt.read_text().splitlines()[0] == "enabled"
    except (OSError, IndexError):
        enabled = False
    if not enabled:
        problems.append(f"qemu does not run ARM programs here (no {binfmt}): {INSTALLER_APT}")
    if zesdr is not None and not (zesdr / ZESDR_PACKAGES[0] / "__init__.py").exists():
        problems.append(f"no ZeSDR checkout in {zesdr}: git submodule update --init")
    return problems


def bind_path(path):
    """`path`, absolute, as podman binds it; InstallerError for a path
    with a character podman's --volume takes as a separator."""
    path = Path(path).resolve()
    if any(c in str(path) for c in ":,") or any(c.isspace() for c in str(path)):
        raise InstallerError(f"{path}: a path with a colon, a comma or a blank cannot be bound into a "
                             "container: give --output elsewhere")
    return str(path)


def builder_command(argv, binds):
    """The command line that runs `argv` in ZeSDR's builder image as this
    user, without the network, each of `binds` bound at its own path."""
    volumes = [a for d in binds for a in ("--volume", f"{bind_path(d)}:{bind_path(d)}")]
    return ["podman", "run", "--rm", "--network", "none", "--userns=keep-id", "--env", "HOME=/tmp",
            *volumes, "--workdir", "/tmp", BUILDER_IMAGE, *argv]


def board_command(root, argv, env=(), binds=()):
    """The command line that runs `argv` with `root` as its root, the
    board's programs run by qemu, without the network, in a clean
    environment of ROOT_PATH and `env`, each (source, target) of `binds`
    bound at its target."""
    volumes = [a for source, target in binds for a in ("--volume", f"{bind_path(source)}:{target}")]
    return ["podman", "run", "--rm", "--network", "none", *volumes, "--workdir", "/",
            "--rootfs", bind_path(root),
            "/usr/bin/env", "-i", ROOT_PATH, "HOME=/tmp", "TMPDIR=/tmp", "PYTHONDONTWRITEBYTECODE=1", *env, *argv]


def run(command, what):
    """Runs `command`; its standard output, or InstallerError naming
    `what` with the end of its output when it fails."""
    r = subprocess.run(command, capture_output=True, text=True)
    if r.returncode:
        raise InstallerError(f"{what} failed:\n{(r.stdout + r.stderr).strip()[-3000:]}")
    return r.stdout


def on_board(root, argv, what, env=(), binds=()):
    """`argv` run in `root` under qemu (board_command); its standard
    output. The mount points of `binds` are removed from the root after."""
    try:
        return run(board_command(root, argv, env, binds), what)
    finally:
        for _, target in binds:
            point = root / target.lstrip("/")
            if point.is_dir() and not point.is_symlink() and not any(point.iterdir()):
                point.rmdir()


# ---------------------------------------------------------------------------
# The Alpine root


def _safe(member, dest):
    """tarfile's "tar" filter, but a symbolic link to an absolute path is
    allowed (a root file system has them; they point into the root)."""
    if member.issym() and member.linkname.startswith("/"):
        relative = Path(member.linkname).relative_to("/")
        depth = len(Path(member.name.lstrip("./")).parts) - 1
        checked = tarfile.tar_filter(member.replace(linkname=str(Path(*[".."] * depth, relative))), dest)
        return checked.replace(linkname=member.linkname)
    return tarfile.tar_filter(member, dest)


def unpack(archive, root):
    """A .tar.gz or an .apk (gzip tar segments one after another) into
    `root`; Alpine's metadata files (.PKGINFO, .SIGN.*, install scripts)
    left out; a link already there where the archive has a file is
    replaced by it, as apk does."""
    with tarfile.open(archive, "r:gz", ignore_zeros=True) as tar:
        members = [m for m in tar if not Path(m.name).name.startswith(".") or "/" in m.name.lstrip("./")]
        for m in members:
            target = root / m.name.lstrip("./")
            if not m.isdir() and target.is_symlink():
                target.unlink()
        tar.extractall(root, members=members, filter=_safe)


def site_packages(root):
    """The root's Python's site-packages; InstallerError without one."""
    sites = sorted(root.glob(ROOT_SITE))
    if not sites:
        raise InstallerError("the root has no Python (python3 in packages.yaml)")
    return sites[-1]


def install_wheel(wheel, root):
    """A wheel into the root's site-packages, as pip would without
    scripts: its .data's purelib and platlib beside the rest, its scripts
    left out (programs run as python3 -m NAME)."""
    site = site_packages(root)
    with zipfile.ZipFile(wheel) as z:
        for member in z.infolist():
            parts = Path(member.filename).parts
            if not parts or member.is_dir() or ".." in parts or Path(member.filename).is_absolute():
                continue
            if parts[0].endswith(".data"):
                if len(parts) < 3 or parts[1] not in ("purelib", "platlib"):
                    continue
                target = site.joinpath(*parts[2:])
            else:
                target = site.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def make_builder(root, build_archives, builder):
    """The builder root: a copy of `root` with the build packages in it."""
    shutil.rmtree(builder, ignore_errors=True)
    shutil.copytree(root, builder, symlinks=True)
    for archive in build_archives:
        unpack(archive, builder)
    return builder


def compile_sdists(sdists, builder, cache, build_key):
    """A wheel for the board from each source ((path, version)), made by
    the builder's pip under qemu, or kept in `cache` from a run before
    under the source's SHA-256 and `build_key` (the builder's packages,
    the compiler's flags); their paths. A build requirement the builder
    lacks stops it (build_want gets it: ./installer.py pin --build). The
    pinned version is given to setuptools-scm, as a source archive has no
    history to find it in."""
    src = builder / "tmp" / "src"
    src.mkdir(parents=True, exist_ok=True)
    wheels = []
    for sdist, version in sdists:
        # A wheel kept from before.
        kept = cache / key_of(sha256_of(sdist), build_key)
        if kept.is_dir() and any(kept.glob("*.whl")):
            say("kept", f"{next(kept.glob('*.whl')).name}, compiled before")
            wheels += sorted(kept.glob("*.whl"))
            continue

        # Compiled, then kept.
        out = builder / "tmp" / "wheels" / sdist.name
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy(sdist, src / sdist.name)
        say("compiling", f"{sdist.name} for the board (qemu)")
        on_board(builder, ["python3", "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                           "--check-build-dependencies", "--no-index", "--no-cache-dir",
                           "--wheel-dir", f"/tmp/wheels/{sdist.name}", f"/tmp/src/{sdist.name}"],
                 f"compiling {sdist.name}",
                 env=(f"CFLAGS={ROOT_CFLAGS}", f"CXXFLAGS={ROOT_CFLAGS}",
                      f"SETUPTOOLS_SCM_PRETEND_VERSION={version}"))
        shutil.rmtree(kept, ignore_errors=True)
        shutil.copytree(out, kept)
        wheels += sorted(kept.glob("*.whl"))
    return wheels


def size_of(path):
    """The bytes below `path` (or of it), links not followed."""
    if path.is_symlink() or not path.is_dir():
        return path.lstat().st_size
    total = 0
    for top, dirs, files in os.walk(path):
        total += sum(os.lstat(os.path.join(top, f)).st_size for f in files)
    return total


def matches(root, kind, patterns, kept):
    """The paths a rule of STRIP_RULES removes, outermost only, none below
    another; kind "any" takes directories and files alike."""
    # Every path a pattern names, of the rule's kind.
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

    # Those kept left out, then those below another.
    relative = {p: p.relative_to(root).as_posix() for p in found}
    found = {p for p in found if not any(fnmatch.fnmatch(relative[p], k) for k in kept)}
    return sorted(p for p in found if not any(q in p.parents for q in found))


def foreign(path):
    """Whether a file is a program or library for another platform: PE (MZ
    and a PE header), Mach-O, or ELF for another machine than ARM."""
    with open(path, "rb") as f:
        head = f.read(STRIP_HEAD_SIZE)
        if head[:4] in STRIP_MACH_O and not path.suffix == ".class":
            return True
        if head[:4] == b"\x7fELF" and len(head) >= 20:
            machine, = struct.unpack_from("<H" if head[5] == 1 else ">H", head, 18)
            return machine != STRIP_ELF_ARM
        if head[:2] == b"MZ" and len(head) >= STRIP_HEAD_SIZE:
            pe, = struct.unpack_from("<I", head, 60)
            f.seek(pe)
            return f.read(4) == b"PE\0\0"
    return False


def strip_root(root, remove=()):
    """STRIP_RULES applied below `root`, then the programs for other
    platforms, then the globs of packages.yaml's remove:; [(what, bytes,
    paths)], one line per sentence."""
    # The rules, and remove: as one rule more.
    report = {}
    rules = list(STRIP_RULES) + [("packages.yaml's remove:", "any", list(remove), [])]
    for what, kind, patterns, kept in rules:
        removed, count = 0, 0
        for path in matches(root, kind, patterns, kept):
            if not path.exists() and not path.is_symlink():
                continue                        # Under a path removed before.
            removed += size_of(path)
            count += 1
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        bytes_before, count_before = report.get(what, (0, 0))
        report[what] = (bytes_before + removed, count_before + count)

    # The programs and libraries for other platforms, by their headers.
    found = []
    for top, dirs, files in os.walk(root):
        for name in files:
            path = Path(top) / name
            if not path.is_symlink() and path.stat().st_size >= STRIP_HEAD_SIZE and foreign(path):
                found.append(path)
    report["programs for other platforms"] = (sum(p.stat().st_size for p in found), len(found))
    for path in found:
        path.unlink()
    return [(what, b, n) for what, (b, n) in report.items()]


def strip_binaries(root):
    """Every library and executable of `root` stripped (--strip-unneeded)
    by the builder image's strip for the board's ARM, run natively; what
    is no ELF file is left as it is."""
    find = (f"find {shlex.quote(bind_path(root))} -type f \\( -name '*.so' -o -name '*.so.*' -o -perm -u+x \\) "
            f"-exec {BUILDER_STRIP} --strip-unneeded {{}} + 2>/dev/null; true")
    run(builder_command(["sh", "-c", find], [root]), "stripping")


def alpine_root(data, downloads, out, key):
    """The root of packages.yaml (`data`) in out/alpine: unpacked, PyPI's
    packages put in, its sources compiled, stripped, its bytecode
    compiled; kept as it is when `key` (packages.yaml's and installer.py's
    contents) is the one it was made with. Its path."""
    # Kept from a run before.
    root, builder, mark = out / "alpine", out / "builder", out / "alpine.key"
    if root.is_dir() and mark.exists() and mark.read_text() == key:
        say("kept", f"the Alpine root ({mib(size_of(root))}): packages.yaml and installer.py unchanged")
        return root
    mark.unlink(missing_ok=True)

    # The packages, each checked against its SHA-256.
    paths = fetch_packages(data, downloads)
    shutil.rmtree(builder, ignore_errors=True)
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)

    # Alpine's packages, then PyPI's wheels.
    for archive in paths["packages"]:
        unpack(archive, root)
    versions = {p["file"]: p["version"] for p in data.get("pypi") or []}
    sdists = [(p, versions[p.name]) for p in paths["pypi"] if p.suffix != ".whl"]
    for wheel in (p for p in paths["pypi"] if p.suffix == ".whl"):
        install_wheel(wheel, root)

    # PyPI's sources, compiled in the builder root.
    before = size_of(root)
    make_builder(root, paths["build_packages"], builder)
    build_key = key_of(ROOT_CFLAGS, *(sha256_of(p) for p in paths["build_packages"]))
    for wheel in compile_sdists(sdists, builder, out / "cache" / "wheels", build_key) if sdists else []:
        install_wheel(wheel, root)
        say("built", wheel.name)

    # Stripped: the rules, then the binaries' symbols; the builder removed.
    for what, removed, count in strip_root(root, data.get("remove") or []):
        if count:
            say("stripped", f"{what}: {count} paths, {mib(removed)}")
    unstripped = size_of(root)
    strip_binaries(root)
    shutil.rmtree(builder)
    say("stripped", f"the binaries' symbols: {mib(unstripped - size_of(root))}")
    say("the root", f"{mib(before)} -> {mib(size_of(root))}")

    # Its bytecode, the board's root being read-only; then marked as made.
    compile_bytecode(root, ["/usr/lib"])
    mark.write_text(key)
    return root


def compile_bytecode(root, directories):
    """The bytecode of every Python source below `directories` of `root`
    that has none or an older one: by this computer's Python when it is
    the board's version (the same bytecode), the paths in it the board's;
    else by the board's own Python under qemu."""
    before = sum(1 for _ in root.rglob("*.pyc"))
    if (root / f"usr/lib/python{sys.version_info[0]}.{sys.version_info[1]}").is_dir():
        run([sys.executable, "-I", "-m", "compileall", "-q", "-j", "0", "-s", str(root), "-p", "/",
             *(str(root / d.lstrip("/")) for d in directories)], "compiling the bytecode")
    else:
        on_board(root, ["/usr/bin/python3", "-m", "compileall", "-q", "-j", "0", *directories],
                 "compiling the bytecode")
    say("compiled", f"the bytecode of {sum(1 for _ in root.rglob('*.pyc')) - before} modules")


# ---------------------------------------------------------------------------
# The application


def read_app(app_dir):
    """app.json of `app_dir`, checked: `name`, `start` (the program's
    command line), `environment` ("NAME=value" each), `proxy` (None, or
    `prefix` and `port`) and `mounts` (OCI mounts). InstallerError for one
    not so."""
    # The file.
    path = app_dir / "app.json"
    try:
        app = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise InstallerError(f"{path}: {e}") from e
    if not isinstance(app, dict):
        raise InstallerError(f"{path}: no object")

    # Each field in its form.
    name, start = app.get("name"), app.get("start")
    environment, proxy, mounts = app.get("environment", []), app.get("proxy"), app.get("mounts", [])
    if not isinstance(name, str) or not CARD_APP_NAME.fullmatch(name):
        raise InstallerError(f"{path}: name {name!r} is not lower-case letters, digits and _")
    if not isinstance(start, list) or not start or not all(isinstance(a, str) for a in start):
        raise InstallerError(f"{path}: start is no command line, a list of words")
    if not isinstance(environment, list) or not all(isinstance(e, str) and re.fullmatch(r"[A-Z_][A-Z0-9_]*=.*", e)
                                                    for e in environment):
        raise InstallerError(f"{path}: environment is no list of NAME=value")
    if proxy is not None:
        prefix, port = (proxy.get("prefix"), proxy.get("port")) if isinstance(proxy, dict) else (None, None)
        if not isinstance(prefix, str) or not CARD_PREFIX.fullmatch(prefix) or prefix.split("/")[1] == "api":
            raise InstallerError(f"{path}: proxy's prefix {prefix!r} is no path of its own, such as /{name}")
        if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
            raise InstallerError(f"{path}: proxy's port {port!r} is no port")
    if not isinstance(mounts, list) or not all(isinstance(m, dict) and isinstance(m.get("destination"), str)
                                               and m["destination"].startswith("/") for m in mounts):
        raise InstallerError(f"{path}: mounts is no list of mounts, each with its destination")
    return {"name": name, "start": start, "environment": environment, "proxy": proxy, "mounts": mounts}


def start_script(app):
    """The start script, CARD_START: the application in the background in
    its environment, started again CARD_RESTART_S seconds after it ends;
    then the server by exec, the container's first process (ARCH-141),
    with --proxy for an application with a web page (ARCH-140)."""
    server = list(CARD_SERVER_ARGS)
    if app["proxy"]:
        server += ["--proxy", f"{app['proxy']['prefix']}=127.0.0.1:{app['proxy']['port']}"]
    environment = " ".join(shlex.quote(e) for e in [ROOT_PATH, *app["environment"]])
    return (f"#!/bin/sh\n"
            f"#\n"
            f"# {CARD_START.rsplit('/', 1)[1]}: written by installer.py. The application {app['name']} in\n"
            f"# the background, started again {CARD_RESTART_S} s after it ends; then the radio\n"
            f"# server, by exec: it stays the container's first process (ARCH-141).\n"
            f"\n"
            f"(\n"
            f"\texport {environment}\n"
            f"\twhile :; do\n"
            f"\t\t{shlex.join(app['start'])}\n"
            f"\t\tsleep {CARD_RESTART_S}\n"
            f"\tdone\n"
            f") &\n"
            f"exec {shlex.join(server)}\n")


def patched_config(config, app):
    """The card's config.json (`config`, parsed) with the application:
    process.args the start script, its mounts added; the rest as it was
    (ARCH-141). InstallerError for a card that does not start the server
    alone, or whose mounts an application's would meet."""
    # The release's start: the server alone, nothing else.
    process = config.get("process") if isinstance(config, dict) else None
    if not isinstance(process, dict) or process.get("args") != CARD_SERVER_ARGS:
        raise InstallerError(f"{CARD_CONFIG} does not start {CARD_SERVER_ARGS[0]} alone: no released card's")

    # The start script and the application's mounts, each destination once.
    config = json.loads(json.dumps(config))
    config["process"]["args"] = ["/bin/sh", f"/{CARD_START}"]
    taken = {m.get("destination") for m in config.get("mounts", [])}
    for mount in app["mounts"]:
        if mount["destination"] in taken:
            raise InstallerError(f"app.json mounts {mount['destination']}, which {CARD_CONFIG} mounts already")
        taken.add(mount["destination"])
        config.setdefault("mounts", []).append(mount)
    return config


def mount_points(config):
    """The mount points `config` names that Alpine's root lacks (not
    /media, /dev, /proc, /sys or below them): the read-only root needs
    them."""
    return [m["destination"] for m in config.get("mounts", [])
            if m["destination"] not in CARD_OWN_MOUNTS
            and not m["destination"].startswith(tuple(d + "/" for d in CARD_OWN_MOUNTS))]


# ---------------------------------------------------------------------------
# The card


def card_of(path):
    """The match of INDEX_CARD for the zip at `path`: its board, its
    features left out, debug, its version. InstallerError for a name
    ZeSDR's make sdcard does not give, and for a card that holds an
    application already (this installer's own, <card>-<app>.zip)."""
    match = INDEX_CARD.fullmatch(Path(path).name)
    if match is None:
        raise InstallerError(f"{path}: not named as a released card, zesdr-sdcard-<board>-<version>.zip")
    if match["app"] or match["without"] or match["debug"]:
        raise InstallerError(f"{path}: not a plain released card, zesdr-sdcard-<board>-<version>.zip: "
                             "no feature left out, no debug image, no application in it")
    return match


def read_card(path):
    """The card's zip at `path`, checked: every file of CARD_FILES in it,
    no name that leaves the card's root. Its open ZipFile."""
    # A zip.
    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise InstallerError(f"{path}: {e}") from e

    # Its names: none outside the root, CARD_FILES among them.
    names = z.namelist()
    bad = [n for n in names if n.startswith("/") or ".." in Path(n).parts or "\\" in n]
    if bad:
        z.close()
        raise InstallerError(f"{path}: {bad[0]} leaves the card's root")
    missing = [f for f in CARD_FILES if f not in names]
    if missing:
        z.close()
        raise InstallerError(f"{path}: no {', '.join(missing)}: no released card")
    return z


def server_root(card, work):
    """The card's server root, unpacked from its rootfs.sqfs by the
    builder's unsquashfs into work/server. Its path."""
    # The image, out of the zip.
    image, server = work / "rootfs.sqfs", work / "server"
    shutil.rmtree(server, ignore_errors=True)
    with card.open(CARD_ROOTFS) as src, open(image, "wb") as out:
        shutil.copyfileobj(src, out)

    # Unpacked, its owners as this user's (the image's are root's).
    run(builder_command(["unsquashfs", "-no-xattrs", "-quiet", "-no-progress", "-d", str(server), str(image)],
                        [work]), "unpacking the card's server root")
    image.unlink()
    if not (server / CARD_SERVER_BINARY).is_file():
        raise InstallerError(f"{CARD_ROOTFS} has no /{CARD_SERVER_BINARY}: no released card")
    return server


def gateware_python(release, downloads, out):
    """The gateware release's python/ (bitqan, zesdr_constants.py),
    downloaded and checked, unpacked into out/gateware/<release>. Its
    path."""
    # The tarball.
    path = downloads / release.name
    fetched = download(release.url, path, release.sha256, release.size)
    say("fetched" if fetched else "kept", release.name)

    # Its python/ alone, by tarfile's data filter.
    target = out / "gateware" / release.name.removesuffix(".tar.bz2")
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    with tarfile.open(path, "r:bz2") as tar:
        members = [m for m in tar if len(Path(m.name).parts) > 2 and Path(m.name).parts[1] == "python"]
        if not members:
            raise InstallerError(f"{release.name} has no python/")
        tar.extractall(target, members=members, filter="data")
    python = next(target.iterdir()) / "python"
    if not (python / "zesdr_constants.py").is_file() or not (python / "bitqan").is_dir():
        raise InstallerError(f"{release.name}: its python/ has no zesdr_constants.py or bitqan")
    return python


def install_zesdr(zesdr, gateware, root, work):
    """ZeSDR's Python into `root`, in ZESDR_PREFIX as its checkout lays it
    out: the client and the command line from the checkout `zesdr`, the
    protocol's messages made by the builder's protoc, the shared
    constants and bitqan from the gateware release's python/ `gateware`;
    a .pth naming the two, the shipped settings files in /usr/share/zesdr,
    and /usr/local/bin/zesdr."""
    prefix = root / ZESDR_PREFIX
    shutil.rmtree(prefix, ignore_errors=True)

    # The packages, the launcher and the command's pages, as in the checkout.
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "_pb", "zesdr_constants.py")
    for package in ZESDR_PACKAGES:
        shutil.copytree(zesdr / package, prefix / package, ignore=ignore)
    shutil.copy2(zesdr / ZESDR_LAUNCHER, prefix / ZESDR_LAUNCHER)
    shutil.copytree(zesdr / ZESDR_PAGES, prefix / ZESDR_PAGES)

    # The generated files: the protocol's messages, the shared constants.
    messages = work / "_pb"
    shutil.rmtree(messages, ignore_errors=True)
    messages.mkdir(parents=True)
    run(builder_command(["protoc", "-I", str((zesdr / ZESDR_PROTO).resolve()), f"--python_out={messages}",
                         "zesdr.proto"], [zesdr / ZESDR_PROTO, work]), "protoc on zesdr.proto")
    shutil.copytree(messages, prefix / ZESDR_PACKAGES[0] / "_pb")
    shutil.copy2(gateware / "zesdr_constants.py", prefix / ZESDR_PACKAGES[0] / "zesdr_constants.py")
    shutil.copytree(gateware / "bitqan", prefix / ZESDR_GATEWARE / "bitqan", ignore=ignore)

    # Python's path to them, the shipped files, the command on PATH.
    (site_packages(root) / "zesdr.pth").write_text(f"/{ZESDR_PREFIX}/host\n/{ZESDR_PREFIX}/{ZESDR_GATEWARE}\n")
    share = root / "usr/share/zesdr"
    share.mkdir(parents=True, exist_ok=True)
    for toml in sorted((zesdr / ZESDR_SHARE).glob("*.toml")):
        shutil.copy2(toml, share / toml.name)
    command = root / "usr/local/bin/zesdr"
    command.parent.mkdir(parents=True, exist_ok=True)
    command.unlink(missing_ok=True)
    command.symlink_to(f"/{ZESDR_PREFIX}/{ZESDR_LAUNCHER}")


def copy_tree(source, target):
    """`source`'s files laid over `target`, links kept as links, a file
    already there replaced."""
    for top, dirs, files in os.walk(source):
        relative = Path(top).relative_to(source)
        (target / relative).mkdir(parents=True, exist_ok=True)
        for name in dirs + files:
            src, dst = Path(top) / name, target / relative / name
            if src.is_symlink() or not src.is_dir():
                if dst.is_symlink() or (dst.exists() and not dst.is_dir()):
                    dst.unlink()
                if src.is_symlink():
                    dst.symlink_to(os.readlink(src))
                else:
                    shutil.copy2(src, dst)
        dirs[:] = [d for d in dirs if not (Path(top) / d).is_symlink()]


def check_root(root, modules):
    """The root checked with the board's Python under qemu: the modules
    imported, zesdr --help run. InstallerError when one fails."""
    code = "import " + ", ".join(modules) + "; print('ok')"
    on_board(root, ["/usr/bin/python3", "-c", code], f"the check (import {', '.join(modules)})")
    on_board(root, ["/usr/local/bin/zesdr", "--help"], "the check (zesdr --help)")


def warm(app_dir, app, root, kept, key):
    """The caches app/warm.py makes, when there is one: run by the board's
    Python in the root, with XDG_CACHE_HOME and MPLCONFIGDIR in
    /var/cache/<app>, which stays in the root; or the caches kept in
    `kept` under `key` (the root's, ZeSDR's and the application's files)
    from a run before. Their size, or None without warm.py."""
    script = app_dir / "warm.py"
    if not script.exists():
        return None
    cache = root / "var/cache" / app["name"]
    shutil.rmtree(cache, ignore_errors=True)
    if (kept / key).is_dir():
        shutil.copytree(kept / key, cache, symlinks=True)
        say("kept", "the caches of app/warm.py, made before")
        return size_of(cache)
    cache.mkdir(parents=True)
    scratch = root / ROOT_SCRATCH
    scratch.mkdir(parents=True, exist_ok=True)
    shutil.copy(script, scratch / "warm.py")
    try:
        on_board(root, ["/usr/bin/python3", f"/{ROOT_SCRATCH}/warm.py"], "warming the caches (app/warm.py)",
                 env=(f"XDG_CACHE_HOME=/var/cache/{app['name']}", f"MPLCONFIGDIR=/var/cache/{app['name']}/matplotlib"))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    shutil.rmtree(kept / key, ignore_errors=True)
    shutil.copytree(cache, kept / key, symlinks=True)
    return size_of(cache)


def has_proxy(binary):
    """Whether the server's binary at `binary` has --proxy: its usage, as
    the binary holds it, read without running it."""
    return CARD_PROXY_USAGE in binary.read_bytes()


def make_squashfs(root, image):
    """`root` packed by the builder's mksquashfs into `image`, LZ4 (the
    board's kernel has xz and LZ4), owned by root, the files' times kept:
    the bytecode's are checked against them."""
    image.unlink(missing_ok=True)
    run(builder_command(["mksquashfs", str(root.resolve()), str(image.resolve()), *ROOT_SQUASHFS],
                        [root, image.parent]), "mksquashfs")


def write_card(card, config, image, card_dir, path):
    """The new card's zip at `path`: the card's files as they were, its
    config.json `config`, its rootfs.sqfs `image`, the files of
    `card_dir` (app/card) beside them; written to a part file renamed
    into place."""
    part = path.with_name(path.name + ".part")
    try:
        with zipfile.ZipFile(part, "w") as out:
            # The card's own files, each as it was in the zip.
            for info in card.infolist():
                if info.filename == CARD_CONFIG:
                    out.writestr(info, json.dumps(config, indent=2) + "\n", compress_type=zipfile.ZIP_DEFLATED)
                elif info.filename == CARD_ROOTFS:
                    out.write(image, CARD_ROOTFS, compress_type=zipfile.ZIP_STORED)
                else:
                    out.writestr(info, card.read(info), compress_type=info.compress_type)

            # The application's own files on the card, none in a card's file's place.
            if card_dir.is_dir():
                for file in sorted(card_dir.rglob("*")):
                    name = file.relative_to(card_dir).as_posix()
                    if name in card.namelist():
                        raise InstallerError(f"app/card/{name} would replace the card's own")
                    if file.is_file():
                        out.write(file, name, compress_type=zipfile.ZIP_DEFLATED)
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def install(card_path, app_dir, app, alpine, alpine_key, data, zesdr, gateware, out):
    """The new card of the card's zip `card_path` with the application
    (`app` of `app_dir`) in its server's container: the root `alpine`
    (made with `alpine_key`) copied, the server's root laid over it, ZeSDR's Python, the
    application, checked, packed and zipped. The new zip's path."""
    work = out / card_path.stem
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    with read_card(card_path) as card:
        # The configuration, patched before anything is built.
        try:
            config = json.loads(card.read(CARD_CONFIG))
        except ValueError as e:
            raise InstallerError(f"{card_path}: {CARD_CONFIG}: {e}") from e
        config = patched_config(config, app)

        # The roots: Alpine's, the server's over it, unchanged.
        server = server_root(card, work)
        binary = sha256_of(server / CARD_SERVER_BINARY)
        root = work / "root"
        shutil.copytree(alpine, root, symlinks=True)
        copy_tree(server, root)
        shutil.rmtree(server)
        say("server", f"SHA-256 {binary[:12]}, {'with' if has_proxy(root / CARD_SERVER_BINARY) else 'without'} "
                      f"--proxy ({card_path.name})")
        if app["proxy"] and not has_proxy(root / CARD_SERVER_BINARY):
            raise InstallerError(f"{card_path.name}: its zesdr-server has no --proxy (ARCH-140), which "
                                 f"app.json's proxy needs: a card of a later release")

        # ZeSDR's Python, the application's files, the start script.
        install_zesdr(zesdr, gateware, root, work)
        if (app_dir / "root").is_dir():
            copy_tree(app_dir / "root", root)
        start = root / CARD_START
        start.parent.mkdir(parents=True, exist_ok=True)
        start.write_text(start_script(app))
        start.chmod(0o755)
        for destination in mount_points(config):
            point = root / destination.lstrip("/")
            if not point.exists() and not point.is_symlink():
                point.mkdir(parents=True)

        # Bytecode, the check, the caches.
        compile_bytecode(root, [f"/{ZESDR_PREFIX}", "/usr/share", "/usr/local"])
        modules = list(data.get("check") or []) + [m for m in ZESDR_CHECK if m not in (data.get("check") or [])]
        check_root(root, modules)
        say("checked", f"import {', '.join(modules)}; zesdr --help: ok")
        warmed = warm(app_dir, app, root, out / "cache" / "warm",
                      key_of(alpine_key, key_of_tree(root / ZESDR_PREFIX), key_of_tree(app_dir)))
        if warmed is not None:
            say("warmed", f"the caches (app/warm.py): {mib(warmed)}")

        # The server's binary as the card had it, then the image and the zip.
        if sha256_of(root / CARD_SERVER_BINARY) != binary:
            raise InstallerError(f"/{CARD_SERVER_BINARY} changed in the root: refused")
        image = work / "rootfs.sqfs"
        make_squashfs(root, image)
        say("packed", f"{CARD_ROOTFS}: {mib(image.stat().st_size)}")
        path = out / f"{card_path.stem}-{app['name']}.zip"
        write_card(card, config, image, app_dir / "card", path)
    shutil.rmtree(work)
    say("the card", f"{path} ({mib(path.stat().st_size)}, SHA-256 {sha256_of(path)}): unzip it onto the root "
                    "of a FAT32 microSD card")
    return path


# ---------------------------------------------------------------------------
# pin: packages.yaml written anew from Alpine's indexes and PyPI


def name_of(dependency):
    """A dependency's or a provided name without its version constraint."""
    return re.split(r"[<>=~]", dependency, maxsplit=1)[0]


def parse_apkindex(text, repository):
    """An APKINDEX's packages: {name: fields}, each with its repository."""
    index = {}
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(":", 1) for line in block.splitlines() if ":" in line)
        fields["repo"] = repository
        index[fields["P"]] = fields
    return index


def providers_of(index):
    """{name provided: package}: every package provides itself, and its p:
    entries (so:libfoo.so.1, cmd:foo, py3.14:numpy)."""
    providers = {}
    for name, fields in index.items():
        providers.setdefault(name, name)
        for provided in fields.get("p", "").split():
            providers.setdefault(name_of(provided), name)
    return providers


def resolve(index, want, installed, leave_out=()):
    """The packages `want` needs, beyond `installed` (names): each one's
    dependencies followed through what packages provide, then the ones
    whose install_if is met, until nothing changes; a package in
    `leave_out` is never taken, whatever names it. KeyError for an unknown
    name."""
    providers = providers_of(index)
    have, chosen = set(installed), set()

    def add(names):
        """The packages `names` and their dependencies, into chosen."""
        todo = list(names)
        while todo:
            name = todo.pop()
            if name in chosen or name in have or name in leave_out:
                continue
            if name not in index:
                raise KeyError(name)
            chosen.add(name)
            for dependency in index[name].get("D", "").split():
                if dependency.startswith("!"):
                    continue                    # A conflict, not a need.
                provider = providers.get(name_of(dependency))
                if provider is None:
                    raise KeyError(dependency)
                todo.append(provider)

    # What is wanted, then what installs itself beside it, until no more.
    add(providers.get(name, name) for name in want)
    while True:
        present = chosen | have
        extra = [name for name, fields in index.items()
                 if name not in present and name not in leave_out and fields.get("i")
                 and all(name_of(c) in present for c in fields["i"].split())]
        if not extra:
            return chosen
        add(extra)


def fetch_url(url):
    """The bytes at `url`."""
    with urllib.request.urlopen(url, timeout=INDEX_TIMEOUT) as response:
        return response.read()


def minirootfs(release, arch):
    """The release's mini root filesystem: (file, url, sha256) from its
    latest-releases.yaml."""
    base = f"{PIN_MIRROR}/{release}/releases/{arch}"
    text = fetch_url(f"{base}/latest-releases.yaml").decode()
    for block in text.split("\n-"):
        fields = dict(re.findall(r"^\s*(\w+):\s*(\S+)\s*$", block, re.M))
        if fields.get("flavor") == "alpine-minirootfs":
            return fields["file"], f"{base}/{fields['file']}", fields["sha256"]
    raise KeyError(f"no alpine-minirootfs in {base}/latest-releases.yaml")


def installed_in(tarball):
    """The package names a mini root filesystem has installed."""
    with tarfile.open(tarball, mode="r:gz") as tar:
        member = next(m for m in tar.getmembers() if m.name.lstrip("./") == "lib/apk/db/installed")
        text = tar.extractfile(member).read().decode()
    return {line[2:] for line in text.splitlines() if line.startswith("P:")}


def pin_download(url, path):
    """`url` into `path` (kept when already there); its SHA-256 and size."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        try:
            part.write_bytes(fetch_url(url))
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)
    return sha256_of(path), path.stat().st_size


def normalized(name):
    """A Python distribution's name as PyPI compares them (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def pypi_file(release):
    """From a release's JSON (PyPI's /pypi/NAME/VERSION/json): the file to
    take, the pure wheel (py3-none-any) or else the source; None
    without."""
    files = release["urls"]
    for f in files:
        if f["packagetype"] == "bdist_wheel" and re.search(r"-py3(\.py\d+)?-none-any\.whl$|-py2\.py3-none-any\.whl$",
                                                          f["filename"]):
            return f
    return next((f for f in files if f["packagetype"] == "sdist"), None)


def unmet(requires_dist, covered):
    """The requirements (`requires_dist`) without an extra that no name in
    `covered` (normalized distribution names) satisfies."""
    missing = []
    for requirement in requires_dist or []:
        name, _, marker = requirement.partition(";")
        if "extra" in marker or "emscripten" in marker and "==" in marker:
            continue
        base = normalized(re.split(r"[<>=!~\[ (]", name.strip(), maxsplit=1)[0])
        if base not in covered:
            missing.append(requirement.strip())
    return missing


def covered_by(alpine, pypi):
    """The distribution names Alpine's packages (py3-NAME, or NAME) and
    the PyPI pins provide, as PyPI names them."""
    names = {normalized(n[4:] if n.startswith("py3-") else n) for n in alpine}
    # Alpine drops a "py" or "python-" its distributions have: py3-yaml is
    # PyYAML, py3-dateutil python-dateutil.
    names |= {f"py{n}" for n in names} | {f"python-{n}" for n in names}
    return names | {normalized(n) for n in pypi}


def pin_pypi(specs, downloads):
    """[entry] for the specs (NAME or NAME==VERSION), each with its
    requirements; KeyError for a package or version PyPI lacks."""
    entries = []
    for spec in specs:
        # The release's JSON, and the file to take.
        name, _, version = spec.partition("==")
        url = f"{PIN_PYPI}/{name}/{version}/json" if version else f"{PIN_PYPI}/{name}/json"
        try:
            release = json.loads(fetch_url(url))
        except OSError as e:
            raise KeyError(f"{spec} on PyPI ({e})") from e
        f = pypi_file(release)
        if f is None:
            raise KeyError(f"{spec}: no pure wheel or source on PyPI")

        # Downloaded and checked against PyPI's digest.
        sha, _ = pin_download(f["url"], downloads / f["filename"])
        if sha != f["digests"]["sha256"]:
            (downloads / f["filename"]).unlink()
            raise OSError(f"{f['filename']}: SHA-256 {sha}, PyPI lists {f['digests']['sha256']}")
        info = release["info"]
        entries.append({"name": info["name"], "version": info["version"], "file": f["filename"],
                        "url": f["url"], "sha256": sha, "requires": info.get("requires_dist") or []})
    return entries


def apk_entries(names, index, release, arch, downloads):
    """[entry] and their bytes, for Alpine's package names."""
    entries, total = [], 0
    for name in sorted(names):
        fields = index[name]
        file = f"{name}-{fields['V']}.apk"
        url = f"{PIN_MIRROR}/{release}/{fields['repo']}/{arch}/{urllib.parse.quote(file)}"
        sha, size = pin_download(url, downloads / file)
        entries.append({"name": name, "version": fields["V"], "file": file, "url": url, "sha256": sha})
        total += size
    return entries, total


def changes(old, new, what):
    """Prints what was added, removed or moved on between two lists of
    entries; the number unchanged."""
    before = {p["name"]: p["version"] for p in old or []}
    after = {p["name"]: p["version"] for p in new}
    for name in sorted(set(before) | set(after)):
        if name not in before:
            print(f"added     {what}{name} {after[name]}")
        elif name not in after:
            print(f"removed   {what}{name} {before[name]}")
        elif before[name] != after[name]:
            print(f"moved on  {what}{name} {before[name]} -> {after[name]}")
    return sum(1 for n in after if before.get(n) == after[n])


def pin(argv):
    """The pin command: packages.yaml written anew; the exit status 0, 1
    for a package not found or a download that failed, 2 for a wrong
    command line."""
    # The command line.
    parser = argparse.ArgumentParser(
        prog="installer.py pin",
        description="Pin the container's Alpine Linux packages into packages.yaml: what is "
                    "wanted and everything it needs, each file with its SHA-256.",
        epilog="examples:\n"
               "  ./installer.py pin                   pin again what packages.yaml wants\n"
               "  ./installer.py pin py3-scipy         add a package\n"
               "  ./installer.py pin --drop py3-scipy  no longer want it\n"
               "  ./installer.py pin --leave-out py3-qt5   never take it, though a package needs it\n"
               "  ./installer.py pin --release v3.25   move to another Alpine release\n"
               "  ./installer.py pin --pypi marimo==0.26.0   a package from PyPI (pure wheel or source)\n"
               "  ./installer.py pin --build build-base   a package for the builder alone\n"
               "  ./installer.py pin --check marimo    a module the check imports\n"
               "exit status: 0 written, 1 a package not found or a download failed, "
               "2 a wrong command line",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("add", nargs="*", metavar="PACKAGE", help="packages to want as well")
    parser.add_argument("--drop", action="append", default=[], metavar="PACKAGE",
                        help="a package no longer wanted, or no longer left out (repeatable)")
    parser.add_argument("--leave-out", action="append", default=[], metavar="PACKAGE",
                        help="a package never taken, though another names it: for a part "
                             "the container does not use (repeatable)")
    parser.add_argument("--pypi", action="append", default=[], metavar="NAME[==VERSION]",
                        help="a package from PyPI, its newest version without one (repeatable)")
    parser.add_argument("--build", action="append", default=[], metavar="PACKAGE",
                        help="an Alpine package for the builder root alone (repeatable)")
    parser.add_argument("--check", action="append", default=[], metavar="MODULE",
                        help="a module the check imports in the root (repeatable)")
    parser.add_argument("--release", help="the Alpine release, such as v3.25 (default: packages.yaml's, else v3.24)")
    parser.add_argument("--arch", help="Alpine's architecture (default: packages.yaml's, else armv7)")
    parser.add_argument("--file", default="packages.yaml", type=Path, help="the list to write (default: packages.yaml)")
    parser.add_argument("--downloads", default=Path("build/downloads"), type=Path,
                        help="where the files are kept, a directory per architecture (default: build/downloads)")
    args = parser.parse_args(argv)

    # What is wanted: packages.yaml's, changed as the command line says.
    old = parse_packages(args.file.read_text()) if args.file.exists() else dict(PACKAGES_DEFAULTS, packages=[])
    release = args.release or old.get("release") or PACKAGES_DEFAULTS["release"]
    arch = args.arch or old.get("arch") or PACKAGES_DEFAULTS["arch"]
    want = [n for n in (old.get("want") or PACKAGES_DEFAULTS["want"]) if n not in args.drop]
    want += [n for n in args.add if n not in want]
    leave_out = [n for n in (old.get("leave_out") or []) if n not in args.drop]
    leave_out += [n for n in args.leave_out if n not in leave_out]
    build_want = [n for n in (old.get("build_want") or []) if n not in args.drop]
    build_want += [n for n in args.build if n not in build_want]
    check = [n for n in (old.get("check") or []) if n not in args.drop]
    check += [n for n in args.check if n not in check]
    added = {normalized(s.partition("==")[0]) for s in args.pypi}
    pypi_specs = [f"{p['name']}=={p['version']}" for p in old.get("pypi") or []
                  if p["name"] not in args.drop and normalized(p["name"]) not in added] + args.pypi

    # Alpine's indexes, its mini root filesystem, the packages resolved.
    downloads = args.downloads / arch           # Alpine's ports share file names.
    try:
        print(f"alpine {release} {arch}: APKINDEX {', '.join(PIN_REPOSITORIES)}", file=sys.stderr)
        index = {}
        for repository in PIN_REPOSITORIES:
            url = f"{PIN_MIRROR}/{release}/{repository}/{arch}/APKINDEX.tar.gz"
            with tarfile.open(fileobj=io.BytesIO(fetch_url(url)), mode="r:gz") as tar:
                index.update(parse_apkindex(tar.extractfile("APKINDEX").read().decode(), repository))
        root_file, root_url, root_sha = minirootfs(release, arch)
        root_path = downloads / root_file
        got, _ = pin_download(root_url, root_path)
        if got != root_sha:
            root_path.unlink()
            print(f"installer.py pin: {root_file}: SHA-256 {got}, Alpine lists {root_sha}", file=sys.stderr)
            return 1
        installed = installed_in(root_path)
        chosen = resolve(index, want, installed, leave_out)
        building = resolve(index, build_want, installed | chosen) if build_want else set()
        entries, total = apk_entries(chosen, index, release, arch, downloads)
        build_entries, _ = apk_entries(building, index, release, arch, downloads)
        pypi = pin_pypi(pypi_specs, downloads)
    except KeyError as e:
        print(f"installer.py pin: no package {e.args[0]} in Alpine {release} {arch}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"installer.py pin: {e}", file=sys.stderr)
        return 1
    total += root_path.stat().st_size + sum((downloads / p["file"]).stat().st_size for p in pypi)

    # What changed, what PyPI's packages need that nothing has, the file.
    unchanged = changes(old.get("packages"), entries, "")
    changes(old.get("build_packages"), build_entries, "build ")
    changes(old.get("pypi"), pypi, "pypi ")
    covered = covered_by(chosen | installed, [p["name"] for p in pypi])
    for p in pypi:
        for requirement in unmet(p["requires"], covered):
            print(f"installer.py pin: {p['name']} needs {requirement}: neither Alpine's packages nor "
                  "pypi: has it (./installer.py pin --pypi or a py3- package)", file=sys.stderr)
    print(f"unchanged {unchanged} packages")
    write_packages(args.file, {"release": release, "arch": arch, "want": want, "leave_out": leave_out,
                               "check": check, "build_want": build_want, "remove": old.get("remove") or [],
                               "minirootfs": {"file": root_file, "url": root_url, "sha256": root_sha},
                               "packages": entries, "build_packages": build_entries,
                               "pypi": [{k: p[k] for k in PACKAGES_FIELDS} for p in pypi]})
    print(f"{args.file}: {len(entries)} packages, {len(pypi)} from PyPI and the mini root "
          f"filesystem, {total / 2**20:.1f} MiB; {len(build_entries)} for the builder")
    return 0


# ---------------------------------------------------------------------------
# The command line


def say(what, text):
    """A line of progress on standard error: what, then the text."""
    print(f"{what:<9} {text}", file=sys.stderr, flush=True)


def mib(n):
    """`n` bytes in MiB, for a person."""
    return f"{n / 2**20:.1f} MiB"


def cards_wanted(args):
    """The cards the command line names, nothing downloaded yet: a zip at
    hand, its Path, or a board's card from the index, its Release. Lists
    the cards on standard output, and returns [], when it names none."""
    # A table of the index's cards, when nothing is named.
    if not args.cards:
        sys.stdout.write(table(parse_index(fetch_index(INDEX_CARDS_URL), INDEX_CARDS_URL, INDEX_CARD)))
        return []

    # Each a zip at hand, or a board's card from the index.
    paths, releases = [], None
    for name in args.cards:
        if name.endswith(".zip"):
            path = Path(name)
            if not path.is_file():
                raise InstallerError(f"{name}: no such file")
            card_of(path)
            paths.append(path.resolve())
            continue
        if releases is None:
            releases = parse_index(fetch_index(INDEX_CARDS_URL), INDEX_CARDS_URL, INDEX_CARD)
        try:
            paths.append(choose(releases, name))
        except MissingCard as e:
            raise MissingCard(f"{e}; the cards:\n{table(releases)}") from e
    return paths


def fetched_card(card, out):
    """The path of `card`, a zip at hand as it is, or a Release
    downloaded and checked into out/downloads/zesdr.org."""
    if isinstance(card, Path):
        return card
    path = out / "downloads" / "zesdr.org" / card.name
    fetched = download(card.url, path, card.sha256, card.size)
    say("fetched" if fetched else "kept", card.name)
    return path


def main(argv=None):
    """Installs the application into each card the command line names,
    or lists the released cards, or runs pin; the exit status 0, 1 on a
    refusal, 2 on a wrong command line, 130 after Ctrl-C."""
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["pin"]:
        return pin(argv[1:])

    # The command line.
    parser = argparse.ArgumentParser(
        description="Install this repository's application into a released ZeSDR card: the card's zip "
                    "from zesdr.org, or one at hand, made into a new card's zip with the application in its "
                    "radio server's container. Given no card, the released cards, as a table.",
        epilog="examples:\n"
               "  ./installer.py                          the released cards\n"
               "  ./installer.py plutosky_r2              the board's latest card, installed\n"
               "  ./installer.py zesdr-sdcard-plutosky_r2-0.2.zip   a card's zip at hand\n"
               "  ./installer.py pin --help               packages.yaml's packages\n"
               "exit status: 0 written, 1 a refusal, 2 a wrong command line, 130 after Ctrl-C",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cards", nargs="*", metavar="BOARD|ZIP",
                        help="a board, as the table names it (its latest card), or a card's zip")
    parser.add_argument("--app", default=Path("app"), type=Path, help="the application (default: app)")
    parser.add_argument("--zesdr", default=Path("ZeSDR"), type=Path,
                        help="ZeSDR's checkout, for its Python client (default: the submodule, ZeSDR)")
    parser.add_argument("--output", default=Path("build"), type=Path,
                        help="where the downloads, the roots and the cards go (default: build)")
    args = parser.parse_args(argv)
    os.umask(INSTALLER_UMASK)

    try:
        # The released cards, or the cards named.
        out = Path(bind_path(args.output))
        if not args.cards:
            cards_wanted(args)
            return 0
        problems = check_computer(zesdr=args.zesdr)
        if problems:
            raise InstallerError("this computer cannot install yet:\n  " + "\n  ".join(problems))
        app = read_app(args.app)
        wanted = cards_wanted(args)

        # Each card's gateware release, for its Python files, found before
        # anything is downloaded: then each card and its release, alone.
        gateware_index = parse_index(fetch_index(INDEX_GATEWARE_URL), INDEX_GATEWARE_URL, INDEX_GATEWARE)
        releases = []
        for card in wanted:
            match = card_of(card if isinstance(card, Path) else card.name)
            releases.append(choose(gateware_index, match["board"], match["version"]))
        cards, gateware = [], {}
        for card, release in zip(wanted, releases):
            path = fetched_card(card, out)
            cards.append(path)
            gateware[path] = gateware_python(release, out / "downloads" / "zesdr.org", out)

        # The Alpine root, once; then each card.
        data = parse_packages(Path("packages.yaml").read_text())
        alpine_key = key_of(Path("packages.yaml").read_bytes(), Path(__file__).read_bytes())
        alpine = alpine_root(data, out / "downloads" / data["arch"], out, alpine_key)
        for card in cards:
            print(install(card, args.app.resolve(), app, alpine, alpine_key, data, args.zesdr.resolve(),
                          gateware[card], out))
    except InstallerError as e:
        print(f"installer.py: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return INSTALLER_INTERRUPTED
    return 0


if __name__ == "__main__":
    sys.exit(main())
