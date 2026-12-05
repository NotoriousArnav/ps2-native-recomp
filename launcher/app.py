#!/usr/bin/env python3
# PS2 Native Recomp launcher: a small, dependency-free local web app.
#
# Run it with `python3 launcher/app.py` (or launch.sh / launch.cmd). It serves a page on 127.0.0.1, opens it in the
# browser, and talks to the same scripts the command line uses:
#   scripts/port.sh <name> <image> --native-only   turns a disc image into build/native-<name>/ps2run
#   build/native-<name>/ps2run --disc ... --scale N --widescreen --texture-dir ...   plays it
#
# Nothing is uploaded and the server listens on the loopback address only. Game code never leaves the PC: the launcher
# only runs the translator on the disc you own, exactly like scripts/port.sh.

import functools
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

if getattr(sys, "frozen", False):
    # A one-file build (PyInstaller): the page is unpacked beside the running program, and the repo is the folder the
    # program was put in (next to scripts/, recomp/, ...).
    HERE = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    ROOT = Path(sys.executable).resolve().parent
else:
    HERE = Path(__file__).resolve().parent
    ROOT = HERE.parent

GAMES = ROOT / "games"
BUILD = ROOT / "build"

DISC_SUFFIXES = {".iso", ".bin", ".cue", ".chd", ".zip", ".7z", ".img"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


# ---------------------------------------------------------------------------------------------------------------------
# Per-game settings, kept in games/<name>/app.json in the same shape the Windows app uses, so both can read a game.

def game_dir(name):
    return GAMES / name


def read_game(name):
    path = game_dir(name) / "app.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        data.setdefault("name", name)
        data["sections"] = list(data.get("sections") or [])
        return data
    except (OSError, ValueError):
        return None


def write_game(name, data):
    directory = game_dir(name)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "app.json"
    temp = directory / "app.json.tmp"
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, target)


def runner_path(name):
    exe = "ps2run.exe" if os.name == "nt" else "ps2run"
    return BUILD / f"native-{name}" / exe


def load_game(name):
    """A game's record: its app.json, or one made for a game built straight with scripts/port.sh (no app.json)."""
    game = read_game(name)
    if game:
        return game
    directory = game_dir(name)
    if not directory.is_dir():
        return None
    if not runner_path(name).exists() and not (directory / "disc.iso").exists():
        return None
    return {"name": name, "sections": []}


def disc_image(name, game):
    """The disc the runner boots: the copy port.sh made, else the recorded image, else the source."""
    for candidate in (game_dir(name) / "disc.iso", game.get("iso"), game.get("source")):
        if candidate:
            path = Path(candidate)
            if not path.is_absolute():
                path = ROOT / path
            if path.exists():
                return path
    return None


