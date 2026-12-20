import assert from "node:assert/strict";
import test from "node:test";

let extension, dialog;
globalThis.window = { comfyAPI: { app: { app: { registerExtension(e) { extension = e; } } } } };
class Element extends EventTarget {
  fields = {};
  children = [];
  querySelector(selector) { return this.fields[selector] ??= new Element(); }
  setAttribute() {}
  append(item) { this.children.push(item); }
  replaceChildren() { this.children = []; }
  showModal() { this.open = true; }
  scrollIntoView(options) { this.scrolled = options; }
  close() { this.open = false; this.dispatchEvent(new Event("close")); }
  remove() { this.removed = true; }
}
globalThis.document = {
  createElement: () => new Element(),
  body: { append(el) { dialog = el; } },
  querySelector: () => dialog?.open ? dialog : null,
};
const { selection } = await import("../web/model_guide.js");

const proteus = { model: "Proteus", goal: "Clean up", tip: "Auto" };
const starlight = { model: "Starlight 2.7", allowed_interpolation: ["off", "Apollo", "Chronos"] };
const motion = { model: "None (interpolation only)", start_interpolation: "Apollo" };
const video = "TopazAPIVideoUpscale";
const choices = [proteus, starlight, motion];
extension.beforeRegisterNodeDef(null, { name: video, input: { required: {
  model: ["COMFY_DYNAMICCOMBO_V3", { topaz_guide: choices }],
} } });

function createNode() {
  const events = [];
  const canvas = { emitBeforeChange() { events.push("before"); }, emitAfterChange() { events.push("after"); } };
  const combo = (name, value, values) => ({
    name, value, options: { values }, callback(v) { events.push([name, v]); },
  });
  const node = {
    events, comfyClass: video, inputs: [{ name: "video", link: 1 }],
    graph: { canvasAction(callback) { callback(canvas); } },
    widgets: [
      combo("model", proteus.model, choices.map(c => c.model)),
      combo("interpolation", "off", ["off", "Apollo", "Aion", "Chronos"]),
      { name: "max_credits", value: 5 }, { name: "estimate_only", value: true },
    ],
    addWidget(type, name, value, callback, options) {
      assert.equal(type, "button");
      assert.equal(options.serialize, false);
      this.button = { name, callback };
      return this.button;
    },
  };
  extension.nodeCreated(node);
  return node;
}
const find = selector => dialog.querySelector(selector);
const choose = i => find(".choices").children[i].querySelector("input").onchange();

test("only nodes with a guide get a non-serialized button, and browsing makes no edits", () => {
  extension.nodeCreated({ comfyClass: "TopazAPIRetrieveVideo" });
  const node = createNode();
  assert.equal(node.button.serialize, false);
  node.button.callback();
  assert.equal(find(".apply").disabled, true);
  choose(1);
  assert.equal(find(".apply").disabled, false);
  find(".cancel").onclick();
  assert.ok(dialog.removed);
  assert.deepEqual(node.events, []);
  assert.equal(node.widgets[0].value, "Proteus");
});

test("frame rate only previews Apollo and applies both widgets as one edit, preserving budget and mode", () => {
  const node = createNode();
  node.button.callback();
  choose(2);
  assert.match(find('[role="status"]').textContent, /Apollo/);
  assert.deepEqual(node.events, []);
  find(".apply").onclick();
  assert.deepEqual(node.widgets.map(w => w.value), [motion.model, "Apollo", 5, true]);
  assert.deepEqual(node.events, ["before", ["model", motion.model], ["interpolation", "Apollo"], "after"]);
  assert.ok(dialog.removed);
});

test("keep existing interpolation, refuse incompatible choices and never substitute unavailable models", () => {
  const node = createNode();
  node.widgets[1].value = "Aion";
  assert.deepEqual(selection(node, motion).changes, { model: motion.model });
  assert.match(selection(node, starlight).error, /Apollo.*Chronos/);
  node.widgets[1].value = "Chronos";
  assert.deepEqual(selection(node, starlight).changes, { model: starlight.model });
  assert.ok(selection(node, { model: "missing" }).error);
  node.widgets[1].value = "off";
  node.widgets[1].options.values = ["off"];
  assert.ok(selection(node, motion).error);
  assert.deepEqual(node.events, []);
});

test("check connected settings again on apply so dynamic inputs never lose links", () => {
  const node = createNode();
  node.button.callback();
  choose(1);
  node.inputs.push({ name: "model.parameters", link: 0 });
  find(".apply").onclick();
  assert.equal(find(".apply").disabled, true);
  assert.match(find('[role="status"]').textContent, /connected/);
  assert.deepEqual(node.events, []);
  assert.ok(dialog.open);
  dialog.close();
  node.isInputConnected = i => i === 1;
  for (const name of ["model", "model.prompt", "interpolation", "interpolation.fps"]) {
    node.inputs[1] = { name };
    assert.ok(selection(node, starlight).error);
    assert.ok(selection(node, motion).error);
  }
});

