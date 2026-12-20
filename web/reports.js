import { attachPicker, remember } from "./video_jobs.js";
import { attachReview, reviewButton } from "./video_cancel.js";

// The report shows on the node itself, so it can be read without wiring a Preview Any node.
const { app } = window.comfyAPI.app;

const WIDGET = "report";
const LINE = 15;
const PAD = 12;
const MAX = 24 * LINE + PAD;
const boxes = new WeakMap();

// Nothing is laid out yet, so estimate wrapping from the node width (~6.6 px per monospace character).
function estimate(node, text) {
  const perLine = Math.max(Math.floor((node.size[0] - 40) / 6.6), 20);
  const lines = text.split("\n").reduce((n, line) => n + Math.max(1, Math.ceil(line.length / perLine)), 0);
  return Math.min(lines * LINE + PAD, MAX);
}

function setHeight(r, h) {
  r.height = h;
  // fixed on all three, so a flex layout (Nodes 2.0) can neither stretch nor squash the box
  r.box.style.height = r.box.style.minHeight = r.box.style.maxHeight = h + "px";
}

// the classic canvas needs the node resized around the box; Nodes 2.0 lays the node out itself, and computeSize there
// would also count the hidden advanced widgets
function fit(node, exact) {
  if (app.extensionManager?.setting?.get?.("Comfy.VueNodes.Enabled")) {
    node.setDirtyCanvas?.(true, true);
    return;
  }
  const size = node.computeSize();
  node.setSize([Math.max(node.size[0], size[0]), exact ? size[1] : Math.max(node.size[1], size[1])]);
  node.setDirtyCanvas?.(true, true);
}

function makeBox() {
  const box = document.createElement("div");
  Object.assign(box.style, {
    flex: "0 0 auto",
    alignSelf: "flex-start",
    width: "100%",
    boxSizing: "border-box",
    overflowY: "auto",
    padding: PAD / 2 + "px 6px",
    borderRadius: "6px",
    background: "var(--comfy-input-bg, #222)",
    color: "var(--input-text, #ddd)",
    cursor: "text",
    userSelect: "text",
  });
  // the text lives in its own element, whose height is the text's whatever the box is stretched to
  const text = document.createElement("div");
  Object.assign(text.style, {
    whiteSpace: "pre-wrap",
    overflowWrap: "anywhere",
    font: `11px/${LINE}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`,
  });
  box.appendChild(text);
  // scrolling a long report must not zoom the canvas
  box.addEventListener("wheel", (e) => {
    if (box.scrollHeight > box.clientHeight) e.stopPropagation();
  }, { passive: true });
  return { box, text, height: 0, message: "" };
}

function showReport(node, message, requestId) {
  let r = boxes.get(node);
  if (!r) {
    r = makeBox();
    const widget = node.addDOMWidget(WIDGET, "topaz_api_report", r.box, {
      serialize: false,
      hideOnZoom: false,
      getValue: () => r.message,
      setValue: () => {},
      getMinHeight: () => r.height,
      getMaxHeight: () => r.height,
    });
    widget.serialize = false;
    boxes.set(node, r);
  }
  r.message = message;
  // one element per line, so warnings can stand out in color
  r.text.replaceChildren(...message.split("\n").map((line) => {
    const el = document.createElement("div");
    el.textContent = line || " ";
    if (line.startsWith("WARNING")) el.style.color = "var(--p-yellow-400, #f5c542)";
    return el;
  }));
  if (requestId) r.text.append(reviewButton(requestId));
  setHeight(r, estimate(node, message) + (requestId ? 34 : 0));
  r.box.scrollTop = 0;
  fit(node, false);
  // once laid out at its real width, size the box to the text exactly
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (!r.text.isConnected || r.text.offsetHeight === 0) return;
    setHeight(r, Math.min(r.text.offsetHeight + PAD, MAX));
    fit(node, true);
  }));
}

app.registerExtension({
  name: "TopazAPI.Reports",
  setup() {
    window.comfyAPI.api.api.addEventListener("topaz-video-request", ({ detail }) => {
      if (!detail.reused) remember(detail);
      if (detail.workflow_id && app.graph?.id && detail.workflow_id !== app.graph.id) return;
      const node = app.graph?.getNodeById(detail.node_id);
      if (node?.comfyClass === "TopazAPIVideoUpscale") {
        const heading = detail.reused ? "Reusing an existing job. No new render submitted.\n" : "";
        showReport(node, `${heading}Topaz request ${detail.request_id}\nStop ends the local wait. Use Retrieve Video to check the job later.`, detail.request_id);
      }
    });
  },
  nodeCreated(node) {
    if (node.comfyClass === "TopazAPIRetrieveVideo") {
      attachReview(node);
      attachPicker(node);
    }
  },
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (!nodeData.name?.startsWith("TopazAPI")) return;
    const onExecuted = nodeType.prototype.onExecuted;
    nodeType.prototype.onExecuted = function (message) {
      onExecuted?.apply(this, arguments);
      const text = message?.text;
      if (Array.isArray(text) && text.length) showReport(this, text.join("\n"));
    };
  },
});
