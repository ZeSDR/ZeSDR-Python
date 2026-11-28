#!/usr/bin/env python3
#
# pin.py: pins the container's packages: Alpine Linux's, resolved with
# everything they need, and Python packages from PyPI, each file with its
# SHA-256 in packages.yaml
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
# What it does: reads packages.yaml's release, architecture and the
# packages wanted (want:); fetches that release's package indexes (main and
# community, APKINDEX) and its mini root filesystem; resolves the wanted
# packages and every dependency, by name and by what packages provide
# (so:libfoo.so.1, cmd:...), adds the packages Alpine installs by itself
# (install_if, such as the precompiled *-pyc ones), leaves out what the
# mini root filesystem has already and what leave_out names; resolves the
# builder's packages (build_want: the compiler and its kin, for what comes
# from PyPI as source) the same way, beyond the root's; pins the PyPI
# packages (pypi:) at a version, the py3-none-any wheel or else the source
# (sdist), and says which of their requirements neither Alpine's packages
# nor pypi: cover (it resolves none of them itself); downloads every file
# into build/downloads and hashes it; and writes packages.yaml anew, with
# the modules build.py imports to check the root (check:). It prints what
# was added, removed or moved on, and the root's size.
#
# The architecture is Alpine's armv7 port (ARMv7-A, Thumb-2, VFPv3: OpenSSL
# with NEON, numpy with NEON dispatch), not armhf (ARMv6, VFPv2, no NEON).
#
# Inputs: packages.yaml (or the defaults: v3.24, armv7, python3 py3-numpy
# pyc), Alpine's mirror (dl-cdn.alpinelinux.org), PyPI's JSON API. Outputs:
# packages.yaml, the files in build/downloads/ARCH (build.py takes them
# from there; Alpine's ports give their packages the same file names). Exit status: 0 written; 1 a package not found, a download
# failed; 2 a wrong command line. Nothing it downloads is run.
#
# Run it from the repository's root:
#   tools/pin.py                      pin again what packages.yaml wants
#   tools/pin.py py3-scipy            add a package to what is wanted
#   tools/pin.py --drop py3-scipy     no longer want it
#   tools/pin.py --release v3.25      move to another Alpine release
#   tools/pin.py --pypi marimo==0.26.0  a package from PyPI
#   tools/pin.py --build build-base   a package for the builder alone
#   tools/pin.py --check marimo       a module build.py's check imports

import argparse
import hashlib
import io
import json
import re
import sys
import tarfile
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packages  # noqa: E402

MIRROR = "https://dl-cdn.alpinelinux.org/alpine"
REPOSITORIES = ("main", "community")
PYPI = "https://pypi.org/pypi"
DEFAULTS = {"release": "v3.24", "arch": "armv7", "want": ["python3", "py3-numpy", "pyc"]}


def fetch(url):
    """The bytes at url."""
    with urllib.request.urlopen(url, timeout=120) as response:
        return response.read()


def name_of(dependency):
    """A dependency's or a provided name without its version constraint."""
    return re.split(r"[<>=~]", dependency, maxsplit=1)[0]


def parse_index(text, repository):
    """An APKINDEX's packages: {name: fields}, each with the repository."""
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
    """The packages want needs, beyond installed (names): each one's
    dependencies followed through what packages provide, then the ones whose
    install_if is met, until nothing changes; a package in leave_out is never
    taken, whatever names it. Unknown names raise KeyError."""
    providers = providers_of(index)
    have = set(installed)
    chosen = set()

    def add(names):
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

    add(providers.get(name, name) for name in want)
    while True:
        present = chosen | have
        extra = [name for name, fields in index.items()
                 if name not in present and name not in leave_out and fields.get("i")
                 and all(name_of(c) in present for c in fields["i"].split())]
        if not extra:
            return chosen
        add(extra)


