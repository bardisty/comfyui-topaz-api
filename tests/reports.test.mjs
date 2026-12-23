import test from "node:test";
import assert from "node:assert/strict";

class Element {
  constructor(tag) { this.tag = tag; }
  style = {};
  children = [];
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this[name] = value; }
}

let extension;
const events = {};
const videoRequest = event => events["topaz-video-request"](event);
const app = {
  registerExtension(ext) { extension = ext; },
  extensionManager: { setting: { get: () => false } },
};
const api = { addEventListener(name, listener) { events[name] = listener; } };
globalThis.window = { comfyAPI: { app: { app }, api: { api } } };
globalThis.document = { head: new Element("head"), createElement: tag => new Element(tag) };
globalThis.ResizeObserver = class {
  constructor(callback) { this.callback = callback; }
  observe(el) { el.resize = this.callback; }
};
await import("../web/reports.js");
extension.setup();

class Node {
  size = [400, 200];
  widgets = [];
  addDOMWidget(name, type, box, options) {
    const widget = { name, type, box, options };
    this.widgets.push(widget);
    return widget;
  }
  setSize(size) { this.size = size; }
  computeSize() { return [400, 100 + this.widgets[0].options.getMinHeight()]; }
}
await extension.beforeRegisterNodeDef(Node, { name: "TopazAPIImageUpscale" });
const panel = node => node.widgets[0].box.children[0];
const reportText = node => panel(node).children[1];
const steps = node => panel(node).children[0].hidden ? [] : panel(node).children[0].children
  .filter(row => !row.hidden).map(row => row.children.map(cell => cell.textContent));

test("reports preserve raw text, blank lines and literal markup, highlighting only warnings", () => {
  const node = new Node();
  const lines = ["<b>Standard 2</b>", "", "WARNING Unexpected size", "Example WARNING in filename"];
  node.onExecuted({ text: lines });
  const [widget] = node.widgets;
  assert.equal(widget.name, "report");
  assert.equal(widget.serialize, false);
  assert.equal(widget.options.serialize, false);
  assert.equal(widget.options.getValue(), lines.join("\n"));
  assert.equal(widget.box["aria-label"], "Topaz job report");
  const text = reportText(node);
  assert.equal(text["aria-live"], "polite");
  assert.equal(text.children.length, lines.length);
  assert.equal(text.children[0].textContent, lines[0]);
  assert.equal(text.children[1].textContent.trim(), "");
  assert.deepEqual(text.children.filter(row => row.className === "warning").map(row => row.textContent), [lines[2]]);
});

test("long reports scroll without zooming and return to the original node size on the next run", () => {
  const node = new Node();
  node.onExecuted({ text: ["Long report"] });
  const [{ box, options }] = node.widgets;
  const [body] = box.children;
  body.offsetHeight = box.scrollHeight = 700;
  body.resize();
  box.clientHeight = parseInt(box.style.height);
  assert.ok(box.clientHeight < body.offsetHeight);
  assert.equal(node.size[1], 100 + box.clientHeight + 2 * options.margin);
  assert.equal(box.tabIndex, 0);
  let stopped = 0;
  const wheel = { stopPropagation() { stopped++; } };
  box.onwheel(wheel);
  assert.equal(stopped, 1);
  box.scrollTop = 200;
  node.onExecuted({ text: ["Short report"] });
  body.offsetHeight = box.scrollHeight = 38;
  body.resize();
  assert.equal(box.scrollTop, 0);
  assert.equal(box.tabIndex, -1);
  assert.equal(node.widgets.length, 1);
  assert.equal(options.getValue(), "Short report");
  assert.deepEqual(node.size, [400, 200]);
  box.onwheel(wheel);
  assert.equal(stopped, 1);
});

test("the running video report offers cancellation until the final report on Nodes 2.0", () => {
  const node = new Node();
  node.comfyClass = "TopazAPIVideoUpscale";
  app.graph = { id: "workflow", getNodeById: () => node };
  app.extensionManager.setting.get = () => true;
  node.computeSize = () => assert.fail("Nodes 2.0 manages layout");
  const detail = { reused: true, workflow_id: "other", node_id: 1, request_id: "example-id" };
  videoRequest({ detail });
  assert.equal(node.widgets.length, 0);
  videoRequest({ detail: { ...detail, workflow_id: "workflow" } });
  const [{ box, options }] = node.widgets;
  const [body] = box.children;
  const text = reportText(node);
  body.offsetHeight = 150;
  body.resize();
  assert.equal(options.getMinHeight(), 150);
  assert.match(options.getValue(), /Reusing an existing job.*\nTopaz request example-id/);
  assert.equal(text.children.at(-1).tag, "button");
  node.onExecuted({ text: ["Done"] });
  assert.equal(text.children.length, 1);
  assert.equal(text.children[0].textContent, "Done");
});

