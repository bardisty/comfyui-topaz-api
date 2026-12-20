import test from "node:test";
import assert from "node:assert/strict";

const api = {};
let extension, dialog;
globalThis.window = { comfyAPI: { api: { api }, app: { app: { registerExtension(ext) { extension = ext; } } } } };
const { group, matches, openImages, openVideo } = await import("../web/history.js");

const video = {
  id: "6c74a4d0-d9fc-4969-8122-d4999c73217c", seq: 72, model: "Proteus + Apollo", status: "processing",
  kind: "video", width: 1920, height: 1080, low: 3, high: 5, created: 5000, updated: 6000,
};
const image = {
  id: "p_137", seq: 71, model: "Bloom 2", status: "complete", kind: "image", width: 2048, height: 2048,
  delivered_width: 2044, delivered_height: 2044, credits: 0, low: 3, high: 3, created: 1234, updated: 2345,
};

test("search combines words and filters across requested and received sizes, filenames and IDs", () => {
  assert.ok(matches(video, "  APOLLO 1920 ", "video", "active"));
  assert.ok(matches(video, "1920x1080", "", ""));
  assert.ok(matches(image, "bloom 2044", "", "complete"));
  assert.ok(matches(image, "P_137 2048", "image", ""));
  assert.ok(matches({ ...video, filename: "clip_123.mp4" }, "123.MP4", "", ""));
  assert.ok(!matches(video, "", "image", ""));
  assert.ok(!matches(image, "", "", "active"));
  assert.equal(group({ status: "canceling" }), "active");
  for (const status of ["failed", "expired", "canceled", "deleted"]) assert.equal(group({ status }), "stopped");
});

test("Open Retrieve Video builds only a single recovery node and never queues the graph", () => {
  let workflow;
  const app = { loadApiJson(graph) { workflow = graph; } };
  assert.throws(() => openVideo(app, "../wrong"));
  openVideo(app, video.id);
  assert.deepEqual(workflow, {
    1: { class_type: "TopazAPIRetrieveVideo", inputs: { request_id: video.id, filename_prefix: "video/topaz" } },
  });
});

test("Open Retrieve Image includes just the requested jobs and a connected preview", () => {
  let workflow;
  const app = { loadGraphData(graph) { workflow = graph; } };
  for (const bad of [[], ["ok", "../wrong"], [null], ["a\nb"], [""]]) assert.throws(() => openImages(app, bad));
  assert.equal(workflow, undefined);
  openImages(app, [image.id]);
  assert.deepEqual(workflow.nodes.map(n => n.type), ["TopazAPIRetrieveImage", "PreviewImage"]);
  assert.deepEqual(workflow.nodes[0].inputs, [{ name: "mask", type: "MASK", link: null, shape: 7 }]);
  assert.deepEqual(workflow.nodes[0].widgets_values_named, { process_id: image.id, crop_to_fill: false });
  assert.deepEqual(workflow.nodes[0].widgets_values, [image.id, false]);
  assert.deepEqual(workflow.links, [[1, 1, 0, 2, 0, "IMAGE"]]);
});

class Element extends EventTarget {
  constructor(tag) {
    super();
    this.tag = tag;
  }
  children = [];
  dataset = {};
  fields = {};
  value = "";
  classList = { toggle() {} };
  querySelector(selector) {
    if (selector === "section") return this.children.find(c => c.tag === "section");
    if (selector === ".pick") return this.querySelector("section")?.children.at(-1)?.children.find(c => c.className === "pick");
    return this.fields[selector] ??= new Element();
  }
  querySelectorAll(selector) { return this.children.filter(c => c.tag === selector); }
  setAttribute(name, value) { this[name] = value; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatchEvent(new Event("close")); }
  remove() { this.removed = true; }
  focus() {}
}
globalThis.document = {
  createElement: tag => new Element(tag),
  body: { append(el) { dialog = el; } },
  querySelector: () => dialog?.open ? dialog : null,
};
const find = name => dialog.querySelector(name);
const open = extension.commands[0].function;
const response = jobs => ({ ok: true, json: async () => ({ jobs, days: 30, limit: 500 }) });
test.afterEach(() => dialog?.close());

