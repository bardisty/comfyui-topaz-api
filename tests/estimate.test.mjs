import test from "node:test";
import assert from "node:assert/strict";

let extension, Box;
globalThis.window = { comfyAPI: { app: { app: { registerExtension: (e) => { extension = e; } } } } };
globalThis.HTMLElement = class {
  style = {};
  hidden = false;
  append() {}
  setAttribute(name, value) { this[name] = value; }
  getAttribute(name) { return this[name]; }
  addEventListener() {}
  // Real elements refuse to have these replaced.
  get prefix() { return null; }
  get children() { return []; }
  get attributes() { return []; }
};
globalThis.customElements = { define: (_, ctor) => { Box = ctor; } };
globalThis.document = {
  head: new HTMLElement(),
  createElement: (name) => name === "topaz-credit-estimate" ? new Box() : new HTMLElement(),
};
globalThis.ResizeObserver = class { observe() {} };
const { cheaperSize, dimensions, estimate } = await import("../web/estimate.js");
const pricing = {
  topaz_rates: { "Standard 2": 24, "Wonder 4": 8, "Bloom 2": 2, "High Fidelity 3": 24, "Recover 3": 4 },
  topaz_max_side: 32000, topaz_max_pixels: 178956970,
};

let id = 0;
function node(comfyClass, widgets = {}, sources = {}) {
  return {
    comfyClass, graph: {}, id: ++id,
    widgets: Object.entries(widgets).map(([name, value]) => ({ name, value })),
    inputs: Object.keys(sources).map((name) => ({ name, link: 1 })),
    getInputNode: (index) => Object.values(sources)[index],
  };
}

test("live estimate follows edits through sampler and decode, and checks the whole batch", () => {
  const latent = node("EmptyLatentImage", { width: 1024, height: 1024, batch_size: 3 });
  const sampler = node("KSampler", {}, { latent_image: latent });
  const decoded = node("VAEDecode", {}, { samples: sampler });
  const upscale = node("TopazAPIImageUpscale", { model: "Standard 2", scale: 4, max_credits: 8 });
  const read = () => estimate(upscale, dimensions(decoded), pricing);
  assert.equal(read().title, "Est. 3 credits");
  upscale.widgets[0].value = "Wonder 4";
  assert.equal(read().title, "Est. 9 credits (Over limit)");
  upscale.widgets[0].value = "Bloom 2";
  assert.equal(read().title, "Est. 27 credits (Over limit)");
  upscale.widgets[1].value = 2;
  latent.widgets[0].value = 512;
  assert.equal(read().title, "Est. 6 credits");
  latent.widgets[1].value = 20000;
  assert.equal(read().title, "Output too large");
  upscale.inputs.push({ name: "scale", link: 5 });
  assert.equal(read().title, "Estimate unavailable");
});

