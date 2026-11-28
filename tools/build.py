#!/usr/bin/env python3
#
# build.py: builds the microSD card's files: the container's root file
# system as a squashfs, the card's files beside it, and the zip of them all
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
# What it does, on Ubuntu only (the same build on one's own computer and in
# GitHub Actions):
#   1. checks the computer: Ubuntu, Python 3.11 or later, mksquashfs with
#      LZ4; for what is missing it prints the line that installs it
#      (sudo apt-get install ...) and stops;
#   2. downloads every file of packages.yaml into build/downloads, checked
#      against its SHA-256 (a file already there and matching is kept; one
#      that does not match is refused and removed);
#   3. unpacks them into build/root: the mini root filesystem, then each
#      package (an .apk is gzip-compressed tar segments one after another;
#      Alpine's metadata files are left out, nothing of a package is run);
#      the Python packages of lib/ (zesdr: the radio) into its
#      site-packages; the mount points config.json names are made;
#   4. makes the root a squashfs, LZ4 (the fastest to read on the board),
#      owned by root, as rootfs.sqfs in each container directory of the
#      card (the directories of sdcard/ with a config.json);
#   5. copies sdcard/ beside it into build/sdcard and writes
#      build/zesdr-sdcard.zip, whose root is the card's root.
#
# Inputs: packages.yaml, lib/, sdcard/. Outputs: build/downloads, build/root,
# build/sdcard, build/zesdr-sdcard.zip. Exit status: 0 built; 1 a tool
# missing, not Ubuntu, a download failed or did not match; 2 a wrong command
# line. Run it from the repository's root:
#   tools/build.py
#   tools/build.py --output /tmp/card

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packages  # noqa: E402

PYTHON_MIN = (3, 11)
ZIP_NAME = "zesdr-sdcard.zip"


class BuildError(Exception):
    """Something the build cannot go on without, said in a sentence."""


def check_system(os_release=Path("/etc/os-release")):
    """Ubuntu, Python 3.11 or later, mksquashfs with LZ4: the sentences for
    what is missing (an empty list when all is there)."""
    problems = []
    try:
        fields = dict(line.split("=", 1) for line in os_release.read_text().splitlines() if "=" in line)
    except OSError:
        fields = {}
    if fields.get("ID", "").strip('"') != "ubuntu":
        name = fields.get("PRETTY_NAME", "this system").strip('"')
        problems.append(f"{name} is not Ubuntu: build.py supports Ubuntu only "
                        "(or build with GitHub Actions: docs/build-on-github.md)")
        return problems
    if sys.version_info < PYTHON_MIN:
        problems.append(f"Python {sys.version.split()[0]} is older than 3.11: "
                        "sudo apt-get install python3")
    mksquashfs = shutil.which("mksquashfs")
    if not mksquashfs:
        problems.append("mksquashfs is missing: sudo apt-get install squashfs-tools")
    else:
        if not lz4_works(mksquashfs):
            problems.append("this mksquashfs has no LZ4 (Ubuntu 24.04's has not): build on Ubuntu "
                            "26.04 or later, or with GitHub Actions: docs/build-on-github.md")
    return problems


def lz4_works(mksquashfs):
    """Whether mksquashfs makes LZ4 images: tried on an empty directory, as
    its versions report their compressors differently."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "in").mkdir()
        r = subprocess.run([mksquashfs, str(Path(d) / "in"), str(Path(d) / "out.sqfs"), "-comp", "lz4",
                            "-noappend", "-quiet"], capture_output=True)
        return r.returncode == 0


def sha256_of(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(file, url, sha256, downloads):
    """file in downloads, matching sha256: kept when already there, else
    downloaded; a file that does not match is removed and refused."""
    path = downloads / file
    if path.exists() and sha256_of(path) == sha256:
        return path, False
    downloads.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=120) as response, open(part, "wb") as out:
            shutil.copyfileobj(response, out)
    except OSError as e:
        part.unlink(missing_ok=True)
        raise BuildError(f"{url}: {e} (has Alpine moved the package on? tools/pin.py)") from e
    got = sha256_of(part)
    if got != sha256:
        part.unlink()
        path.unlink(missing_ok=True)
        raise BuildError(f"{file}: its SHA-256 is {got}, packages.yaml pins {sha256}: refused")
    part.rename(path)
    return path, True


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
    """A .tar.gz or an .apk (gzip tar segments one after another) into root;
    Alpine's metadata files (.PKGINFO, .SIGN.*, install scripts) left out."""
    with tarfile.open(archive, "r:gz", ignore_zeros=True) as tar:
        members = [m for m in tar if not Path(m.name).name.startswith(".") or "/" in m.name.lstrip("./")]
        tar.extractall(root, members=members, filter=_safe)


