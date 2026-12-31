import test from "node:test";
import assert from "node:assert/strict";
import { defaultView, ZOOM_CHOSEN_KEY } from "./readerDefaults.ts";

const store = (chosen: boolean) => ({ getItem: (k: string) => (chosen && k === ZOOM_CHOSEN_KEY ? "1" : null) });

test("a new book opens in the view chosen in Settings", () => {
  assert.deepEqual(defaultView({ reader_mode: "double", default_zoom: 1.2 }, "paged", store(false)), { mode: "double" });
  assert.deepEqual(defaultView({ reader_mode: "vertical", default_zoom: 1.5 }, null, store(true)), { mode: "vertical", zoom: 1.5 });
});
test("a recognised webtoon stays vertical", () => {
  assert.deepEqual(defaultView({ reader_mode: "single" }, "vertical", store(false)), {});
});
test("the unused stored zoom does not suddenly change how books open", () => {
  assert.equal(defaultView({ reader_mode: "single", default_zoom: 1.2 }, null, store(false)).zoom, undefined);
});
test("no settings, or nonsense in them: the reader's own defaults", () => {
  assert.deepEqual(defaultView(null, null, store(true)), {});
  assert.deepEqual(defaultView({ reader_mode: "sideways", default_zoom: 99 }, null, store(true)), {});
});
