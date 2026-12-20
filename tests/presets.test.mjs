import assert from "node:assert/strict";
import test from "node:test";
import { PresetLibrary, PresetError, withPrompt } from "../web/presets.js";
import { settingsText } from "../web/preset_editor.js";

const option = (key, required) => ({ key, inputs: { required } });
const definition = { options: [
  option("Wonder 4", {}),
  option("Creative", {
    strength: ["FLOAT", { min: -1, max: 1 }],
    seed: ["INT", { min: 1, max: 2000 }],
    preserve: ["BOOLEAN", {}],
    mode: ["COMBO", { options: ["high", "low"] }],
    prompt: ["STRING", {}],
  }),
] };
const settings = { strength: -0.125, seed: 123, preserve: false, mode: "low" };
const item = { name: "Porcelain", model: "Creative", settings };
const portable = { version: 1, kind: "image", preset: item };
const file = data => new Blob([JSON.stringify(data)]);

function storage() {
  const files = new Map();
  return {
    user: "first", files,
    async getUserData(path, options) {
      assert.equal(options.cache, "no-store");
      const data = files.get(this.user + "/" + path);
      return data ? Response.json(data) : new Response(null, { status: 404 });
    },
    async fetchApi(url, options) {
      assert.equal(options.method, "POST");
      assert.match(url, /^\/topaz-api\/presets\/(image|video)$/);
      const kind = url.split("/").at(-1);
      const key = this.user + "/topaz-api/" + kind + "-presets.json";
      const { expected, presets } = JSON.parse(options.body);
      if (JSON.stringify(files.get(key)?.presets ?? []) !== JSON.stringify(expected)) {
        return new Response(null, { status: 409 });
      }
      files.set(key, { version: 1, kind, presets });
      return new Response(null, { status: 204 });
    },
  };
}

function library(api = storage()) {
  return new PresetLibrary("image", definition, api);
}

test("capture reads only this model's schema, including hidden and false values", () => {
  const widgets = Object.entries({
    model: "Creative", "model.other": "ignore", "model.prompt": "private",
    ...Object.fromEntries(Object.entries(settings).map(([k, v]) => ["model." + k, v])),
    max_credits: 30, estimate_only: true, render_version: 4, filename_prefix: "private",
    audio: "Remove", render_range: "Test clip", "render_range.duration_seconds": 3,
  }).map(([name, value]) => ({ name, value }));
  const lib = library();
  const captured = lib.capture({ widgets });
  assert.deepEqual(withPrompt(captured).settings, settings);
  assert.deepEqual(withPrompt(captured, true).settings, { ...settings, prompt: "private" });
  assert.doesNotMatch(settingsText(captured), /private/);
  assert.match(settingsText(captured), /preserve off/);
  widgets[0].value = "Wonder 4";
  assert.deepEqual(lib.capture({ widgets }).settings, {});
  widgets[0].value = "Creative";
  assert.throws(() => lib.capture({ widgets: widgets.filter(w => w.name !== "model.seed") }), /seed/);
});

test("personal edits persist by profile and media type without changing the source objects", async () => {
  const api = storage();
  const lib = library(api);
  assert.deepEqual(await lib.read(), []);
  const first = await lib.edit([], null, item);
  assert.deepEqual(await library(api).read(), [item]);
  assert.deepEqual(await new PresetLibrary("video", definition, api).read(), []);
  const copy = { ...item, name: "Copy" };
  const both = await lib.edit(first, null, copy);
  assert.deepEqual(both, [copy, item]);
  const renamed = await lib.edit(both, copy, { ...copy, name: "Dusk" });
  const update = { name: "Dusk", model: "Wonder 4", settings: {} };
  const changed = await lib.edit(renamed, renamed[0], update);
  assert.deepEqual(changed, [update, item]);
  await lib.edit(changed, item, null);
  assert.deepEqual(await library(api).read(), [update]);
  assert.deepEqual(first, [item]);
  api.user = "second";
  assert.deepEqual(await library(api).read(), []);
  await assert.rejects(lib.edit([update], update, null), /Profile changed/);
  assert.equal(api.files.size, 1);
});

test("duplicate names, stale changes and failed reads cannot overwrite a library", async () => {
  const api = storage();
  const lib = library(api);
  const items = await lib.edit([], null, item);
  await assert.rejects(lib.edit(items, null, { ...item, name: "PORCELAIN" }), /already/);
  await assert.rejects(lib.edit([], null, { ...item, name: "Frost" }), /changed/);
  const original = structuredClone(api.files);
  for (const response of [new Response(null, { status: 403 }), Response.json({}), Response.json(portable),
    Response.json({ version: 2, kind: "image", presets: [] }), new Response("{")]) {
    api.getUserData = async () => response;
    await assert.rejects(lib.read());
  }
  assert.deepEqual(api.files, original);
});

test("concurrent editors cannot silently replace each other's changes", async () => {
  const api = storage();
  const first = library(api), second = library(api);
  const a = await first.read(), b = await second.read();
  const results = await Promise.allSettled([
    first.edit(a, null, item), second.edit(b, null, { ...item, name: "Frost" }),
  ]);
  assert.deepEqual(results.map(result => result.status), ["fulfilled", "rejected"]);
  assert.match(results[1].reason.message, /changed.*Reopen/);
  assert.deepEqual(await second.read(), [item]);
});

test("a retired model can be deleted without losing compatible presets", async () => {
  const api = storage();
  const lib = library(api);
  const retired = { ...item, name: "Old", model: "Retired" };
  api.files.set("first/" + lib.path, { version: 1, kind: "image", presets: [retired, item] });
  const saved = await lib.read();
  assert.throws(() => lib.choice(saved[0]), /unavailable/);
  assert.equal(lib.choice(saved[1]).goal, item.name);
  assert.deepEqual(await lib.edit(saved, saved[0], null), [item]);
});

test("sharing a preset round-trips only the selected fields and never writes the imported file", async () => {
  const api = storage();
  const lib = library(api);
  const full = { ...item, settings: { ...settings, prompt: "private text" } };
  const result = await lib.importFile(lib.encode(withPrompt(full, true)));
  assert.deepEqual(result, full);
  assert.deepEqual(await lib.importFile(lib.encode(withPrompt(result, false))), item);
  assert.deepEqual(await lib.importFile(file(portable)), item);
  assert.equal(api.files.size, 0);
});

test("reject malformed, incompatible and out-of-range imports", async () => {
  const lib = library();
  const bad = [
    null, [], {}, { ...portable, version: 2 }, { ...portable, kind: "video" }, { ...portable, api_key: "secret" },
    ...[{ name: " " }, { name: "a".repeat(81) }, { model: "unknown" }, { render_version: 5 }, { settings: [] },
      { settings: {} }, { model: "Wonder 4" }].map(change => ({ ...portable, preset: { ...item, ...change } })),
    ...[{ seed: 1.1 }, { seed: 0 }, { seed: 2001 }, { strength: 1.01 }, { strength: "0.5" }, { strength: null },
      { preserve: 0 }, { prompt: {} }, { mode: "other" }, { estimate_only: false }, { constructor: "bad" },
      { ["__proto__"]: { model: "fake" } }].map(change => ({
        ...portable, preset: { ...item, settings: { ...settings, ...change } },
      })),
  ];
  for (const data of bad) await assert.rejects(lib.importFile(file(data)), PresetError);
  await assert.rejects(lib.importFile(new Blob(["{"])), /JSON/);
  await assert.rejects(lib.importFile(new Blob(["a".repeat(65537)])), /64 KB/);
});
