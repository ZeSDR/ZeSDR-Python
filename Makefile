#
# Makefile: what installer.py needs on this computer, the cards it makes, and
# the tests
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
# The targets, from the first a checkout needs:
#   make depend     podman and qemu's user-mode emulation (sudo apt), the
#                   ZeSDR submodule checked out, shallow, without its own
#   make builder    ZeSDR's builder image, pulled (its squashfs tools, protoc)
#   make list       the released cards at zesdr.org
#   make card BOARD=<board> [VERSION=<version>]
#                   the board's latest card (or VERSION's) with the
#                   application installed: build/<card>-<app>.zip
#   make test       the tests on this computer; with ZESDR_BOARD and
#                   ZESDR_WEB_PASSWORD set, the board's as well
#   make clean      build/ deleted

BOARD   ?=
VERSION ?=
PACKAGES := podman qemu-user qemu-user-binfmt
BUILDER_IMAGE := $(shell python3 -c 'import installer; print(installer.BUILDER_IMAGE)')

.PHONY: help depend builder list card test clean
.DEFAULT_GOAL := help

help:
	@sed -n '/^# The targets, from/,/^#   make clean/s/^# \{0,1\}//p' $(firstword $(MAKEFILE_LIST))

depend:
	@missing=$$(for p in $(PACKAGES); do dpkg-query -W -f='$${Status}\n' $$p 2>/dev/null | \
	    grep -q 'install ok installed' || echo $$p; done); \
	    if [ -n "$$missing" ]; then sudo apt-get install --no-install-recommends $$missing; \
	    else echo "every package installer.py needs is installed" >&2; fi
	git submodule update --init --depth 1

builder:
	podman pull $(BUILDER_IMAGE)

list:
	./installer.py

card:
	@test -n "$(BOARD)" || { echo "name the board: make card BOARD=<board> (make list names them)" >&2; exit 1; }
	./installer.py $(BOARD) $(if $(VERSION),--version $(VERSION))

test:
	python3 -m unittest discover -s tests

clean:
	rm -rf build