function actions(index) {
  const row = find(".jobs").children[index];
  row.open = true;
  row.ontoggle();
  return Object.fromEntries(row.querySelector("section").children.at(-1).children.map(b => [b.textContent, b]));
}

test("image selection survives filtering and opens a batch in click order without submitting a prompt", async () => {
  const calls = [];
  const jobs = [image, { ...image, seq: 70, id: "two", status: "processing" },
    { ...image, seq: 69, id: "failed", status: "failed" }];
  api.fetchApi = async (_, options) => { calls.push(JSON.parse(options.body)); return response(jobs); };
  let workflow;
  window.comfyAPI.app.app.loadGraphData = graph => { workflow = graph; };
  await open();
  assert.ok(!actions(2)["Open Retrieve Image"] && !actions(2)["Select for batch"]);
  assert.ok(!actions(1)["Download PNG"] && actions(1)["Open Retrieve Image"]);
  actions(1)["Select for batch"].onclick();
  find("input").value = image.id;
  find("input").oninput();
  assert.match(actions(0)["Download PNG"].title, /original mask/);
  actions(0)["Select for batch"].onclick();
  assert.ok(actions(0)["Deselect #2"]);
  const batch = find(".batch").children.at(-1);
  assert.equal(batch.textContent, "Open batch (2)");
  await batch.onclick();
  assert.ok(dialog.removed);
  assert.equal(workflow.nodes[0].widgets_values_named.process_id, "two\n" + image.id);
  assert.deepEqual(calls, [{ action: "list" }]);
});

test("batch selection flags known size mismatches and drops removed or failed jobs", async () => {
  const other = { ...image, seq: 70, id: "two", delivered_width: 99 };
  api.fetchApi = async () => response([image, other]);
  await open();
  actions(0)["Select for batch"].onclick();
  actions(1)["Select for batch"].onclick();
  assert.ok(find(".batch").children.at(-1).disabled);
  assert.match(find(".batch").children[0].textContent, /sizes differ/);
  actions(0)["Deselect #1"].onclick();
  assert.ok(actions(1)["Deselect #1"]);
  assert.ok(!find(".batch").children.at(-1).disabled);
  other.status = "canceled";
  await find(".reload").onclick();
  assert.equal(find(".batch").children.length, 0);
});

test("the Help command lists locally and clear confirms the exact snapshot even with active filters", async () => {
  assert.deepEqual(extension.menuCommands, [{ path: ["Help"], commands: [extension.commands[0].id] }]);
  const calls = [];
  api.fetchApi = async (url, init) => {
    assert.equal(url, "/topaz-api/history");
    assert.equal(init.method, "POST");
    const body = JSON.parse(init.body);
    calls.push(body);
    return response(body.action === "list" ? [video, image] : []);
  };
  await open();
  await open();
  const rows = find(".jobs").children;
  const cost = row => row.children[0].children[3].children.map(c => c.textContent);
  assert.deepEqual(cost(rows[0]), ["3–5 credits", "Estimated"]);
  assert.deepEqual(cost(rows[1]), ["0 credits", "Reported"]);
  find(".kind").value = "image";
  find(".kind").onchange();
  assert.equal(find(".jobs").children.length, 1);
  find(".clear").onclick();
  find(".confirm").children[2].children[0].onclick();
  assert.deepEqual(calls, [{ action: "list" }]);
  find(".clear").onclick();
  await find(".confirm").children[2].children[1].onclick();
  assert.deepEqual(calls[1], { action: "remove", rows: [72, 71] });
  assert.equal(find(".clear").disabled, true);
});

test("errors never display private API messages and closing aborts a pending history request", async () => {
  api.fetchApi = async () => ({ ok: false, json: async () => ({ error: "disabled", message: "private" }) });
  await open();
  assert.match(find(".notice").textContent, /disabled/);
  assert.doesNotMatch(find(".notice").textContent, /private/);
  let signal;
  api.fetchApi = async (_url, init) => {
    signal = init.signal;
    find(".close").onclick();
    return response([image]);
  };
  await find(".reload").onclick();
  assert.ok(signal.aborted && dialog.removed);
  assert.equal(find(".jobs").children[0].tag, "p");
});
