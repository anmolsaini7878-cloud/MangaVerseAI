"""The narration release gate (25 Dec): one command, one table.

    python tests/release_gate.py            backend + shared engine (about 3 minutes)
    python tests/release_gate.py --browser  the same, then the four readers in a real browser (about 45 minutes)

Nothing here calls Gemini. A pass belongs to the code it was made with: the program's
fingerprint is taken before and after, and a run during which it changed is NOT PASSED
(30 Dec: results had been counted from before the last repair). Browser parts run one after another: two at once ran
this 16 GB computer out of memory (24 Dec).
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = {
    "A real saved answers": ["test_release_gate", "test_round32", "test_visual_claims", "test_narration_checks", "test_lettering"],
    "All features, Google's own endings": ["test_gemini_wire"],
    "Every address of the server": ["test_every_address"],
    "B failures": ["test_gemini_outage", "test_gemini_gate", "test_gemini_limits", "test_request_ownership", "test_stop_session", "test_request_protection", "test_four_requests",
                   "test_waited_page_first", "test_active_warnings"],
    "C groups, order, cache": ["test_preparation", "test_magic_groups", "test_narration_order", "test_store_collisions", "test_gemini_single_flight"],
    "D voice (backend)": ["test_mithi_service", "test_pronunciation_context", "test_pronunciation_loanword_r", "test_speech_names"],
    "F languages": ["test_korean_narration", "test_narration_source_language", "test_ocr_languages", "test_book_language", "test_book_translation"],
}
FRONTEND = "src/lib/*.test.ts src/narration/*.test.ts src/services/*.test.ts"
BROWSER = {"All AI features, only Google a stand-in": "wire", "Every other button, on the real server": "every_action", "C+D+E AI readers, long chapters, ready audio": "aistory", "E pages, books, paste, magic": "story,reader,books,paste,magic", "D real Mithi voice": "hindi10"}


def fingerprint() -> str:
    """Of everything that runs: backend, frontend and extension sources, and the tests themselves."""
    h = hashlib.sha256()
    for top, kinds in (("backend", (".py",)), ("frontend/src", (".ts", ".tsx", ".css")), ("extension", (".js", ".json", ".html")), ("tests", (".py",)), ("frontend/e2e", (".mjs",))):
        for p in sorted((ROOT / top).rglob("*")):
            if p.suffix in kinds and "__pycache__" not in p.parts:
                h.update(p.relative_to(ROOT).as_posix().encode() + b"\0" + p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


def run(name: str, cmd: list[str], cwd: Path, limit: int) -> bool:
    t = time.time()
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=limit)
        out, code = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        out, code = f"no end after {limit} s\n{e.stdout or ''}", 1
    count = re.findall(r"^Ran (\d+) tests|^ℹ pass (\d+)", out, re.M)
    skipped = re.findall(r"skipped=(\d+)", out)
    n = sum(int(a or b) for a, b in count) if count else len(re.findall(r"^PASS ", out, re.M))
    print(f"{'PASS' if code == 0 else 'FAIL'}  {name:<48} {n:>5} checks  {('skipped ' + skipped[0]) if skipped else '':<12} {time.time() - t:6.0f} s", flush=True)
    if code:
        print("\n".join(x for x in out.splitlines() if re.match(r"(?:FAIL|ERROR)\b|✖|AssertionError", x.strip()))[:3000], flush=True)
    return code == 0


def main() -> int:
    code = fingerprint()
    print(f"Code under test: {code}", flush=True)
    ok = [run(k, [sys.executable, "-m", "unittest", *(f"tests.{m}" for m in v)], ROOT, 600) for k, v in PARTS.items()]
    files = [str(p.relative_to(ROOT / "frontend")) for g in FRONTEND.split() for p in sorted((ROOT / "frontend").glob(g))]
    ok.append(run("B+C+D+F shared engine (frontend)", ["node", "--no-warnings", "--test", *files], ROOT / "frontend", 300))
    if "--browser" in sys.argv:
        ok += [run(k, [sys.executable, "tests/e2e_run_all.py", "--only", v], ROOT, 2700) for k, v in BROWSER.items()]
    same = fingerprint() == code
    if not same:
        print("The code changed during this run: its results belong to no version. Run it again.")
    print(f"ALL PASSED for {code}" if all(ok) and same else "NOT PASSED")
    return 0 if all(ok) and same else 1


if __name__ == "__main__":
    sys.exit(main())
