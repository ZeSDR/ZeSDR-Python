# Making the card with GitHub

GitHub Actions makes the cards on every push: nothing to install on your computer. Step 4 of the
[README](../README.md#4-make-the-card).

## 1. Push your change

```sh
git add -A
git commit -m "My application"
git push
```

## 2. Watch the run

On your repository's GitHub page, open **Actions**. The run for your push is at the top, named
after your commit. It takes a few minutes:

1. it installs what [`installer.py`](../installer.py) needs: podman, qemu's user-mode emulation,
   and ZeSDR's builder image;
2. it runs the tests;
3. it runs `./installer.py antsdr_e200 plutosky_r2`, the same as on your computer
   ([making the card on Linux](build-on-linux.md#2-make-it)): the latest released card of each
   board, with your application installed;
4. it keeps both cards as the artifact `cards`.

A green check mark means the cards are made. The badge at the top of the README shows the
latest run's result.

## 3. Download the cards

Open the run and scroll to **Artifacts**: `cards` is a zip that holds one card's zip for each
board. Take your board's, `zesdr-sdcard-<board>-<version>-<app>.zip`, and go on with
[step 5 of the README](../README.md#5-put-it-onto-a-microsd-card).

Artifacts are kept for 90 days. For cards that stay, make a release.

## 4. A release

Tag the commit and push the tag:

```sh
git tag v1.0
git push origin v1.0
```

The run for the tag makes the cards as above and the release `v1.0` with both attached, under
**Releases** on the repository's page.

## When a run fails

Open the failed run and the step with the red cross; its log names the cause:

| Step | Usually |
|---|---|
| Test | your change broke a test: `make test` on your computer |
| Make the cards | a download: Alpine has moved a package on (`./installer.py pin`, then commit [`packages.yaml`](../packages.yaml)); a compile or the check that failed: its output is in the log ([making the card on Linux](build-on-linux.md#when-it-fails) has the causes) |
