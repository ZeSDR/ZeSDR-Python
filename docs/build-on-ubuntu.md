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
  mksquashfs is missing: sudo apt-get install squashfs-tools
```

Run that line and `tools/build.py` again. It needs Ubuntu, Python 3.11 or later (Ubuntu's own)
and `mksquashfs` with LZ4 (the package `squashfs-tools`); nothing else, as it downloads, checks
and unpacks with Python alone.

## 2. What it does

```
kept     alpine-minirootfs-3.24.4-armhf.tar.gz
fetched  python3-3.14.10-r2.apk
...
built    sdcard/HELLO/rootfs.sqfs: 44.6 MiB
the card: .../build/zesdr-sdcard.zip (44.8 MiB): unzip it onto the root of a FAT32 microSD card
```

1. Downloads the files of `packages.yaml` into `build/downloads`, each checked against its
   SHA-256: one that does not match is refused. A file already there and matching is kept, so
   a second build fetches nothing.
2. Unpacks Alpine's mini root filesystem and the packages into `build/root`. Nothing of theirs
   is run.
3. Makes it the container's root, `rootfs.sqfs`, a squashfs compressed with LZ4 (the fastest
   for the board to read), and puts it with `sdcard/` into `build/sdcard`.
4. Zips `build/sdcard` into `build/zesdr-sdcard.zip`.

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
| `mksquashfs is missing` | `sudo apt-get install squashfs-tools` |
| `this mksquashfs has no LZ4` | An Ubuntu before 26.04: build on 26.04 or later, or with GitHub. |
| `<url>: HTTP Error 404 ... (has Alpine moved the package on? tools/pin.py)` | `tools/pin.py`, then build again (and commit `packages.yaml`). |
| `<file>: its SHA-256 is ..., packages.yaml pins ...: refused` | The download is not the pinned file: `packages.yaml` was edited by hand, or the mirror served something else. `tools/pin.py` pins what Alpine has now. |
