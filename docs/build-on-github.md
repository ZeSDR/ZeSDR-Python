# Building the card with GitHub

GitHub Actions builds the card on every push: nothing to install on your computer. Step 4 of the
[README](../README.md#4-build-the-card); the steps before and after it are there.

## 1. Push your change

```sh
git add -A
git commit -m "My application"
git push
```

## 2. Watch the build

On your repository's GitHub page, open **Actions**. The run for your push is at the top, named
after your commit. It takes about a minute:

1. it installs `squashfs-tools`, which the build needs;
2. it runs `python3 tools/build.py`, the same build as on an Ubuntu computer: downloads the
   packages of `packages.yaml`, checks every one against its SHA-256, and makes the card;
3. it runs the tests;
4. it keeps the card as the artifact `zesdr-sdcard`.

A green check mark means the card is built. The badge at the top of the README shows the
latest run's result.

## 3. Download the card

Open the run and scroll to **Artifacts**: `zesdr-sdcard` is a zip whose root is the card's root.
Download it: that is `zesdr-sdcard.zip`. Go on with
[step 5 of the README](../README.md#5-put-it-onto-a-microsd-card).

Artifacts are kept for 90 days. For a card that stays, make a release.

## 4. A release

Tag the commit and push the tag:

```sh
git tag v1.0
git push origin v1.0
```

The run for the tag builds the card as above and makes the release `v1.0` with
`zesdr-sdcard.zip` attached, under **Releases** on the repository's page: a link that stays.

## When a run fails

Open the failed run and the step with the red cross; its log names the cause:

| Step | Usually |
|---|---|
| Build the card | a download: Alpine has moved a package on (`tools/pin.py`, then commit `packages.yaml`), or a SHA-256 that does not match (`packages.yaml` edited by hand: run `tools/pin.py`) |
| Test | your change broke a test: run them on your computer, `python3 -m unittest discover -s tests` |
