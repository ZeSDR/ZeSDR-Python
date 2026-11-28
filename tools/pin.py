#!/usr/bin/env python3
#
# pin.py: pins the container's Alpine Linux packages: resolves what is
# wanted and everything it needs, and writes each file with its SHA-256 to
# packages.yaml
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
# mini root filesystem has already; downloads every file into
# build/downloads and hashes it; and writes packages.yaml anew. It prints
# what was added, removed or moved on, and the root's size.
#
# Inputs: packages.yaml (or the defaults: v3.24, armhf, python3 py3-numpy
# pyc), Alpine's mirror (dl-cdn.alpinelinux.org). Outputs: packages.yaml,
# the files in build/downloads (build.py takes them from there). Exit
# status: 0 written; 1 a package not found, a download failed; 2 a wrong
# command line. Nothing it downloads is run.
#
# Run it from the repository's root:
#   tools/pin.py                      pin again what packages.yaml wants
#   tools/pin.py py3-scipy            add a package to what is wanted
#   tools/pin.py --drop py3-scipy     no longer want it
#   tools/pin.py --release v3.25      move to another Alpine release

import argparse
import hashlib
import io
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
DEFAULTS = {"release": "v3.24", "arch": "armhf", "want": ["python3", "py3-numpy", "pyc"]}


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
               "exit status: 0 written, 1 a package not found or a download failed, "
               "2 a wrong command line",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("add", nargs="*", metavar="PACKAGE", help="packages to want as well")
    parser.add_argument("--drop", action="append", default=[], metavar="PACKAGE",
                        help="a package no longer wanted, or no longer left out (repeatable)")
    parser.add_argument("--leave-out", action="append", default=[], metavar="PACKAGE",
                        help="a package never taken, though another names it: for a part "
                             "the container does not use (repeatable)")
    parser.add_argument("--release", help="the Alpine release, such as v3.25 (default: "
                                          "packages.yaml's, else v3.24)")
    parser.add_argument("--file", default="packages.yaml", type=Path,
                        help="the list to write (default: packages.yaml)")
    parser.add_argument("--downloads", default=Path("build/downloads"), type=Path,
                        help="where the files are kept (default: build/downloads)")
    args = parser.parse_args(argv)

    old = packages.read(args.file) if args.file.exists() else dict(DEFAULTS, packages=[])
    release = args.release or old.get("release") or DEFAULTS["release"]
    arch = old.get("arch") or DEFAULTS["arch"]
    want = [n for n in (old.get("want") or DEFAULTS["want"]) if n not in args.drop]
    want += [n for n in args.add if n not in want]
    leave_out = [n for n in (old.get("leave_out") or []) if n not in args.drop]
    leave_out += [n for n in args.leave_out if n not in leave_out]

    try:
        print(f"alpine {release} {arch}: APKINDEX {', '.join(REPOSITORIES)}", file=sys.stderr)
        index = {}
        for repository in REPOSITORIES:
            url = f"{MIRROR}/{release}/{repository}/{arch}/APKINDEX.tar.gz"
            with tarfile.open(fileobj=io.BytesIO(fetch(url)), mode="r:gz") as tar:
                index.update(parse_index(tar.extractfile("APKINDEX").read().decode(), repository))
        root_file, root_url, root_sha = minirootfs(release, arch)
        root_path = args.downloads / root_file
        got, _ = download(root_url, root_path)
        if got != root_sha:
            root_path.unlink()
            print(f"pin.py: {root_file}: SHA-256 {got}, Alpine lists {root_sha}", file=sys.stderr)
            return 1
        chosen = resolve(index, want, installed_in(root_path.read_bytes()), leave_out)
    except KeyError as e:
        print(f"pin.py: no package {e.args[0]} in Alpine {release} {arch}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"pin.py: {e}", file=sys.stderr)
        return 1

    entries, total = [], 0
    for name in sorted(chosen):
        fields = index[name]
        file = f"{name}-{fields['V']}.apk"
        url = f"{MIRROR}/{release}/{fields['repo']}/{arch}/{urllib.parse.quote(file)}"
        try:
            sha, size = download(url, args.downloads / file)
        except OSError as e:
            print(f"pin.py: {url}: {e}", file=sys.stderr)
            return 1
        entries.append({"name": name, "version": fields["V"], "file": file, "url": url, "sha256": sha})
        total += size
    total += root_path.stat().st_size

    before = {p["name"]: p["version"] for p in old.get("packages") or []}
    after = {p["name"]: p["version"] for p in entries}
    for name in sorted(set(before) | set(after)):
        if name not in before:
            print(f"added     {name} {after[name]}")
        elif name not in after:
            print(f"removed   {name} {before[name]}")
        elif before[name] != after[name]:
            print(f"moved on  {name} {before[name]} -> {after[name]}")
    unchanged = sum(1 for n in after if before.get(n) == after[n])
    print(f"unchanged {unchanged} packages")
    packages.write(args.file, {"release": release, "arch": arch, "want": want, "leave_out": leave_out,
                               "minirootfs": {"file": root_file, "url": root_url, "sha256": root_sha},
                               "packages": entries})
    print(f"{args.file}: {len(entries)} packages and the mini root filesystem, "
          f"{total / 2**20:.1f} MiB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
