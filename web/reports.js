import { addPanelWidget, panelBody, renderLines } from "./node_panel.js";
import { attachPicker, remember } from "./video_jobs.js";
import { attachReview, reviewButton } from "./video_cancel.js";

// The report shows on the node itself, so it can be read without wiring a Preview Any node.
const { app } = window.comfyAPI.app;

const boxes = new WeakMap();

function executionNode(graph, id) {
  // ComfyUI prefixes an inner ID with each enclosing subgraph instance.
  // A local ID can occur in several graphs, so never search by the leaf alone.
  if (typeof id !== "string" || !id.includes(":")) return graph?.getNodeById(id);
  const path = id.split(":");
  const leaf = path.pop();
  for (const parent of path) {
    graph = graph?.getNodeById(parent)?.subgraph;
    if (!graph) return;
  }
  return graph.getNodeById(leaf);
}

function showReport(node, message, requestId) {
  let report = boxes.get(node);
  if (!report) {
    const box = document.createElement("div");
    const body = panelBody(box, "Topaz job report");
    const text = document.createElement("div");
    text.className = "report-text";
    text.setAttribute("aria-live", "polite");
    body.append(text);
    report = { box, text, message };
    boxes.set(node, report);
    addPanelWidget(node, "report", "topaz_api_report", box, body, {
      min: 38, max: 380, margin: 4, getValue: () => report.message,
    });
  }
  report.message = message;
  renderLines(report.text, message);
  if (requestId) report.text.append(reviewButton(requestId));
  report.box.scrollTop = 0;
}

app.registerExtension({
  name: "TopazAPI.Reports",
  setup() {
    window.comfyAPI.api.api.addEventListener("topaz-video-request", ({ detail }) => {
      if (!detail.reused) remember(detail);
      if (detail.workflow_id && app.graph?.id && detail.workflow_id !== app.graph.id) return;
      const node = executionNode(app.graph, detail.node_id);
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
