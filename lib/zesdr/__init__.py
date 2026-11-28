#
# __init__.py: the radio of a ZeSDR board, for Python programs on the board
# and in its containers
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
# Three classes, and nothing of sockets, JSON or packets for their user:
#
#   Radio    the session with the board's zesdr service (127.0.0.1:9361):
#            the AD9361 powered while it is open, in reset after; every
#            setting (frequencies, rates, bandwidths, gains, the stream)
#   IQ       IQ samples to and from the radio over the board's own link,
#            as complex numpy arrays, full scale 1.0
#   SpectrumEngine  the gateware's spectrum engine: spectra in dBFS
#
#   from zesdr import Radio, IQ
#   with Radio() as radio:
#       radio.init("1r1t")
#       radio.rx.lo = 2.44e9
#       iq = IQ(radio)
#       samples, counter = iq.receive(4096)

from .iq import FULL_SCALE, IQ
from .radio import Radio, ZesdrError
from .spectrum_engine import SpectrumEngine

__all__ = ["FULL_SCALE", "IQ", "Radio", "SpectrumEngine", "ZesdrError"]
