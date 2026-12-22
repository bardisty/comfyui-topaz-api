import { addPanelWidget, panelBody, setControl, undoStep } from "./node_panel.js";

// Estimate locally from the graph. Never queue a job or query Topaz for a price.
const { app } = window.comfyAPI.app;
const NODE = "TopazAPIImageUpscale";
const manualLabels = ["Width", "Height", "Batch size"];
let pricing;
const fileSizes = new WeakMap();
const panels = new WeakMap();
// The input each node received in its last run, for sources that only resolve at run time.
// Keyed by ID so it survives switching workflow tabs. Never saved with the workflow.
const lastInputs = new Map();
const nodeKey = node => [app.graph?.id, node.graph?.id, node.id].join(":");

function connected(node, name) {
  const index = node.inputs?.findIndex((slot) => slot.name === name);
  if (index == null || index < 0) return false;
  return node.isInputConnected ? node.isInputConnected(index) : node.inputs[index].link != null;
}

function input(node, name) {
  const index = node.inputs?.findIndex((slot) => slot.name === name);
  let source = node.graph && index >= 0 ? node.getInputNode(index) : null;
  // ComfyUI passes a bypassed node's first input of the same type straight through.
  const { type } = node.inputs?.[index] ?? {};
  for (let i = 0; source?.mode === 4 && i < 100; i++) {
    const through = source.inputs?.findIndex((slot) => slot.type === type) ?? -1;
    source = through < 0 ? null : source.getInputNode(through);
  }
  return source;
}

// A connected widget's stored value may be unrelated to the value it will receive.
function value(node, name, fallback) {
  if (connected(node, name)) return undefined;
  const widget = node.widgets?.find((widget) => widget.name === name);
  return widget ? widget.value : fallback;
}

// Nodes 2.0 displays its own preview without populating node.imgs. In that case
// read the selected file through ComfyUI's local view endpoint, once per selection.
function fileSize(node, file) {
  if (node.isUploading) {
    // The file picker already contains the new name, but /view can still
    // return the previous contents (or a 404) until the upload completes.
    fileSizes.set(node, { uploading: true });
    return null;
  }
  if (!file) {
    fileSizes.delete(node);
    return null;
  }
  const preview = node.imgs?.[0];
  if (preview?.naturalWidth && preview.naturalHeight) {
    fileSizes.delete(node);
    return { w: preview.naturalWidth, h: preview.naturalHeight };
  }
  const api = window.comfyAPI.api?.api;
  if (typeof file !== "string" || !api?.apiURL) return null;
  let cached = fileSizes.get(node);
  if (cached?.file !== file || cached.retryAt <= Date.now()) {
    const retries = cached?.file === file ? cached.retries + 1 : 0;
    const refresh = cached?.uploading || retries > 0;
    cached = { file, size: null, loading: true, retries };
    fileSizes.set(node, cached);
    const suffix = file.match(/ \[(input|output|temp)\]$/);
    const path = (suffix ? file.slice(0, -suffix[0].length) : file).replaceAll("\\", "/");
    const parts = path.split("/");
    const query = new URLSearchParams({
      type: suffix?.[1] ?? "input", filename: parts.pop(), subfolder: parts.join("/"),
    });
    const img = new Image();
    if (refresh) query.set("t", String(Date.now()));
    img.onload = () => {
      cached.loading = false;
      cached.size = { w: img.naturalWidth, h: img.naturalHeight };
    };
    img.onerror = () => {
      cached.loading = false;
      if (retries < 2) cached.retryAt = Date.now() + 5000;
    };
    img.src = api.apiURL("/view?" + query);
  }
  return cached.size;
}

function positive(n) {
  return Number.isSafeInteger(n) && n > 0;
}

// Python rounds ties to the even number.
function round(n) {
  const whole = Math.floor(n);
  return n - whole === 0.5 ? whole + whole % 2 : Math.round(n);
}

