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
  const text = widget.box.children[0].children[0];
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
  const [text] = body.children;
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
  assert.equal(nodes[1].widgets[0].box.children[0].children[0].children.at(-1).textContent, "Review cancellation…");
  assert.match(text(nodes[2]), /Stop ends the local wait/);
  nodes[2].onExecuted({ text: ["Saved"] });
  events.execution_interrupted({ detail: { prompt_id: "second", node_id: "9" } });
  assert.equal(text(nodes[2]), "Saved");
  start(3, "third");
  events.execution_interrupted({ detail: { prompt_id: "third", node_id: "3" } });
  assert.match(text(nodes[2]), /^This run stopped/);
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
      const [{ box, options }] = node.widgets;
      assert.ok(options.getValue().includes("job-" + path));
      assert.equal(box.children[0].children[0].children.at(-1).textContent, "Review cancellation…");
    }
  });
}
