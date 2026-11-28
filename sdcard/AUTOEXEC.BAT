#!/bin/sh
#
# AUTOEXEC.BAT: the hello-world card's script: says hello on the console
# and starts the container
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
# Run by the board when the card goes in, as the user zesdr, in the card's
# root (AUTOEXEC_DIR, /media/sd); what it prints goes to the serial
# console, each line prefixed "autoexec: ". zesdr-launch starts the
# container in HELLO (its name: hello) and says where the page is.

echo "Hello world from the SD card at $AUTOEXEC_DIR"
exec sudo zesdr-launch start "$AUTOEXEC_DIR/HELLO"