test("image sections show the current choice, compare costs and apply only the chosen model", () => {
  const name = "TopazAPIImageUpscale";
  const guide = [
    { model: "Standard 2", goal: "General", tip: "Try first" },
    { model: "Art & CGI", section: "Graphics", goal: "Line art", tip: "Keep outlines" },
    { model: "Recover 3", section: "Restoration", goal: "Old scans", tip: "Try low strength" },
  ];
  extension.beforeRegisterNodeDef(null, { name, input: { required: {
    model: ["COMFY_DYNAMICCOMBO_V3", { topaz_guide: guide }],
  } } });
  const node = createNode();
  node.comfyClass = name;
  node.widgets = [
    { name: "model", value: "Recover 3", options: { values: guide.map(c => c.model) } },
    { name: "credit_estimate", modelCosts: () => ({ "Art & CGI": "Est. 1 credit", "Recover 3": "Est. 5 credits" }) },
    { name: "max_credits", value: 1 }, { name: "output_width", value: 4096 },
  ];
  extension.nodeCreated(node);
  node.button.callback();
  const [, heading, art, restoration, current] = find(".choices").children;
  assert.equal(heading.textContent, "Graphics");
  assert.equal(restoration.textContent, "Restoration");
  assert.equal(current.querySelector("input").checked, true);
  assert.equal(current.scrolled.block, "nearest");
  assert.equal(art.querySelector(".info").children[0].textContent, "Est. 1 credit");
  art.querySelector("input").onchange();
  find(".apply").onclick();
  assert.deepEqual(node.widgets.map(w => w.value), ["Art & CGI", undefined, 1, 4096]);
  assert.ok(dialog.removed);
});

function presetNode() {
  const node = createNode();
  const name = node.comfyClass = "TopazAPIImageUpscale";
  const guide = [
    { model: "Standard 2", goal: "Photo", presets: [
      { goal: "Gentle", settings: { sharpen: 0.2, denoise: 0.15 } },
      { goal: "Repair", settings: { sharpen: 0.4, denoise: 0.45 } },
    ] },
    { model: "Wonder 3.5", goal: "Scan", presets: [
      { goal: "Restoration", settings: { enhancement_strength: "medium" } },
    ] },
  ];
  extension.beforeRegisterNodeDef(null, { name, input: { required: {
    model: ["COMFY_DYNAMICCOMBO_V3", { topaz_guide: guide }],
  } } });
  const model = node.widgets[0];
  model.value = "Standard 2";
  model.options.values = guide.map(c => c.model);
  model.callback = value => {
    node.widgets = node.widgets.filter(w => !w.name.startsWith("model."));
    if (value === "Standard 2") node.widgets.push({ name: "model.sharpen", value: 0.5 }, { name: "model.denoise", value: 0.5 });
    else node.widgets.push({ name: "model.enhancement_strength", value: "high" });
  };
  model.callback(model.value);
  node.widgets.push({ name: "credit_estimate", modelCosts: () => ({ "Wonder 3.5": "Est. 2 credits" }) });
  extension.nodeCreated(node);
  node.button.callback();
  find(".presets").onclick();
  return node;
}

test("presets preview settings, apply to the current model and recognize a match on reopen", () => {
  const node = presetNode();
  const choices = find(".choices").children;
  assert.equal(choices.length, 3);
  assert.match(choices[1].querySelector(".tip").textContent, /sharpen 0.4, denoise 0.45/);
  assert.equal(choices[2].querySelector(".info").children[0].textContent, "Est. 2 credits");
  choose(1);
  assert.deepEqual(node.events, []);
  assert.equal(find(".apply").textContent, "Apply preset");
  find(".apply").onclick();
  assert.deepEqual(node.events, ["before", "after"]);
  assert.deepEqual(node.widgets.slice(2, 6).map(w => w.value), [5, true, 0.4, 0.45]);
  node.button.callback();
  find(".presets").onclick();
  assert.ok(find(".choices").children[1].querySelector("input").checked);
  assert.ok(find(".apply").disabled);
  find(".models").onclick();
  assert.equal(find(".apply").textContent, "Apply model");
  find(".cancel").onclick();
});

test("apply a new model's preset only after its controls exist and preserve other values", () => {
  const node = presetNode();
  choose(2);
  find(".apply").onclick();
  assert.equal(node.widgets[0].value, "Wonder 3.5");
  assert.equal(node.widgets.at(-1).value, "medium");
  assert.deepEqual(node.widgets.slice(2, 4).map(w => w.value), [5, true]);
  assert.deepEqual(node.events, ["before", "after"]);
});

test("presets refuse linked controls, incompatible motion and partial edits", () => {
  const node = presetNode();
  choose(2);
  node.inputs.push({ name: "model.sharpen", link: 0 });
  find(".apply").onclick();
  assert.deepEqual(node.events, []);
  assert.equal(node.widgets[0].value, "Standard 2");
  assert.match(find('[role="status"]').textContent, /connected/);
  node.inputs.pop();
  node.widgets[0].callback = () => {};
  find(".apply").onclick();
  assert.equal(node.widgets[0].value, "Standard 2");
  assert.match(find('[role="status"]').textContent, /missing/);
  dialog.close();
  const clip = createNode();
  clip.widgets[1].value = "Aion";
  assert.match(selection(clip, { ...starlight, settings: { sharpness: 2 } }).error, /Apollo/);
  const plan = selection(clip, { ...proteus, settings: { parameters: "Relative", grain: 0 } });
  assert.match(plan.error, /missing/);
});
