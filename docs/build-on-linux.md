# Making the card on Linux

The same cards as GitHub's, on your own computer: quicker to try a change, no push needed. Step 4
of the [README](../README.md#4-make-the-card).

## 1. What it needs, once

```sh
make depend          # podman, qemu-user, qemu-user-binfmt (sudo apt), the ZeSDR submodule, shallow
make builder         # ZeSDR's builder image, pulled with podman
```

A Linux computer with Python 3.11 or later, podman (rootless), and qemu's user-mode emulation
registered for ARM programs. `make depend` installs them with `apt` on Ubuntu or Debian; on another
distribution install the same three packages by hand. Nothing runs as root but that install.

## 2. Make it

```sh
make card BOARD=plutosky_r2                   # the board's latest card (or antsdr_e200)
make card BOARD=plutosky_r2 VERSION=0.2       # a version of the board's card
./installer.py ~/Downloads/zesdr-sdcard-plutosky_r2-0.2.zip    # a card's zip at hand
```

`installer.py` says what it does, a line each:

```
fetched   zesdr-sdcard-plutosky_r2-0.2.zip
fetched   zesdr-gateware-plutosky_r2-0.2.tar.bz2
kept      alpine-minirootfs-3.24.4-armv7.tar.gz
...
stripped  type stubs: 186 paths, 1.1 MiB
the root  74.3 MiB -> 68.8 MiB
server    zesdr-server 0.2 (zesdr-sdcard-plutosky_r2-0.2.zip)
compiled  the bytecode of 65 modules
checked   import numpy, zesdr_client, zesdr_cli; zesdr --help: ok
packed    zesdr-server/rootfs.sqfs: 43.3 MiB
the card  build/zesdr-sdcard-plutosky_r2-0.2-hello.zip (49.2 MiB, SHA-256 ...)
```

1. Reads [zesdr.org's index of the cards](https://zesdr.org/sdcard.json), every field checked,
   and downloads the board's card, checked against its size and SHA-256; then the gateware's
   release of the same board and version, for its Python files.
2. Downloads the files of [`packages.yaml`](../packages.yaml) into `build/downloads`, each
   checked against its SHA-256 (a file already there and matching is kept), and unpacks them into
   `build/alpine`. A package PyPI has only as source is compiled there for the board's Cortex-A9,
   by the board's own pip, under qemu.
3. Strips the root: tests, documentation, headers, sources, type stubs, caches (`STRIP_RULES` in
   [`installer.py`](../installer.py), a line of output each), then the libraries' symbols with
   the board's own `strip`.
4. Lays the card's own radio server over it, unpacked from its `rootfs.sqfs` by the builder
   image's `unsquashfs`, unchanged; then ZeSDR's Python client and command line from the
   submodule, the protocol's messages made by the builder image's `protoc`; then
   [`app/root`](../app/root) and the start script.
5. Compiles the bytecode (the board's root is read-only), imports the modules `check:` names and
   ZeSDR's, runs `zesdr --help`, and `app/warm.py` when there is one: the board's Python, under
   qemu.
6. Packs the root with the builder image's `mksquashfs`, LZ4, and writes the new card's zip
   beside the downloads: the card's own files byte for byte, `zesdr-server/config.json` starting
   the application before the server, the new root.

`--output DIR` works elsewhere than `build/`; `--app DIR` takes another application.
`./installer.py --help` says the same in short.

## When it fails

| Message | What to do |
|---|---|
| `this computer cannot install yet` | It names each lack with the line that mends it. |
| `podman ... cannot be bound` | `build/` lies below a path with a colon, a comma or a blank: give `--output` elsewhere. |
| `compiling <package> failed` | The package's source does not build for the board: its output follows. Often a library it needs is missing from `build_want` (`./installer.py pin --build <package>-dev`). |
| `the check (import ...) failed` | A module does not import in the finished root: a package missing from [`packages.yaml`](../packages.yaml), or a strip rule too eager. |
| `<url>: HTTP Error 404` | Alpine has moved the package on: `./installer.py pin`, then make the card again (and commit [`packages.yaml`](../packages.yaml)). |
| `... not the ... it should be: refused` | The download is not the pinned file: [`packages.yaml`](../packages.yaml) was edited by hand, or the mirror served something else. `./installer.py pin` pins what Alpine has now. |
| `no card of <board>` | The index has no such board or version; the table of what it has follows. |
