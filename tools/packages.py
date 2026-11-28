#
# packages.py: packages.yaml, the container's pinned Alpine Linux packages:
# read and written by build.py and pin.py, with Python's standard library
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
# packages.yaml is written by pin.py and read by build.py, in a small
# subset of YAML that needs no YAML library: comments, "key: value" at the
# top, one mapping (minirootfs) and lists of mappings (packages,
# build_packages, pypi) indented below their key, want, leave_out, check,
# build_want and remove as flow lists ([a, b]). For example:
#
#   release: v3.24
#   arch: armv7
#   want: [python3, py3-numpy, pyc]
#   leave_out: [py3-qt5]
#   check: [numpy, zesdr]
#   build_want: [build-base, python3-dev]
#   minirootfs:
#     file: alpine-minirootfs-3.24.4-armhf.tar.gz
#     url: https://dl-cdn.alpinelinux.org/alpine/v3.24/releases/armhf/...
#     sha256: 5d3c3deb...
#   packages:
#     - name: python3
#       version: 3.14.10-r2
#       file: python3-3.14.10-r2.apk
#       url: https://dl-cdn.alpinelinux.org/alpine/v3.24/main/armhf/...
#       sha256: 36ba300e...

from pathlib import Path

HEADER = """\
# packages.yaml: the container's root file system, Alpine Linux's packages
# pinned by their SHA-256. Written by tools/pin.py (do not edit by hand: run
# tools/pin.py PACKAGE to add one, tools/pin.py to pin them again when
# Alpine has moved one on); read by tools/build.py.
"""
FIELDS = ("name", "version", "file", "url", "sha256")


class FormatError(ValueError):
    """packages.yaml is not in the subset this module reads."""


def _scalar(text):
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        return [item.strip() for item in text[1:-1].split(",") if item.strip()]
    return text


def parse(text):
    """packages.yaml's text: a dict with release, arch, want, leave_out,
    check and build_want (when there are any), minirootfs (a dict), packages,
    build_packages and pypi (lists of dicts)."""
    data, key, item = {}, None, None
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()
        if indent == 0:
            if ":" not in content:
                raise FormatError(f"line {number}: no key")
            key, _, value = content.partition(":")
            key = key.strip()
            data[key] = _scalar(value) if value.strip() else None
            item = None
        elif key is None:
            raise FormatError(f"line {number}: indented without a key")
        elif content.startswith("- "):
            if data[key] is None:
                data[key] = []
            if not isinstance(data[key], list):
                raise FormatError(f"line {number}: a list item in {key}")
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


def read(path):
    """packages.yaml at path, parsed."""
    return parse(Path(path).read_text())


def write(path, data):
    """data (as parse returns it) to path, in the subset parse reads."""
    lines = [HEADER.rstrip("\n"), ""]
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
            for n, field in enumerate(FIELDS):
                lines.append(f"  {'- ' if n == 0 else '  '}{field}: {package[field]}")
    Path(path).write_text("\n".join(lines) + "\n")


def files(data, key="packages"):
    """Every file of a list (packages, build_packages, pypi): (file, url,
    sha256), for packages the minirootfs first."""
    entries = ([data["minirootfs"]] if key == "packages" else []) + list(data.get(key) or [])
    return [(e["file"], e["url"], e["sha256"]) for e in entries]
