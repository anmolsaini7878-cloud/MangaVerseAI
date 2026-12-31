import { test } from "node:test";
import assert from "node:assert/strict";
import { keepFocus } from "./keepFocus.ts";

const page = () => {
  const body = {} as HTMLElement;
  const doc = { body, activeElement: body as Element | null };
  const field = { isConnected: true, focus: () => { doc.activeElement = field as unknown as Element; } };
  return { body, doc, field, d: doc as unknown as Document };
};
const now = (f: () => void) => f();

test("the control that was switched off while saving gets the focus back", () => {
  const { body, doc, field, d } = page();
  doc.activeElement = field as unknown as Element;
  const back = keepFocus(d, now);
  doc.activeElement = body;
  back();
  assert.equal(doc.activeElement, field);
});

test("somebody who went on meanwhile, or a control that is gone, is left alone", () => {
  const { body, doc, field, d } = page();
  doc.activeElement = field as unknown as Element;
  const back = keepFocus(d, now);
  const other = {} as Element;
  doc.activeElement = other;
  back();
  assert.equal(doc.activeElement, other);
  doc.activeElement = body;
  field.isConnected = false;
  back();
  assert.equal(doc.activeElement, body);
});
