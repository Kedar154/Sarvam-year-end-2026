import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

test("KALO desktop keeps existing data identity without an upstream updater", () => {
  const config = JSON.parse(readFileSync(new URL("../../desktop/src-tauri/tauri.conf.json", import.meta.url), "utf8"));
  assert.equal(config.productName, "KALO");
  assert.equal(config.identifier, "dev.ygpt.loka");
  assert.equal(config.plugins.updater, undefined);
  assert.ok(config.plugins["deep-link"].desktop.schemes.includes("loka"));
});