// Follow only nodes whose output dimensions we understand. Arbitrary preview images
// can be stale, reduced in size, or even from a different output.
export function dimensions(node, seen = new Set()) {
  if (!node || seen.has(node) || node.mode === 2) return null;
  seen.add(node);
  const from = (name) => dimensions(input(node, name), seen);
  const get = (name) => value(node, name);
  const type = node.comfyClass ?? node.type;
  switch (type) {
    case "LoadImage":
    case "LoadImageOutput":
      // A single preview doesn't tell us how many frames an animated file contains.
      return fileSize(node, get("image"));
    case "EmptyImage":
    case "EmptyLatentImage":
    case "EmptySD3LatentImage":
    case "EmptyFlux2LatentImage":
    case "EmptyHunyuanImageLatent":
      return { w: get("width"), h: get("height"), batch: get("batch_size") };
    case "KSampler":
    case "KSamplerAdvanced":
    case "SamplerCustom":
    case "SamplerCustomAdvanced":
      return from("latent_image");
    case "VAEDecode":
    case "VAEDecodeTiled":
      return from("samples");
    case "ImageInvert":
      return from("image");
    case "Reroute":
      return from(node.inputs?.[0]?.name);
    case "ImageScale": {
      const [w, h, source] = [get("width"), get("height"), from("image")];
      if (w && h) return { w, h, batch: source?.batch };
      // One side at 0 keeps the proportions, and both leave the image alone.
      if (w === 0 && h === 0) return source;
      if (!positive(w || h) || !positive(source?.w) || !positive(source?.h)) return null;
      return w ? { ...source, w, h: Math.max(1, round(source.h * w / source.w)) }
        : { ...source, w: Math.max(1, round(source.w * h / source.h)), h };
    }
    case "ImageScaleBy": {
      const [by, source] = [get("scale_by"), from("image")];
      if (!(by > 0) || !positive(source?.w) || !positive(source?.h)) return null;
      return { ...source, w: round(source.w * by), h: round(source.h * by) };
    }
    case NODE: {
      // An estimate returns no image for a downstream upscale. A connected
      // switch can also change the branch at execution time.
      if (value(node, "estimate_only", false) !== false) return null;
      const source = from("image");
      const size = outputSize(node, source, pricing);
      return size ? { w: size.w, h: size.h, batch: source?.batch } : null;
    }
    default:
      return null;
  }
}

// Undefined means a setting is unknown. Null means only the source size is
// missing, so a manual estimate is still possible. Match dimensions.py.
function outputSize(node, source, config) {
  let w = value(node, "output_width", 0);
  let h = value(node, "output_height", 0);
  const edge = value(node, "output_long_edge", 0);
  if (![w, h, edge].every(n => Number.isSafeInteger(n) && n >= 0)) return;
  if (edge) {
    if (w || h) return;
    if (!positive(source?.w) || !positive(source?.h)) return null;
    if (source.w >= source.h) w = edge;
    else h = edge;
  }
  if (w && h) return { w, h, custom: true };
  const scale = value(node, "scale");
  if (!w && !h && (!positive(scale) || scale > (config?.max ?? 6))) return;
  if (!positive(source?.w) || !positive(source?.h)) return null;
  if (w) return { w, h: Math.max(1, Math.round(w * source.h / source.w)), custom: true };
  if (h) return { w: Math.max(1, Math.round(h * source.w / source.h)), h, custom: true };
  return { w: source.w * scale, h: source.h * scale };
}

export function estimate(node, source, config, model = value(node, "model")) {
  if (value(node, "output_long_edge", 0) && (value(node, "output_width", 0) || value(node, "output_height", 0))) {
    return { title: "Choose one size setting", warn: true, conflict: true,
      detail: "Set output_long_edge, or output_width and output_height, but not both." };
  }
  const rate = config.topaz_rates[model];
  const target = outputSize(node, source, config);
  if (!positive(rate) || target === undefined) {
    const active = value(node, "estimate_only") === true;
    const title = active ? "Run to estimate the full batch" : "Estimate unavailable";
    const detail = active ? "Model or size set at runtime" : "Model or size set at runtime. Try estimate_only.";
    return { title, detail, unavailable: true };
  }
  if (!target) {
    return { title: "1 credit per " + rate + " output MP", detail: "Connect an image to estimate cost", needsSource: true };
  }
  const { w, h } = target;
  const size = w + " × " + h;
  if (Math.max(w, h) > config.topaz_max_side || w * h > config.topaz_max_pixels) {
    return { title: "Output too large", detail: size + "  Reduce output size", warn: true };
  }
  const batch = positive(source?.batch) ? source.batch : null;
  const each = Math.ceil(w * h / (rate * 1e6));
  const total = each * (batch ?? 1);
  const limit = value(node, "max_credits");
  const warn = limit > 0 && total > limit;
  const units = total === 1 ? " credit" : " credits";
  const title = "Est. " + total + units + (batch ? "" : " / image") + (warn ? " (Over limit)" : "");
  let detail = (target.custom ? "Custom  " : "") + size + " px";
  if (batch > 1) detail += "   " + batch + " images × " + each + " cr";
  if (source?.w && source.h && value(node, "output_width") && value(node, "output_height")
      && w * source.h !== h * source.w && !connected(node, "crop_to_fill")) {
    detail += value(node, "crop_to_fill") ? "   Crop" : "   Letterbox";
  }
  return { title, detail, warn };
}

