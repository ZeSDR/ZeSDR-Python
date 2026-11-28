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
#      LZ4, qemu's user-mode emulation registered for ARM, sudo; for what is
#      missing it prints the line that installs it (sudo apt-get install
#      ...) and stops;
#   2. downloads every file of packages.yaml into build/downloads/ARCH, checked
#      against its SHA-256 (a file already there and matching is kept; one
#      that does not match is refused and removed);
#   3. unpacks them into build/root: the mini root filesystem, then each
#      package (an .apk is gzip-compressed tar segments one after another;
#      Alpine's metadata files are left out, nothing of a package is run);
#      the Python packages of lib/ (zesdr: the radio) and pypi:'s pure
#      wheels into its site-packages;
#   4. a builder root in build/builder: the root and build_packages (strip,
#      and for sources the compiler and pip); pypi:'s sources (sdists)
#      compiled there by pip under qemu, for the Cortex-A9 with NEON,
#      without a cache, and their wheels put into the root;
#   5. strips the root: strip.py's rules (tests, documentation, headers,
#      sources, caches, ...), then every library and executable by the
#      board's own strip under qemu in the builder, which is then removed;
#      it prints what each step removed;
#   6. compiles the bytecode of every Python module that has none (what
#      came from PyPI and lib/; Alpine's are compiled), with the board's
#      Python under qemu: on the board the root is read-only, and a module
#      without bytecode would be compiled again at every start (marimo's
#      imports: 35 s without, 12 s with);
#   7. checks it: imports check:'s modules in the root under qemu; a failure
#      stops the build; then, when the repository has tools/warm.py, runs it
#      there to make caches its programs would otherwise make at every
#      start on the board (matplotlib's font list, jedi's parsed modules),
#      in XDG_CACHE_HOME and MPLCONFIGDIR; they go onto the card as cache/
#      beside each container, writable and kept, not into the root;
#   8. the mount points config.json names are made; the root becomes a
#      squashfs, LZ4 (the fastest to read on the board), owned by root, as
#      rootfs.sqfs in each container directory of the card (the directories
#      of sdcard/ with a config.json);
#   9. copies sdcard/ beside it into build/sdcard and writes
#      build/zesdr-sdcard.zip, whose root is the card's root.
# Steps 4 to 7 run the board's programs in a chroot, which needs root:
# `sudo unshare --mount` (its mounts of /dev and /proc go with it), the
# programs themselves as the user who runs build.py.
#
# Inputs: packages.yaml, lib/, sdcard/, tools/warm.py. Outputs: build/downloads, build/root,
# build/sdcard, build/zesdr-sdcard.zip. Exit status: 0 built; 1 a tool
# missing, not Ubuntu, a download failed or did not match, a compile or the
# check failed; 2 a wrong command line. Run it from the repository's root:
#   tools/build.py
#   tools/build.py --output /tmp/card

import argparse
import hashlib
import json
import os
import shlex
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
import strip  # noqa: E402

PYTHON_MIN = (3, 11)
ZIP_NAME = "zesdr-sdcard.zip"
BINFMT = Path("/proc/sys/fs/binfmt_misc/qemu-arm")
APT = "sudo apt-get install squashfs-tools qemu-user qemu-user-binfmt"
# The board's processor, for what is compiled here: Alpine's own packages
# are built for any ARMv7 (VFPv3, no NEON at compile time).
CFLAGS = "-O2 -mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard"


class BuildError(Exception):
    """Something the build cannot go on without, said in a sentence."""


