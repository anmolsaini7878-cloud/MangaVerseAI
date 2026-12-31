import assert from "node:assert/strict";
import { test } from "node:test";
import { allowCommand, connectSteps, lanProblems, lanState, phoneUrl } from "./lanHelp.ts";

const all = (port: string, url: string | null) => JSON.stringify([connectSteps(url), lanProblems(port)]);

test("the help covers every problem that was met", () => {
  const ids = lanProblems("5173").map((p) => p.id);
  assert.deepEqual(ids, ["unreachable", "refused", "timeout", "interrupted", "no-pairing", "pin-missing", "pin-wrong", "firewall", "public", "security", "hotspot", "different", "address"]);
  assert.ok(lanProblems("5173").every((p) => p.tips.length > 0));
  assert.equal(connectSteps(null).length, 9);
});

test("it never says to switch a protection off, and opens one port on the private network only", () => {
  const text = all("5173", null);
  assert.doesNotMatch(text, /(disable|turn off|switch off|deactivate)[^.]*(firewall|antivirus|defender|protection|security)/i);
  const cmd = allowCommand("6001");
  for (const part of ["-LocalPort 6001", "-Profile Private", "-RemoteAddress LocalSubnet", "-Protocol TCP", "-Direction Inbound"]) assert.ok(cmd.includes(part), part);
  assert.doesNotMatch(cmd, /Public|Any/);
});

test("no address, port or PIN is written into the help: they are the app's own", () => {
  assert.doesNotMatch(all("6001", null), /\d+\.\d+\.\d+\.\d+|\b\d{8}\b|5173/);
  assert.ok(all("6001", phoneUrl("192.0.2.7", "6001")).includes("http://192.0.2.7:6001"));
});

test("the panel tells apart: off, not listening yet, no network, ready", () => {
  const a = ["192.0.2.7"];
  assert.equal(lanState({ enabled: false, addresses: a, listening: true }), "off");
  assert.equal(lanState({ enabled: true, addresses: a, listening: false }), "restart");
  assert.equal(lanState({ enabled: true, addresses: [], listening: null }), "no-network");
  assert.equal(lanState({ enabled: true, addresses: a, listening: true }), "ready");
  assert.equal(lanState({ enabled: true, addresses: a, listening: null }), "unknown");
});
