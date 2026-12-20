import { addPanelWidget, panelBody, renderLines } from "./node_panel.js";
import { linked, loadedFile, VideoInfo } from "./video_info.js";

const { app } = window.comfyAPI.app;
const NODE = "TopazAPIVideoUpscale";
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
    this.panel = panelBody(this, "Video info and credit estimate");
    this.info = new VideoInfo(node, () => {
      this.info.clear();
      this.body = this.file = undefined;
      this.refresh();
    });
    this.button = document.createElement("button");
    this.button.type = "button";
    this.button.textContent = "Estimate credits";
    this.button.title = "Send video metadata, settings and any prompt to Topaz. No upload or credit reservation.";
    this.button.className = "estimate-button";
    this.button.onclick = () => this.request();
    const actions = document.createElement("div");
    actions.className = "quote-actions";
    actions.append(this.info.reload, this.button);
    this.message = document.createElement("div");
    this.message.className = "quote-text";
    this.message.setAttribute("aria-live", "polite");
    this.panel.append(this.info.element, actions, this.info.warning, this.message);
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
    this.button.setAttribute("aria-disabled", String(!body));
    this.message.className = "quote-text";
    this.message.style.minHeight = "";
    this.scrollTop = 0;
    if (body) {
      this.message.textContent = "Sends metadata, settings and any prompt to Topaz. No video upload or credit reservation.";
    } else if (clip) {
      this.message.textContent = "Run with estimate_only on for a clip quote.\nTest renders cost credits.";
    } else if (file && !file.toLowerCase().endsWith(".mp4")) {
      this.message.textContent = "ComfyUI converts this file to MP4. Run with estimate_only on to check upload size and credits.";
    } else if (file) {
      this.message.textContent = "Run with estimate_only on to get a quote using connected settings.";
    } else {
      this.message.textContent = "Use Load Video with an MP4 directly in the input folder, or run with estimate_only on.";
    }
  }

  async request() {
    this.refresh();
    if (!this.body || this.pending) return;
    const ticket = this.pending = {};
    // Keep focus on the button while the pending ticket prevents duplicate requests.
    this.button.setAttribute("aria-disabled", "true");
    this.message.style.minHeight = this.message.offsetHeight + "px";
    this.message.className = "quote-text";
    this.message.textContent = "Checking with Topaz…";
    let text, failed;
    try {
      const response = await window.comfyAPI.api.api.fetchApi("/topaz-api/video/estimate", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: this.body,
      });
      const result = await response.json();
      failed = !response.ok || typeof result.report !== "string" || !result.report;
      text = failed ? result.error : result.report;
      if (!text || typeof text !== "string") text = "Estimate unavailable.";
    } catch {
      text = "Could not reach the estimate service. Check ComfyUI and try again.";
      failed = true;
    }
    this.refresh();
    if (ticket !== this.pending) return;
    this.pending = null;
    this.button.setAttribute("aria-disabled", "false");
    this.message.style.minHeight = "";
    this.message.className = failed ? "quote-text warning" : "quote-text";
    renderLines(this.message, text);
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
    addPanelWidget(node, "video_estimate", "topaz_video_estimate", box, box.panel, {
      min: 268, max: 420, margin: 6, minWidth: 330,
    });
  },
});
