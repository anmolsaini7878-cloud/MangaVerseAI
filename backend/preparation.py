"""One way of preparing pictures for narration, for every reader (24 Dec).

Magic Copy-Paste (a chapter's pictures) and the Manga Reader (a book's pages)
hand over consecutive pictures; this module
- decides how many go into one request (at most story_service.GROUP_MAX, fewer
  when they hold much text or when recent answers for this book were not
  complete);
- looks at the pictures locally first (lettering_check): bubbles cut in two by
  the end of a picture are handed to Gemini whole;
- gives every picture back the moment its own part has arrived and passed the
  checks, while the rest of the same answer is still arriving;
- keeps what arrived whole when the request breaks off;
- compares each part with the picture itself. A part that lacks words the
  picture clearly shows is NOT handed out: all such pictures of the request are
  asked for once more, together, with the doubtful place enlarged. The more
  complete answer is used. When there is no second answer, the first one is
  used with a visible warning, so a doubt never ends the story.

Books are text and keep their own batches (book_translation), which follow the
same rules: parts that arrived whole survive, only the rest is asked for again.
"""
from __future__ import annotations

import contextvars
import io
import logging
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from . import lettering_check

_log = logging.getLogger("mangaverse.preparation")

MIN_GROUP = 3
# The real 8-picture test held 284 letters of recognised text (292 of dialogue).
# Full manga pages often hold more than that each, and groups of them were never
# tried with Gemini: a request stays in the region of what was.
TEXT_BUDGET = 450
LATIN = {"eng", "spa", "fra", "deu", "ita", "por"}  # languages the second reading is used for


@dataclass
class Unit:
    """One picture. ``open``: the picture itself (PIL); ``save``: keeps a good
    result; ``free``: called exactly once, when nobody works on it any more."""

    id: str
    number: int
    image: tuple[bytes, str]
    ocr_text: str
    open: Callable[[], Any]
    save: Callable[[dict[str, Any]], Any]
    free: Callable[[], None] = lambda: None
    scope_note: str = ""
    mark: str = ""  # identifies the picture's content (scan cache)
    places: list[dict[str, Any]] = field(default_factory=list, repr=False)  # recognised lettering: box, text, kind
    ordered: bool = False  # its text stands in a trustworthy reading order (a library page knows that itself)
    _freed: bool = field(default=False, repr=False)

    def let_go(self) -> None:
        if not self._freed:
            self._freed = True
            self.free()


# ------------------------------------------------------------- group size
# Real answers of 24 Dec for the same pictures 21-23: 91 words of description in
# a request of 3 pictures, 37 and 30 in requests of 8 - the dialogue was whole,
# but looks and actions were gone. So a book starts with START_GROUP pictures
# and goes on to more only while its answers keep describing what is seen.
START_GROUP = 4
THIN_WORDS = 17.0   # words of description per picture, average of one answer (saved chapter: 19.5 or more)
_sizes: OrderedDict[str, tuple[int, int]] = OrderedDict()  # book -> (size, good groups in a row)
_most: dict[str, int] = {}  # book -> the largest group that was not thin
# book -> (smallest group that got no answer, how often). Twice, while Gemini is
# slow: groups stay below that size, or every second request would be lost.
_too_slow: dict[str, tuple[int, int]] = {}
_sizes_lock = threading.Lock()


def group_size(book: str, wanted: int) -> int:
    from . import story_service as ss

    with _sizes_lock:
        size = _sizes.get(book, (START_GROUP, 0))[0]
    return max(1, min(int(wanted or 1), size, ss.GROUP_MAX))


def described(res: dict[str, Any]) -> float:
    """Words of a narration that are not somebody's spoken line."""
    text = str(res.get("narration") or "")
    for p in res.get("script") or []:
        if isinstance(p, dict) and p.get("speaker"):
            text = text.replace(str(p.get("text") or "\0"), " ", 1)
    dense = sum("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" for ch in text)
    if dense > 0.3 * max(1, len(lettering_check.key(text))):
        return dense / 2.0  # Japanese and Chinese are written without spaces
    return float(sum(1 for w in text.split() if lettering_check.key(w)))


