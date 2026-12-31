"""Global request guard (20 Dec): an identical Gemini request already in flight
is never sent twice; different requests are never merged; a failed first
request is not repeated by those who waited for it. Stand-in client: nothing is sent anywhere."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from backend import api_usage, gemini_limits as gl


class Client:
    def __init__(self, delay=0.3, fail=False):
        self.calls, self.delay, self.fail = [], delay, fail
        self.models = SimpleNamespace(generate_content=self._gen)

    def _gen(self, *, model, contents, config):
        self.calls.append(contents)
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("503")
        return SimpleNamespace(text=f"reply {len(self.calls)}", usage_metadata=None)


def part(data):
    return SimpleNamespace(inline_data=SimpleNamespace(data=data, mime_type="image/png"))


class SingleFlight(unittest.TestCase):
    def run_parallel(self, client, contents_list):
        out = [None] * len(contents_list)

        def go(k):
            try:
                out[k] = gl.generate_content(client, model="m", contents=contents_list[k]).text
            except Exception as e:  # noqa: BLE001
                out[k] = e

        ts = [threading.Thread(target=go, args=(k,)) for k in range(len(contents_list))]
        for t in ts:
            t.start()
            time.sleep(0.02)
        for t in ts:
            t.join()
        return out

    def test_identical_requests_at_once_are_sent_once(self):
        c = Client()
        out = self.run_parallel(c, [["describe", part(b"PIC")]] * 3)
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(out, ["reply 1"] * 3)

    def test_different_pictures_are_never_merged(self):
        c = Client()
        self.run_parallel(c, [["describe", part(b"PIC1")], ["describe", part(b"PIC2")]])
        self.assertEqual(len(c.calls), 2)

    def test_finished_replies_are_not_reused(self):
        c = Client(delay=0)
        gl.generate_content(c, model="m", contents="same")
        gl.generate_content(c, model="m", contents="same")
        self.assertEqual(len(c.calls), 2)  # a re-send after a failed check gets a fresh answer

    def test_a_failed_request_is_not_repeated_by_those_who_waited(self):
        # 22 Dec: each of them used to send its own request into the failure.
        c = Client(fail=True)
        out = self.run_parallel(c, ["same", "same"])
        self.assertEqual(len(c.calls), 1)
        self.assertTrue(all(isinstance(x, RuntimeError) for x in out))

    def test_unreadable_contents_are_sent_normally(self):
        c = Client(delay=0)
        gl.generate_content(c, model="m", contents=[object()])
        self.assertEqual(len(c.calls), 1)

    def test_shared_reply_counts_as_reuse_not_request(self):
        bumps = []
        with mock.patch.object(api_usage, "_bump", side_effect=lambda feat, **inc: bumps.append(inc)):
            t = api_usage.begin_attempt()
            api_usage.mark_shared()
            api_usage.end_attempt(t, ok=True)
            t = api_usage.begin_attempt()
            api_usage.end_attempt(t, ok=True)
        self.assertEqual(bumps[0].get("cache_hits"), 1)
        self.assertNotIn("requests", bumps[0])
        self.assertEqual(bumps[1]["requests"], 1)


if __name__ == "__main__":
    unittest.main()