test("estimate widget handles file changes, manual inputs and disconnect without serializing", () => {
  const load = node("LoadImage", { image: "example.png" });
  const sources = { image: load };
  const upscale = node("TopazAPIImageUpscale", { model: "Wonder 4", scale: 2 }, sources);
  let widget, box;
  upscale.addDOMWidget = (_, type, el, options) => { box = el; widget = { type, options }; return widget; };
  upscale.size = [300, 200];
  upscale.computeSize = () => [200, 270];
  upscale.setSize = (size) => { upscale.size = size; };
  extension.beforeRegisterNodeDef(null, { name: upscale.comfyClass, input: { required: { scale: ["INT", pricing] } } });
  extension.nodeCreated(upscale);
  assert.equal(widget.serialize, false);
  assert.equal(widget.options.getMinHeight() - 2 * widget.options.margin, 58);
  assert.equal(widget.options.getMaxHeight(), widget.options.getMinHeight());
  assert.deepEqual(upscale.size, [300, 270]);
  const read = () => { box.refresh(); return box.heading.textContent; };
  assert.match(read(), /Manual/);
  load.imgs = [{ naturalWidth: 1920, naturalHeight: 1080 }];
  assert.equal(read(), "Est. 2 credits / image");
  load.imgs[0].naturalWidth = 1000;
  assert.equal(read(), "Est. 1 credit / image");
  sources.image = node("Unknown");
  assert.match(read(), /Manual/);
  box.fields.forEach((f, i) => { f.valueAsNumber = [2000, 1000, 4][i]; });
  assert.equal(read(), "Manual  Est. 4 credits");
  assert.match(box.title, /4000 × 2000 px/);
  assert.equal(box.detail.hidden, false);
  assert.match(box.detail.textContent, /4000 × 2000 px/);
  box.fields[2].validity = { badInput: true };
  assert.match(read(), /whole numbers/);
  assert.equal(box.detail.textContent, "Check Batch size.");
  assert.equal(box.fields[2]["aria-invalid"], "true");
  assert.equal(box.summary.className, "estimate-summary warning");
  box.fields[2].validity.badInput = false;
  assert.equal(read(), "Manual  Est. 4 credits");
  assert.equal(box.fields[2]["aria-invalid"], "false");
  assert.equal(box.summary.className, "estimate-summary");
  box.fields[0].value = "512.5";
  box.fields[0].valueAsNumber = 512.5;
  assert.match(read(), /whole numbers/);
  sources.image = null;
  upscale.inputs[0].link = null;
  assert.equal(read(), "1 credit per 8 output MP");
  assert.equal(box.manual.hidden, true);
});

test("cycles and runtime dimensions do not produce a stale quote", () => {
  const links = { image: null };
  const invert = node("ImageInvert", {}, links);
  links.image = invert;
  assert.equal(dimensions(invert), null);
  const source = node("EmptyImage", { width: 100, height: 100, batch_size: 2 }, { width: node("Unknown") });
  const upscale = node("TopazAPIImageUpscale", { model: "Standard 2", scale: 2 });
  assert.equal(estimate(upscale, dimensions(source), pricing).title, "1 credit per 24 output MP");
});

test("estimate-only runs can resolve wired settings but cannot supply downstream image dimensions", () => {
  const image = node("EmptyImage", { width: 1024, height: 1024, batch_size: 3 });
  const upscale = node("TopazAPIImageUpscale", {
    model: "Wonder 4", scale: 4, max_credits: 5, estimate_only: true,
  }, { image });
  const read = () => estimate(upscale, dimensions(image), pricing);
  assert.equal(read().title, "Est. 9 credits (Over limit)");
  assert.equal(dimensions(upscale), null);
  upscale.widgets[3].value = false;
  assert.deepEqual(dimensions(upscale), { w: 4096, h: 4096, batch: 3 });
  upscale.inputs.push({ name: "scale", link: 4 });
  assert.match(read().detail, /estimate_only/);
  upscale.widgets[3].value = true;
  assert.equal(read().title, "Run to estimate the full batch");
  upscale.inputs.push({ name: "estimate_only", link: 5 });
  assert.equal(read().title, "Estimate unavailable");
  upscale.inputs.splice(1, 1);
  assert.equal(dimensions(upscale), null);
});

test("Nodes 2.0 reads local image dimensions once per selection and ignores late results", (t) => {
  const images = [];
  window.comfyAPI.api = { api: { apiURL: (path) => "/api" + path } };
  globalThis.Image = class {
    constructor() { images.push(this); }
  };
  t.after(() => { delete globalThis.Image; delete window.comfyAPI.api; });
  const load = node("LoadImage", { image: "folder/a b.png [output]" });
  assert.equal(dimensions(load), null);
  assert.equal(dimensions(load), null);
  assert.equal(images.length, 1);
  assert.equal(images[0].src, "/api/view?type=output&filename=a+b.png&subfolder=folder");
  load.widgets[0].value = "other.png";
  assert.equal(dimensions(load), null);
  Object.assign(images[1], { naturalWidth: 640, naturalHeight: 480 }).onload();
  Object.assign(images[0], { naturalWidth: 2048, naturalHeight: 2048 }).onload();
  assert.deepEqual(dimensions(load), { w: 640, h: 480 });
  load.isUploading = true;
  assert.equal(dimensions(load), null);
  assert.equal(images.length, 2);
  load.isUploading = false;
  assert.equal(dimensions(load), null);
  assert.equal(images.length, 3);
  assert.match(images[2].src, /&t=/);
  images[2].onerror();
  t.mock.method(Date, "now", () => Number.MAX_SAFE_INTEGER);
  assert.equal(dimensions(load), null);
  assert.equal(images.length, 4);
  Object.assign(images[3], { naturalWidth: 2048, naturalHeight: 1536 }).onload();
  assert.deepEqual(dimensions(load), { w: 2048, h: 1536 });
});

