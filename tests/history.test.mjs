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

test("search finds jobs by setting and submission date, and the date filter counts whole days", t => {
  const now = new Date(2026, 11, 22, 0, 30).getTime();
  t.mock.timers.enable({ apis: ["Date"], now });
  const at = (day, hour) => ({ ...video, created: new Date(2026, 11, day, hour).getTime(),
    settings: { parameters: "Relative", noise: 0.25, file_compression: "Low", prompted: true } });
  assert.ok(matches(at(15, 9), "noise 0.25 relative", "", ""));
  assert.ok(matches(at(15, 9), "file compression low with a prompt", "", ""));
  const written = new Date(2026, 11, 15).toLocaleDateString(undefined, { month: "long" });
  assert.ok(matches(at(15, 9), written + " 15", "", ""));
  assert.ok(!matches(video, "noise", "", ""));
  assert.ok(matches(at(22, 0), "", "", "", "1"));
  assert.ok(!matches(at(21, 23), "", "", "", "1"));
  assert.ok(matches(at(16, 0), "", "", "", "7"));
  assert.ok(!matches(at(15, 23), "", "", "", "7"));
  assert.ok(matches(at(1, 1), "", "", "", ""));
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
  style = { setProperty(name, value) { this[name] = value; } };
  dataset = {};
  fields = {};
  value = "";
  classList = { toggle() {} };
  closest() { return null; }
  matches() { return false; }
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
  focus() { document.activeElement = this; }
}
globalThis.document = {
  createElement: tag => new Element(tag),
  body: { append(el) { dialog = el; } },
  querySelector: () => dialog?.open ? dialog : null,
};
const find = name => dialog.querySelector(name);
const open = extension.commands[0].function;
const response = jobs => ({ ok: true, json: async () => ({ jobs, days: 30, limit: 500 }) });
test.afterEach(() => {
  dialog?.close();
  document.activeElement = null;
});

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

test("a job shows its settings and copies them with the model, and older jobs show none", async t => {
  const copied = [];
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: { writeText: async text => copied.push(text) } } });
  const settings = { creativity: 0.2, resolution: "2x source", remove_noise: true, prompted: true };
  api.fetchApi = async () => response([{ ...video, settings }, image]);
  await open();
  await actions(0)["Copy settings"].onclick();
  assert.deepEqual(copied, ["model: Proteus + Apollo\ncreativity: 0.2\nresolution: 2x source\nremove_noise: true\nprompt: used, not saved"]);
  assert.equal(find(".notice").textContent, "Settings copied.");
  const facts = index => find(".jobs").children[index].querySelector("section").children[1].children.map(c => c.textContent);
  const shown = facts(0);
  assert.equal(shown[shown.indexOf("Settings") + 1], "creativity 0.2, resolution 2x source, remove noise on, with a prompt");
  assert.ok(!actions(1)["Copy settings"] && !facts(1).includes("Settings"));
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
  assert.deepEqual(extension.menuCommands, [{ path: ["Help"], commands: ["TopazAPI.JobHistory", "TopazAPI.CreditUsage"] }]);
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

test("credit usage reads the full local list independently of history filters and batch selection", async () => {
  const created = Date.now();
  const jobs = [{ ...image, created }, { ...video, created, status: "complete" },
    ...Array.from({ length: 30 }, (_, i) => ({ ...video, created, seq: i, id: "clip" + i }))];
  const calls = [];
  api.fetchApi = async (url, init) => { calls.push([url, JSON.parse(init.body)]); return response(jobs); };
  await open();
  actions(0)["Select for batch"].onclick();
  find("input").value = "proteus";
  find("input").oninput();
  find(".switch").onclick();
  const usage = selector => find(".usage-view").querySelector(selector);
  assert.equal(find(".history-view").hidden, true);
  assert.equal(find(".clear").hidden, true);
  assert.equal(usage(".report-total").textContent, "0");
  assert.equal(usage(".estimate-total").textContent, "3–5");
  assert.equal(usage(".job-total").textContent, "2");
  assert.match(usage(".usage-message").textContent, /Excluded 30 jobs/);
  assert.equal(usage(".plot").children.length, 7);
  assert.equal(find(".export").disabled, false);
  usage(".model").value = image.model;
  usage(".model").onchange();
  assert.equal(usage(".estimate-total").textContent, "—");
  usage(".media").value = "video";
  usage(".media").onchange();
  assert.equal(usage(".model").value, "");
  assert.equal(usage(".report-total").textContent, "—");
  assert.equal(usage(".estimate-total").textContent, "3–5");
  find(".switch").onclick();
  assert.equal(find("input").value, "proteus");
  assert.equal(find(".batch").children.at(-1).textContent, "Open batch (1)");
  assert.deepEqual(calls, [["/topaz-api/history", { action: "list" }]]);
});

test("history success notices stay local while a load failure is visible in both views", async () => {
  api.fetchApi = async () => response([video]);
  await open();
  await actions(0)["Refresh status"].onclick();
  assert.equal(find(".notice").textContent, "Status updated.");
  find(".switch").onclick();
  assert.match(find(".usage-hint").textContent, /final charges/);
  find(".switch").onclick();
  api.fetchApi = async () => ({ ok: false, json: async () => ({ error: "storage" }) });
  await find(".reload").onclick();
  find(".switch").onclick();
  assert.match(find(".usage-message").textContent, /user directory/);
  assert.equal(find(".empty-heading").textContent, "Job history unavailable");
});

