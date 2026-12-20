import test from "node:test";
import assert from "node:assert/strict";
import { attachPicker, recent, remember } from "../web/video_jobs.js";

const store = new Map();
const api = { user: "owner" };
globalThis.window = { comfyAPI: { api: { api } } };
globalThis.localStorage = {
  getItem: k => store.get(k),
  setItem: (k, v) => store.set(k, v),
  removeItem: k => store.delete(k),
};
const request = {
  request_id: "2cd964b5-2a98-49eb-8750-ebe3e91960a6", width: 1920, height: 1080,
  prompt: "private", url: "https://storage.example?secret", node_id: "3",
};

test("browser history is bounded, deduplicated, scoped and pruned on access", () => {
  store.clear();
  for (let i = 0; i < 22; i++) remember({ ...request, request_id: String(i).padStart(2, "0") + request.request_id.slice(2) });
  remember(request);
  remember(request);
  remember({ ...request, request_id: "not an ID" });
  assert.equal(recent().length, 20);
  assert.equal(recent()[0].id, request.request_id);
  assert.deepEqual(Object.keys(recent()[0]).sort(), ["height", "id", "time", "width"]);
  api.user = "other";
  assert.deepEqual(recent(), []);
  api.user = "owner";
  const key = [...store.keys()][0];
  store.set(key, JSON.stringify(recent().map(job => ({ ...job, time: Date.now() - 7 * 86400_000 }))));
  assert.deepEqual(recent(), []);
  assert.equal(store.size, 0);
});

test("corrupt or disabled storage does not block manual retrieval", () => {
  store.clear();
  remember(request);
  store.set([...store.keys()][0], "{");
  assert.deepEqual(recent(), []);
  const storage = globalThis.localStorage;
  try {
    delete globalThis.localStorage;
    remember(request);
    assert.deepEqual(recent(), []);
  } finally {
    globalThis.localStorage = storage;
  }
});

test("a reused request is identified on the node without making it a new browser recent", async () => {
  store.clear();
  let announce, report;
  const node = {
    comfyClass: "TopazAPIVideoUpscale", size: [430, 300],
    addDOMWidget(name, type, box, options) { report = options.getValue; return {}; },
    computeSize() { return this.size; }, setSize() {},
  };
  api.addEventListener = (name, callback) => { if (name === "topaz-video-request") announce = callback; };
  window.comfyAPI.app = { app: {
    graph: { getNodeById: () => node },
    registerExtension: extension => extension.setup(),
  } };
  globalThis.document = { head: { append() {} }, createElement: () => ({
    style: {}, setAttribute() {}, append() {}, replaceChildren() {},
  }) };
  globalThis.ResizeObserver = class { observe() {} };
  await import("../web/reports.js");
  announce({ detail: { ...request, reused: true } });
  assert.match(report(), /Reusing an existing job/);
  assert.ok(report().includes(request.request_id));
  assert.deepEqual(recent(), []);
  announce({ detail: request });
  assert.doesNotMatch(report(), /Reusing/);
  assert.equal(recent()[0].id, request.request_id);
});

test("choosing a request only fills the ID, clearing history keeps that choice", () => {
  store.clear();
  const picker = {
    style: {}, setAttribute() {}, replaceChildren(item) { this.items = [item]; },
    append(item) { this.items.push(item); },
  };
  globalThis.document = { createElement: () => picker };
  globalThis.Option = class {
    constructor(text, value) { this.value = value; }
  };
  const field = { name: "request_id", value: "" };
  const widget = {};
  const node = {
    size: [300, 100], widgets: [field], addDOMWidget: () => widget,
    computeSize() { return this.size; }, setSize() {},
  };
  attachPicker(node);
  remember(request);
  assert.equal(widget.serialize, false);
  assert.equal(field.value, "");
  assert.equal(picker.items[1].value, request.request_id);
  picker.value = request.request_id;
  picker.onchange();
  assert.equal(field.value, request.request_id);
  picker.value = "clear";
  picker.onchange();
  assert.deepEqual(recent(), []);
  assert.equal(field.value, request.request_id);
  node.onRemoved();
  remember(request);
  assert.equal(picker.items.length, 1);
});