test("subgraph inputs offer manual estimates unless scale or model is linked", (t) => {
  const app = window.comfyAPI.app.app;
  app.extensionManager = { setting: { get: () => true } };
  t.after(() => { delete app.extensionManager; });
  const upscale = node("TopazAPIImageUpscale", { model: "Bloom 2", scale: 2 }, { image: null });
  upscale.isInputConnected = (i) => i >= 0;
  let box;
  upscale.addDOMWidget = (_, type, el, options) => {
    box = el;
    assert.equal(options.getMaxHeight(), 58);
    return { type };
  };
  extension.beforeRegisterNodeDef(null, { name: upscale.comfyClass, input: { required: { scale: ["INT", pricing] } } });
  extension.nodeCreated(upscale);
  box.refresh();
  assert.equal(box.manual.hidden, false);
  for (const name of ["model", "scale"]) {
    upscale.inputs[1] = { name, get link() { throw Error("deprecated"); } };
    box.refresh();
    assert.equal(box.manual.hidden, true);
    assert.equal(box.detail.hidden, false);
    assert.match(box.detail.textContent, /runtime/);
  }
});

test("guide prices use current scale, limit and manual batch without changing the live estimate", () => {
  const upscale = node("TopazAPIImageUpscale", { model: "Standard 2", scale: 2, max_credits: 5 }, { image: null });
  Object.assign(upscale, { size: [300, 300], computeSize: () => [300, 300], setSize() {} });
  let box;
  const widget = {};
  upscale.addDOMWidget = (_, type, el) => {
    box = el;
    return widget;
  };
  extension.beforeRegisterNodeDef(null, { name: upscale.comfyClass, input: { required: { scale: ["INT", pricing] } } });
  extension.nodeCreated(upscale);
  assert.equal(widget.modelCosts()["Wonder 4"], "1 credit per 8 output MP");
  box.fields.forEach((field, i) => { field.valueAsNumber = [1024, 1024, 2][i]; });
  upscale.widgets[1].value = 4;
  assert.deepEqual(widget.modelCosts(), {
    "Standard 2": "Manual  Est. 2 credits",
    "Wonder 4": "Manual  Est. 6 credits (Over limit)",
    "Bloom 2": "Manual  Est. 18 credits (Over limit)",
    "High Fidelity 3": "Manual  Est. 2 credits",
    "Recover 3": "Manual  Est. 10 credits (Over limit)",
  });
  assert.equal(box.heading.textContent, "Manual  Est. 2 credits");
  assert.equal(upscale.widgets[0].value, "Standard 2");
  upscale.inputs.push({ name: "scale", link: 7 });
  assert.equal(widget.modelCosts()["Wonder 4"], "Estimate unavailable");
});

