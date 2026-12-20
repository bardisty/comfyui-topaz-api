// Estimate locally from the graph. Never queue a job or query Topaz for a price.
const { app } = window.comfyAPI.app;
const NODE = "TopazAPIImageUpscale";
let pricing;
const fileSizes = new WeakMap();
const vueNodes = () => app.extensionManager?.setting?.get?.("Comfy.VueNodes.Enabled");
const margin = 4;
const slotHeight = () => 58 + (vueNodes() ? 0 : 2 * margin);

function connected(node, name) {
  const index = node.inputs?.findIndex((slot) => slot.name === name);
  if (index == null || index < 0) return false;
  return node.isInputConnected ? node.isInputConnected(index) : node.inputs[index].link != null;
}

function input(node, name) {
  const index = node.inputs?.findIndex((slot) => slot.name === name);
  return node.graph && index >= 0 ? node.getInputNode(index) : null;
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

// Follow only nodes whose output dimensions we understand. Arbitrary preview images
// can be stale, reduced in size, or even from a different output.
export function dimensions(node, seen = new Set()) {
  if (!node || seen.has(node) || node.mode === 2) return null;
  seen.add(node);
  const from = (name) => dimensions(input(node, name), seen);
  const get = (name) => value(node, name);
  const type = node.comfyClass ?? node.type;
  if (node.mode === 4) return null; // bypassed
  switch (type) {
    case "LoadImage":
      // A single preview doesn't tell us how many frames an animated file contains.
      return fileSize(node, get("image"));
    case "EmptyImage":
    case "EmptyLatentImage":
    case "EmptySD3LatentImage":
      return { w: get("width"), h: get("height"), batch: get("batch_size") };
    case "KSampler":
    case "KSamplerAdvanced":
      return from("latent_image");
    case "VAEDecode":
    case "VAEDecodeTiled":
      return from("samples");
    case "ImageInvert":
      return from("image");
    case "Reroute":
      return from(node.inputs?.[0]?.name);
    case "ImageScale":
      if (get("width") && get("height")) {
        return { w: get("width"), h: get("height"), batch: from("image")?.batch };
      }
      return null;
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

function positive(n) {
  return Number.isSafeInteger(n) && n > 0;
}

// Undefined means a setting is unknown. Null means only the source size is
// missing, so a manual estimate is still possible. Match dimensions.py.
function outputSize(node, source, config) {
  const w = value(node, "output_width", 0);
  const h = value(node, "output_height", 0);
  if (![w, h].every(n => Number.isSafeInteger(n) && n >= 0)) return;
  if (w && h) return { w, h, custom: true };
  const scale = value(node, "scale");
  if (!w && !h && (!positive(scale) || scale > (config?.max ?? 6))) return;
  if (!positive(source?.w) || !positive(source?.h)) return null;
  if (w) return { w, h: Math.max(1, Math.round(w * source.h / source.w)), custom: true };
  if (h) return { w: Math.max(1, Math.round(h * source.w / source.h)), h, custom: true };
  return { w: source.w * scale, h: source.h * scale };
}

export function estimate(node, source, config, model = value(node, "model")) {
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
    this.style.cssText = "display:flex;flex-direction:column;justify-content:center;gap:3px;" +
      "box-sizing:border-box;width:100%;height:58px;min-height:58px;max-height:58px;flex:0 0 auto;" +
      "padding:5px 9px;border-radius:6px;" +
      "background:var(--comfy-input-bg,#222);color:var(--input-text,#ddd);font:12px/16px system-ui;" +
      "font-variant-numeric:tabular-nums";
    this.heading = document.createElement("strong");
    this.heading.style.cssText = "white-space:pre;text-overflow:ellipsis;overflow:hidden";
    this.heading.setAttribute("aria-live", "polite");
    this.detail = document.createElement("span");
    this.detail.style.cssText = this.heading.style.cssText;
    this.manual = document.createElement("div");
    this.manual.style.cssText = "display:flex;gap:4px;align-items:center";
    this.manual.append("Input");
    this.fields = ["Width", "Height", "Batch"].map((name) => {
      const field = document.createElement("input");
      field.type = "number";
      field.min = "1";
      field.step = "1";
      field.placeholder = name;
      field.title = "Source " + name.toLowerCase() + " for estimate only. Does not change the job.";
      field.setAttribute("aria-label", field.title);
      field.style.cssText = "width:0;flex:1;min-width:0;background:var(--comfy-menu-bg,#333);" +
        "color:inherit;border:1px solid var(--border-color,#666);border-radius:4px;padding:2px 4px;font:inherit";
      field.addEventListener("input", () => this.refresh());
      this.manual.append(field);
      return field;
    });
    this.append(this.heading, this.detail, this.manual);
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
    const manual = linked && !!result.needsSource;
    // Reset a manual quote on rewiring or changes to the source's size controls.
    const settings = manual ? upstream?.widgets?.filter((w) => /^(width|height|output_width|output_height|batch_size|scale|scale_by|image)$/.test(w.name))
      .map((w) => w.value).filter((v) => typeof v === "number" || typeof v === "string") : null;
    const sourceId = JSON.stringify([upstream?.id, linked, settings]);
    if (sourceId !== this.upstreamId) {
      this.upstreamId = sourceId;
      for (const field of this.fields) field.value = "";
    }
    this.wasManual = manual;
    if (manual) {
      const [w, h, batch] = this.fields.map((f) => f.valueAsNumber);
      if (this.fields.some((f) => f.validity?.badInput || (f.value && !positive(f.valueAsNumber)))) {
        result = { title: "Use whole numbers ≥ 1", detail: "Invalid input", warn: true };
      } else if (positive(w) && positive(h)) {
        source = { w, h, batch };
        result = estimate(this.node, source, pricing);
      } else {
        result.detail = "Enter source width, height and optional batch size.";
      }
    }
    this.quotedSource = source;
    this.manualQuote = manual && positive(source?.w) && positive(source?.h);
    const { title, detail, warn } = result;
    const heading = manual ? "Manual  " + title : title;
    if (this.heading.textContent === heading && this.detail.textContent === detail) return;
    this.heading.textContent = heading;
    this.heading.style.color = warn ? "var(--p-yellow-400,#f5c542)" : "";
    this.detail.textContent = detail;
    this.detail.hidden = manual;
    this.manual.style.display = manual ? "flex" : "none";
    this.title = heading + "\n" + detail;
  }
}

if (!customElements.get?.("topaz-credit-estimate")) customElements.define("topaz-credit-estimate", CreditEstimate);
app.registerExtension({
  name: "TopazAPI.ImageEstimate",
  beforeRegisterNodeDef(_type, data) {
    if (data.name === NODE) pricing = data.input?.required?.scale?.[1];
  },
  nodeCreated(node) {
    if (node.comfyClass !== NODE || !pricing?.topaz_rates) return;
    const box = document.createElement("topaz-credit-estimate");
    box.init(node);
    const widget = node.addDOMWidget("credit_estimate", "topaz_credit_estimate", box, {
      serialize: false, hideOnZoom: false, margin, getMinHeight: slotHeight, getMaxHeight: slotHeight,
    });
    widget.serialize = false;
    // The model guide compares the same dimensions, including manual entries.
    widget.modelCosts = () => {
      box.refresh();
      const costs = {};
      for (const model of Object.keys(pricing.topaz_rates)) {
        const quote = estimate(node, box.quotedSource, pricing, model);
        costs[model] = (box.manualQuote ? "Manual  " : "") + quote.title;
      }
      return costs;
    };
    if (!vueNodes()) {
      const [width, height] = node.computeSize();
      node.setSize([Math.max(260, node.size[0], width), Math.max(node.size[1], height)]);
    }
  },
});