def note_quality(book: str, sent: int, doubtful: int, words: float | None = None) -> None:
    """After an answer for ``sent`` pictures. Two or more incomplete parts, or
    descriptions that got short (``words`` per picture): smaller groups for this
    book. Two good answers in a row: larger ones, but never again a size whose
    descriptions were thin."""
    from . import gemini_health, story_service as ss

    with _sizes_lock:
        size, good = _sizes.get(book, (START_GROUP, 0))
        thin = words is not None and words < THIN_WORDS
        if thin and sent > MIN_GROUP:
            _most[book] = max(MIN_GROUP, sent // 2)
            while len(_most) > 200:
                _most.pop(next(iter(_most)))
        most = min(ss.GROUP_MAX, _most.get(book, ss.GROUP_MAX))
        if book in _too_slow:
            if not gemini_health.slow():
                del _too_slow[book]
            elif _too_slow[book][1] >= 2:
                most = min(most, max(1, _too_slow[book][0] // 2))
        if (doubtful >= 2 or thin) and sent > MIN_GROUP:
            size, good = max(MIN_GROUP, sent // 2), 0
        elif doubtful == 0 and not thin and size < most and sent >= min(size, MIN_GROUP):
            good += 1
            if good >= 2:
                size, good = min(most, size * 2), 0
        size = min(size, most)
        _sizes[book] = (size, good)
        _sizes.move_to_end(book)
        while len(_sizes) > 200:
            _sizes.popitem(last=False)


# Errors about the content of a picture, not about the service.
_ABOUT_ONE = ("content_blocked", "reply_cut_short")


def note_refused(book: str, sent: int) -> None:
    """A group was refused as a whole: half as many together from here on,
    down to one by one, so the picture it is about is soon the only one left."""
    with _sizes_lock:
        _sizes[book] = (max(1, sent // 2), 0)
        _sizes.move_to_end(book)


def note_no_answer(book: str, sent: int) -> None:
    """Gemini did not finish a group in time: the next try is a smaller request
    than the one that just failed, and the size comes back only if it works."""
    with _sizes_lock:
        size, times = _too_slow.get(book, (sent, 0))
        _too_slow[book] = (min(size, sent), times + 1)
        while len(_too_slow) > 200:
            _too_slow.pop(next(iter(_too_slow)))
    note_refused(book, sent)


def fits(texts: list[str], least: int = 1, each: int = 0) -> int:
    """How many of these pictures (their recognised text, in order) go together;
    ``least``: a number that is known to work whatever they hold; ``each``: a
    full page counts at least this much, also when its text was not recognised."""
    total, n = 0, 0
    for t in texts:
        total += max(each, len(lettering_check.key(t)))
        if n >= least and total > TEXT_BUDGET:
            break
        n += 1
    return n


# ------------------------------------------------------------- local look
# (picture, language) -> [(the pictures after it that were given, how many of them it runs on into, the look)]
_scans: OrderedDict[tuple[str, str], list[tuple[tuple[str, ...], int, dict[str, Any]]]] = OrderedDict()
_scans_lock = threading.Lock()
_scan_locks: dict[tuple[str, str], threading.Lock] = {}


SPAN = 3  # a bubble is followed over at most this many pictures after its first


def _scan(this: tuple[str, Callable[[], Any]], following: list[tuple[str, Callable[[], Any]]],
          lang: str) -> dict[str, Any] | None:
    """The local look at one picture, done once: a look on its way is joined."""
    key, marks = (this[0], lang), tuple(f[0] for f in following)
    with _scans_lock:
        lock = _scan_locks.setdefault(key, threading.Lock())
    with lock:
        with _scans_lock:
            out = _known_look(key, marks)
        if out is not None:
            return out
        try:
            out = lettering_check.scan(this[1](), [f[1]() for f in following], lang,
                                       read=lang.split("+")[0] in LATIN)
        except Exception:  # noqa: BLE001 - the look is a check on top; narration never depends on it
            _log.warning("the local look at a picture failed; it is narrated without it", exc_info=True)
            return None
        with _scans_lock:
            _scans[key] = [*_scans.get(key, [])[-3:], (marks, int(out.get("chain", len(marks))), out)]
            _scans.move_to_end(key)
            while len(_scans) > 300:
                _scan_locks.pop(_scans.popitem(last=False)[0], None)
        return out


def _speakers(u: Unit) -> dict[str, Any] | None:
    """The picture's bubbles with what their tails lead to (speaker_sheet.py)."""
    from . import speaker_sheet

    return speaker_sheet.of_page(u.open, u.places)


def _known_look(key: tuple[str, str], marks: tuple[str, ...]) -> dict[str, Any] | None:
    """A look made with other pictures after it is the same one when the
    picture runs on into the same of them: it was made ahead with the next
    three, and the request may hold fewer (the last pictures of a group)."""
    for had, chain, out in _scans.get(key, ()):
        if marks == had or (chain < len(had) and (marks[:chain + 1] == had[:chain + 1] or marks == had[:chain])):
            _scans.move_to_end(key)
            return out
    return None


# The look takes 1.3-2.2 s for 4 pictures and up to 6.8 s for 8 (measured
# 25 Dec), and it was done after Play and again before every request. It needs
# neither Gemini nor the listener, so it is made ahead for the next pictures
# while the reader looks at the page or listens: one picture at a time, and
# never while a request is being got ready.
LOOK_AHEAD = 16
_looks_lock = threading.Lock()
_looks: dict[str, Any] = {"owner": "", "todo": [], "thread": None}


def look_ahead(owner: str, items: list[tuple[tuple[str, Callable[[], Any]], list[tuple[str, Callable[[], Any]]], str]]) -> None:
    """``items``: (picture, the pictures after it, language), in reading order.
    A new list replaces the old one; an empty list ends ``owner``'s."""
    with _looks_lock:
        if not items and _looks["owner"] != owner:
            return
        _looks["owner"], _looks["todo"] = owner, list(items[:LOOK_AHEAD])
        if items and (_looks["thread"] is None or not _looks["thread"].is_alive()):
            _looks["thread"] = threading.Thread(target=_look_worker, name="look-ahead", daemon=True)
            _looks["thread"].start()


def requests_first(seconds: float = 5.0) -> None:
    """Background work waits here: a request being got ready has the processor first."""
    with _lanes_change:
        _lanes_change.wait_for(lambda: all(x["asked"] for lanes in _lanes.values() for x in lanes), timeout=seconds)


def _look_worker() -> None:
    while True:
        requests_first()
        with _looks_lock:
            if not _looks["todo"]:
                _looks["thread"] = None
                return
            this, following, lang = _looks["todo"].pop(0)
        _scan(this, following[:SPAN], lang)


def _crop(unit: Unit, following: list[tuple[str, Callable[[], Any]]], boxes: list[list[int]], enlarge: bool) -> tuple[bytes, str]:
    """The place of ``boxes`` (lettering_check scale), cut edge joined."""
    im = unit.open().convert("RGB")
    k = im.width / lettering_check.WORK_W
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    m = 60
    box = [max(0, round((x0 - m) * k)), max(0, round((y0 - m) * k)), min(im.width, round((x1 + m) * k)), round((y1 + m) * k)]
    if box[3] > im.height and following:
        im = lettering_check.under(im, [f[1]() for f in following], box[3] - im.height)
    im = im.crop((box[0], box[1], box[2], min(im.height, box[3])))
    if enlarge and im.width < 700:
        f = min(3.0, 700 / im.width)
        im = im.resize((round(im.width * f), round(im.height * f)))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue(), "image/jpeg"


def _lines(res: dict[str, Any] | None) -> list[str]:
    if not res or "error" in res:
        return []
    return [str(x.get("text") or "") for x in (res.get("dialogue") or []) if isinstance(x, dict)]


_QUOTES = ("\"", "\u201c", "\u201d", "\u2018", "\u2019", "'", "\u300c", "\u300d")
_TWICE = "May be heard twice: the end of a line cut between two pictures"


def without_lines(res: dict[str, Any], which: list[int]) -> dict[str, Any]:
    """``res`` without these dialogue lines. A line is taken out only where its
    own spoken part is found word for word; otherwise it stays and is marked.
    Nothing is rewritten and nothing is added."""
    out = {**res, "dialogue": list(res.get("dialogue") or []), "script": [dict(p) for p in res.get("script") or []],
           "sequence": list(res.get("sequence") or [])}
    narration = str(res.get("narration") or "")
    for i in sorted(which, reverse=True):
        line = out["dialogue"][i]
        says = {str(line.get(k) or "").strip() for k in ("translation", "text")} - {""}
        at = next((k for k, p in enumerate(out["script"]) if str(p.get("text") or "").strip() in says), None)
        said = str(out["script"][at]["text"]).strip() if at is not None else next((x for x in says if x in narration), "")
        pos = narration.find(said) if said else -1
        if pos < 0 or (out["script"] and at is None):
            out["uncertain"] = [f"{_TWICE} (\"{str(line.get('text') or '')[:60]}\")", *(out.get("uncertain") or [])]
            continue
        a, z = pos, pos + len(said)
        opened, closed = a > 0 and narration[a - 1] in _QUOTES, z < len(narration) and narration[z] in _QUOTES
        if opened == closed:  # else: other lines stand in the same quotation marks, which then stay
            a, z = a - opened, z + closed
        head, tail = narration[:a].rstrip(), narration[z:].lstrip()
        if opened and not closed:
            head, tail = head[:-1].rstrip(), head[-1] + tail
        stop = "\u0964" if any("\u0900" <= ch <= "\u097f" for ch in head[-12:]) else "."
        if head.endswith((",", ":")) and tail[:1] not in _QUOTES:  # "he shouts," without what he shouts
            head = head[:-1] + stop
        narration = f"{head} {tail}".strip()
        if at is not None:
            del out["script"][at]
            after_it = out["script"][at] if at < len(out["script"]) else {}
            if (at and str(out["script"][at - 1].get("text") or "").rstrip().endswith((",", ":"))
                    and not out["script"][at - 1].get("speaker") and not after_it.get("speaker")):
                out["script"][at - 1]["text"] = str(out["script"][at - 1]["text"]).rstrip()[:-1] + stop
        del out["dialogue"][i]
        out["sequence"] = [q for q in out["sequence"] if not (isinstance(q, dict) and str(q.get("text") or "") == str(line.get("text") or ""))]
    out["narration"] = narration
    return out


# ------------------------------------------------------------- two requests side by side
# Real answers of 24 Dec: 8 pictures took 71-77 s and were heard in 73-80 s. One
# request after the other can then never build a store, whatever the app does
# better. So while too little speech is ready and Gemini works, the NEXT group is
# asked for beside the running one. It costs no request more (every picture is
# still asked for once), only earlier. Rules, the same for every reader:
#  - never more than LANES at once for one book, and none while Gemini fails;
#    a THIRD only when Gemini has been silent for 45 s and next to nothing can
#    be heard (25 Dec, measured in real time: 8 pictures are heard in 62 s; with
#    answers after 70 s the listener then waited 5.5 s, with 85 s about 20 s);
#  - which pictures the running request takes along is settled before the next
#    group is chosen, so no picture is in both and none is left between them;
#  - a bubble cut between the two groups belongs to the earlier one, as always;
#  - the later group is told the recognised text of the pictures it cannot have
#    a summary of yet, so the story goes on.
LANES = 2
_lanes: dict[str, list[dict[str, Any]]] = {}
_lanes_change = threading.Condition()


class Lane:
    """One running preparation of ``book`` (book + language + style)."""

    def __init__(self, book: str) -> None:
        self.book, self.me = book, {"planned": False, "asked": False}
        self.held = False  # the rest of its answer is still arriving: it ends with that

    def __enter__(self) -> "Lane":
        with _lanes_change:
            _lanes.setdefault(self.book, []).append(self.me)
        return self

    def planned(self) -> None:
        """The pictures of this request are fixed (and marked as taken)."""
        with _lanes_change:
            self.me["planned"] = True
            _lanes_change.notify_all()

    def wait_turn(self, seconds: float = 20.0) -> None:
        """The group beside a running request never goes first (25 Dec: getting
        the first pictures ready took longer than the later ones, so pages 5-6
        were asked for before pages 1-4 the listener was waiting for). Called by
        gemini_limits right before the queue; nothing is held meanwhile."""
        from . import gemini_limits

        if not gemini_limits.BESIDE.get():
            return

        def before_me() -> list[dict[str, Any]]:
            lanes = _lanes.get(self.book, [])
            at = next((i for i, x in enumerate(lanes) if x is self.me), 0)
            return lanes[:at]
        with _lanes_change:
            _lanes_change.wait_for(lambda: all(x["asked"] for x in before_me()), timeout=seconds)

    def asked(self) -> None:
        """Its request has left the queue (called by gemini_limits)."""
        with _lanes_change:
            self.me["asked"] = True
            _lanes_change.notify_all()

    def __exit__(self, *_exc: Any) -> None:
        if not self.held:
            self.end()

    def end(self) -> None:
        with _lanes_change:
            rest = [x for x in _lanes.get(self.book, []) if x is not self.me]
            if rest:
                _lanes[self.book] = rest
            else:
                _lanes.pop(self.book, None)
            _lanes_change.notify_all()


def wait_until_planned(book: str, seconds: float = 20.0) -> None:
    """Read-ahead waits here, holding nothing, until the requests already running
    for ``book`` have taken their pictures (25 Dec: it asked for picture 2 a few
    ms before the listener's request took it along; that one then went out with
    one picture: 13 requests instead of 11, and 24-28 s of silence at picture 6)."""
    with _lanes_change:
        _lanes_change.wait_for(lambda: all(x["planned"] for x in _lanes.get(book, [])), timeout=seconds)


def beside(book: str, seconds: float = 20.0, third: bool = False) -> bool:
    """May another group be asked for beside what runs for ``book``? Waits until
    the pictures of the running request are settled. ``third``: Gemini is slow."""
    from . import gemini_health, gemini_limits

    if gemini_health.failures(True) > 0 or gemini_limits.slots(True) < gemini_limits.SLOTS_NORMAL:
        return False
    with _lanes_change:
        if not _lanes_change.wait_for(lambda: all(x["planned"] for x in _lanes.get(book, [])), timeout=seconds):
            return False
        return 0 < len(_lanes.get(book, [])) < LANES + third


def being_told(texts: list[tuple[int, str]]) -> str:
    """For the story so far: pictures whose narration is still on its way."""
    rows = [f"[picture {n}, being narrated at this moment, not summarised yet; its recognised text, may be wrong: "
            f"{' '.join(t.split())[:200] or '(none)'}]" for n, t in texts[-8:]]
    return " ".join(rows)


# ------------------------------------------------------------- one request
_running: list[threading.Thread] = []
_running_lock = threading.Lock()


def wait_idle(seconds: float = 30.0) -> None:
    """Until the parts that arrive after the first one are saved too (tests)."""
    with _running_lock:
        now = list(_running)
    for t in now:
        t.join(seconds)


def prepare(units: list[Unit], *, book: str, narrate: Callable[..., dict[str, Any]], ocr_lang: str,
            before: tuple[str, Callable[[], Any]] | None = None, after: tuple[str, Callable[[], Any]] | None = None,
            lane: Lane | None = None) -> dict[str, Any]:
    """Prepare ``units`` with one request; returns the FIRST one's result as soon
    as it is there. The others are saved (and freed) as they arrive.

    ``before``: the picture just before them, only when a bubble cut at its end
    was already told whole with it. ``after``: the picture that follows them,
    only when it is not narrated yet (it would tell its half itself).
    ``narrate(pictures, on_picture=...)``: story_service's group narrator."""
    job = _Job(units, book, narrate, ocr_lang, before, after, lane)
    # The context (whose request this is, how urgent) goes along.
    ctx = contextvars.copy_context()

    def work() -> None:
        try:
            job.run()
        finally:
            if lane is not None:
                lane.end()

    t = threading.Thread(target=ctx.run, args=(work,), name="prepare-pictures", daemon=True)
    if lane is not None:
        lane.held = True
    with _running_lock:
        _running[:] = [x for x in _running if x.is_alive()] + [t]
        t.start()
    job.first.wait()
    return job.answer or {"error": "gemini_call_failed", "detail": "The preparation ended without a result."}


class _Job:
    def __init__(self, units: list[Unit], book: str, narrate: Any, ocr_lang: str, before: Any, after: Any,
                 lane: Lane | None = None) -> None:
        self.lane = lane
        self.units, self.book, self.narrate, self.lang = units, book, narrate, ocr_lang
        self.before, self.after = before, after
        self.first = threading.Event()
        self.answer: dict[str, Any] | None = None
        self.results: dict[int, dict[str, Any]] = {}
        self.settled: set[int] = set()
        self.doubtful: dict[int, dict[str, Any]] = {}
        self.waiting: set[int] = set()  # good, but a cut line of the picture before is still in doubt
        self.scans: list[dict[str, Any] | None] = [None] * len(units)
        self.speakers: list[dict[str, Any] | None] = [None] * len(units)
        self.before_scan: dict[str, Any] | None = None

    # -- the end of one picture
    def give(self, i: int, res: dict[str, Any]) -> None:
        if i in self.settled:
            return
        self.settled.add(i)
        try:
            if "error" not in res:
                self.units[i].save(res)
        except Exception as e:  # noqa: BLE001 - one file that cannot be written must not lose the others
            _log.exception("a prepared picture could not be saved")
            res = {"error": "store_busy", "detail": f"The narration could not be saved ({type(e).__name__})."}
        if i == 0:
            self.answer = res
            self.first.set()
        self.units[i].let_go()

    def run(self) -> None:
        try:
            if self.lane is not None:
                from . import gemini_limits

                gemini_limits.TURN.set(self.lane)  # (this thread's own context)
            self.look()
            self.ask()
            if self.doubtful:
                self.ask_again()
            self.release()
        except Exception as e:  # noqa: BLE001 - whoever waits must always get an answer
            _log.exception("preparing pictures failed")
            for i, res in list(self.doubtful.items()):
                self.give(i, self.flagged(i, res))
            for i in sorted(self.waiting):
                self.give(i, self.marked(i, self.results[i]))
            self.give(0, {"error": "gemini_call_failed", "detail": f"{type(e).__name__}: {str(e)[:200]}"})
        finally:
            for u in self.units:
                u.let_go()
            self.first.set()

    # -- before the request
    def following(self, i: int) -> list[tuple[str, Callable[[], Any]]]:
        return [*((u.mark, u.open) for u in self.units[i + 1:]), *([self.after] if self.after else [])][:SPAN]

    def look(self) -> None:
        n = len(self.units)
        with ThreadPoolExecutor(max_workers=3) as ex:
            jobs = [ex.submit(_scan, (u.mark, u.open), self.following(i), self.lang) for i, u in enumerate(self.units)]
            if self.before is not None:
                jobs.append(ex.submit(_scan, self.before, [(u.mark, u.open) for u in self.units[:SPAN]], self.lang))
            tails = [ex.submit(_speakers, u) for u in self.units]
            done = [j.result() for j in jobs]
            self.speakers = [j.result() for j in tails]
        self.scans = done[:n]
        self.before_scan = done[n] if self.before is not None else None

    def picture(self, i: int) -> dict[str, Any]:
        u, s = self.units[i], self.scans[i]
        out: dict[str, Any] = {"number": u.number, "image": u.image, "ocr_text": u.ocr_text, "scope_note": u.scope_note}
        if self.speakers[i]:
            out["speakers"] = self.speakers[i]
        if u.ordered:
            out["ordered"] = True
        cut = [b["box"] for b in (s or {}).get("blocks") or [] if b["split"]]
        nxt = self.following(i)
        if cut and nxt:
            out["cut_after"] = _crop(u, nxt, cut, enlarge=False)
        if self.told_before(i):
            out["cut_before"] = True
        if s:
            # Words the page's own OCR does not have (it had missed the "YOU").
            new = [w for ws in lettering_check.missing_from(lettering_check.judged(self.scans, i, self.before_scan),
                                                            [u.ocr_text]) for w in ws]
            if new:
                out["second_reading"] = new
        return out

    def told_before(self, i: int) -> bool:
        return lettering_check.own_part(self.scans, i, self.before_scan) > 0

    # -- the request and its parts
    def ask(self) -> None:
        def arrived(i: int, res: dict[str, Any]) -> None:
            self.results[i] = res
            # (a part that never came is dealt with at the end)
            if i - 1 in self.results and not self.decided(i - 1):
                self.judge(i - 1, final=True)
            self.judge(i, final=i == len(self.units) - 1)

        res = self.narrate([self.picture(i) for i in range(len(self.units))], on_picture=arrived)
        if res.get("error") in _ABOUT_ONE and not self.results and len(self.units) > 1:
            # Refused as a whole: that says nothing about WHICH picture it was.
            # Only the picture someone waits for is asked again, alone; the
            # others are free and go into a smaller group next time.
            note_refused(self.book, len(self.units))
            for u in self.units[1:]:
                u.let_go()
            following = self.following(0)
            self.after, self.units, self.scans = following[0] if following else None, self.units[:1], self.scans[:1]
            res = self.narrate([self.picture(0)], on_picture=arrived)
        if (res.get("cause") or res.get("error")) == "timeout" and not self.results and not res.get("not_sent"):
            note_no_answer(self.book, len(self.units))
        parts = res.get("pictures") or [res] * len(self.units)
        for i, part in enumerate(parts):
            self.results.setdefault(i, part)
        for i in range(len(self.units)):
            if not self.decided(i):
                self.judge(i, final=True)
        if "error" not in res:
            good = [described(r) for r in self.results.values() if "error" not in r]
            note_quality(self.book, len(self.units), len(self.doubtful),
                         sum(good) / len(good) if len(good) >= MIN_GROUP else None)

    def decided(self, i: int) -> bool:
        return i in self.settled or i in self.doubtful or i in self.waiting

    def lacks(self, i: int, instead: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        lines = [_lines(self.results.get(k)) for k in range(len(self.units))]
        if instead is not None:
            lines[i] = _lines(instead)
        found = lettering_check.check_reply(self.scans, lines, self.before_scan)[i]
        return found["lost"] + found["moved"]

    def judge(self, i: int, final: bool) -> None:
        res = self.results[i]
        if "error" in res:
            self.give(i, res)
            return
        lack = self.lacks(i)
        if not lack:
            if self.told_before(i) and (i - 1 in self.doubtful or i - 1 in self.waiting):
                # Which half of the cut line this picture may tell is not known
                # before the picture it begins in is settled.
                self.waiting.add(i)
                return
            self.give(i, self.marked(i, res))
        elif final:  # else: the next picture's part may hold the rest of a cut line
            self.doubtful[i] = res

    def release(self) -> None:
        for i in sorted(self.waiting):
            self.give(i, self.marked(i, self.results[i]))
        self.waiting.clear()

    def told(self, i: int) -> list[str]:
        """The lines told with the picture(s) before ``i``, for a bubble that is cut there."""
        if i:
            return [t for k in range(max(0, i - SPAN), i) for t in _lines(self.results.get(k))]
        return [" ".join(w for w, _c in b["words"]) for b in (self.before_scan or {}).get("blocks") or [] if b["split"]]

    def marked(self, i: int, res: dict[str, Any]) -> dict[str, Any]:
        """The last step for a good part: a cut line is told ONCE, where it
        begins. Its second half is taken out here when Gemini gave it again."""
        if "error" in res:
            return res
        if self.told_before(i):
            s = self.scans[i]
            own = lettering_check.judged(self.scans, i, self.before_scan) if s and self.lang.split("+")[0] in LATIN else None
            again = lettering_check.told_again(self.told(i), [x for x in res.get("dialogue") or [] if isinstance(x, dict)], own)
            if again:
                res = without_lines(res, again)
            if i == 0:  # the picture before must still hand its cut line over whole if it is asked for later
                res = {**res, "begun_before": True}
        blocks = [b for b in (self.scans[i] or {}).get("blocks") or [] if b["split"]]
        if not blocks or not self.following(i):
            return res
        # Only a line that was really told whole here is left out of the next picture.
        whole = not any(lettering_check.missing_from(blocks, _lines(res)))
        return {**res, "cut_after": True} if whole else res

    def flagged(self, i: int, res: dict[str, Any]) -> dict[str, Any]:
        words = [w for x in self.lacks(i, res) for w in x["words"]]
        if not words:
            return self.marked(i, res)
        note = ("May be incomplete: this computer read words in the picture that the narration does not have: "
                + ", ".join(words[:12]).upper())
        return self.marked(i, {**res, "missing_lettering": words, "uncertain": [note, *(res.get("uncertain") or [])]})

    # -- the one second look
    def ask_again(self) -> None:
        from . import gemini_limits

        which = sorted(self.doubtful)
        if len(which) > 2 and len(which) > len(self.units) / 2:
            # Most of them: rather a kind of page this check does not suit than
            # forgotten lines. No second request; the doubt is shown.
            for i in which:
                self.give(i, self.flagged(i, self.doubtful[i]))
            return
        if self.first.is_set():
            gemini_limits.set_priority("ahead")  # nobody waits for these at this moment
        gemini_limits.ONE_TRY.set(True)  # (this thread's own context)
        pictures = []
        for i in which:
            lack = self.lacks(i)
            nxt = self.following(i)
            pictures.append({**self.picture(i), "reread": {
                "words": [w.upper() for x in lack for w in x["words"]],
                "image": _crop(self.units[i], nxt, [x["box"] for x in lack], enlarge=True)}})
        _log.info("asking once more for %d of %d pictures: words seen in the picture were missing", len(which), len(self.units))

        def arrived(k: int, res: dict[str, Any]) -> None:
            i = which[k]
            first = self.doubtful[i]
            best = first
            if "error" not in res:
                a, b = (sum(len(x["words"]) for x in self.lacks(i, r)) for r in (first, res))
                size = [sum(len(lettering_check.key(t)) for t in _lines(r)) for r in (first, res)]
                if b < a and size[1] >= 0.8 * size[0]:
                    best = self.results[i] = res
            self.give(i, self.flagged(i, best))

        try:
            self.narrate(pictures, on_picture=arrived)
        finally:
            for i in which:
                if i not in self.settled:
                    self.give(i, self.flagged(i, self.doubtful[i]))