test("setting both output sizes keeps manual entries and still counts the batch", () => {
  const source = node("Unknown", { width: 64 });
  const sources = { image: source };
  const upscale = node("TopazAPIImageUpscale", {
    model: "Bloom 2", scale: 2, output_width: 0, output_height: 0 }, sources);
  Object.assign(upscale, { size: [300, 300], computeSize: () => [300, 300], setSize() {} });
  const widget = {};
  let box;
  upscale.addDOMWidget = (_, type, el) => { box = el; return widget; };
  extension.beforeRegisterNodeDef(null, { name: upscale.comfyClass, input: { required: { scale: ["INT", pricing] } } });
  extension.nodeCreated(upscale);
  const edit = (key, value) => { upscale.widgets.find(w => w.name === key).value = value; };
  const read = () => { box.refresh(); return box.heading.textContent; };
  const type = values => box.fields.forEach((field, i) => { field.value = String(values[i] ?? ""); field.valueAsNumber = values[i] ?? NaN; });
  read();
  type([1024, 1024, 8]);
  assert.equal(read(), "Manual  Est. 24 credits");
  assert.ok(box.labels.every(label => !label.hidden));
  edit("output_width", 2048);
  assert.equal(read(), "Manual  Est. 24 credits");
  // The text stays the same here, so only the fields show the change.
  edit("output_height", 2048);
  assert.equal(read(), "Manual  Est. 24 credits");
  assert.equal(box.manual.hidden, false);
  assert.deepEqual(box.labels.map(label => !!label.hidden), [true, true, false]);
  assert.equal(widget.modelCosts()["Standard 2"], "Manual  Est. 8 credits");
  type([]);
  assert.equal(read(), "Est. 3 credits / image");
  type([undefined, undefined, 2]);
  assert.equal(read(), "Manual  Est. 6 credits");
  edit("output_height", 0);
  assert.match(read(), /output MP/);
  assert.deepEqual(box.fields.map(field => field.value), ["", "", "2"]);
  source.widgets[0].value = 128;
  read();
  assert.deepEqual(box.fields.map(field => field.value), ["", "", ""]);
  type([512, 512, 3]);
  sources.image = node("EmptyImage", { width: 512, height: 512, batch_size: 1 });
  edit("output_width", 0);
  assert.equal(read(), "Est. 1 credit");
  assert.equal(box.manual.hidden, true);
});

test("a slightly smaller size is offered only when it saves a credit", () => {
  const settings = { model: "Bloom 2", scale: 2, output_width: 0, output_height: 0 };
  const offer = (changes, source) => cheaperSize(node("TopazAPIImageUpscale", { ...settings, ...changes }), source, pricing);
  assert.deepEqual(offer({}, { w: 1024, h: 1024 }), { side: "output_width", size: 2000, w: 2000, h: 2000, each: 2 });
  assert.deepEqual(offer({}, { w: 832, h: 1216 }), { side: "output_width", size: 1654, w: 1654, h: 2417, each: 2 });
  assert.deepEqual(offer({ output_height: 2048 }, { w: 1216, h: 832 }),
    { side: "output_height", size: 2026, w: 2961, h: 2026, each: 3 });
  assert.equal(offer({ model: "Wonder 4", scale: 4 }, { w: 1024, h: 1024 }).each, 2);
  for (const [changes, source] of [
    [{ model: "Standard 2" }, { w: 1024, h: 1024 }], // already one credit
    [{}, { w: 1536, h: 640 }], // more than 5% over the step
    [{ scale: 1 }, { w: 2048, h: 2048 }], // would shrink the source
    [{ output_width: 2048, output_height: 2048 }, { w: 1024, h: 1024 }], // exact size requested
    [{}, null], [{ scale: 6 }, { w: 9000, h: 9000 }],
  ]) assert.equal(offer(changes, source), null);
  const wired = node("TopazAPIImageUpscale", settings, { output_width: node("Unknown") });
  assert.equal(cheaperSize(wired, { w: 1024, h: 1024 }, pricing), null);
});

