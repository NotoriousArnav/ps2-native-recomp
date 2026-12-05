# PS2 Native Recomp launcher

A small, dependency-free GUI for turning a disc image you own into a native PC program and playing it.

It is a local web app: `app.py` serves one page on `127.0.0.1`, opens it in your browser, and runs the same scripts the
command line uses (`scripts/port.sh`, then `build/native-<name>/ps2run`). Nothing leaves your PC and nothing is uploaded.

## Run it

Windows:

```
launcher\launch.cmd
```

Linux / macOS:

```
./launcher/launch.sh
```

Or directly, with any Python 3:

```
python3 launcher/app.py
```

Set `PS2_LAUNCHER_PORT` to use another port and `PS2_LAUNCHER_NO_BROWSER=1` to not open a browser.

## What it does

- **Add a game** — choose a `.iso`, `.bin`/`.cue`, `.chd`, `.zip` or `.7z` you ripped from your own disc. The launcher runs
  `scripts/port.sh <name> <image> --native-only` and shows its output. The first build downloads the free build tools
  (about 300 MB) and takes 5–30 minutes; later builds reuse them.
- **Play** — starts `build/native-<name>/ps2run` in its own window with the per-game settings below.
- **Settings** (per game, no rebuild needed):
  - **Resolution** — 1x (the console's own), 2x, 3x or 4x. It is passed as `--scale`, which is the same switch the in-game
    quick menu (F1) changes live and `keys.ini` keeps. Higher resolutions are sharper but need a faster graphics card.
  - **Widescreen** — passes `--widescreen` (16:9 picture and the console's 16:9 OSD setting).
  - **Texture pack folder** — passes `--texture-dir`; the folder holds `textures_index.tsv` and the replacement `.png`
    files.
- **Dump textures** — plays once with `--dump-textures`, writing the textures the game draws to its `tex_dump` folder, so a
  pack can be made from them.

The launcher keeps each game's settings in `games/<name>/app.json`, in the same shape the Windows app (`Start.cmd`) uses,
so either front end can read a game the other made.

## Requirements

- Python 3 (the launcher and `scripts/port.sh` need it).
- The build itself needs the same tools `scripts/setup.sh` installs: a C++ compiler (Clang), CMake, Ninja and the
  dependencies `scripts/port.sh` fetches. On Windows, `bash` from Git for Windows or the bundled tools the Windows app
  installs.

## Notes

- A built `ps2run` is **one game**: the game's translated code is baked into it. Another disc means another build.
- Game data never goes into git: `/games/`, `/build/`, `/generated/`, disc images and memory cards are ignored.