def minirootfs(release, arch):
    """The release's mini root filesystem: (file, url, sha256) from its
    latest-releases.yaml."""
    base = f"{MIRROR}/{release}/releases/{arch}"
    text = fetch(f"{base}/latest-releases.yaml").decode()
    for block in text.split("\n-"):
        fields = dict(re.findall(r"^\s*(\w+):\s*(\S+)\s*$", block, re.M))
        if fields.get("flavor") == "alpine-minirootfs":
            return fields["file"], f"{base}/{fields['file']}", fields["sha256"]
    raise KeyError(f"no alpine-minirootfs in {base}/latest-releases.yaml")


def installed_in(tarball):
    """The package names a mini root filesystem has installed."""
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        member = next(m for m in tar.getmembers() if m.name.lstrip("./") == "lib/apk/db/installed")
        text = tar.extractfile(member).read().decode()
    return {line[2:] for line in text.splitlines() if line.startswith("P:")}


def download(url, path):
    """url into path (kept when already there); its SHA-256 and size."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(path.suffix + ".part")
        part.write_bytes(fetch(url))
        part.rename(path)
    data = path.read_bytes()
    return hashlib.sha256(data).hexdigest(), len(data)


def normalized(name):
    """A Python distribution's name as PyPI compares them (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def pypi_file(release):
    """From a release's JSON (PyPI's /pypi/NAME/VERSION/json): the file to
    take, the pure wheel (py3-none-any) or else the source; None without."""
    files = release["urls"]
    for f in files:
        if f["packagetype"] == "bdist_wheel" and re.search(r"-py3(\.py\d+)?-none-any\.whl$|-py2\.py3-none-any\.whl$",
                                                          f["filename"]):
            return f
    return next((f for f in files if f["packagetype"] == "sdist"), None)


def unmet(requires_dist, covered):
    """The requirements (requires_dist) without an extra that no name in
    covered (normalized distribution names) satisfies."""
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
    """The distribution names Alpine's packages (py3-NAME, or NAME) and the
    PyPI pins provide, as PyPI names them."""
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
        name, _, version = spec.partition("==")
        url = f"{PYPI}/{name}/{version}/json" if version else f"{PYPI}/{name}/json"
        try:
            release = json.loads(fetch(url))
        except OSError as e:
            raise KeyError(f"{spec} on PyPI ({e})") from e
        f = pypi_file(release)
        if f is None:
            raise KeyError(f"{spec}: no pure wheel or source on PyPI")
        sha, _ = download(f["url"], downloads / f["filename"])
        if sha != f["digests"]["sha256"]:
            (downloads / f["filename"]).unlink()
            raise OSError(f"{f['filename']}: SHA-256 {sha}, PyPI lists {f['digests']['sha256']}")
        info = release["info"]
        entries.append({"name": info["name"], "version": info["version"], "file": f["filename"],
                        "url": f["url"], "sha256": sha, "requires": info.get("requires_dist") or []})
    return entries


def apk_entries(names, index, release, arch, downloads):
    """[entry] and their bytes, for Alpine package names."""
    entries, total = [], 0
    for name in sorted(names):
        fields = index[name]
        file = f"{name}-{fields['V']}.apk"
        url = f"{MIRROR}/{release}/{fields['repo']}/{arch}/{urllib.parse.quote(file)}"
        sha, size = download(url, downloads / file)
        entries.append({"name": name, "version": fields["V"], "file": file, "url": url, "sha256": sha})
        total += size
    return entries, total