test("choosing the cheaper size edits one control in one undo step", () => {
  const source = node("EmptyImage", { width: 1024, height: 1024, batch_size: 2 });
  const upscale = node("TopazAPIImageUpscale", {
    model: "Bloom 2", scale: 2, output_width: 0, output_height: 0 }, { image: source });
  Object.assign(upscale, { size: [300, 300], computeSize: () => [300, 300], setSize() {} });
  const log = [];
  Object.assign(upscale.graph, { beforeChange: () => log.push("before"), afterChange: () => log.push("after") });
  upscale.onWidgetChanged = (...args) => log.push(args.slice(0, 3));
  let box;
  upscale.addDOMWidget = (_, type, el) => { box = el; return {}; };
  extension.beforeRegisterNodeDef(null, { name: upscale.comfyClass, input: { required: { scale: ["INT", pricing] } } });
  extension.nodeCreated(upscale);
  box.refresh();
  assert.equal(box.saving.hidden, false);
  assert.equal(box.saving.textContent, "Use 2000 × 2000 for 4 credits");
  box.saving.onclick();
  assert.deepEqual(log, ["before", ["output_width", 2000, 0], "after"]);
  assert.equal(box.saving.hidden, true);
  assert.equal(box.heading.textContent, "Est. 4 credits");
});

test("newer samplers, image scaling and bypassed nodes keep the input size known", () => {
  const latent = node("EmptyFlux2LatentImage", { width: 833, height: 1216, batch_size: 2 });
  const sampler = node("SamplerCustomAdvanced", {}, { latent_image: latent });
  const decoded = node("VAEDecode", {}, { samples: sampler });
  assert.deepEqual(dimensions(decoded), { w: 833, h: 1216, batch: 2 });
  // Python rounds 1249.5 to 1250 and 2082.5 to 2082.
  const by = node("ImageScaleBy", { scale_by: 1.5 }, { image: decoded });
  assert.deepEqual(dimensions(by), { w: 1250, h: 1824, batch: 2 });
  by.widgets[0].value = 2.5;
  assert.deepEqual(dimensions(by), { w: 2082, h: 3040, batch: 2 });
  by.inputs.push({ name: "scale_by", link: 9 });
  assert.equal(dimensions(by), null);
  const scale = node("ImageScale", { width: 0, height: 608 }, { image: decoded });
  assert.deepEqual(dimensions(scale), { w: 416, h: 608, batch: 2 });
  scale.widgets[1].value = 0;
  assert.deepEqual(dimensions(scale), { w: 833, h: 1216, batch: 2 });
  assert.equal(dimensions(node("ImageScale", { width: 512, height: 0 }, { image: node("Unknown") })), null);
  const invert = node("ImageInvert", {}, { image: scale });
  Object.assign(scale, { mode: 4 });
  Object.assign(scale.inputs[0], { type: "IMAGE" });
  Object.assign(invert.inputs[0], { type: "IMAGE" });
  assert.deepEqual(dimensions(invert), { w: 833, h: 1216, batch: 2 });
  scale.inputs[0].type = "LATENT";
  assert.equal(dimensions(invert), null);
});

test("one long edge prices portrait and landscape images alike", () => {
  const source = node("EmptyImage", { width: 1280, height: 720, batch_size: 1 });
  const upscale = node("TopazAPIImageUpscale", {
    model: "Bloom 2", scale: 6, output_width: 0, output_height: 0, output_long_edge: 2048 }, { image: source });
  const edit = (key, value) => { upscale.widgets.find(w => w.name === key).value = value; };
  const read = () => estimate(upscale, dimensions(source), pricing);
  assert.deepEqual(dimensions(upscale), { w: 2048, h: 1152, batch: 1 });
  assert.equal(read().title, "Est. 2 credits");
  source.widgets[0].value = 720;
  source.widgets[1].value = 1280;
  assert.deepEqual(dimensions(upscale), { w: 1152, h: 2048, batch: 1 });
  assert.equal(read().title, "Est. 2 credits");
  assert.equal(estimate(upscale, null, pricing).needsSource, true);
  edit("output_long_edge", 1920);
  assert.deepEqual(cheaperSize(upscale, dimensions(source), pricing),
    { side: "output_long_edge", size: 1885, w: 1060, h: 1885, each: 1 });
  edit("output_width", 1000);
  assert.match(read().detail, /not both/);
  assert.equal(read().warn, true);
  assert.equal(dimensions(upscale), null);
  assert.equal(cheaperSize(upscale, { w: 720, h: 1280 }, pricing), null);
  edit("output_width", 0);
  upscale.inputs.push({ name: "output_long_edge", link: 3 });
  assert.equal(read().unavailable, true);
});

