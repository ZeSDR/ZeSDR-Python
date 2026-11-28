# zesdr-python

[![build](https://github.com/bitqan-ae/zesdr-python/actions/workflows/build.yml/badge.svg)](https://github.com/bitqan-ae/zesdr-python/actions/workflows/build.yml)

A template for Python applications on a [ZeSDR](https://github.com/bitqan-ae/ZeSDR) board (the
MicroPhase AntSDR E200 running ZeSDR's firmware): your program runs in a container from the
board's microSD card, with Python, numpy, the network and the gateware's registers at hand. No
embedded toolchain, no firmware build: you edit Python, GitHub builds the card, you unzip it onto
a microSD card. The example is a web page on port 80 that switches the board's LED, runs numpy
and reads a gateware register live:

![The example's web page: "ZeSDR Python Container: Hello World", the LED button, numpy finding a test tone, the AD9361's data clock read from the gateware, ZeSDR and LiteX SDR logos bouncing behind](docs/images/screenshot.png)

What the board does with a card, and what a container gets there, is ZeSDR's
[software from the microSD card](https://github.com/bitqan-ae/ZeSDR/blob/main/docs/user/containers.md).

## Step by step

### 1. Make your own repository

On this repository's GitHub page, press **Use this template**, then **Create a new repository**,
give it a name, and clone it:

```sh
git clone git@github.com:<you>/<your-repository>.git
cd <your-repository>
```

### 2. Change the application

Everything that goes onto the card is in [`sdcard/`](sdcard):

| File | What |
|---|---|
| [`sdcard/AUTOEXEC.BAT`](sdcard/AUTOEXEC.BAT) | the script the board runs when the card goes in: starts the container |
| [`sdcard/HELLO/config.json`](sdcard/HELLO/config.json) | the container's configuration: the program to run, its user, mounts |
| [`sdcard/HELLO/www/server.py`](sdcard/HELLO/www/server.py) | the example's web server: the page, the LED, numpy, the register |
| [`sdcard/HELLO/www/index.html`](sdcard/HELLO/www/index.html) | its page |
| [`lib/zesdr/`](lib/zesdr) | the radio's library, in every container ([below](#the-radio-from-python)) |

The application stays on the card, beside the container's root (`HELLO/rootfs.sqfs`, which the
build makes): change [`server.py`](sdcard/HELLO/www/server.py) or the page as you like. On the board the container sees its
directory at the same path as the board does, `/media/sd/HELLO`, and has `/media/temp` (up to
64 MiB) to write to.

For a container of another name, rename [`sdcard/HELLO`](sdcard/HELLO) and its paths in [`AUTOEXEC.BAT`](sdcard/AUTOEXEC.BAT) and in
[`config.json`](sdcard/HELLO/config.json) (`/media/sd/HELLO/...`).

### 3. Add Python packages

The container's root is Alpine Linux with Python and numpy, every package pinned by its SHA-256
in [`packages.yaml`](packages.yaml). To add one from Alpine's repository (`py3-...`):

```sh
tools/pin.py py3-scipy
```

It finds the package and everything it needs, downloads them, records their hashes in
[`packages.yaml`](packages.yaml) and prints what it added. `tools/pin.py --help` lists the rest (removing a
package, another Alpine release, pinning again after Alpine has moved a package on).

A package another one names but your application never uses can be left out, with everything
only it needs: `tools/pin.py --leave-out py3-qt5` (Jupyter's `nbconvert` names Qt, for an
export through it, and with it X11 and Mesa). This template leaves out `py3-numpy-tests`, numpy's
own test suite, which apk would add beside numpy.

A package Alpine does not have comes from PyPI:

```sh
tools/pin.py --pypi narwhals                 # the newest version
tools/pin.py --pypi msgspec==0.22.0          # a version of your choice
```

It pins the package's pure wheel, or its source when it has compiled parts (the build then
compiles it for the board), and names whatever the package needs that neither Alpine's packages
nor PyPI pins cover yet: pin those too (`py3-...` or `--pypi`). A package from source needs the
board's compiler for the build: `tools/pin.py --build build-base --build python3-dev
--build py3-pip --build py3-setuptools --build py3-wheel`. These go into the builder alone,
never into the card.

The build checks the finished root by importing modules with the board's Python;
`tools/pin.py --check NAME` adds one (this template checks `numpy` and `zesdr`).

### 4. Build the card

Two ways, the same result, `zesdr-sdcard.zip`:

- [With GitHub](docs/build-on-github.md): push, and GitHub Actions builds it; nothing to install.
- [On your own Ubuntu computer](docs/build-on-ubuntu.md): `python3 tools/build.py`.

### 5. Put it onto a microSD card

Take a microSD card formatted FAT32 (as cards come), unzip `zesdr-sdcard.zip` onto its root, and
eject it:

```sh
unzip zesdr-sdcard.zip -d /media/$USER/<card>/
sync
```

The card's root then holds [`AUTOEXEC.BAT`](sdcard/AUTOEXEC.BAT) and [`HELLO/`](sdcard/HELLO).

### 6. Run it on the board

Put the card into the slot of the running board. Within about two seconds its serial console
shows:

```
sd: mmcblk0p1 at /media/sd
autoexec: running /media/sd/AUTOEXEC.BAT
autoexec: Hello world from the SD card at /media/sd
autoexec: zesdr-launch: hello runs, from /media/sd/HELLO
autoexec: zesdr-launch: zesdr-XXXX.local at <IP address>: http://zesdr-XXXX.local/ and http://<IP address>/
autoexec: AUTOEXEC.BAT ended, exit status 0
hello: serving http://zesdr-XXXX.local/ on port 80, numpy 2.4.6
```

Open the address it names in a browser. A card that is in at boot runs as the boot ends.

### 7. Change the application without building again

Only [`packages.yaml`](packages.yaml) changes the container's root; [`server.py`](sdcard/HELLO/www/server.py) and the page are files on the
card. Edit them on the card (on your computer, or on the board over SSH), then start the
container again:

```sh
ssh zesdr@zesdr-XXXX.local
sudo mount -o remount,rw /media/sd                 # the card is read-only by default
vi /media/sd/HELLO/www/server.py
sudo mount -o remount,ro /media/sd
sudo zesdr-launch stop hello
sudo zesdr-launch start /media/sd/HELLO
```

## The radio from Python

Every container built from this template has `zesdr`, a Python library for the board's radio
([`lib/zesdr`](lib/zesdr), installed into the container's Python by the build):

```python
from zesdr import IQ, Radio, SpectrumEngine

with Radio() as radio:                  # Connect to the board's radio service (continuous session).
    radio.init("1r1t", rx=1, tx=1)      # One channel each way, then the data port tuned.
    radio.rx.rate = 61.44e6
    radio.rx.lo = radio.tx.lo = 2.44e9
    radio.rx.gain = 20
    radio.tx.gain = -50                 # dB: TX1's attenuation
    iq = IQ(radio)                      # The IQ stream, bound to this program.
    samples, counter = iq.receive(4096) # Complex samples (complex64), full scale 1.0.
```

| Class | What |
|---|---|
| `Radio` | the session with the board's `zesdr` listen server on `127.0.0.1:9361`: one continuous session, kept across disconnects; a new `Radio()` takes over and `reconnect()` resumes it, so a crashed program finds the radio as it was; `quit()` stops the server and holds the chip in reset. `rx` and `tx` have `lo`, `rate`, `bandwidth` and `gain`; `init`, `enable`, `stream`, `slot`, `tone`; `command(line)` sends any [zesdr command](https://github.com/bitqan-ae/ZeSDR/blob/main/docs/user/zesdr.md) and returns its reply as a dict; a failure raises `ZesdrError` |
| `IQ` | the IQ stream on slot 1, bound to the container's own UDP socket on the board's link: `receive(sets)`, `transmit(samples, at=counter)` (any length, at once by default: split into packets that play back to back), `duplex(samples)` (a packet sent and the samples received at the same instants), `send` and `reply` (the same in two halves, so the next packet goes out while the last reply is worked on) |
| `SpectrumEngine` | the gateware's spectrum engine on slot 3: `start(los)`, `scan()` (each LO's spectrum), `spectrum()` (joined), in dBFS |

How the container reaches the radio is ZeSDR's
[the radio from a container](https://github.com/bitqan-ae/ZeSDR/blob/main/docs/user/containers.md#the-radio-from-a-container).
[zesdr-jupyter](https://github.com/bitqan-ae/zesdr-jupyter), made from this template, uses it from
Jupyter notebooks.

## Good to know

- **Built for ARMv7.** The packages are Alpine's `armv7` port, not `armhf`, which is built for
  the first Raspberry Pi's ARMv6 and its VFPv2 and leaves the board's Cortex-A9 half used.
  Measured on the board: OpenBLAS runs its `ARMV7` core instead of `ARMV6`, single-precision
  matrix products 24 % faster (1732 against 1396 MFLOP/s for 256×256); everything is Thumb-2.
  Alpine's numpy uses no NEON on 32-bit ARM in either port. What the build compiles itself gets
  `-mcpu=cortex-a9 -mfpu=neon`.
- **Stripped.** The build removes from the root what nothing on the board runs (tests,
  documentation, headers, sources, type stubs, caches: [tools/strip.py](tools/strip.py) lists
  every rule) and the libraries' symbols, with the board's own `strip`; the hello world's root
  goes from 65 to 60 MiB, its squashfs is 33 MiB.
- **Fast to start.** The build compiles the bytecode of what comes from PyPI (the board's root
  is read-only: Python would compile it again at every start) and can make caches ahead
  (`tools/warm.py`, onto the card as `cache/`);
  [building on Ubuntu](docs/build-on-ubuntu.md#2-what-it-does) says how.
- **Trust.** A card is trusted like the board's console: [`AUTOEXEC.BAT`](sdcard/AUTOEXEC.BAT) runs as the board's user
  `zesdr`, who may use `sudo`. Put in only cards you made.
- **The register's offset** ([`registers.json`](sdcard/HELLO/www/registers.json)) does not depend on the gateware's build: ZeSDR
  keeps every register's offset for good.
- **The page's style** comes from Tailwind CSS's CDN: the browser needs the internet for it.
- **Tests.** `python3 -m unittest discover -s tests` (the library's need numpy); with a board,
  `ZESDR_BOARD=zesdr-XXXX.local python3 -m unittest tests.test_board` checks the running card.

## Troubleshooting

| What you see | Why, and what to do |
|---|---|
| No `autoexec:` lines on the console | The card has no FAT partition, or [`AUTOEXEC.BAT`](sdcard/AUTOEXEC.BAT) is not in its root (unzip the zip's contents, not its folder), or the board has `/persistent/etc/autoexec-off`. |
| `AUTOEXEC.BAT has no #! line` | It must start with `#!/bin/sh`. |
| `crun did not start hello` | The container's configuration is wrong; the console shows crun's message, prefixed `hello:`. |
| A build stops at a download | Alpine keeps only each package's newest build: run [`tools/pin.py`](tools/pin.py) to pin the current ones, and commit [`packages.yaml`](packages.yaml). |

## Licence

Apache-2.0 ([LICENSE](LICENSE)). The card built from this template carries Alpine Linux's
packages under their own licences, among them GPL software (BusyBox, readline): whoever gives a
card to others offers its corresponding source. Developed with the help of Anthropic's Claude Code.