def list_games():
    games = []
    if not GAMES.is_dir():
        return games
    for entry in sorted(GAMES.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        game = load_game(entry.name)
        if not game:
            continue
        game["name"] = entry.name
        game["built"] = runner_path(entry.name).exists()
        game["disc"] = str(disc_image(entry.name, game) or "")
        try:
            game["built_at"] = runner_path(entry.name).stat().st_mtime if game["built"] else 0
        except OSError:
            game["built_at"] = 0
        games.append(game)
    games.sort(key=lambda g: (g["built"], g.get("built_at") or 0), reverse=True)
    return games


def find_discs():
    """Disc images the launcher can offer without a file dialog (not the per-game copies port.sh keeps)."""
    found = []
    seen = set()
    for root in (ROOT / "isos", ROOT / "discs"):
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if path.is_file() and path.suffix.lower() in DISC_SUFFIXES:
                key = str(path)
                if key not in seen:
                    seen.add(key)
                    found.append(key)
            if len(found) >= 200:
                return found
    return found


def tools_ready():
    eerecomp = BUILD / "tools" / ("eerecomp.exe" if os.name == "nt" else "eerecomp")
    vurecomp = BUILD / "tools" / ("vurecomp.exe" if os.name == "nt" else "vurecomp")
    wgpu = ROOT / "third_party" / "wgpu-native" / "lib" / "libwgpu_native.a"
    return eerecomp.exists() and vurecomp.exists() and wgpu.exists()


# ---------------------------------------------------------------------------------------------------------------------
# Build jobs: one subprocess per build, its output kept so the page can poll for it.

class Job:
    def __init__(self, name):
        self.id = f"{int(time.time() * 1000)}-{id(self) % 10000}"
        self.name = name
        self.lines = []
        self.done = False
        self.ok = False
        self.error = ""
        self.started = time.time()
        self.process = None
        self.lock = threading.Lock()

    def add(self, line):
        with self.lock:
            self.lines.append(line.rstrip("\n"))

    def finish(self, ok, error=""):
        with self.lock:
            self.done = True
            self.ok = ok
            self.error = error

    def snapshot(self, start=0):
        with self.lock:
            return {
                "id": self.id,
                "name": self.name,
                "lines": self.lines[start:],
                "next": len(self.lines),
                "done": self.done,
                "ok": self.ok,
                "error": self.error,
            }


JOBS = {}
JOBS_LOCK = threading.Lock()


def bash_executable():
    for name in ("bash", "bash.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


def posix_arg(path):
    text = str(path)
    if os.name == "nt":
        text = text.replace("\\", "/")
    return text


def start_build(name, image, widescreen, scale="2"):
    bash = bash_executable()
    if not bash:
        raise RuntimeError("bash was not found. On Windows install Git for Windows (it brings bash) or use the Windows app (Start.cmd).")
    job = Job(name)
    with JOBS_LOCK:
        JOBS[job.id] = job

    def run():
        args = [bash, posix_arg(ROOT / "scripts" / "port.sh"), name, posix_arg(image), "--native-only"]
        if widescreen:
            args.append("--widescreen")
        job.add("$ " + " ".join(args))
        try:
            job.process = subprocess.Popen(
                args,
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                errors="replace",
            )
            assert job.process.stdout is not None
            for line in job.process.stdout:
                job.add(line)
            code = job.process.wait()
            if code == 0 and runner_path(name).exists():
                # remember the build the same way the Windows app does
                game = read_game(name) or {"name": name, "sections": []}
                game["source"] = str(image)
                game["built"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                game["built_at"] = time.time()
                game["widescreen"] = "1" if widescreen else ""
                game["scale"] = scale if re.fullmatch(r"[1-4]", str(scale)) else ""
                disc = disc_image(name, game)
                if disc:
                    game["iso"] = str(disc)
                write_game(name, game)
                job.add(f"== built {name}")
                job.finish(True)
            else:
                job.finish(False, f"port.sh exited with {code}")
        except Exception as exc:  # noqa: BLE001 - the page must see any failure
            job.add(f"launcher error: {exc}")
            job.finish(False, str(exc))

    threading.Thread(target=run, daemon=True).start()
    return job


# ---------------------------------------------------------------------------------------------------------------------
# Playing.

def launch(name, dump_textures=False):
    game = load_game(name)
    if not game:
        raise RuntimeError(f"no game named {name}")
    exe = runner_path(name)
    if not exe.exists():
        raise RuntimeError(f"{name} is not built yet")
    disc = disc_image(name, game)
    if not disc:
        raise RuntimeError(f"the disc image of {name} was not found; add the game again")
    directory = game_dir(name)
    directory.mkdir(parents=True, exist_ok=True)
    args = [str(exe), "--disc", str(disc), "--game-dir", str(directory), "--window"]
    if str(game.get("widescreen") or "") in ("1", "true", "True"):
        args.append("--widescreen")
    scale = str(game.get("scale") or "").strip()
    if re.fullmatch(r"[1-4]", scale):
        args += ["--scale", scale]
    textures = str(game.get("textures") or "").strip()
    if textures:
        folder = Path(textures)
        if not folder.is_absolute():
            folder = ROOT / folder
        args += ["--texture-dir", str(folder)]
    if dump_textures:
        args += ["--dump-textures", str(directory / "tex_dump")]
    args += ["--memcard", str(directory / f"{name}.ps2")]

    if os.environ.get("PS2_LAUNCHER_DRY_RUN"):
        return {"command": " ".join(args), "dryRun": True}
    kwargs = {"cwd": str(directory), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, **kwargs)
    return {"command": " ".join(args)}


# ---------------------------------------------------------------------------------------------------------------------
# HTTP.

class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "PS2Launcher/1.0"

    def log_message(self, fmt, *args):  # keep the console quiet; the page shows what matters
        pass

    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
                return
            if path == "/api/state":
                self._send(200, {
                    "root": str(ROOT),
                    "platform": sys.platform,
                    "toolsReady": tools_ready(),
                    "bash": bool(bash_executable()),
                    "games": list_games(),
                    "discs": find_discs(),
                })
                return
            if path.startswith("/api/job/"):
                job = JOBS.get(path.rsplit("/", 1)[-1])
                if not job:
                    self._send(404, {"error": "no such job"})
                    return
                start = int(query.get("from", ["0"])[0] or 0)
                self._send(200, job.snapshot(start))
                return
            if path == "/api/fs":
                target = Path((query.get("path", [""])[0]) or (ROOT / "isos" if (ROOT / "isos").is_dir() else Path.home()))
                target = target.expanduser()
                try:
                    target = target.resolve()
                except OSError:
                    pass
                if not target.is_dir():
                    target = Path.home()
                dirs, files = [], []
                try:
                    for entry in sorted(target.iterdir(), key=lambda p: p.name.lower()):
                        if entry.name.startswith("."):
                            continue
                        try:
                            if entry.is_dir():
                                dirs.append({"name": entry.name, "path": str(entry)})
                            elif entry.suffix.lower() in DISC_SUFFIXES:
                                files.append({"name": entry.name, "path": str(entry), "size": entry.stat().st_size})
                        except OSError:
                            continue
                except OSError as exc:
                    self._send(200, {"path": str(target), "dirs": [], "files": [], "error": str(exc)})
                    return
                self._send(200, {"path": str(target), "parent": str(target.parent), "dirs": dirs, "files": files})
                return
            self._send(404, {"error": "not found"})
        except Exception as exc:  # noqa: BLE001
            self._send(500, {"error": str(exc)})

    def do_POST(self):  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        body = self._json_body()
        try:
            if path == "/api/build":
                name = str(body.get("name") or "").strip()
                image = str(body.get("image") or "").strip()
                if not NAME_RE.match(name):
                    self._send(400, {"error": "Use letters, numbers, . _ and - only (up to 32 characters, starting with a letter or number)."})
                    return
                image_path = Path(image).expanduser()
                if not image_path.is_file():
                    self._send(400, {"error": f"No disc image at {image_path}"})
                    return
                job = start_build(name, image_path, bool(body.get("widescreen")), str(body.get("scale") or "2"))
                self._send(200, {"job": job.id})
                return
            if path == "/api/play":
                result = launch(str(body.get("name") or "").strip(), bool(body.get("dumpTextures")))
                self._send(200, result)
                return
            if path == "/api/settings":
                name = str(body.get("name") or "").strip()
                game = load_game(name)
                if not game:
                    self._send(404, {"error": "no such game"})
                    return
                scale = str(body.get("scale") or "").strip()
                game["scale"] = scale if re.fullmatch(r"[1-4]", scale) else ""
                game["widescreen"] = "1" if body.get("widescreen") else ""
                textures = str(body.get("textures") or "").strip()
                if textures:
                    folder = Path(textures).expanduser()
                    if not folder.is_absolute():
                        folder = ROOT / folder
                    game["textures"] = str(folder)
                else:
                    game["textures"] = ""
                write_game(name, game)
                self._send(200, {"ok": True})
                return
            if path == "/api/stop":
                job = JOBS.get(str(body.get("job") or ""))
                if job and job.process and job.process.poll() is None:
                    job.process.terminate()
                self._send(200, {"ok": True})
                return
            if path == "/api/remove":
                name = str(body.get("name") or "").strip()
                if not NAME_RE.match(name):
                    self._send(400, {"error": "bad name"})
                    return
                # only the launcher's record and the built program; the disc copy and saves stay
                for target in (runner_path(name).parent, game_dir(name)):
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                self._send(200, {"ok": True})
                return
            self._send(404, {"error": "not found"})
        except Exception as exc:  # noqa: BLE001
            self._send(500, {"error": str(exc)})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    port = int(os.environ.get("PS2_LAUNCHER_PORT") or 8777)
    try:
        server = Server(("127.0.0.1", port), Handler)
    except OSError:
        port = 0
        server = Server(("127.0.0.1", port), Handler)
    actual = server.server_address[1]
    url = f"http://127.0.0.1:{actual}/"
    print(f"PS2 Native Recomp launcher: {url}")
    print("Close this window to stop the launcher.")
    if not os.environ.get("PS2_LAUNCHER_NO_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
