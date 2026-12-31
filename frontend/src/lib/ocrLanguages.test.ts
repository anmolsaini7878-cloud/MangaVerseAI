import { test } from "node:test";
import assert from "node:assert/strict";
import { installedOcrOptions } from "./ocrLanguages.ts";

test("only installed OCR languages are offered", () => {
  const v = installedOcrOptions(["eng", "hin", "osd"]).map((o) => o.value);
  assert.deepEqual(v, ["eng+hin", "eng", "hin"]);
});

test("all installed languages, including jpn_vert, are offered", () => {
  const v = installedOcrOptions(["chi_sim", "chi_tra", "eng", "hin", "jpn", "jpn_vert", "kor", "osd", "spa"]).map((o) => o.value);
  assert.deepEqual(v, ["eng+hin", "eng", "hin", "jpn", "jpn_vert", "chi_sim", "chi_tra", "kor", "spa"]);
});

test("a combined option needs every part installed", () => {
  assert.ok(!installedOcrOptions(["eng", "jpn"]).some((o) => o.value === "eng+hin"));
});

test("automatic is offered first when languages can be compared (27 Dec: it no longer needs osd)", async () => {
  const { ocrChoices } = await import("./ocrLanguages.ts");
  assert.equal(ocrChoices(["eng", "hin", "osd", "jpn"])[0].value, "auto");
  assert.equal(ocrChoices(["eng", "hin", "jpn"])[0].value, "auto");
  assert.ok(!ocrChoices(["eng", "osd"]).some((o) => o.value === "auto"));
  assert.ok(!ocrChoices([]).some((o) => o.value === "auto"));
});

test("Settings: the old default eng+hin means automatic; a chosen language stays chosen", async () => {
  const { settingsOcrOptions, settingsOcrValue } = await import("./ocrLanguages.ts");
  const all = settingsOcrOptions(["eng", "hin", "jpn", "kor"]);
  assert.equal(all[0].value, "auto");
  assert.ok(all.some((o) => o.value === "hin+eng") && !all.some((o) => o.value === "eng+hin"));
  for (const [saved, shown] of [["eng+hin", "auto"], ["", "auto"], [null, "auto"], ["auto", "auto"], ["kor", "kor"], ["hin+eng", "hin+eng"]] as const) {
    assert.equal(settingsOcrValue(saved), shown);
  }
});

test("Settings says what is installed, missing and damaged", async () => {
  const { installedLine } = await import("./ocrLanguages.ts");
  assert.equal(installedLine(["eng", "hin", "jpn", "jpn_vert", "kor", "chi_sim", "chi_tra", "spa"]),
    "Installed: English, Hindi, Japanese, Korean, Chinese (Simplified), Chinese (Traditional), Spanish.");
  const t = installedLine(["eng", "jpn"], ["jpn"]);
  assert.match(t, /^Installed: English\. Not installed: Hindi, Korean/);
  assert.match(t, /cannot be opened \(damaged file\?\): Japanese\./);
  assert.equal(installedLine([]), "");
});