test("the last run's input fills in an unknown source until it changes or is edited", () => {
  const app = window.comfyAPI.app.app;
  app.graph = { id: "workflow" };
  class Upscale {}
  extension.beforeRegisterNodeDef(Upscale, { name: "TopazAPIImageUpscale", input: { required: { scale: ["INT", pricing] } } });
  const source = node("Subgraph", { width: 64 });
  const make = () => {
    const upscale = Object.assign(new Upscale(), node("TopazAPIImageUpscale", {
      model: "Bloom 2", scale: 2, output_width: 0, output_height: 0 }, { image: source }));
    Object.assign(upscale, { id: "shared", size: [300, 300], computeSize: () => [300, 300], setSize() {} });
    const widget = {};
    let box;
    upscale.addDOMWidget = (_, type, el) => { box = el; return widget; };
    extension.nodeCreated(upscale);
    for (const field of box.fields) {
      field.value = "";
      Object.defineProperty(field, "valueAsNumber", { get: () => field.value === "" ? NaN : Number(field.value) });
    }
    const read = () => { box.refresh(); return box.heading.textContent; };
    return { upscale, widget, box, read, fields: () => box.fields.map(field => field.value) };
  };
  const { upscale, widget, box, read, fields } = make();
  assert.match(read(), /^Manual  1 credit per/);
  upscale.onExecuted({ text: ["report"], topaz_input: [[1024, 1024, 2]] });
  assert.equal(box.heading.textContent, "Last run  Est. 6 credits");
  assert.deepEqual(fields(), ["1024", "1024", "2"]);
  assert.equal(widget.modelCosts()["Wonder 4"], "Last run  Est. 2 credits");
  assert.equal(box.saving.textContent, "Use 2000 × 2000 for 4 credits");
  // Switching workflow tabs recreates the node.
  const again = make();
  assert.equal(again.read(), "Last run  Est. 6 credits");
  // A changed source clears the size. Changing it back restores what that source produced.
  source.widgets[0].value = 128;
  assert.match(read(), /output MP/);
  assert.deepEqual(fields(), ["", "", ""]);
  source.widgets[0].value = 64;
  assert.equal(read(), "Last run  Est. 6 credits");
  box.fields[2].value = "5";
  box.edited = true;
  assert.equal(read(), "Manual  Est. 15 credits");
  upscale.onExecuted({ topaz_input: [[512, 512, 1], [512, 512, 1]] });
  assert.equal(read(), "Last run  Est. 1 credit / image");
  upscale.onExecuted({ topaz_input: [[512, 512, 1], [640, 512, 1]] });
  assert.match(read(), /^Manual  1 credit per/);
  upscale.onExecuted({ topaz_input: [[512, 512, 1]] });
  upscale.onExecuted({ text: ["A server from before the update"] });
  assert.equal(read(), "Last run  Est. 1 credit");
});

test("manual prices reject invalid dimensions and out-of-range scale", () => {
  const upscale = node("TopazAPIImageUpscale", { model: "Bloom 2", scale: 2 });
  assert.doesNotMatch(estimate(upscale, { w: 0.5, h: 512 }, pricing).title, /Est\./);
  upscale.widgets[1].value = 7;
  assert.equal(estimate(upscale, { w: 512, h: 512 }, pricing).unavailable, true);
});

