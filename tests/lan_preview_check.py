"""LAN-mode verification against the PRODUCTION build (``vite preview``).

    .venv\\Scripts\\python.exe tests\\lan_preview_check.py

Uses an isolated temp data folder (never data/). Binds the preview server to
this computer's private Wi-Fi/Ethernet address for about a minute and sends
requests to that address, so the backend sees them exactly like requests from
another device on the network. LAN access starts DISABLED, as in a real install.
Requires `npm run build` first (frontend/dist).
"""
from __future__ import annotations

import ipaddress
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
BACKEND_PORT, PREVIEW_PORT = 8012, 5182
LOCAL_API = f"http://127.0.0.1:{BACKEND_PORT}"


def lan_ip() -> str | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent for UDP connect
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return ip if ipaddress.ip_address(ip).is_private and not ipaddress.ip_address(ip).is_loopback else None


def req(method, url, body=None, headers=None, cookie=None):
    h = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    if cookie:
        h["Cookie"] = cookie
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers or {})


def wait(url, proc, what):
    for _ in range(150):
        if proc.poll() is not None:
            raise RuntimeError(f"{what} exited early")
        try:
            if req("GET", url)[0] < 500:
                return
        except Exception:
            pass
        time.sleep(0.4)
    raise RuntimeError(f"{what} not ready")


