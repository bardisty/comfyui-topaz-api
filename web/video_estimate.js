const { app } = window.comfyAPI.app;
const NODE = "TopazAPIVideoUpscale";
const vueNodes = () => app.extensionManager?.setting?.get?.("Comfy.VueNodes.Enabled");
const height = () => vueNodes() ? 124 : 136;

function linked(node, index) {
  return node.isInputConnected ? node.isInputConnected(index) : node.inputs[index].link != null;
}

// Never evaluate a workflow to get a quote. Only the native loader and unlinked
// settings describe the actual input without executing upstream nodes.
export function previewData(node) {
  const i = node.inputs?.findIndex(input => input.name === "video");
  if (!(i >= 0) || !linked(node, i)) return null;
  const source = node.getInputNode(i);
  if (source?.comfyClass !== "LoadVideo" || source.mode || source.isUploading) return null;
  if (source.inputs?.some((_, j) => linked(source, j))) return null;
  const file = source.widgets?.find(w => w.name === "file")?.value;
  if (typeof file !== "string" || !file.toLowerCase().endsWith(".mp4")) return null;
  const data = { file, model: {}, interpolation: {} };
  const fields = ["resolution", "encoder", "compression", "max_credits"];
  const relevant = name => fields.includes(name) || /^(model|interpolation)(\.|$)/.test(name);
  if (node.inputs.some((input, j) => relevant(input.name) && linked(node, j))) return null;
  for (const { name, value } of node.widgets ?? []) {
    if (!relevant(name)) continue;
    const [group, key] = name.split(".");
    if (fields.includes(group)) data[group] = value;
    else data[group][key ?? group] = value;
  }
  return data.model.model && data.interpolation.interpolation ? data : null;
}

class VideoEstimate extends HTMLElement {
  connectedCallback() {
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 350);
  }

  disconnectedCallback() {
    clearInterval(this.timer);
  }

  init(node) {
    this.node = node;
    this.style.cssText = "display:flex;flex-direction:column;gap:5px;padding:5px 8px;width:100%;height:124px;" +
      "min-height:124px;max-height:124px;" +
      "box-sizing:border-box;border-radius:6px;background:var(--comfy-input-bg,#222);" +
      "color:var(--input-text,#ddd);font:12px/16px system-ui;font-variant-numeric:tabular-nums";
    this.button = document.createElement("button");
    this.button.type = "button";
    this.button.textContent = "Estimate credits";
    this.button.title = "Send video metadata, settings and any prompt to Topaz. No upload or credit reservation.";
    this.button.style.cssText = "padding:4px;border:1px solid var(--border-color,#666);border-radius:5px;" +
      "background:var(--comfy-menu-bg,#333);color:inherit;font:inherit;cursor:pointer";
    this.button.onclick = () => this.request();
    this.message = document.createElement("div");
    this.message.style.cssText = "white-space:pre-line;overflow-y:auto;user-select:text";
    this.message.setAttribute("aria-live", "polite");
    this.message.onwheel = event => {
      if (this.message.scrollHeight > this.message.clientHeight) event.stopPropagation();
    };
    this.append(this.button, this.message);
    this.refresh();
  }

  refresh() {
    const data = previewData(this.node);
    const body = data && JSON.stringify(data);
    if (body === this.body) return;
    this.body = body;
    this.pending = null;
    this.button.disabled = !body;
    this.button.style.opacity = body ? "1" : "0.6";
    this.button.style.cursor = body ? "pointer" : "default";
    this.message.style.color = "";
    this.message.textContent = body
      ? "Send metadata, settings and any prompt to Topaz. No video upload or credit reservation."
      : "Connect an MP4 from Load Video, or turn on estimate_only and run the workflow.";
  }

  async request() {
    this.refresh();
    if (!this.body || this.pending) return;
    const ticket = this.pending = {};
    this.button.disabled = true;
    this.message.style.color = "";
    this.message.textContent = "Checking with Topaz…";
    let text, warning;
    try {
      const response = await window.comfyAPI.api.api.fetchApi("/topaz-api/video/estimate", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: this.body,
      });
      const result = await response.json();
      text = result.report || result.error || "Estimate unavailable.";
      warning = !response.ok || text.includes("WARNING");
    } catch {
      text = "Could not reach the estimate service. Check ComfyUI and try again.";
      warning = true;
    }
    this.refresh();
    if (ticket !== this.pending) return;
    this.pending = null;
    this.button.disabled = false;
    this.message.style.color = warning ? "var(--p-yellow-400,#f5c542)" : "";
    this.message.textContent = text;
  }
}

const tag = "topaz-video-estimate";
if (!customElements.get(tag)) customElements.define(tag, VideoEstimate);
app.registerExtension({
  name: "TopazAPI.VideoEstimate",
  nodeCreated(node) {
    if (node.comfyClass !== NODE) return;
    const box = document.createElement(tag);
    box.init(node);
    const widget = node.addDOMWidget("video_estimate", "topaz_video_estimate", box, {
      serialize: false, hideOnZoom: false, margin: 6, getMinHeight: height, getMaxHeight: height,
    });
    widget.serialize = false;
    if (!vueNodes()) {
      const [w, h] = node.computeSize();
      node.setSize([Math.max(330, node.size[0], w), Math.max(node.size[1], h)]);
    }
  },
});