test("a failed or stopped run replaces the waiting message and keeps its request", () => {
  const nodes = [1, 2, 3].map(() => Object.assign(new Node(), { comfyClass: "TopazAPIVideoUpscale" }));
  const text = node => node.widgets[0].options.getValue();
  app.extensionManager.setting.get = () => false;
  app.graph = { id: "active", getNodeById: id => nodes[id - 1] };
  const start = (node_id, prompt_id) => videoRequest({ detail: {
    prompt_id, node_id: String(node_id), workflow_id: "active", request_id: "job-" + node_id } });
  start(1, "first");
  start(2, "first");
  start(3, "second");
  events.execution_error({ detail: { prompt_id: "first", node_id: "1", exception_message: "Topaz request job-1. Job failed.\n" } });
  assert.match(text(nodes[0]), /^WARNING Topaz request job-1\. Job failed\.\nCheck the job in Job history/);
  assert.match(text(nodes[1]), /^This run stopped before the video was saved\.\nTopaz request job-2/);
  assert.equal(reportText(nodes[1]).children.at(-1).textContent, "Review cancellation…");
  assert.match(text(nodes[2]), /Stop ends the local wait/);
  nodes[2].onExecuted({ text: ["Saved"] });
  events.executed({ detail: { prompt_id: "second", node: "3" } });
  events.execution_interrupted({ detail: { prompt_id: "second", node_id: "9" } });
  assert.equal(text(nodes[2]), "Saved");
  start(3, "third");
  events.execution_interrupted({ detail: { prompt_id: "third", node_id: "3" } });
  assert.match(text(nodes[2]), /^This run stopped/);
});

function running(ids, workflow = "active") {
  const nodes = Object.fromEntries(Object.entries(ids).map(([id, comfyClass]) =>
    [id, Object.assign(new Node(), { comfyClass: "TopazAPI" + comfyClass })]));
  app.extensionManager.setting.get = () => false;
  app.graph = { id: workflow, getNodeById: id => nodes[id] };
  return nodes;
}
const step = (prompt_id, node_id, text, more = {}) =>
  events["topaz-step"]({ detail: { prompt_id, node_id, workflow_id: "active", item: 0, text, percent: null, ...more } });

test("the current step replaces the last report and counts the time since it started", t => {
  t.mock.timers.enable({ apis: ["Date", "setInterval"], now: 1000 });
  const { 8: node } = running({ 8: "ImageUpscale" });
  node.onExecuted({ text: ["Previous run"] });
  step("steps", "8", "Image 1 of 2. Queued at Topaz");
  assert.equal(reportText(node).hidden, true);
  assert.equal(node.widgets[0].options.getValue(), "");
  t.mock.timers.tick(65000);
  assert.deepEqual(steps(node), [["Image 1 of 2. Queued at Topaz", "1:05"]]);
  step("steps", "8", "Image 1 of 2. Processing at Topaz", { percent: 10 });
  t.mock.timers.tick(3000);
  step("steps", "8", "Image 1 of 2. Processing at Topaz", { percent: 40 });
  assert.deepEqual(steps(node), [["Image 1 of 2. Processing at Topaz", "40%   0:03"]]);
  t.mock.timers.tick(3600000);
  assert.match(steps(node)[0][1], /1:00:03/);
  step("steps", "8", "");
  assert.equal(steps(node).length, 1); // stays until the report arrives
  node.onExecuted({ text: ["Done"] });
  events.executed({ detail: { prompt_id: "steps", node: "8" } });
  t.mock.timers.tick(5000);
  assert.deepEqual(steps(node), []);
  assert.equal(reportText(node).hidden, false);
  assert.equal(node.widgets[0].options.getValue(), "Done");
});

test("list items get a line each and waiting items share one", t => {
  t.mock.timers.enable({ apis: ["Date", "setInterval"], now: 0 });
  const { 4: node } = running({ 4: "ImageUpscale" });
  step("list", "4", "Uploading");
  step("list", "4", "Processing at Topaz", { item: 1, percent: 5 });
  for (const item of [2, 3, 4]) step("list", "4", "Waiting for other Topaz jobs to finish", { item, waiting: true });
  assert.deepEqual(steps(node).map(([name]) => name), ["Item 1. Uploading", "Item 2. Processing at Topaz",
    "3 items waiting for other Topaz jobs to finish"]);
  step("list", "4", "", { item: 0 });
  step("list", "4", "Uploading", { item: 2 });
  step("list", "4", "Uploading", { item: 3 });
  assert.deepEqual(steps(node).map(([name]) => name), ["Item 2. Processing at Topaz", "Item 3. Uploading", "Item 4. Uploading",
    "Item 5. Waiting for other Topaz jobs to finish"]);
  events.execution_interrupted({ detail: { prompt_id: "list", node_id: "4" } });
  assert.deepEqual(steps(node), []);
  assert.match(node.widgets[0].options.getValue(), /^This run stopped before the image was finished\.\nCheck Job history/);
});