def mount_points(config):
    """The mount points config.json names that Alpine's root lacks (not
    /media, /dev, /proc, /sys or below them): the read-only root needs them."""
    data = json.loads(Path(config).read_text())
    own = ("/media", "/dev", "/proc", "/sys")          # Alpine's root has them.
    return [m["destination"] for m in data.get("mounts", [])
            if m["destination"] not in own and not m["destination"].startswith(tuple(d + "/" for d in own))]


def install_library(lib, root):
    """The packages in lib/ (zesdr, the radio's) into the root's Python,
    its site-packages, without compiled files."""
    sites = sorted(root.glob("usr/lib/python3.*/site-packages"))
    if not sites:
        raise BuildError("the root has no Python (python3 in packages.yaml)")
    for package in sorted(p for p in lib.iterdir() if (p / "__init__.py").exists()):
        shutil.copytree(package, sites[-1] / package.name, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def build(repo, out):
    """The whole build: out/downloads, out/root, out/sdcard, out/zesdr-sdcard.zip."""
    data = packages.read(repo / "packages.yaml")
    downloads, root, card = out / "downloads", out / "root", out / "sdcard"

    archives = []
    for file, url, sha256 in packages.files(data):
        path, fetched = fetch(file, url, sha256, downloads)
        print(f"{'fetched' if fetched else 'kept   '}  {file}")
        archives.append(path)

    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    for archive in archives:
        unpack(archive, root)

    install_library(repo / "lib", root)

    containers = sorted(p.parent for p in (repo / "sdcard").glob("*/config.json"))
    if not containers:
        raise BuildError("no container in sdcard/: a directory with a config.json")
    for container in containers:
        for destination in mount_points(container / "config.json"):
            (root / destination.lstrip("/")).mkdir(parents=True, exist_ok=True)

    shutil.rmtree(card, ignore_errors=True)
    shutil.copytree(repo / "sdcard", card, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for container in containers:
        image = card / container.name / "rootfs.sqfs"
        subprocess.run(["mksquashfs", str(root), str(image), "-comp", "lz4", "-all-root",
                        "-noappend", "-quiet"], check=True)
        print(f"built    {image.relative_to(out)}: {image.stat().st_size / 2**20:.1f} MiB")

    zip_path = out / ZIP_NAME
    with zipfile.ZipFile(zip_path, "w") as z:
        for path in sorted(card.rglob("*")):
            if path.is_file():
                kind = zipfile.ZIP_STORED if path.suffix == ".sqfs" else zipfile.ZIP_DEFLATED
                z.write(path, path.relative_to(card), compress_type=kind)
    print(f"the card: {zip_path} ({zip_path.stat().st_size / 2**20:.1f} MiB): "
          "unzip it onto the root of a FAT32 microSD card")
    return zip_path


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build the microSD card's files on Ubuntu: the container's root as an "
                    "LZ4 squashfs, the card's files beside it, and zesdr-sdcard.zip.",
        epilog="examples:\n"
               "  tools/build.py                   build into build/\n"
               "  tools/build.py --output /tmp/x   build elsewhere\n"
               "exit status: 0 built, 1 a tool missing, not Ubuntu, a download failed or did "
               "not match, 2 a wrong command line",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", default=Path("build"), type=Path,
                        help="where the build goes (default: build)")
    args = parser.parse_args(argv)

    problems = check_system()
    if problems:
        print("build.py: this computer cannot build the card yet:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    repo = Path(__file__).resolve().parent.parent
    try:
        build(repo, args.output.resolve())
    except (BuildError, packages.FormatError, subprocess.CalledProcessError) as e:
        print(f"build.py: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