test("chained estimates require valid source dimensions and integer scales", () => {
  const source = node("EmptyImage", { width: 1000, height: 500, batch_size: 2 });
  const first = node("TopazAPIImageUpscale", { scale: 2 }, { image: source });
  assert.deepEqual(dimensions(first), { w: 2000, h: 1000, batch: 2 });
  for (const scale of [0.5, 7, 0, undefined]) {
    first.widgets[0].value = scale;
    assert.equal(dimensions(first), null);
  }
  first.widgets[0].value = 2;
  source.widgets[0].value = 10.5;
  assert.equal(dimensions(first), null);
});

test("custom image sizes drive pricing, aspect hints and downstream dimensions", () => {
  const source = node("EmptyImage", { width: 1280, height: 720, batch_size: 2 });
  const upscale = node("TopazAPIImageUpscale", {
    model: "Bloom 2", scale: 6, max_credits: 2, output_width: 1000, output_height: 0, crop_to_fill: false,
  }, { image: source });
  const read = () => estimate(upscale, dimensions(source), pricing);
  const edit = (key, value) => { upscale.widgets.find(w => w.name === key).value = value; };
  assert.deepEqual(dimensions(upscale), { w: 1000, h: 563, batch: 2 });
  assert.equal(read().title, "Est. 2 credits");
  edit("output_width", 0);
  edit("output_height", 1080);
  assert.deepEqual(dimensions(upscale), { w: 1920, h: 1080, batch: 2 });
  assert.equal(read().title, "Est. 4 credits (Over limit)");
  edit("output_width", 1080);
  assert.match(read().detail, /1080 × 1080.*Letterbox/);
  edit("crop_to_fill", true);
  assert.match(read().detail, /Crop/);
  assert.equal(read().warn, false);
  assert.equal(estimate(upscale, null, pricing).title, "Est. 1 credit / image");
  edit("output_height", 32000);
  edit("output_width", 32000);
  assert.equal(read().title, "Output too large");
  upscale.inputs.push({ name: "output_height", link: 4 });
  assert.equal(read().unavailable, true);
  assert.equal(dimensions(upscale), null);
});

test("model comparison uses custom pixel count without relying on a connected scale", () => {
  const source = node("EmptyImage", { width: 100, height: 100, batch_size: 2 });
  const upscale = node("TopazAPIImageUpscale", {
    model: "Standard 2", scale: 1, output_width: 3000, output_height: 0,
  }, { image: source, scale: node("Unknown") });
  let widget;
  upscale.addDOMWidget = () => widget = {};
  upscale.size = [340, 300];
  upscale.setSize = () => {};
  upscale.computeSize = () => upscale.size;
  extension.beforeRegisterNodeDef(null, { name: upscale.comfyClass, input: { required: { scale: ["INT", pricing] } } });
  extension.nodeCreated(upscale);
  assert.deepEqual(widget.modelCosts(), {
    "Standard 2": "Est. 2 credits", "Wonder 4": "Est. 4 credits", "Bloom 2": "Est. 10 credits",
    "High Fidelity 3": "Est. 2 credits", "Recover 3": "Est. 6 credits",
  });
});

test("indirect image loads show progress and stop retrying a missing file", (t) => {
  const images = [];
  let now = 0;
  t.mock.method(Date, "now", () => now);
  window.comfyAPI.api = { api: { apiURL: (path) => path } };
  globalThis.Image = class { constructor() { images.push(this); } };
  t.after(() => { delete globalThis.Image; delete window.comfyAPI.api; });
  const load = node("LoadImage", { image: "missing.tiff" });
  const middle = node("ImageInvert", {}, { image: load });
  const upscale = node("TopazAPIImageUpscale", { model: "Wonder 4", scale: 2 }, { image: middle });
  extension.beforeRegisterNodeDef(null, { name: upscale.comfyClass, input: { required: { scale: ["INT", pricing] } } });
  const box = new Box();
  box.init(upscale);
  box.refresh();
  assert.equal(box.heading.textContent, "Reading image size…");
  for (let i = 0; i < 3; i++) {
    images[i].onerror();
    now += 6000;
    box.refresh();
  }
  assert.equal(images.length, 3);
  assert.equal(box.manual.hidden, false);
});
