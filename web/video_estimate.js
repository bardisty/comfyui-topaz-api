import { linked, loadedFile, VideoInfo } from "./video_info.js";

const { app } = window.comfyAPI.app;
const NODE = "TopazAPIVideoUpscale";
const vueNodes = () => app.extensionManager?.setting?.get?.("Comfy.VueNodes.Enabled");
const panelHeight = 268;
const height = () => panelHeight + (vueNodes() ? 0 : 12);
const testClip = node => node.widgets?.find(w => w.name === "render_range")?.value === "Test clip";

// Never evaluate a workflow to get a quote. Only the native loader and unlinked
// settings describe the actual input without executing upstream nodes.
export function previewData(node, file = loadedFile(node)) {
  if (!file?.toLowerCase().endsWith(".mp4")) return null;
  const data = { file, model: {}, interpolation: {} };
  const fields = ["resolution", "output_width", "output_height", "encoder", "compression", "max_credits", "audio"];
  const relevant = name => fields.includes(name) || /^(model|interpolation)(\.|$)/.test(name);
  if (node.inputs.some((input, j) => (relevant(input.name) || input.name?.startsWith("render_range")) && linked(node, j))) {
    return null;
  }
  for (const { name, value } of node.widgets ?? []) {
    if ((name === "render_range" && value !== "Full video") || name?.startsWith("render_range.")) return null;
    if (!relevant(name)) continue;
    const [group, key] = name.split(".");
    if (fields.includes(group)) data[group] = value;
    else data[group][key ?? group] = value;
  }
  return data.model.model && data.interpolation.interpolation ? data : null;
}

class VideoEstimate extends HTMLElement {
  connectedCallback() {
    clearInterval(this.timer);
    this.timer = setInterval(() => this.refresh(), 350);
    this.refresh();
  }

  disconnectedCallback() {
    clearInterval(this.timer);
    this.timer = null;
    this.info.clear();
  }

  init(node) {
    this.node = node;
    this.style.cssText = "display:flex;flex-direction:column;gap:5px;padding:5px 8px;width:100%;" +
      `height:${panelHeight}px;min-height:${panelHeight}px;max-height:${panelHeight}px;` +
      "box-sizing:border-box;border-radius:6px;background:var(--comfy-input-bg,#222);" +
      "color:var(--input-text,#ddd);font:12px/16px system-ui;font-variant-numeric:tabular-nums";
    this.info = new VideoInfo(node, () => {
      this.info.clear();
      this.body = this.file = undefined;
      this.refresh();
    });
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
    this.onwheel = event => {
      if (event.target.scrollHeight > event.target.clientHeight) event.stopPropagation();
    };
    this.append(this.info.element, this.button, this.message);
    this.refresh();
  }

  refresh() {
    const file = loadedFile(this.node);
    if (this.timer) this.info.refresh(file);
    const data = previewData(this.node, file);
    const body = data && JSON.stringify(data);
    const clip = testClip(this.node);
    if (body === this.body && file === this.file && clip === this.clip) return;
    this.clip = clip;
    this.body = body;
    this.file = file;
    this.pending = null;
    this.button.disabled = !body;
    this.button.style.opacity = body ? "1" : "0.6";
    this.button.style.cursor = body ? "pointer" : "default";
    this.message.style.color = "";
    if (body) {
      this.message.textContent = "Click to send metadata, settings and any prompt to Topaz. No video upload or credit reservation.";
    } else if (clip) {
      this.message.textContent = "Run with estimate_only on for a clip quote.\nTest renders cost credits.";
    } else if (file && !file.toLowerCase().endsWith(".mp4")) {
      this.message.textContent = "ComfyUI converts this file to MP4. Run with estimate_only on to check upload size and credits.";
    } else if (file) {
      this.message.textContent = "Run with estimate_only on to get a quote using connected settings.";
    } else {
      this.message.textContent = "Connect an MP4 from Load Video, or turn on estimate_only and run the workflow.";
    }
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
