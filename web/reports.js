import { addPanelWidget, panelBody, renderLines } from "./node_panel.js";
import { attachPicker, remember } from "./video_jobs.js";
import { attachReview, reviewButton } from "./video_cancel.js";

// The report shows on the node itself, so it can be read without wiring a Preview Any node.
const { app } = window.comfyAPI.app;

const boxes = new WeakMap();
// Keyed by prompt and node path, not by node object, so a running job can be
// shown again after switching workflow tabs.
const running = new Map();
let timer;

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
    const steps = document.createElement("div");
    steps.className = "steps";
    const text = document.createElement("div");
    text.className = "report-text";
    text.setAttribute("aria-live", "polite");
    body.append(steps, text);
    report = { box, steps, rows: [], text, message };
    boxes.set(node, report);
    addPanelWidget(node, "report", "topaz_api_report", box, body, {
      min: 38, max: 380, margin: 4, getValue: () => report.message,
    });
  }
  report.message = message;
  report.steps.hidden = true;
  report.text.hidden = !message;
  renderLines(report.text, message);
  if (requestId) report.text.append(reviewButton(requestId));
  report.box.scrollTop = 0;
}

const jobKey = ({ prompt_id, node_id }) => prompt_id + ":" + node_id;

function track(detail) {
  const key = jobKey(detail);
  const { prompt_id, node_id, workflow_id } = detail;
  const job = running.get(key) ?? { prompt_id, node_id, request: null, steps: new Map(), list: false };
  // Before a restart, an updated pack can still get events without a prompt ID.
  job.workflow_id = workflow_id;
  running.set(key, job);
  return job;
}

function jobNode(job) {
  if (job.workflow_id && app.graph?.id && job.workflow_id !== app.graph.id) return;
  const node = executionNode(app.graph, job.node_id);
  return node?.comfyClass?.startsWith("TopazAPI") ? node : undefined;
}

function showJob(job) {
  const node = jobNode(job);
  if (!node) return;
  const { request } = job;
  const heading = request?.reused ? "Reusing an existing job. No new render submitted.\n" : "";
  showReport(node, request ? `${heading}Topaz request ${request.request_id}\nStop ends the local wait. Use Retrieve Video to check the job later.` : "",
    request?.request_id);
  showSteps(job);
}

function clock(since) {
  const seconds = Math.max(0, Math.floor((Date.now() - since) / 1000));
  const pad = n => String(n).padStart(2, "0");
  const minutes = Math.floor(seconds / 60);
  return (minutes < 60 ? minutes : Math.floor(minutes / 60) + ":" + pad(minutes % 60)) + ":" + pad(seconds % 60);
}

function showSteps(job) {
  const node = jobNode(job);
  const report = node && boxes.get(node);
  if (!report) return;
  const steps = [...job.steps].sort(([a], [b]) => a - b);
  // A long list has one line per running item and a single line for the rest.
  const waiting = steps.filter(([, step]) => step.waiting);
  const lines = steps.filter(([, step]) => !step.waiting || waiting.length === 1).map(([item, step]) => [
    (job.list ? `Item ${item + 1}. ` : "") + step.text,
    (step.percent == null ? "" : step.percent + "%   ") + clock(step.since),
  ]);
  if (waiting.length > 1) lines.push([waiting.length + " items waiting for other Topaz jobs to finish", ""]);
  while (report.rows.length < lines.length) {
    const row = document.createElement("div");
    const name = document.createElement("span");
    name.setAttribute("aria-live", "polite");
    const time = document.createElement("span");
    time.className = "step-time";
    row.append(name, time);
    report.steps.append(row);
    report.rows.push({ row, name, time });
  }
  report.rows.forEach(({ row, name, time }, i) => {
    row.hidden = i >= lines.length;
    if (row.hidden) return;
    // Announce a new step, not every second of it.
    if (name.textContent !== lines[i][0]) name.textContent = lines[i][0];
    time.textContent = lines[i][1];
  });
  report.steps.hidden = !lines.length;
}

function tick() {
  if (![...running.values()].some(job => job.steps.size)) {
    clearInterval(timer);
    timer = null;
  }
  for (const job of running.values()) showSteps(job);
}

function onStep({ detail }) {
  const { item = 0, text, percent, waiting } = detail;
  if (!text) {
    // The other items of a list are still running.
    const job = running.get(jobKey(detail));
    if (job?.steps.size > 1) {
      job.steps.delete(item);
      showSteps(job);
    }
    return;
  }
  const known = running.has(jobKey(detail));
  const job = track(detail);
  if (item) job.list = true;
  const previous = job.steps.get(item);
  job.steps.set(item, { text, percent, waiting, since: previous?.text === text ? previous.since : Date.now() });
  if (known) showSteps(job);
  else showJob(job);
  timer ??= setInterval(tick, 1000);
}

// A failed or stopped run never reaches onExecuted, so the panel would keep
// saying that ComfyUI is waiting. Another branch can end the run too.
function showStopped({ detail }) {
  for (const [key, job] of running) {
    if (job.prompt_id !== detail.prompt_id) continue;
    running.delete(key);
    const node = jobNode(job);
    if (!node) continue;
    const id = job.request?.request_id;
    const result = node.comfyClass.includes("Image") ? "image was finished" : "video was saved";
    const failed = String(detail.node_id) === String(job.node_id) && detail.exception_message;
    const lines = [failed ? "WARNING " + detail.exception_message.trim() : `This run stopped before the ${result}.`];
    if (id && !lines[0].includes(id)) lines.push("Topaz request " + id);
    if (id) lines.push("Check the job in Job history or with Retrieve Video.");
    else if (!failed) lines.push("Check Job history before you queue it again.");
    showReport(node, lines.join("\n"), id);
  }
}

// Frontend 1.61 and newer drop the results of a job until the server has answered its queue request. An estimate takes
// milliseconds, so on a slow machine its result can come first. Keep those, and show them once the job is known.
let early = null;

function showEarly({ workflow_id, node: node_id, output }) {
  const node = workflow_id && jobNode({ workflow_id, node_id });
  const text = output?.text;
  if (!node || !Array.isArray(text) || !text.length) return;
  if (boxes.get(node)?.message !== text.join("\n")) node.onExecuted?.(output);
}

app.registerExtension({
  name: "TopazAPI.Reports",
  setup() {
    const { api } = window.comfyAPI.api;
    api.addEventListener("topaz-step", onStep);
    api.addEventListener("topaz-video-request", ({ detail }) => {
      if (!detail.reused) remember(detail);
      const job = track(detail);
      job.request = detail;
      showJob(job);
    });
    api.addEventListener("execution_error", showStopped);
    api.addEventListener("execution_interrupted", showStopped);
    api.addEventListener("promptQueueing", () => { early = []; });
    api.addEventListener("executed", ({ detail }) => {
      running.delete(detail.prompt_id + ":" + detail.node);
      early?.push(detail);
    });
    api.addEventListener("promptQueued", () => {
      const results = early ?? [];
      early = null;
      results.forEach(showEarly);
    });
    api.addEventListener("execution_success", ({ detail }) => {
      for (const [key, job] of running) if (job.prompt_id === detail.prompt_id) running.delete(key);
    });
    // Without a connection, a running timer would only be a guess.
    api.addEventListener("reconnecting", () => {
      for (const job of running.values()) {
        job.steps.clear();
        showSteps(job);
      }
    });
  },
  afterConfigureGraph() {
    for (const job of running.values()) showJob(job);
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