test("direct usage command handles invalid dates, cleared history and key changes without stale exports", async () => {
  api.fetchApi = async () => response([{ ...image, created: Date.now() }]);
  await extension.commands.find(command => command.id === "TopazAPI.CreditUsage").function();
  const usage = selector => find(".usage-view").querySelector(selector);
  assert.equal(find(".usage-view").hidden, false);
  assert.equal(usage(".usage-results").hidden, false);
  usage(".period").value = "custom";
  usage(".end").value = "";
  usage(".period").onchange();
  assert.ok(find(".export").disabled && usage(".usage-results").hidden);
  assert.match(usage(".usage-message").textContent, /Choose dates/);
  usage(".period").value = "1";
  usage(".period").onchange();
  assert.equal(usage(".plot").children.length, 1);
  find(".switch").onclick();
  api.fetchApi = async () => response([]);
  find(".clear").onclick();
  await find(".confirm").children[2].children[1].onclick();
  find(".switch").onclick();
  assert.ok(find(".export").disabled && usage(".usage-results").hidden);
  assert.match(usage(".empty-heading").textContent, /No jobs/);
  api.fetchApi = async () => response([{ ...image, created: Date.now() }]);
  await find(".reload").onclick();
  assert.ok(!find(".export").disabled);
  api.fetchApi = async () => ({ ok: false, json: async () => ({ error: "key" }) });
  await find(".reload").onclick();
  assert.ok(find(".export").disabled && usage(".usage-results").hidden);
  assert.equal(find(".export").onclick, null);
  assert.match(find(".notice").textContent, /API key/);
  assert.equal(usage(".controls").disabled, true);
});

test("the day slider, step buttons and pointer share one day and respect keyboard focus", async () => {
  api.fetchApi = async () => response([{ ...image, created: Date.now() }]);
  await extension.commands[1].function();
  const usage = selector => find(".usage-view").querySelector(selector);
  const slider = usage(".day-slider"), back = usage(".previous-day"), forward = usage(".next-day");
  assert.equal(slider.value, "6");
  assert.match(slider["aria-valuetext"], /1 job, 0 reported, No estimate/);
  assert.equal(forward["aria-disabled"], "true");
  forward.onclick();
  assert.equal(slider.value, "6");
  back.onclick();
  assert.equal(slider.value, "5");
  assert.equal(usage(".day-detail").children[1].textContent, "0 jobs");
  slider.value = "0";
  slider.oninput();
  back.onclick();
  assert.equal(slider.value, "0");
  assert.equal(back["aria-disabled"], "true");
  slider.getBoundingClientRect = () => ({ left: 100, width: 700 });
  slider.onpointermove({ pointerType: "touch", clientX: 755 });
  assert.equal(slider.value, "0");
  slider.onpointermove({ pointerType: "mouse", clientX: 460 });
  assert.equal(slider.value, "3");
  slider.matches = () => true;
  slider.onpointermove({ pointerType: "mouse", clientX: 755 });
  assert.equal(slider.value, "3");
  assert.equal(usage(".plot").children.filter(day => day.className === "day current").length, 1);
  usage(".period").value = "1";
  usage(".period").onchange();
  assert.ok(slider.hidden && back.hidden && forward.hidden);
});

test("opening and reloading keep focus inside the dialog without overriding a user's next choice", async () => {
  let finish;
  api.fetchApi = () => new Promise(resolve => { finish = () => resolve(response([])); });
  const opening = extension.commands[1].function();
  assert.equal(document.activeElement, find("#topaz-history-title"));
  finish();
  await opening;
  assert.equal(document.activeElement, find(".period"));
  const reload = find(".reload");
  reload.focus();
  const loading = reload.onclick();
  assert.equal(document.activeElement, find("#topaz-history-title"));
  finish();
  await loading;
  assert.equal(document.activeElement, reload);
  const again = reload.onclick();
  find(".close").focus();
  finish();
  await again;
  assert.equal(document.activeElement, find(".close"));
});

test("resetting an invalid range restores all history and distinguishes missing prices from zero", async () => {
  api.fetchApi = async () => response([{ ...image, created: Date.now(), credits: null, low: null, high: null }]);
  await extension.commands[1].function();
  const usage = selector => find(".usage-view").querySelector(selector);
  assert.ok(usage(".trend").hidden && !usage(".unpriced").hidden);
  assert.equal(usage(".report-total").textContent, "—");
  usage(".period").value = "custom";
  usage(".start").value = "";
  usage(".period").onchange();
  assert.equal(usage(".start")["aria-invalid"], "true");
  assert.equal(usage(".reset-filters").hidden, false);
  usage(".reset-filters").onclick();
  assert.equal(usage(".period").value, "all");
  assert.equal(usage(".start")["aria-invalid"], "false");
  assert.equal(document.activeElement, usage(".period"));
  assert.ok(!usage(".usage-results").hidden && usage(".reset-filters").hidden);
  api.fetchApi = async () => response([{ ...image, created: Date.now() }]);
  await find(".reload").onclick();
  assert.ok(!usage(".trend").hidden && usage(".unpriced").hidden);
  assert.equal(usage(".report-total").textContent, "0");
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
