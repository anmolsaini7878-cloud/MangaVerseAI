import { test } from "node:test";
import assert from "node:assert/strict";
import { filterBooks, sortBooks, type LibraryBook } from "./librarySort.ts";

const B = (title: string, o: Partial<LibraryBook> = {}): LibraryBook => ({
  manga_id: title, title, progress_percent: 0, last_opened_at: null, created_at: null, ...o,
});
const books = [
  B("Vol 10", { progress_percent: 50, last_opened_at: "2026-12-01T00:00:00Z", created_at: "2026-11-01T00:00:00Z" }),
  B("vol 2", { progress_percent: 100, last_opened_at: "2026-12-05T00:00:00Z", created_at: "2026-11-05T00:00:00Z" }),
  B("Alpha", { favorite: true, created_at: "2026-10-01T00:00:00Z" }),
  B("Secret", { hidden: true, progress_percent: 20 }),
];

test("favorites first, then the chosen order", () => {
  assert.deepEqual(sortBooks(books, "recent").map((b) => b.title), ["Alpha", "vol 2", "Vol 10", "Secret"]);
  assert.deepEqual(sortBooks(books, "recent", false).map((b) => b.title)[0], "vol 2");
});

test("title sort is case-insensitive and numeric-aware", () => {
  assert.deepEqual(sortBooks(books, "title", false).map((b) => b.title), ["Alpha", "Secret", "vol 2", "Vol 10"]);
});

test("progress sorts", () => {
  assert.equal(sortBooks(books, "progress", false)[0].title, "vol 2");
  assert.equal(sortBooks(books, "unread", false)[0].title, "Alpha");
  assert.equal(sortBooks(books, "added", false)[0].title, "vol 2");
});

test("filters: hidden only in hidden view; favorites; in progress; finished; search", () => {
  assert.deepEqual(filterBooks(books, "all", "").map((b) => b.title), ["Vol 10", "vol 2", "Alpha"]);
  assert.deepEqual(filterBooks(books, "hidden", "").map((b) => b.title), ["Secret"]);
  assert.deepEqual(filterBooks(books, "favorites", "").map((b) => b.title), ["Alpha"]);
  assert.deepEqual(filterBooks(books, "in_progress", "").map((b) => b.title), ["Vol 10"]);
  assert.deepEqual(filterBooks(books, "finished", "").map((b) => b.title), ["vol 2"]);
  assert.deepEqual(filterBooks(books, "all", "VOL").map((b) => b.title), ["Vol 10", "vol 2"]);
});