// Each image rounds up to a whole credit. A 1 MP image at 2× or 4× usually lands
// just over a step, so trimming up to 5% per side can save a credit.
export function cheaperSize(node, source, config) {
  if (["model", "scale", "output_width", "output_height", "output_long_edge"].some(name => connected(node, name))) return null;
  const rate = config.topaz_rates[value(node, "model")];
  const target = outputSize(node, source, config);
  const byEdge = !!value(node, "output_long_edge", 0);
  const byHeight = byEdge ? source?.h > source?.w : !!value(node, "output_height", 0);
  if (!positive(rate) || !target || !positive(source?.w) || !positive(source?.h)
      || (byHeight && value(node, "output_width", 0))
      || Math.max(target.w, target.h) > config.topaz_max_side || target.w * target.h > config.topaz_max_pixels) return null;
  const each = Math.ceil(target.w * target.h / (rate * 1e6)) - 1;
  if (each < 1) return null;
  const limit = each * rate * 1e6;
  const [side, start, across, along] = byHeight ? ["output_height", target.h, source.w, source.h]
    : ["output_width", target.w, source.h, source.w];
  let size = Math.min(start, Math.ceil(Math.sqrt(limit * along / across)));
  const other = () => Math.max(1, Math.round(size * across / along));
  while (size * other() > limit) size--;
  if (size < start * 0.95 || size < along) return null;
  const [w, h] = byHeight ? [other(), size] : [size, other()];
  return { side: byEdge ? "output_long_edge" : side, size, w, h, each };
}

