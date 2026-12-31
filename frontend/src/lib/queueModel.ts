// Pure narration-queue logic (no React, no network) so it can be unit-tested.
import type { QueueItem, QueueState } from "../services/v2Api";

export function newItem(partial: Partial<QueueItem> & Pick<QueueItem, "kind">): QueueItem {
  const id = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID().replace(/-/g, "")
    : Math.random().toString(16).slice(2) + Date.now().toString(16);
  return {
    id, page_start: null, page_end: null, region: null, text: "", label: "",
    status: "pending", repeat: false, progress: 0, ...partial,
  };
}

export function itemLabel(it: QueueItem): string {
  if (it.label) return it.label;
  if (it.kind === "text") return `“${it.text.slice(0, 40)}${it.text.length > 40 ? "…" : ""}”`;
  if (it.kind === "region") return `Area on page ${it.page_start}`;
  if (it.kind === "range" && it.page_end && it.page_end !== it.page_start) return `Pages ${it.page_start}–${it.page_end}`;
  return `Page ${it.page_start}`;
}

/** Pages an item still has to read, resuming after `progress` finished pages. */
export function remainingPages(it: QueueItem): number[] {
  if (it.kind === "text" || it.page_start == null) return [];
  const end = it.page_end ?? it.page_start;
  const out: number[] = [];
  for (let p = it.page_start + it.progress; p <= end; p++) out.push(p);
  return out;
}

export function itemLength(it: QueueItem): number {
  if (it.kind === "text" || it.kind === "region" || it.page_start == null) return 1;
  return (it.page_end ?? it.page_start) - it.page_start + 1;
}

export function move(q: QueueState, from: number, to: number): QueueState {
  if (from === to || from < 0 || to < 0 || from >= q.items.length || to >= q.items.length) return q;
  const items = q.items.slice();
  const [it] = items.splice(from, 1);
  items.splice(to, 0, it);
  // Keep the "current" pointer on the same item it pointed to.
  const currentId = q.items[q.index]?.id;
  const index = Math.max(0, items.findIndex((x) => x.id === currentId));
  return { ...q, items, index };
}

export function remove(q: QueueState, at: number): QueueState {
  if (at < 0 || at >= q.items.length) return q;
  const items = q.items.filter((_, i) => i !== at);
  let index = q.index;
  if (at < q.index) index -= 1;
  index = Math.max(0, Math.min(index, items.length - 1));
  return { ...q, items, index: items.length ? index : 0 };
}

/** Record one finished page of the current item. */
export function pageDone(q: QueueState): QueueState {
  const items = q.items.slice();
  const it = items[q.index];
  if (!it) return q;
  items[q.index] = { ...it, progress: Math.min(it.progress + 1, itemLength(it)), status: "playing" };
  return { ...q, items };
}

/**
 * Called when the current item finished. Returns the next state and whether
 * playback should continue. Item repeat replays the same item; queue repeat
 * starts again from the top after the last item.
 */
export function advance(q: QueueState): { state: QueueState; play: boolean } {
  const items = q.items.slice();
  const it = items[q.index];
  if (!it) return { state: q, play: false };
  if (it.repeat) {
    items[q.index] = { ...it, progress: 0, status: "playing" };
    return { state: { ...q, items }, play: true };
  }
  items[q.index] = { ...it, status: "done", progress: itemLength(it) };
  if (q.index + 1 < items.length) return { state: { ...q, items, index: q.index + 1 }, play: true };
  if (q.repeat_queue && items.length) {
    return { state: { ...q, items: items.map((x) => ({ ...x, status: "pending", progress: 0 })), index: 0 }, play: true };
  }
  return { state: { ...q, items }, play: false };
}

export function resetAll(q: QueueState): QueueState {
  return { ...q, index: 0, items: q.items.map((x) => ({ ...x, status: "pending", progress: 0 })) };
}
