import { test } from "node:test";
import assert from "node:assert/strict";
import { placePath, placeToOffer, resumeTarget, type LastPlace, type LastSession } from "./lastSession.ts";

const books = new Set(["a", "b"]);
const local: LastSession = { manga_id: "a", mode: "story", page: 4, at: Date.parse("2026-12-07T10:00:00Z") };

test("exact local session wins when it is the latest", () => {
  const r = resumeTarget(local, [{ manga_id: "a", page: 2, at: "2026-12-07T09:00:00Z" }], books);
  assert.deepEqual(r, { manga_id: "a", mode: "story", page: 4, exact: true });
});

test("newer reading on another book (other browser) wins, labelled not exact", () => {
  const r = resumeTarget(local, [{ manga_id: "b", page: 7, at: "2026-12-07T12:00:00Z" }], books);
  assert.deepEqual(r, { manga_id: "b", mode: "reader", page: 7, exact: false });
});

test("no local record falls back to backend history", () => {
  assert.equal(resumeTarget(null, [{ manga_id: "b", page: 3 }], books)?.exact, false);
});

test("deleted books are never offered", () => {
  assert.equal(resumeTarget({ ...local, manga_id: "gone" }, [{ manga_id: "gone2", page: 1 }], books), null);
});

test("books/magic place: offered when newer than the manga place and still existing", () => {
  const book: LastPlace = { kind: "book", id: "b1", title: "Novel", at: Date.parse("2026-12-07T11:00:00Z") };
  assert.equal(placeToOffer(book, local, true), book); // newer than the manga session (10:00)
  assert.equal(placeToOffer({ ...book, at: Date.parse("2026-12-07T09:00:00Z") }, local, true), null); // manga newer
  assert.equal(placeToOffer(book, local, false), null); // deleted: never offered
  assert.equal(placeToOffer(book, null, true), book);
  assert.equal(placePath(book), "/books/b1");
  assert.equal(placePath({ kind: "magic", id: "abc", at: 1 }), "/magic-paste/abc");
});