// DOM lifecycle covers graph switches, deletion and undo. Sampling just the visible
// widget also catches edits several nodes upstream without wrapping their callbacks.
class CreditEstimate extends HTMLElement {
  connectedCallback() {
    clearInterval(this.timer);
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 300);
  }

  disconnectedCallback() {
    clearInterval(this.timer);
  }

  init(node) {
    this.node = node;
    this.body = panelBody(this, "Image credit estimate");
    this.summary = document.createElement("div");
    this.summary.className = "estimate-summary";
    this.summary.setAttribute("role", "status");
    this.heading = document.createElement("strong");
    this.detail = document.createElement("span");
    this.summary.append(this.heading, this.detail);
    this.saving = document.createElement("button");
    this.saving.type = "button";
    this.saving.hidden = true;
    this.saving.onclick = () => {
      const { side, size } = this.cheaper;
      undoStep(node, () => setControl(node, side, size));
      this.refresh();
    };
    this.manual = document.createElement("div");
    this.manual.className = "source-inputs";
    this.manual.hidden = true;
    this.labels = [];
    this.fields = manualLabels.map(name => {
      const field = document.createElement("input");
      field.type = "number";
      field.min = "1";
      field.step = "1";
      const label = document.createElement("label");
      label.textContent = name;
      field.title = "Source " + name.toLowerCase() + " for estimate only. Does not change the job.";
      field.addEventListener("input", () => {
        this.edited = true;
        this.refresh();
      });
      label.append(field);
      this.manual.append(label);
      this.labels.push(label);
      return field;
    });
    this.body.append(this.summary, this.saving, this.manual);
  }

  refresh() {
    const upstream = input(this.node, "image");
    const visited = new Set();
    let source = dimensions(upstream, visited);
    let result = estimate(this.node, source, pricing);
    const linked = connected(this.node, "image");
    const loading = Array.from(visited).some((node) => {
      const file = fileSizes.get(node);
      return file?.uploading || (file?.loading && !this.wasManual);
    });
    if (result.needsSource && loading) {
      result = { title: "Reading image size…", detail: "Waiting for Load Image", unavailable: true };
    }
    // With both output sizes set, only the batch size of an unknown source affects the price.
    const batchOnly = linked && !source && !loading && !result.needsSource && !result.unavailable && !result.conflict;
    const manual = batchOnly || (linked && !!result.needsSource);
    // Reset a manual quote on rewiring or changes to the source's size controls.
    // This node's own sizes don't change its input, so they keep the entries.
    const settings = source ? null : upstream?.widgets?.filter((w) => /^(width|height|output_width|output_height|output_long_edge|batch_size|scale|scale_by|image)$/.test(w.name))
      .map((w) => w.value).filter((v) => typeof v === "number" || typeof v === "string");
    const sourceId = JSON.stringify([upstream?.id, linked, !source, settings]);
    if (sourceId !== this.upstreamId) {
      this.upstreamId = sourceId;
      this.edited = false;
      for (const field of this.fields) field.value = "";
    }
    const last = manual && !this.edited ? lastInputs.get(nodeKey(this.node)) : null;
    const fromRun = last?.sourceId === sourceId;
    if (fromRun) {
      this.fields.forEach((field, i) => {
        const text = String(last.values[i] ?? "");
        if (field.value !== text) field.value = text;
      });
    }
    this.wasManual = manual;
    if (manual) {
      const [w, h, batch] = this.fields.map((f) => f.valueAsNumber);
      const invalid = manualLabels.filter((_, i) => {
        if (batchOnly && i < 2) return false;
        const f = this.fields[i];
        const bad = !!f.validity?.badInput || (!!f.value && !positive(f.valueAsNumber));
        if (f.getAttribute("aria-invalid") !== String(bad)) f.setAttribute("aria-invalid", String(bad));
        return bad;
      });
      if (invalid.length) {
        result = { title: "Use whole numbers ≥ 1", detail: "Check " + invalid.join(", ") + ".", warn: true };
      } else if (positive(w) && positive(h) || batchOnly && positive(batch)) {
        source = { w, h, batch };
        result = estimate(this.node, source, pricing);
      } else if (!batchOnly) {
        result.detail = "Enter the input size. Batch size is optional.";
      }
    }
    this.manual.hidden = !manual;
    for (const label of this.labels.slice(0, 2)) label.hidden = batchOnly;
    this.quotedSource = source;
    this.sourceLabel = manual && source ? (fromRun ? "Last run  " : "Manual  ") : "";
    this.offerSaving();
    const { title, detail, warn } = result;
    const heading = (this.sourceLabel || (manual && !batchOnly ? "Manual  " : "")) + title;
    if (this.heading.textContent === heading && this.detail.textContent === detail) return;
    this.heading.textContent = heading;
    this.summary.className = warn ? "estimate-summary warning" : "estimate-summary";
    this.detail.textContent = detail;
    this.title = heading + "\n" + detail;
  }

  // Items of a list input can differ in size. Then no single size describes the next run.
  ran(inputs) {
    if (!Array.isArray(inputs) || !inputs.length) return;
    this.refresh();
    const [[w, h, batch]] = inputs;
    const same = inputs.every(item => item[0] === w && item[1] === h);
    if (same && [w, h, batch].every(positive)) {
      lastInputs.set(nodeKey(this.node), { sourceId: this.upstreamId, values: inputs.length > 1 ? [w, h] : [w, h, batch] });
    } else {
      lastInputs.delete(nodeKey(this.node));
    }
    this.edited = false;
    for (const field of this.fields) field.value = "";
    this.refresh();
  }

  offerSaving() {
    const offer = this.cheaper = cheaperSize(this.node, this.quotedSource, pricing);
    this.saving.hidden = !offer;
    if (!offer) return;
    const { side, size, w, h, each } = offer;
    const batch = positive(this.quotedSource.batch) ? this.quotedSource.batch : null;
    const total = each * (batch ?? 1);
    const label = `Use ${w} × ${h} for ${total} ${total === 1 ? "credit" : "credits"}${batch ? "" : " / image"}`;
    if (this.saving.textContent === label) return;
    this.saving.textContent = label;
    this.saving.title = `Sets ${side} to ${size}, which overrides scale. Set it back to 0 to use scale again.`;
  }
}

if (!customElements.get?.("topaz-credit-estimate")) customElements.define("topaz-credit-estimate", CreditEstimate);
app.registerExtension({
  name: "TopazAPI.ImageEstimate",
  beforeRegisterNodeDef(type, data) {
    if (data.name !== NODE) return;
    pricing = data.input?.required?.scale?.[1];
    if (!type) return;
    const onExecuted = type.prototype.onExecuted;
    type.prototype.onExecuted = function (message) {
      onExecuted?.apply(this, arguments);
      panels.get(this)?.ran(message?.topaz_input);
    };
  },
  nodeCreated(node) {
    if (node.comfyClass !== NODE || !pricing?.topaz_rates) return;
    const box = document.createElement("topaz-credit-estimate");
    box.init(node);
    panels.set(node, box);
    const widget = addPanelWidget(node, "credit_estimate", "topaz_credit_estimate", box, box.body, {
      min: 58, max: 240, margin: 4, minWidth: 260,
    });
    // The model guide compares the same dimensions, including manual entries.
    widget.modelCosts = () => {
      box.refresh();
      const costs = {};
      for (const model of Object.keys(pricing.topaz_rates)) {
        const quote = estimate(node, box.quotedSource, pricing, model);
        costs[model] = box.sourceLabel + quote.title;
      }
      return costs;
    };
  },
});