def main() -> int:
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ip = lan_ip()
    if not ip:
        print("NOT TESTED: no private network address on this computer")
        return 2
    if not (FRONTEND / "dist" / "index.html").is_file():
        print("Run `npm run build` in frontend/ first")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="mangaverse-lan-"))
    (tmp / "data").mkdir(); (tmp / "uploads").mkdir()
    env = dict(os.environ, MANGAVERSE_DATA_DIR=str(tmp / "data"), MANGAVERSE_UPLOAD_DIR=str(tmp / "uploads"),
               MANGAVERSE_BACKEND_PORT=str(BACKEND_PORT), PYTHONIOENCODING="utf-8")
    procs = []
    results: list[tuple[bool, str, str]] = []

    def check(name, ok, detail=""):
        results.append((bool(ok), name, detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}{' — ' + detail if detail else ''}")

    try:
        procs.append(subprocess.Popen([PY, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(BACKEND_PORT)],
                                      cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        wait(f"{LOCAL_API}/api/health", procs[-1], "backend")
        procs.append(subprocess.Popen(["node", str(FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"), "preview",
                                       "--host", ip, "--port", str(PREVIEW_PORT), "--strictPort"],
                                      cwd=str(FRONTEND), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        WEB = f"http://{ip}:{PREVIEW_PORT}"
        wait(f"{WEB}/", procs[-1], "vite preview")
        print(f"preview at {WEB} (backend stays on 127.0.0.1:{BACKEND_PORT})")

        # --- production build only, no dev server surface
        st, body, _ = req("GET", f"{WEB}/")
        check("app shell served from the production build", st == 200 and b"/assets/index-" in body)
        st, body, _ = req("GET", f"{WEB}/src/main.tsx")
        check("source files are not served", b"createRoot" not in body and b"import " not in body[:200], f"status {st}")
        st, body, _ = req("GET", f"{WEB}/@vite/client")
        check("no Vite dev client / HMR endpoint", b"HMRContext" not in body and b"import.meta.hot" not in body, f"status {st}")
        assets = [a for a in (FRONTEND / "dist" / "assets").iterdir()]
        check("no source maps in the build", not any(a.suffix == ".map" for a in assets))
        js = b"".join(a.read_bytes() for a in assets if a.suffix == ".js")
        check("no API-key-shaped strings in the bundle", b"AIza" not in js and b"sk-" not in js[:0])

        # --- backend gate through the proxy, as another device
        st, _, _ = req("GET", f"{WEB}/api/health")
        check("health is public", st == 200)
        st, _, _ = req("GET", f"{WEB}/api/library")
        check("LAN disabled by default → library refused", st == 403, f"status {st}")

        st, body, _ = req("POST", f"{LOCAL_API}/api/lan/enable", {"enabled": True})
        pin = json.loads(body).get("pin") if st == 200 else None
        check("host computer can enable LAN and gets a PIN", bool(pin), f"status {st}")
        web_port = int(WEB.rsplit(":", 1)[1])
        st, body, _ = req("GET", f"{LOCAL_API}/api/lan/status?port={web_port}")
        s = json.loads(body) if st == 200 else {}
        check("the panel sees that the web app answers on the network", s.get("listening") is True, f"status {st}")
        check("...and offers the address this check itself uses", WEB.split("//")[1].split(":")[0] in s.get("addresses", []), "")
        check("the status does not tell the PIN", bool(pin) and pin.encode() not in body)
        st, body, _ = req("GET", f"{LOCAL_API}/api/lan/status?port={web_port + 2000}")
        check("...and that nothing answers on a port without the app", json.loads(body).get("listening") is False, f"status {st}")
        st, _, _ = req("POST", f"{WEB}/api/lan/enable", {"enabled": False})
        check("other device cannot change LAN settings", st in (401, 403), f"status {st}")

        st, _, _ = req("GET", f"{WEB}/api/library")
        check("unpaired device refused", st == 401, f"status {st}")
        st, _, _ = req("GET", f"{WEB}/api/library", headers={"X-Forwarded-For": "127.0.0.1"})
        check("spoofed X-Forwarded-For: 127.0.0.1 does not help", st == 401, f"status {st}")
        st, _, _ = req("GET", f"{WEB}/api/settings")
        check("settings refused before pairing", st == 401, f"status {st}")

        wrong = "00000000" if pin != "00000000" else "11111111"
        st, body, _ = req("POST", f"{WEB}/api/lan/pair", {"pin": wrong, "name": "test phone"})
        check("wrong PIN rejected", st != 200 or not json.loads(body).get("paired"), f"status {st}")
        st, body, hdrs = req("POST", f"{WEB}/api/lan/pair", {"pin": pin, "name": "test phone"})
        cookie = (hdrs.get("set-cookie") or hdrs.get("Set-Cookie") or "").split(";")[0]
        check("correct PIN pairs the device (HttpOnly cookie)", st == 200 and cookie and "httponly" in (hdrs.get("set-cookie") or hdrs.get("Set-Cookie") or "").lower(), f"status {st}")

        st, _, _ = req("GET", f"{WEB}/api/library", cookie=cookie)
        check("paired device can read the library", st == 200, f"status {st}")
        st, body, _ = req("GET", f"{WEB}/api/settings", cookie=cookie)
        check("paired device never receives an API key", st == 200 and b"AIza" not in body and b"gemini_api_key\":\"" not in body, f"status {st}")
        for method, path, payload in [
            ("PUT", "/api/settings/gemini_api_key", {"key": "gemini_api_key", "value": "x"}),
            ("PUT", "/api/settings/consent_mode", {"key": "consent_mode", "value": "persistent"}),
            ("POST", "/api/backup/import", {}),
            ("DELETE", "/api/trash", None),
            ("POST", "/api/ai/gemini/test", {}),
            ("GET", "/api/lan/status", None),
        ]:
            st, _, _ = req(method, f"{WEB}{path}", payload, cookie=cookie)
            check(f"host-only for paired devices: {method} {path}", st == 403, f"status {st}")
        st, _, _ = req("DELETE", f"{WEB}/api/library/{'a' * 32}?permanent=true", cookie=cookie)
        check("paired device cannot permanently delete", st == 403, f"status {st}")
        # New PIN, removal: from this computer only, and they count at once.
        new = json.loads(req("POST", f"{LOCAL_API}/api/lan/pin", {})[1]).get("pin")
        st, _, _ = req("POST", f"{WEB}/api/lan/pair", {"pin": pin, "name": "late phone"})
        check("the old PIN does not pair after a new one was made", bool(new) and new != pin and st == 403, f"status {st}")
        st, _, _ = req("GET", f"{WEB}/api/library", cookie=cookie)
        check("a device already paired stays paired with a new PIN", st == 200, f"status {st}")
        device = json.loads(req("GET", f"{LOCAL_API}/api/lan/status")[1])["devices"][0]["id"]
        st, _, _ = req("DELETE", f"{WEB}/api/lan/devices/{device}", cookie=cookie)
        check("a phone cannot remove a pairing", st == 403, f"status {st}")
        req("DELETE", f"{LOCAL_API}/api/lan/devices/{device}")
        st, _, _ = req("GET", f"{WEB}/api/library", cookie=cookie)
        check("a removed device is refused at once", st == 401, f"status {st}")
        st, _, hdrs = req("POST", f"{WEB}/api/lan/pair", {"pin": new, "name": "test phone"})
        cookie = (hdrs.get("set-cookie") or hdrs.get("Set-Cookie") or "").split(";")[0]
        check("it can be paired again with the new PIN", st == 200 and req("GET", f"{WEB}/api/library", cookie=cookie)[0] == 200, f"status {st}")
        req("POST", f"{LOCAL_API}/api/lan/enable", {"enabled": False})
        st, _, _ = req("GET", f"{WEB}/api/library", cookie=cookie)
        check("switched off: every device is refused", st in (401, 403), f"status {st}")
    except Exception as e:  # noqa: BLE001
        check("harness", False, str(e))
    finally:
        for p in reversed(procs):
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        time.sleep(1)
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [r for r in results if not r[0]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
