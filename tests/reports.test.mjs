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

let extension, videoRequest;
const app = {
  registerExtension(ext) { extension = ext; },
  extensionManager: { setting: { get: () => false } },
};
const api = { addEventListener(name, listener) {
  assert.equal(name, "topaz-video-request");
  videoRequest = listener;
} };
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
