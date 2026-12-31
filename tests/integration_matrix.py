"""Which server addresses has a real browser reached, from the app's own pages? (30 Dec)

    set MV_NET_LOG=C:\\...\\net.jsonl     then run the browser suites (tests/e2e_run_all.py)
    python tests/integration_matrix.py C:\\...\\net.jsonl [matrix.md]

e2e/cdp.mjs notes every request that really left the browser, with the server's answer.
An answer made up inside the page never leaves it, so it does not count here, and
neither do requests a test sends by itself. Every address of the server must be reached
by a page with success, or stand in NOT_FROM_A_PAGE with the reason. Exit code 1 otherwise.
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import _testenv  # noqa: E402,F401  (never the real data folder)

from backend.main import app  # noqa: E402

OLD = "kept for older clients; no page of the app calls it (its answers: tests/test_every_address.py and its own backend tests)"
UNUSED = "a client function exists but no page calls it; the page uses another address for the same thing"
EXTENSION = "called by the browser extension's own process, not by a page (suites extension, extension_magic, extension_compat)"
DOWNLOAD = "a download: Chrome takes it over, so the page's network list never shows it; every_action checks that the file lands"
# Looked up one by one in frontend/src and extension/ (30 Dec). An address that gets a button must leave this list.
NOT_FROM_A_PAGE: dict[str, str] = {
    **dict.fromkeys((
        "GET /api/ai/error-help", "POST /api/content/clean", "GET /api/library/{manga_id}/ocr/engines", "GET /api/ocr/max-pages",
        "GET /api/library/{manga_id}/pages/{page_number}/clean", "POST /api/library/{manga_id}/pages/{page_number}/clean/override",
        "DELETE /api/library/{manga_id}/pages/{page_number}/clean/override", "GET /api/pdfs/{doc_id}", "GET /api/pdfs/{doc_id}/pages",
        "POST /api/pdfs/{doc_id}/pages/{page_number}/ocr", "GET /api/story-engine", "GET /api/story/styles",
        "GET /api/tts/providers/{provider_id}", "POST /api/tts/resolve", "GET /api/usage/attempts",
        "GET /api/magic/sessions/{sid}/prepare-pictures"), OLD),
    **dict.fromkeys((
        "POST /api/books/import", "GET /api/library/{manga_id}/chapters", "POST /api/ocr", "POST /api/pdfs/upload", "GET /api/pdfs/{doc_id}/file",
        "GET /api/pdfs/{doc_id}/pages/{page_number}/text", "POST /api/progress/{manga_id}", "GET /api/progress/{manga_id}",
        "GET /api/settings/{key}", "GET /api/story/ai/chapter-context/{manga_id}/{chapter_id}", "POST /api/story/ai/generate-segment",
        "GET /api/story/intel/{manga_id}/boundary", "GET /api/story/memory/{manga_id}", "POST /api/story/memory/{manga_id}/rebuild",
        "POST /api/story/narrate-text", "GET /api/story/session/{manga_id}/segments/{page_number}", "DELETE /api/trash",
        "GET /api/tts/mithi/install/status", "POST /api/tts/mithi/benchmark"), UNUSED),
    **dict.fromkeys(("POST /api/capture/chapter", "POST /api/capture/chapter/{sid}/missing", "POST /api/capture/hello",
                     "POST /api/capture/import", "POST /api/capture/text"), EXTENSION),
    **dict.fromkeys(("GET /api/backup/export", "GET /api/backup/full"), DOWNLOAD),
    "PUT /api/userdata/{manga_id}/character-voices": "no page offers this choice (off for every book); a saved choice, for example from a backup, is read and followed",
    "POST /api/backup/full/undo": "offered only after a restore and a new start; the whole way is tested on the server (tests/test_full_backup.py)",
}
UI, STARTUP, BACKGROUND, DEVICE, UNUSED_KIND = ("browser / button", "startup and health", "background", "extension or other device", "no caller in the app")
# What an address is for. Everything a page asks for because the user opened or pressed something is UI;
# "internal" and "test only" addresses do not exist: tests use the same addresses as the app.
KINDS: dict[str, str] = {
    **dict.fromkeys(("GET /api/health", "GET /api/lan/whoami", "GET /api/onboarding", "GET /api/system/capacity", "GET /api/ai/providers",
                     "GET /api/ai/status", "GET /api/tts/providers", "GET /api/tts/mithi/status"), STARTUP),
    **dict.fromkeys(("GET /api/capture/events", "POST /api/narration/event", "GET /api/narration/live", "GET /api/ai/gemini/quota-status",
                     "POST /api/ai/gemini/cancel-waiting", "GET /api/backup/full/status", "GET /api/library/{manga_id}/ocr/rerun",
                     "GET /api/library/import/progress/{import_id}", "GET /api/books/{book_id}/chapters/{index}/translate/arrived",
                     "GET /api/magic/sessions/{sid}/narration/text/arrived", "POST /api/magic/sessions/{sid}/prepare-pictures",
                     "PUT /api/magic/sessions/{sid}/progress", "PUT /api/books/{book_id}/progress", "POST /api/story/progress/{manga_id}",
                     "PUT /api/userdata/{manga_id}/position", "POST /api/userdata/{manga_id}/time", "POST /api/tts/mithi/warmup"), BACKGROUND),
    **dict.fromkeys(("POST /api/lan/pair",), DEVICE),
}


def kind(name: str) -> str:
    why = NOT_FROM_A_PAGE.get(name)
    if why == EXTENSION:
        return DEVICE
    if why in (OLD, UNUSED) or name == "PUT /api/userdata/{manga_id}/character-voices":
        return UNUSED_KIND
    return KINDS.get(name, UI)


def main() -> int:
    rows = [json.loads(x) for x in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if x.strip()]
    routes = [(m, r.path) for r in app.routes if getattr(r, "path", "").startswith("/api/") for m in sorted(r.methods or ()) if m not in ("HEAD", "OPTIONS")]
    rx = [(m, p, re.compile("^" + "".join(f"(?:{'.+' if ':path' in part else '[^/]+'})" if part.startswith("{") else re.escape(part) for part in re.split(r"(\{[^}]+\})", p)) + "$")) for m, p in routes]
    good, other, where, suites, unknown = defaultdict(int), defaultdict(lambda: defaultdict(int)), defaultdict(set), defaultdict(set), defaultdict(int)
    for x in rows:
        hit = next(((m, p) for m, p, r in sorted(rx, key=lambda a: a[1].count("{")) if m == x["method"] and r.match(x["path"])), None)
        if hit is None:
            if x["method"] != "OPTIONS":
                unknown[f"{x['method']} {x['path']} from {x['from']}"] += 1
            continue
        where[hit].add("/" + x["from"].split("/")[1])
        suites[hit].add(x["suite"])
        if 200 <= (x.get("status") or 0) < 400:
            good[hit] += 1
        else:
            other[hit][str(x.get("status") or "cancelled")] += 1
    lines, missing = ["| Address | Kind | From page | Answered | Refused / cancelled | Browser suites |", "|---|---|---|---|---|---|"], []
    for key in sorted(set(routes), key=lambda a: a[1]):
        name = f"{key[0]} {key[1]}"
        if good[key]:
            lines.append(f"| `{name}` | {kind(name)} | {' '.join(sorted(where[key]))} | {good[key]} | {', '.join(f'{k}: {v}' for k, v in other[key].items()) or '-'} | {', '.join(sorted(suites[key]))} |")
        elif name in NOT_FROM_A_PAGE:
            lines.append(f"| `{name}` | {kind(name)} | - | not from a page | - | {NOT_FROM_A_PAGE[name]} |")
        else:
            missing.append(name + (f"   (only {dict(other[key])})" if other[key] else ""))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(rows)} real browser requests; {sum(1 for k in set(routes) if good[k])} of {len(set(routes))} addresses answered a page; {len(NOT_FROM_A_PAGE)} are not for pages")
    count: dict[str, int] = defaultdict(int)
    for m, path in set(routes):
        count[kind(f"{m} {path}")] += 1
    print("by kind:", ", ".join(f"{k} {n}" for k, n in sorted(count.items(), key=lambda a: -a[1])), "| internal 0, test only 0")
    for x in [x for x in KINDS if x not in {f"{m} {path}" for m, path in routes}]:
        print("KIND FOR AN ADDRESS THAT DOES NOT EXIST:", x)
        missing.append(x)
    # Third argument: what the backend tests got from the server, one [method, address, status, count] per line.
    if len(sys.argv) > 3:
        tested = {f"{m} {path}" for m, path, status, _ in map(json.loads, Path(sys.argv[3]).read_text(encoding="utf-8").splitlines()) if status < 400}
        for x in [x for x in NOT_FROM_A_PAGE if x not in tested]:
            print("NO SUCCESSFUL ANSWER IN THE BACKEND TESTS:", x)
            missing.append(x)
    for x in sorted(unknown):
        print("NO SUCH ADDRESS:", x, unknown[x])
    for x in missing:
        print("NOT REACHED BY A PAGE:", x)
    wrong = [x for x in NOT_FROM_A_PAGE if x not in {f"{m} {p}" for m, p in routes} or good[tuple(x.split(" ", 1))]]
    for x in wrong:
        print("WRONGLY LISTED AS NOT FROM A PAGE:", x)
    return 1 if missing or unknown or wrong else 0


if __name__ == "__main__":
    sys.exit(main())