def check_system(os_release=Path("/etc/os-release"), binfmt=BINFMT):
    """Ubuntu, Python 3.11 or later, mksquashfs with LZ4, qemu for ARM and
    sudo: the sentences for what is missing (an empty list when all is
    there)."""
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
        problems.append(f"mksquashfs is missing: {APT}")
    elif not lz4_works(mksquashfs):
        problems.append("this mksquashfs has no LZ4 (Ubuntu 24.04's has not): build on Ubuntu "
                        "26.04 or later, or with GitHub Actions: docs/build-on-github.md")
    try:
        enabled = binfmt.read_text().splitlines()[0] == "enabled"
    except (OSError, IndexError):
        enabled = False
    if not enabled:
        problems.append(f"qemu does not run ARM programs here (no {binfmt}): {APT}")
    if not shutil.which("sudo"):
        problems.append("sudo is missing: the board's programs run in a chroot, which needs it")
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
    Alpine's metadata files (.PKGINFO, .SIGN.*, install scripts) left out; a
    link already there where the archive has a file is replaced by it."""
    with tarfile.open(archive, "r:gz", ignore_zeros=True) as tar:
        members = [m for m in tar if not Path(m.name).name.startswith(".") or "/" in m.name.lstrip("./")]
        for m in members:                       # A file replaces a link (BusyBox's), as apk does.
            target = root / m.name.lstrip("./")
            if not m.isdir() and target.is_symlink():
                target.unlink()
        tar.extractall(root, members=members, filter=_safe)


def site_packages(root):
    sites = sorted(root.glob("usr/lib/python3.*/site-packages"))
    if not sites:
        raise BuildError("the root has no Python (python3 in packages.yaml)")
    return sites[-1]


def install_library(lib, root):
    """The packages in lib/ (zesdr, the radio's) into the root's Python,
    its site-packages, without compiled files."""
    site = site_packages(root)
    for package in sorted(p for p in lib.iterdir() if (p / "__init__.py").exists()):
        shutil.copytree(package, site / package.name, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def install_wheel(wheel, root):
    """A wheel into the root's site-packages, as pip would without scripts:
    its .data's purelib and platlib beside the rest, its scripts left out
    (programs run as python3 -m NAME)."""
    site = site_packages(root)
    with zipfile.ZipFile(wheel) as z:
        for member in z.infolist():
            parts = Path(member.filename).parts
            if not parts or member.is_dir() or ".." in parts:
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


def chroot_command(root, argv, env=(), binds=()):
    """The command line that runs argv in root as this user, with /dev, a
    tmpfs on /dev/shm and /proc mounted, and (source, target below root)
    bound, in a mount
    namespace of its own, so that nothing stays mounted."""
    lines = [f"mount --bind /dev {shlex.quote(str(root / 'dev'))}",
             # The bind leaves out the host's own tmpfs on /dev/shm, which
             # Python's semaphores (multiprocessing) need.
             f"mount -t tmpfs -o mode=1777,size=64m tmpfs {shlex.quote(str(root / 'dev/shm'))}",
             f"mount -t proc proc {shlex.quote(str(root / 'proc'))}"]
    for source, target in binds:
        (root / target).mkdir(parents=True, exist_ok=True)
        lines.append(f"mount --bind {shlex.quote(str(source))} {shlex.quote(str(root / target))}")
    lines.append(f"exec chroot --userspec={os.getuid()}:{os.getgid()} {shlex.quote(str(root))} "
                 "/usr/bin/env -i " + " ".join(shlex.quote(e) for e in
                                               ("PATH=/usr/bin:/bin:/usr/sbin:/sbin", "HOME=/tmp",
                                                "TMPDIR=/tmp", "PYTHONDONTWRITEBYTECODE=1", *env))
                 + " " + " ".join(shlex.quote(a) for a in argv))
    return ["sudo", "unshare", "--mount", "--", "sh", "-ec", "\n".join(lines)]


def in_chroot(root, argv, what, env=(), binds=()):
    r = subprocess.run(chroot_command(root, argv, env, binds), capture_output=True, text=True)
    if r.returncode:
        raise BuildError(f"{what} failed:\n{(r.stdout + r.stderr).strip()[-3000:]}")
    return r.stdout


def make_builder(root, build_archives, builder):
    """The builder root: a copy of root with the build packages in it."""
    shutil.rmtree(builder, ignore_errors=True)
    shutil.copytree(root, builder, symlinks=True)
    for archive in build_archives:
        unpack(archive, builder)
    (builder / "tmp").chmod(0o755)
    return builder


def compile_sdists(sdists, builder):
    """A wheel for the board from each source ((path, version)), made by
    the builder's pip under qemu; their paths. A build requirement the
    builder lacks stops it (build_want gets it: tools/pin.py --build). The
    pinned version is given to setuptools-scm, as a source archive has no
    history to find it in."""
    src, out = builder / "tmp" / "src", builder / "tmp" / "wheels"
    src.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    for sdist, version in sdists:
        shutil.copy(sdist, src / sdist.name)
        print(f"compiling {sdist.name} for the board (qemu)")
        in_chroot(builder, ["python3", "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                            "--check-build-dependencies", "--no-index", "--no-cache-dir",
                            "--wheel-dir", "/tmp/wheels",
                            f"/tmp/src/{sdist.name}"], f"compiling {sdist.name}",
                  env=(f"CFLAGS={CFLAGS}", f"CXXFLAGS={CFLAGS}",
                       f"SETUPTOOLS_SCM_PRETEND_VERSION={version}"))
    return sorted(out.glob("*.whl"))


def strip_binaries(root, builder):
    """Every library and executable of the root stripped (--strip-unneeded)
    by the board's own strip, run under qemu in the builder root, the root
    bound into it at /mnt/target; what is no ELF file is left as it is."""
    find = ("find /mnt/target -type f \\( -name '*.so' -o -name '*.so.*' -o -perm -u+x \\) "
            "-exec strip --strip-unneeded {} + 2>/dev/null; true")
    in_chroot(builder, ["/bin/sh", "-c", find], "stripping", binds=((root, "mnt/target"),))


def compile_bytecode(root):
    """Bytecode for every Python source of the root that has none (the
    packages from PyPI and lib/; Alpine's come compiled), made by the board's
    own Python under qemu: the root is read-only on the board, where a module
    without it is compiled again at every start. The number compiled."""
    before = sum(1 for _ in root.rglob("*.pyc"))
    in_chroot(root, ["/usr/bin/python3", "-m", "compileall", "-q", "-j", "0", "/usr/lib"],
              "compiling the bytecode")
    return sum(1 for _ in root.rglob("*.pyc")) - before


def warm(repo, root, out):
    """The caches tools/warm.py of the repository makes, when it has one: run
    by the board's Python under qemu in the root, with XDG_CACHE_HOME and
    MPLCONFIGDIR in /tmp/cache, which is then moved out of the root to
    out/cache (each container's directory on the card gets it as cache/).
    Its size, or None without warm.py."""
    script = repo / "tools" / "warm.py"
    if not script.exists():
        return None
    cache = root / "tmp" / "cache"
    shutil.rmtree(cache, ignore_errors=True)
    cache.mkdir(parents=True)
    shutil.copy(script, root / "tmp" / "warm.py")
    try:
        in_chroot(root, ["/usr/bin/python3", "/tmp/warm.py"], "warming the caches (tools/warm.py)",
                  env=("XDG_CACHE_HOME=/tmp/cache", "MPLCONFIGDIR=/tmp/cache/matplotlib"))
    finally:
        (root / "tmp" / "warm.py").unlink(missing_ok=True)
    shutil.rmtree(out / "cache", ignore_errors=True)
    shutil.move(cache, out / "cache")
    return strip.size_of(out / "cache")


def check(root, modules):
    """The modules imported in the root under qemu; BuildError if one fails."""
    if not modules:
        return
    code = "import " + ", ".join(modules) + "; print('ok')"
    in_chroot(root, ["/usr/bin/python3", "-c", code], f"the check (import {', '.join(modules)})")


def mount_points(config):
    """The mount points config.json names that Alpine's root lacks (not
    /media, /dev, /proc, /sys or below them): the read-only root needs them."""
    data = json.loads(Path(config).read_text())
    own = ("/media", "/dev", "/proc", "/sys")          # Alpine's root has them.
    return [m["destination"] for m in data.get("mounts", [])
            if m["destination"] not in own and not m["destination"].startswith(tuple(d + "/" for d in own))]


def mib(n):
    return f"{n / 2**20:.1f} MiB"


def build(repo, out):
    """The whole build: out/downloads, out/root, out/sdcard, out/zesdr-sdcard.zip."""
    data = packages.read(repo / "packages.yaml")
    downloads = out / "downloads" / data["arch"]       # Alpine's ports share file names.
    root, card, builder = out / "root", out / "sdcard", out / "builder"

    paths = {}
    for key in ("packages", "build_packages", "pypi"):
        paths[key] = []
        for file, url, sha256 in packages.files(data, key):
            path, fetched = fetch(file, url, sha256, downloads)
            print(f"{'fetched' if fetched else 'kept   '}  {file}")
            paths[key].append(path)

    shutil.rmtree(builder, ignore_errors=True)
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    for archive in paths["packages"]:
        unpack(archive, root)
    install_library(repo / "lib", root)
    wheels = [p for p in paths["pypi"] if p.suffix == ".whl"]
    versions = {p["file"]: p["version"] for p in data.get("pypi") or []}
    sdists = [(p, versions[p.name]) for p in paths["pypi"] if p.suffix != ".whl"]
    for wheel in wheels:
        install_wheel(wheel, root)

    before = strip.size_of(root)
    make_builder(root, paths["build_packages"], builder)
    for wheel in compile_sdists(sdists, builder) if sdists else []:
        install_wheel(wheel, root)
        print(f"built    {wheel.name}")
    for what, removed, count in strip.apply(root, data.get("remove") or []):
        if count:
            print(f"stripped {what}: {count} paths, {mib(removed)}")
    unstripped = strip.size_of(root)
    strip_binaries(root, builder)
    shutil.rmtree(builder)
    print(f"stripped the binaries' symbols: {mib(unstripped - strip.size_of(root))}")
    print(f"the root: {mib(before)} -> {mib(strip.size_of(root))}")
    print(f"compiled the bytecode of {compile_bytecode(root)} modules")
    check(root, data.get("check") or [])
    print(f"checked  import {', '.join(data.get('check') or [])}: ok")
    warmed = warm(repo, root, out)
    if warmed is not None:
        print(f"warmed   the caches (tools/warm.py): {mib(warmed)}")

    containers = sorted(p.parent for p in (repo / "sdcard").glob("*/config.json"))
    if not containers:
        raise BuildError("no container in sdcard/: a directory with a config.json")
    for container in containers:
        for destination in mount_points(container / "config.json"):
            (root / destination.lstrip("/")).mkdir(parents=True, exist_ok=True)

    shutil.rmtree(card, ignore_errors=True)
    shutil.copytree(repo / "sdcard", card, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for container in containers:
        if warmed is not None:
            shutil.copytree(out / "cache", card / container.name / "cache")
        image = card / container.name / "rootfs.sqfs"
        subprocess.run(["mksquashfs", str(root), str(image), "-comp", "lz4", "-all-root",
                        "-noappend", "-quiet"], check=True)
        print(f"built    {image.relative_to(out)}: {mib(image.stat().st_size)}")

    zip_path = out / ZIP_NAME
    with zipfile.ZipFile(zip_path, "w") as z:
        for path in sorted(card.rglob("*")):
            if path.is_file():
                kind = zipfile.ZIP_STORED if path.suffix == ".sqfs" else zipfile.ZIP_DEFLATED
                z.write(path, path.relative_to(card), compress_type=kind)
    print(f"the card: {zip_path} ({mib(zip_path.stat().st_size)}): "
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
               "not match, a compile or the check failed, 2 a wrong command line",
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