test("a running job returns with its request after switching workflow tabs", t => {
  t.mock.timers.enable({ apis: ["Date", "setInterval"], now: 0 });
  const other = running({ 6: "VideoUpscale" }, "other")[6];
  step("tabs", "6", "Uploading", { percent: 20 });
  videoRequest({ detail: { prompt_id: "tabs", node_id: "6", workflow_id: "active", request_id: "job-6" } });
  assert.equal(other.widgets.length, 0);
  t.mock.timers.tick(4000);
  const { 6: node } = running({ 6: "VideoUpscale" });
  extension.afterConfigureGraph();
  assert.match(node.widgets[0].options.getValue(), /Topaz request job-6/);
  assert.deepEqual(steps(node), [["Uploading", "20%   0:04"]]);
  events.reconnecting();
  assert.deepEqual(steps(node), []);
  assert.match(node.widgets[0].options.getValue(), /Topaz request job-6/);
  step("tabs", "6", "Processing at Topaz");
  assert.equal(steps(node).length, 1);
  events.execution_success({ detail: { prompt_id: "tabs" } });
  events.execution_error({ detail: { prompt_id: "tabs", node_id: "6", exception_message: "too late" } });
  assert.doesNotMatch(node.widgets[0].options.getValue(), /too late/);
});

for (const modern of [false, true]) {
  test("video reports follow the exact subgraph path on " + (modern ? "Nodes 2.0" : "classic nodes"), () => {
    const graph = nodes => ({ getNodeById: id => nodes[id] });
    const video = () => Object.assign(new Node(), { comfyClass: "TopazAPIVideoUpscale" });
    const root = video(), left = video(), right = video(), nested = video();
    app.extensionManager.setting.get = () => modern;
    app.graph = { id: "active", ...graph({
      2: root, 4: { subgraph: graph({ 2: left }) },
      5: { subgraph: graph({ 2: right, 7: { subgraph: graph({ 2: nested }) } }) },
    }) };
    const send = (node_id, workflow_id = "active") => videoRequest({
      detail: { reused: true, workflow_id, node_id, request_id: "job-" + node_id },
    });
    send("4:2", "other");
    send("6:2");
    send("4:7:2");
    send("2:2");
    assert.ok([root, left, right, nested].every(n => !n.widgets.length));
    for (const [path, node] of [["4:2", left], ["5:7:2", nested], ["5:2", right], [2, root]]) {
      assert.equal(node.widgets.length, 0);
      send(path);
      const [{ options }] = node.widgets;
      assert.ok(options.getValue().includes("job-" + path));
      assert.equal(reportText(node).children.at(-1).textContent, "Review cancellation…");
    }
  });
}

const result = (node, text, more = {}) =>
  events.executed({ detail: { prompt_id: "early", workflow_id: "active", node, output: { text: [text] }, ...more } });

test("a report that beats the server's answer to the queue request shows once the job is known", () => {
  const { 2: node } = running({ 2: "ImageUpscale" });
  events.promptQueueing({ detail: {} });
  result("2", "Estimated total: 9");
  assert.equal(node.widgets.length, 0);
  events.promptQueued({ detail: {} });
  assert.equal(node.widgets[0].options.getValue(), "Estimated total: 9");
});

test("a report that the frontend delivered isn't delivered again", () => {
  const { 2: node } = running({ 2: "ImageUpscale" });
  let calls = 0;
  const { onExecuted } = node;
  node.onExecuted = function (message) { calls++; onExecuted.call(this, message); };
  events.promptQueueing({ detail: {} });
  node.onExecuted({ text: ["Done"] });
  result("2", "Done");
  events.promptQueued({ detail: {} });
  assert.equal(calls, 1);
  result("2", "Later"); // the job is known by now, so this one is up to the frontend
  assert.equal(node.widgets[0].options.getValue(), "Done");
});

test("an early report never shows in another workflow, on another pack's node or after a refused request", () => {
  const nodes = running({ 2: "ImageUpscale", 5: "ImageUpscale" });
  nodes[5].comfyClass = "PreviewAny";
  events.promptQueueing({ detail: {} });
  result("2", "Other tab", { workflow_id: "other" });
  result("2", "Unknown tab", { workflow_id: undefined });
  result("5", "Not ours");
  events.promptQueued({ detail: {} });
  events.promptQueueing({ detail: {} }); // refused, so promptQueued never comes
  result("2", "Stale");
  events.promptQueueing({ detail: {} });
  events.promptQueued({ detail: {} });
  assert.deepEqual([nodes[2].widgets.length, nodes[5].widgets.length], [0, 0]);
});
