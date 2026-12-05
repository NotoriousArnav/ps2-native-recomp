# The launcher and the release build

`launcher/` is a cross-platform GUI for the port: a local web page (Python standard library only) that
runs the same scripts as the command line and then starts the built `ps2run`.

## Why a launcher and not a prebuilt game

`ps2run` is built for **one disc**. The translator turns that disc's Emotion Engine code into C++ and links it into the
program; another game has different code at different addresses. So a release cannot ship a playable game. It ships the
launcher, the translator and the runtime sources; each person builds from the disc they own, on their PC. This is also
why game data is never committed (see `.gitignore`).

## Settings it exposes

| Setting | Argument | Where it is honoured |
| --- | --- | --- |
| Resolution 1x–4x | `--scale N` | `PS2_SCALE`, read when the graphics start; also the in-game F1 menu and `keys.ini` |
| Widescreen | `--widescreen` | aspect ratio, the console's OSD setting and the exploring runs |
| Texture pack | `--texture-dir DIR` | `PS2_TEX_OVERRIDE_DIR` in `runtime/src/gs/gpu/gpu.cpp` |
| Dump textures | `--dump-textures DIR` | `PS2_TEX_DUMP`, writes `textures_index.tsv` and the drawn `.png` files |

Resolution, widescreen and the texture folder are applied at play time and do not rebuild the game. A texture pack is a
folder with `textures_index.tsv` beside the replacement images (see the comments at the top of the texture-override code
in `runtime/src/gs/gpu/gpu.cpp`).

## Command line

The launcher adds these switches to `ps2run`; they work without the GUI too:

```
ps2run ... --scale 2 --widescreen --texture-dir path/to/pack
ps2run ... --dump-textures path/to/out
```

`--scale` wins over a `PS2_SCALE` already in the environment, because the command line is the more specific request.
`--dump-textures` with no folder writes to `tex_dump`. An unknown scale is a usage error.

## The release workflow

`.github/workflows/release.yml` runs on a `v*` tag (or by hand):

1. **check** — compiles `launcher/app.py`, checks the shell scripts with `bash -n`.
2. **package** — `git archive` of the commit into `ps2-native-recomp.zip` (tracked sources only; no game data).
3. **release** — attaches that zip to the GitHub Release for the tag.

The zip contains the launcher, `scripts/`, `recomp/`, `runtime/`, `host/`, `CMakeLists.txt` and the rest of the sources.
On first use `scripts/port.sh` calls `scripts/setup.sh --native-only`, which fetches the graphics/window libraries and
builds the translator tools, so a download does not have to carry a 300 MB toolchain.

A downloadable build is a folder with `launcher/launch.cmd` (Windows) or `launcher/launch.sh` (Linux/macOS) next to the
sources; the launcher opens in the browser. The existing Windows app (`Start.cmd`, `app/app.ps1`) remains the
double-click option on Windows and shares the `app.json` format.
