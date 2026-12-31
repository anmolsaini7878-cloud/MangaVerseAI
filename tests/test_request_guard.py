"""Other websites cannot use the app through the reader's browser (27 Dec)."""
import json
import socket
import unittest

from tests import _testenv  # noqa: F401
from fastapi.testclient import TestClient

from backend import request_guard
from backend.config import DATA_DIR
from backend.main import app

EVIL = {"Origin": "https://evil.example"}


class Guard(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app, base_url="http://127.0.0.1:8000")

    def test_a_foreign_host_name_reads_nothing(self):
        for host in ("evil.example:8000", "evil.example", "127.0.0.1.evil.example", "localhost.evil.example", "a@b:c", "[::1"):
            r = self.c.get("/api/library", headers={"Host": host})
            self.assertEqual(r.status_code, 421, host)

    def test_own_names_and_lan_addresses_work(self):
        for host in ("127.0.0.1:8000", "localhost:5173", "192.168.1.20:5173", "[::1]:8000", "app.localhost:1"):
            self.assertEqual(self.c.get("/api/health", headers={"Host": host}).status_code, 200, host)

    def test_foreign_pages_cannot_act(self):
        lan = DATA_DIR / "lan.json"
        before = lan.read_bytes() if lan.exists() else None
        for method, path in (("POST", "/api/lan/pin"), ("POST", "/api/backup/import?dry_run=false"), ("POST", "/api/library/import"),
                             ("POST", "/api/ai/gemini/test"), ("POST", "/api/understand"), ("DELETE", "/api/trash"),
                             ("GET", "/api/backup/full"), ("POST", "/api/backup/full/check")):
            for origin in ("https://evil.example", "null", "http://127.0.0.1:9999", "chrome-extension://" + "a" * 32, "http://["):
                r = self.c.request(method, path, headers={"Origin": origin}, content=b"{}" if method != "GET" else None)
                self.assertEqual(r.status_code, 403, (path, origin))
        self.assertEqual(lan.read_bytes() if lan.exists() else None, before)

    def test_foreign_tags_without_origin(self):
        x = {"Sec-Fetch-Site": "cross-site"}
        self.assertEqual(self.c.get("/api/library", headers=x).status_code, 403)
        self.assertEqual(self.c.get("/api/library", headers={**x, "Referer": "https://evil.example/a"}).status_code, 403)
        self.assertEqual(self.c.get("/api/library", headers={**x, "Referer": "http://localhost:5173/library"}).status_code, 200)

    def test_the_app_itself_and_local_tools(self):
        for h in ({}, {"Origin": "http://127.0.0.1:5173"}, {"Origin": "http://127.0.0.1:8000"},
                  {"Origin": "http://192.168.1.20:5173", "Host": "192.168.1.20:5173"}, {"Sec-Fetch-Site": "same-origin"}):
            self.assertEqual(self.c.get("/api/library", headers=h).status_code, 200, h)

    def test_the_extension_reaches_only_its_own_routes(self):
        ext = {"Origin": "chrome-extension://" + "b" * 32}
        self.assertNotEqual(self.c.post("/api/capture/hello", headers=ext).json().get("detail"), request_guard._FOREIGN)
        self.assertEqual(self.c.get("/api/library", headers=ext).status_code, 403)

    def test_headers_and_no_api_pages_from_a_cdn(self):
        r = self.c.get("/api/health")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertEqual(r.headers["x-frame-options"], "SAMEORIGIN")
        for p in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(self.c.get(p).status_code, 404)


class NoOutsideConnections(unittest.TestCase):
    """Start screens, lists and settings are answered with the network cut off."""

    def test_reading_the_app_contacts_nobody(self):
        real, tried = socket.socket.connect, []

        def connect(s, addr):
            # A UDP "connect" sends nothing (lan.local_addresses asks Windows for the own address this way).
            if isinstance(addr, tuple) and s.type != socket.SOCK_DGRAM and addr[0] not in ("127.0.0.1", "::1", "localhost"):
                tried.append(addr)
                raise ConnectionRefusedError
            return real(s, addr)

        socket.socket.connect = connect
        try:
            c = TestClient(app)
            for r in list(app.router.routes):
                path, methods = getattr(r, "path", ""), getattr(r, "methods", None) or ()
                if "GET" in methods and path.startswith("/api/") and "{" not in path and path != "/api/capture/events":
                    self.assertLess(c.get(path).status_code, 501, path)
        finally:
            socket.socket.connect = real
        self.assertEqual(tried, [])

    def test_no_answer_carries_a_saved_key(self):
        from backend.settings import settings_service

        fake = "AIza" + "SyGUARDTEST0123456789abcdefghijklmn"
        old = settings_service.get().gemini_api_key
        settings_service.get().gemini_api_key = fake
        try:
            c = TestClient(app)
            for r in list(app.router.routes):
                path, methods = getattr(r, "path", ""), getattr(r, "methods", None) or ()
                if "GET" in methods and path.startswith("/api/") and "{" not in path and path != "/api/capture/events":
                    self.assertNotIn(fake.encode(), c.get(path).content, path)
        finally:
            settings_service.get().gemini_api_key = old


class OldBackup(unittest.TestCase):
    def test_a_malformed_book_changes_nothing(self):
        from backend import backup, user_data

        before = json.dumps(user_data.get_global(), sort_keys=True)
        with self.assertRaises(backup.BackupError):
            backup.import_backup({"format": backup.FORMAT, "version": 1, "books": {},
                                  "global": {"pronunciations": 5}} | {"books": {"x" * 32: 7, "y": []}} | {"version": "abc"})
        self.assertEqual(json.dumps(user_data.get_global(), sort_keys=True), before)

    def test_the_words_in_a_note_are_no_key(self):
        from backend import backup

        d = {"format": backup.FORMAT, "version": 1, "books": {"a" * 32: {"userdata": {"notes": [{"id": "1", "text": "where is gemini_api_key set?"}]}}}}
        self.assertTrue(backup.import_backup(d, dry_run=True)["dry_run"])
        d["preferences"] = {"gemini_api_key": "x"}
        with self.assertRaises(backup.BackupError):
            backup.validate(d)


if __name__ == "__main__":
    unittest.main()
