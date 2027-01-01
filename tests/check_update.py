"""The whole way of an update with the real launcher, on this computer (Windows):

    python tests/check_update.py <empty folder> [--ports 8795 8794] [--yes]

1. A release is made from the commit, unpacked and started as a person does it; things of their own are saved.
2. A newer release (9.0.1) is fetched through the app's own addresses; after a restart it runs, with everything of theirs.
3. A release that cannot start (9.0.2) is fetched; the launcher takes it back by itself.
4. "Go back" brings the first version again.
A web server on this computer stands in for GitHub; everything else is real. Exit code 0: all held."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import make_release  # noqa: E402

d = Path(sys.argv[1]).resolve()
if d.exists() and any(d.iterdir()):
    sys.exit(f"{d} is not empty")
i = sys.argv.index("--ports") if "--ports" in sys.argv else None
BE, FE = (int(sys.argv[i + 1]), int(sys.argv[i + 2])) if i else (8000, 5173)
WEB = f"http://127.0.0.1:{FE}"
GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"]
bad: list[str] = []
release: dict = {}


def ok(what: str, yes: bool, more: object = "") -> None:
    print(("PASS " if yes else "FAIL ") + what, more if not yes else "", flush=True)
    if not yes:
        bad.append(what)


def api(path: str, body: object = None, method: str | None = None):
    r = urllib.request.Request(WEB + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json", "Origin": WEB}, method=method)
    with urllib.request.urlopen(r, timeout=60) as a:
        return json.load(a)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        name = self.path.rsplit("/", 1)[-1]
        data = json.dumps(release).encode() if name == "latest" else (d / release["tag_name"] / name).read_bytes()
        start = int(self.headers["Range"][6:-1]) if self.headers.get("Range") else 0
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        self.wfile.write(data[start:])


def publish(version: str, change) -> None:
    """A later release: this commit with its version number and one change."""
    c = d / "source"
    for f, edit in ((c / "backend/config.py", lambda s: re.sub(r'APP_VERSION = "[^"]+"', f'APP_VERSION = "{version}"', s)),
                    (c / "MANGAVERSEAI_CHANGELOG.md", lambda s: s.replace("### ", f"### a test ({version})\n\n- test\n\n### ", 1))):
        f.write_bytes(edit(f.read_bytes().decode("utf-8")).encode("utf-8"))
    change(c)
    subprocess.run([*GIT, "commit", "-qam", version], cwd=c, check=True)
    make_release.make(d / f"v{version}", root=c)
    release.update(tag_name=f"v{version}", body="test", html_url=f"{SERVER}/page",
                   assets=[{"name": p.name, "browser_download_url": f"{SERVER}/dl/{p.name}"} for p in (d / f"v{version}").iterdir()])


class App:
    def __init__(self, name: str):
        self.log = d / f"{name}.log"
        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(d / "MangaVerseAI/RUN_MANGAVERSE.ps1"), "-NoBrowser",
                "-BackendPort", str(BE), "-FrontendPort", str(FE), *(["-Yes"] if "--yes" in sys.argv else [])]
        t = time.time()
        self.p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=open(self.log, "wb"), stderr=subprocess.STDOUT)
        while "MangaVerse AI is running" not in self.text():
            if self.p.poll() is not None or time.time() - t > 1500:
                self.stop()
                sys.exit(f"{name}: the app did not start\n{self.text()[-4000:]}")
            time.sleep(0.5)
        print(f"     {name}: started in {time.time() - t:.0f} s", flush=True)

    def text(self) -> str:
        return self.log.read_bytes().decode("utf-8", "replace") if self.log.exists() else ""

    def stop(self) -> None:
        subprocess.run(["taskkill", "/PID", str(self.p.pid), "/T", "/F"], capture_output=True)
        self.p.wait(20)
        time.sleep(2)


def fetch(version: str) -> None:
    s = api("/api/updates/check", {})
    ok(f"{version} is offered", (s["newer"] or {}).get("version") == version and s["newer"]["installable"], s)
    api("/api/updates/fetch", {})
    for _ in range(120):
        s = api("/api/updates")
        if s["job"]["state"] != "running":
            break
        time.sleep(0.5)
    ok(f"{version} is fetched and checked", s["ready"] == version, s)


def version() -> str:
    return api("/api/health")["version"]


d.mkdir(parents=True, exist_ok=True)
hub = ThreadingHTTPServer(("127.0.0.1", 0), H)
SERVER = f"http://127.0.0.1:{hub.server_port}"
threading.Thread(target=hub.serve_forever, daemon=True).start()
os.environ["MANGAVERSE_UPDATE_SOURCE"] = f"{SERVER}/releases/latest"

subprocess.run([*GIT, "clone", "-q", "--no-hardlinks", str(ROOT), str(d / "source")], check=True)
first = make_release.make(d / "first", root=d / "source")
with zipfile.ZipFile(d / "first" / first["zip"]) as z:
    z.extractall(d)
print(f"     {first['zip']}: {first['size']:,} bytes")

a = App("1-first")
try:
    ok("the unpacked release runs", version() == first["version"], version())
    book = api("/api/books/import-text", {"text": "One lantern.\n\nTwo lanterns.\n\nThree lanterns.", "title": "My book"})["book_id"]
    api("/api/settings/narration_language", {"key": "narration_language", "value": "hi"}, "PUT")
    mine = lambda: (api(f"/api/books/{book}")["title"], [b["book_id"] for b in api("/api/books") if isinstance(b, dict)] if isinstance(api("/api/books"), list) else api("/api/books"), api("/api/settings")["narration_language"])  # noqa: E731
    before = mine()
    publish("9.0.1", lambda c: (c / "backend/new_part.py").write_text("x = 1\n") and subprocess.run(["git", "add", "backend/new_part.py"], cwd=c, check=True))
    r = subprocess.run(["node", str(ROOT / "frontend/e2e/updates.mjs"), WEB, "9.0.1", str(d)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    print(r.stdout.rstrip(), flush=True)  # with real clicks in Chrome
    ok("fetched in Chrome", r.returncode == 0 and api("/api/updates")["ready"] == "9.0.1", r.stderr[-1500:])
    ok("nothing changes while the app runs", version() == first["version"])
    a.stop()
    a = App("2-updated")
    ok("after the restart the new version runs", version() == "9.0.1", version())
    ok("its new file is there", (d / "MangaVerseAI/backend/new_part.py").is_file())
    ok("book and settings are the same", mine() == before, (before, mine()))
    ok("nothing was installed again", "Installing" not in a.text(), a.text()[-1500:])

    def broken(c: Path) -> None:
        with open(c / "backend/main.py", "a", encoding="utf-8") as f:
            f.write("\nraise RuntimeError('a broken release')\n")

    publish("9.0.2", broken)
    fetch("9.0.2")
    a.stop()
    a = App("3-broken")
    ok("a version that does not start is taken back", version() == "9.0.1" and "Version 9.0.2 did not start" in a.text(), a.text()[-2500:])
    ok("book and settings are still the same", mine() == before)
    ok("the app says what happened", api("/api/updates")["last"]["what"] == "went back")
    a.stop()
    a = App("4-once-more")
    ok("the broken version does not come again by itself", version() == "9.0.1")
    s = api("/api/updates")
    a.stop()
    out = subprocess.run([str(d / "MangaVerseAI/.venv/Scripts/python.exe"), "-m", "backend.updater", "--from-file", str(d / "v9.0.2/MangaVerseAI-9.0.2.zip")],
                         cwd=d / "MangaVerseAI", capture_output=True, text=True)
    ok("a package can be put in place without internet", out.returncode == 10, out)
    a = App("5-from-file")
    ok("... and is taken back just the same", version() == "9.0.1", a.text()[-2500:])
    ok("book and settings are the same to the end", mine() == before)
finally:
    a.stop()
print("FAILED: " + "; ".join(bad) if bad else "All held.")
sys.exit(bool(bad))