def report(old, new, what):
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


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pin the container's Alpine Linux packages into packages.yaml: what is "
                    "wanted and everything it needs, each file with its SHA-256.",
        epilog="examples:\n"
               "  tools/pin.py                    pin again what packages.yaml wants\n"
               "  tools/pin.py py3-scipy          add a package\n"
               "  tools/pin.py --drop py3-scipy   no longer want it\n"
               "  tools/pin.py --leave-out py3-qt5   never take it, though a package needs it\n"
               "  tools/pin.py --release v3.25    move to another Alpine release\n"
               "  tools/pin.py --pypi marimo==0.26.0   a package from PyPI (pure wheel or source)\n"
               "  tools/pin.py --build build-base  a package for the builder alone\n"
               "  tools/pin.py --check marimo     a module the build's check imports\n"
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
                        help="a module the build imports in the root to check it (repeatable)")
    parser.add_argument("--release", help="the Alpine release, such as v3.25 (default: "
                                          "packages.yaml's, else v3.24)")
    parser.add_argument("--arch", help="Alpine's architecture (default: packages.yaml's, else "
                                       "armv7)")
    parser.add_argument("--file", default="packages.yaml", type=Path,
                        help="the list to write (default: packages.yaml)")
    parser.add_argument("--downloads", default=Path("build/downloads"), type=Path,
                        help="where the files are kept, a directory per architecture "
                             "(default: build/downloads)")
    args = parser.parse_args(argv)

    old = packages.read(args.file) if args.file.exists() else dict(DEFAULTS, packages=[])
    release = args.release or old.get("release") or DEFAULTS["release"]
    arch = args.arch or old.get("arch") or DEFAULTS["arch"]
    want = [n for n in (old.get("want") or DEFAULTS["want"]) if n not in args.drop]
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

    downloads = args.downloads / arch           # Alpine's ports share file names.
    try:
        print(f"alpine {release} {arch}: APKINDEX {', '.join(REPOSITORIES)}", file=sys.stderr)
        index = {}
        for repository in REPOSITORIES:
            url = f"{MIRROR}/{release}/{repository}/{arch}/APKINDEX.tar.gz"
            with tarfile.open(fileobj=io.BytesIO(fetch(url)), mode="r:gz") as tar:
                index.update(parse_index(tar.extractfile("APKINDEX").read().decode(), repository))
        root_file, root_url, root_sha = minirootfs(release, arch)
        root_path = downloads / root_file
        got, _ = download(root_url, root_path)
        if got != root_sha:
            root_path.unlink()
            print(f"pin.py: {root_file}: SHA-256 {got}, Alpine lists {root_sha}", file=sys.stderr)
            return 1
        installed = installed_in(root_path.read_bytes())
        chosen = resolve(index, want, installed, leave_out)
        building = resolve(index, build_want, installed | chosen) if build_want else set()
        entries, total = apk_entries(chosen, index, release, arch, downloads)
        build_entries, _ = apk_entries(building, index, release, arch, downloads)
        pypi = pin_pypi(pypi_specs, downloads)
    except KeyError as e:
        print(f"pin.py: no package {e.args[0]} in Alpine {release} {arch}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"pin.py: {e}", file=sys.stderr)
        return 1
    total += root_path.stat().st_size + sum((downloads / p["file"]).stat().st_size for p in pypi)

    unchanged = report(old.get("packages"), entries, "")
    report(old.get("build_packages"), build_entries, "build ")
    report(old.get("pypi"), pypi, "pypi ")
    covered = covered_by(chosen | installed, [p["name"] for p in pypi])
    for p in pypi:
        for requirement in unmet(p["requires"], covered):
            print(f"pin.py: {p['name']} needs {requirement}: neither Alpine's packages nor pypi: "
                  "has it (tools/pin.py --pypi or a py3- package)", file=sys.stderr)
    print(f"unchanged {unchanged} packages")
    packages.write(args.file, {"release": release, "arch": arch, "want": want, "leave_out": leave_out,
                               "check": check, "build_want": build_want,
                               "remove": old.get("remove") or [],
                               "minirootfs": {"file": root_file, "url": root_url, "sha256": root_sha},
                               "packages": entries, "build_packages": build_entries,
                               "pypi": [{k: p[k] for k in packages.FIELDS} for p in pypi]})
    print(f"{args.file}: {len(entries)} packages, {len(pypi)} from PyPI and the mini root "
          f"filesystem, {total / 2**20:.1f} MiB; {len(build_entries)} for the builder")
    return 0


if __name__ == "__main__":
    sys.exit(main())
