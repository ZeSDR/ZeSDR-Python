# ZeSDR-Python

[![build](https://github.com/ZeSDR/ZeSDR-Python/actions/workflows/build.yml/badge.svg)](https://github.com/ZeSDR/ZeSDR-Python/actions/workflows/build.yml)

A template for Python applications on a [ZeSDR](https://github.com/ZeSDR/ZeSDR) board (the
MicroPhase AntSDR E200 or the PlutoSky R2 running ZeSDR's firmware). Your program runs on the
board, beside the radio server, from the board's microSD card, with Python, numpy and the radio
at hand. No embedded toolchain and no firmware build: you edit Python, and
[`installer.py`](installer.py) takes ZeSDR's released card from
[zesdr.org](https://zesdr.org/sdcard.html) and makes a new card with your application in it.

The example is a web page at `https://zesdr-XXXX.local/hello/`, behind the board's web password. It
runs numpy and shows the FPGA's temperature and supplies and the AD9361's state, read from the
radio server live:

![The example's web page on a PlutoSky R2: "ZeSDR Python Container: Hello World", numpy finding the 1 kHz test tone, the FPGA's temperature and VCCINT read with zesdr_client, the AD9361 held in reset, ZeSDR and LiteX SDR logos bouncing behind](docs/images/screenshot.png)

## Quickstart

For a first look at a PlutoSky R2, nothing needs building: zesdr.org has the example's card
ready, with ZeSDR's firmware, its radio server and the example in one zip.

**1. Download the card** from [zesdr.org](https://zesdr.org/sdcard.html) and compare its
SHA-256 with the one the page lists:

```sh
wget https://zesdr.org/dl/sdcard/zesdr-sdcard-plutosky_r2-0.1-hello.zip
sha256sum zesdr-sdcard-plutosky_r2-0.1-hello.zip
```

**2. Unzip it onto the root of a microSD card** formatted FAT32 (SDHC, 32 GB at most), so that
`BOOT.BIN`, `AUTOEXEC.BAT` and the folder `zesdr-server/` sit at the card's top level:

```sh
unzip zesdr-sdcard-plutosky_r2-0.1-hello.zip -d /media/$USER/<card>/
sync
```

**3. Boot the R2 from the card:** the card in its slot, both boot switches up (SD), its Ethernet
port on your network, its USB console on your computer, then the power on.

**4. Open its serial console**, 115200 baud, on the port the R2 appears as (here
`/dev/ttyACM0`; `ls /dev/ttyACM* /dev/ttyUSB*` lists them). It lands in the board's shell, and the
boot's last lines name the board, `network: zesdr-XXXX.local, ...`:

```sh
screen /dev/ttyACM0 115200           # leave with Ctrl-a k
```

**5. Once, on an R2 new to ZeSDR: its store.** The radio server keeps its keys in the board's
store on its flash, which a board with its vendor's firmware does not have, and without it the
server does not start. One command makes it, after backing the whole flash up onto the card and
checking the copy (undoing it, and making ZeSDR the board's own firmware: [ZeSDR's
README](https://github.com/ZeSDR/ZeSDR#from-a-microsd-card-then-for-good)). An R2 that already runs
ZeSDR from its flash skips this:

```sh
sudo zesdr-make-permanent
```

**6. The web password, once.** The board's page and the example share it. On the serial console,
once the radio server runs, the password typed without being shown, then Enter:

```sh
sudo zesdr-launch list               # zesdr-server running
read -rs PW && printf '%s\n' "$PW" | sudo zesdr-credential password set; unset PW
sudo zesdr-credential fingerprint    # the certificate's SHA-256, for the next step
```

**7. Open the example** at `https://zesdr-XXXX.local/hello/`, by the board's name. The browser
warns once about the certificate, which the board made itself: compare its SHA-256 with the
fingerprint above, then accept it. Any user name and the web password let you in.

To put your own application on a card, go on with [Step by step](#step-by-step).

## How it fits together

A released card holds `BOOT.BIN` (the board's firmware), `AUTOEXEC.BAT` (which keeps the radio
server running) and the radio server's container, `zesdr-server/`, with its root
`rootfs.sqfs`. `installer.py` keeps the first two byte for byte and gives the container a new root:

1. Alpine Linux for the board's Cortex-A9, with the packages of [`packages.yaml`](packages.yaml),
   each pinned by its SHA-256;
2. the released radio server's own files, unchanged;
3. ZeSDR's Python client, `zesdr_client`, and its command line, `zesdr`, from the
   [`ZeSDR`](https://github.com/ZeSDR/ZeSDR) submodule;
4. your application, [`app/`](app).

The container starts your program first, then the radio server, which serves the board's page at
`/`, the radio at `/api`, and passes your application's prefix (`/hello`) on to your program,
after the same password and over the same certificate. One address, one password, one container.

## Step by step

### 1. Make your own repository

On this repository's GitHub page, press **Use this template**, then **Create a new repository**,
give it a name, and clone it, shallow; `make depend` (below) adds ZeSDR, shallow too and without
its own submodules, which the installer does not need:

```sh
git clone --depth 1 git@github.com:<you>/<your-repository>.git
cd <your-repository>
```

### 2. Change the application

Everything that goes into the card is in [`app/`](app):

| File | What |
|---|---|
| [`app/app.json`](app/app.json) | its name (the new card's zip ends with it), the program to start and its environment, the prefix and loopback port the radio server passes on to it, mounts of its own |
| [`app/root/`](app/root) | the files laid into the container's root: the example's [`server.py`](app/root/usr/share/hello/server.py) and its page |
| `app/card/` | files put onto the card beside the server's (none in the example) |
| `app/warm.py` | caches made ahead, under qemu, when the card is made (none in the example) |

The program listens on the board's loopback alone (`127.0.0.1`, the port app.json names), and
serves below its prefix. It reaches the radio with `zesdr_client` on the board's Unix socket,
which needs no login ([below](#the-radio-from-python)).

### 3. Add Python packages

```sh
./installer.py pin py3-scipy
```

finds Alpine's package and everything it needs, downloads them, records their hashes in
[`packages.yaml`](packages.yaml) and prints what it added. `./installer.py pin --help` lists the
rest: removing a package, a package from PyPI (`--pypi marimo==0.26.0`, compiled for the board
when PyPI has only its source), another Alpine release, pinning again after Alpine has moved one on.

### 4. Make the card

On GitHub: push, and every run keeps the cards of both boards as its artifact `cards`; a tag
`v*` makes a release of them ([building on GitHub](docs/build-on-github.md)).

On your own Linux computer ([building on Linux](docs/build-on-linux.md)):

```sh
make depend builder              # once: podman, qemu, the submodule, ZeSDR's builder image
make list                        # the released cards
make card BOARD=plutosky_r2      # the board's latest card, with app/ installed (or antsdr_e200)
```

It ends with the new card's path, `build/zesdr-sdcard-plutosky_r2-<version>-hello.zip`, and its
SHA-256.

### 5. Put it onto a microSD card

Unzip it onto the root of a FAT32 microSD card (SDHC, 32 GB at most):

```sh
unzip build/zesdr-sdcard-plutosky_r2-<version>-hello.zip -d /media/$USER/<card>/
sync
```

A board new to ZeSDR boots from this card as from the released one: ZeSDR's
[README](https://github.com/ZeSDR/ZeSDR#from-a-microsd-card-then-for-good) goes step by step.

### 6. Open it

Set the board's web password once, over SSH (or `console.py provision --web-password` over its
serial console):

```sh
ssh zesdr@zesdr-XXXX.local 'sudo zesdr-credential password set' < password.txt
```

Then open `https://zesdr-XXXX.local/hello/`. The browser warns once about the certificate, which
the board made itself: compare its fingerprint with
`ssh zesdr@zesdr-XXXX.local sudo zesdr-credential fingerprint` before you accept it. Any user name
and the web password let you in.

## The radio from Python

Your program has ZeSDR's own client, [`zesdr_client`](https://github.com/ZeSDR/ZeSDR/tree/main/host/zesdr_client):

```python
from zesdr_client import Board
from zesdr_client.iq import IQ
from zesdr_client.radio import Radio

with Board.connect() as board, Radio(board) as radio:    # The board's own socket; the radio's lease.
    radio.init("1r1t", rx=1, tx=1)
    radio.rx.rate = 3.84e6
    radio.rx.lo = 2.44e9
    radio.rx.gain = 20
    with IQ(radio) as iq:
        iq.stream_rx(1)
        samples, counter = iq.receive(4096)              # complex64, full scale 1.0.
```

`Board.connect()` without an address takes the board's Unix socket, `/run/zesdr/server.sock`:
no key, no password. `Radio(board)` takes the radio's lease and gives it back, powered down,
when the block ends. Its requests are the radio server's protocol; `zesdr` on the board's
`PATH` is its command line (`zesdr status`, `zesdr help`).

## Good to know

- **The radio server stays as released.** Its binary, its pages and its settings are the
  card's; the installer checks the binary's SHA-256 in the new root, and refuses a card whose
  container starts anything but the server, or whose server has no `--proxy` when app.json asks
  for one.
- **A new ZeSDR release:** run the installer again; it takes the latest card. ZeSDR's own server
  install over SSH refuses such a card, as its `config.json` is not the release's.
- **Nothing runs as root on your computer.** The board's programs (its Python, its pip, its
  `strip`) run in podman under qemu, ZeSDR's tools in its builder image.
- **Trust.** Your program runs as the radio server's user, with its devices and its folder of
  the board's store: a card is trusted like the board's console. Put in only cards you made.
- **Keeping data.** The card is read-only. `/media/temp` (up to 64 MiB) is scratch space;
  `/persistent/apps/zesdr-server/` is the container's folder in the board's flash, small and
  kept.
- **Tests.** `make test`; with a board, `ZESDR_BOARD=zesdr-XXXX.local ZESDR_WEB_PASSWORD=...
  make test` checks the running card.

## Troubleshooting

| What you see | Why, and what to do |
|---|---|
| `this computer cannot install yet` | It names what is missing, with the line that installs it: `make depend builder`. |
| `its zesdr-server has no --proxy` | The card's release predates the proxy: take a later card, or drop `proxy` from app.json. |
| A download stops (`HTTP Error 404`) | Alpine keeps only each package's newest build: `./installer.py pin`, then commit [`packages.yaml`](packages.yaml). |
| `the check (import ...) failed` | A module does not import in the finished root: a package missing from [`packages.yaml`](packages.yaml). |
| The page says *No web password* | Set it, as in step 6. |

## Licence

Apache-2.0 ([LICENSE](LICENSE)). The card made from this template carries Alpine Linux's packages
and ZeSDR's release under their own licences, among them GPL software (BusyBox, readline):
whoever gives a card to others offers its corresponding source. Developed with the help of
Anthropic's Claude Code.
