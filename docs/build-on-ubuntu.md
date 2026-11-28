# Building the card on Ubuntu

The same build as GitHub's, on your own Ubuntu computer: quicker to try a change, no push
needed. Step 4 of the [README](../README.md#4-build-the-card); the steps before and after it are
there. Ubuntu only, 26.04 or later (24.04's `mksquashfs` has no LZ4); on another system,
[build with GitHub](build-on-github.md).

## 1. Build

From your repository's root:

```sh
python3 tools/build.py
```

It checks the computer first. When something is missing it says what, with the line that
installs it, and stops:

```
build.py: this computer cannot build the card yet:
  mksquashfs is missing: sudo apt-get install squashfs-tools qemu-user qemu-user-binfmt
```

Run that line and [`tools/build.py`](../tools/build.py) again. It needs:
- Ubuntu with Python 3.11 or later (Ubuntu's own);
- `mksquashfs` with LZ4 (the package `squashfs-tools`);
- qemu's user-mode emulation, registered for ARM programs (`qemu-user`, `qemu-user-binfmt`): the
  build runs the board's own programs (its Python, its `strip`, its compiler) here;
- `sudo`: those programs run in a chroot, which needs root. The build asks for your password
  once (`sudo`'s prompt) and runs them as you; nothing stays mounted afterwards.

## 2. What it does

```
kept     alpine-minirootfs-3.24.4-armv7.tar.gz
fetched  python3-3.14.10-r2.apk
...
stripped standard library modules nothing on the board uses: 5 paths, 4.1 MiB
stripped type stubs: 154 paths, 1.0 MiB
...
stripped the binaries' symbols: 0.0 MiB
the root: 65.3 MiB -> 60.0 MiB
checked  import numpy, zesdr: ok
built    sdcard/HELLO/rootfs.sqfs: 33.4 MiB
the card: .../build/zesdr-sdcard.zip (33.7 MiB): unzip it onto the root of a FAT32 microSD card
```

1. Downloads the files of [`packages.yaml`](../packages.yaml) into `build/downloads/armv7`, each checked against its
   SHA-256: one that does not match is refused. A file already there and matching is kept, so
   a second build fetches nothing.
2. Unpacks Alpine's mini root filesystem and the packages into `build/root`, and puts the
   Python packages from PyPI (`pypi:` in [`packages.yaml`](../packages.yaml)) and of [`lib/`](../lib) into its Python. Nothing
   of the packages is run.
3. Makes a builder root beside it (`build/builder`: the root and the packages of
   `build_packages:`, the board's `strip` and, for packages from source, its compiler and pip).
   A PyPI package that comes as source is compiled there, under qemu, for the board's
   Cortex-A9 with NEON.
4. Strips the root: the rules of [tools/strip.py](../tools/strip.py) (tests, documentation,
   headers, sources, type stubs, caches; each line of the output is one rule), then every
   library and program by the board's own `strip`, under qemu. The builder is removed.
5. Compiles the bytecode of every Python module that has none (the packages from PyPI come
   without), with the board's Python under qemu: on the board the root is read-only, and
   Python would compile them again at every start.
6. Checks the root: imports the modules `check:` names, with the board's Python under qemu. A
   failure stops the build: the card would not start. Then, if the repository has a
   `tools/warm.py`, runs it there to make the caches its programs would otherwise make at every
   start, and puts them onto the card as `cache/` beside each container.
7. Makes it the container's root, `rootfs.sqfs`, a squashfs compressed with LZ4 (the fastest
   for the board to read), and puts it with [`sdcard/`](../sdcard) into `build/sdcard`.
8. Zips `build/sdcard` into `build/zesdr-sdcard.zip`.

`--output DIR` builds elsewhere than `build/`; `tools/build.py --help` says the same in short.

## 3. Onto the card

`build/zesdr-sdcard.zip` is what [step 5 of the README](../README.md#5-put-it-onto-a-microsd-card)
unzips onto the card. Or copy `build/sdcard/` straight onto it:

```sh
cp -r build/sdcard/* /media/$USER/<card>/
sync
```

## When it fails

| Message | What to do |
|---|---|
| `... is not Ubuntu` | Build with GitHub, or on an Ubuntu computer. |
| `mksquashfs is missing`, `qemu does not run ARM programs here` | `sudo apt-get install squashfs-tools qemu-user qemu-user-binfmt` |
| `compiling <package> failed` | The package's source does not build for the board: its output follows. Often a library it needs is missing from `build_want` (`tools/pin.py --build <package>-dev`). |
| `the check (import ...) failed` | A module does not import in the finished root: a package missing from [`packages.yaml`](../packages.yaml), or a strip rule too eager (its output says which file it missed). |
| `this mksquashfs has no LZ4` | An Ubuntu before 26.04: build on 26.04 or later, or with GitHub. |
| `<url>: HTTP Error 404 ... (has Alpine moved the package on? tools/pin.py)` | [`tools/pin.py`](../tools/pin.py), then build again (and commit [`packages.yaml`](../packages.yaml)). |
| `<file>: its SHA-256 is ..., packages.yaml pins ...: refused` | The download is not the pinned file: [`packages.yaml`](../packages.yaml) was edited by hand, or the mirror served something else. [`tools/pin.py`](../tools/pin.py) pins what Alpine has now. |
