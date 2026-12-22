import { titleMark } from "./branding.js";
import { reviewCancellation } from "./video_cancel.js";
import { UUID } from "./video_jobs.js";
import { createUsage } from "./usage_panel.js";
import { daysAgo, localDay } from "./credit_usage.js";
import { settingsText } from "./preset_editor.js";

const states = {
  requested: "Acceptance unconfirmed", accepted: "Awaiting upload", submitted: "Uploaded", pending: "Pending",
  queued: "Queued", initializing: "Initializing", preprocessing: "Preprocessing", processing: "Processing",
  postprocessing: "Postprocessing", canceling: "Canceling", canceled: "Canceled", failed: "Failed",
  complete: "Complete", expired: "Expired", deleted: "Deleted",
};
const errors = {
  disabled: "This host has disabled Topaz job history.",
  key: "Check the Topaz API key on the ComfyUI host.",
  denied: "This key cannot access the job.",
  missing: "This entry is no longer in the current history. Reload the list.",
  gone: "Topaz couldn't find this job. Its result may have expired.",
  rate_limited: "Too many requests. Try again later.",
  unavailable: "Topaz couldn't return this status or result. Try again later.",
  storage: "Couldn't access job history. Check the ComfyUI user directory.",
};
const pageSize = 30;
const command = "TopazAPI.JobHistory";
const usageCommand = "TopazAPI.CreditUsage";
const date = ms => new Date(ms).toLocaleString();
// Lets a search find "December 15" or "Monday" as well as the date in the row.
const longDate = new Intl.DateTimeFormat(undefined, { dateStyle: "full" });
const size = (w, h) => w && h ? w + " × " + h : "Unknown";
const estimate = job => job.low == null ? "Unknown" : job.low === job.high ? String(job.low) : job.low + "–" + job.high;
const expired = job => job.expires != null && job.expires <= Date.now();

export function group(job) {
  if (job.status === "complete") return "complete";
  if (["failed", "canceled", "expired", "deleted"].includes(job.status)) return "stopped";
  return "active";
}

function describe({ prompted, ...settings }) {
  return settingsText({ settings }) + (prompted ? ", with a prompt" : "");
}

export function settingsList(job) {
  const { prompted, ...settings } = job.settings;
  return ["model: " + job.model, ...Object.entries(settings).map(([name, value]) => name + ": " + value),
    ...(prompted ? ["prompt: used, not saved"] : [])].join("\n");
}

export function matches(job, text, kind, status, days) {
  if (kind && job.kind !== kind || status && group(job) !== status) return false;
  if (days && localDay(new Date(job.created)) < daysAgo(Date.now(), Number(days) - 1)) return false;
  const haystack = [job.model, job.kind, job.id, job.filename, states[job.status],
    date(job.created), longDate.format(job.created), job.settings ? describe(job.settings) : "",
    size(job.width, job.height), size(job.delivered_width, job.delivered_height)].join(" ").toLowerCase();
  const query = text.trim().toLowerCase().replace(/(\d)\s*[x×]\s*(?=\d)/g, "$1 × ");
  return query.split(/\s+/).every(word => haystack.includes(word));
}

// Recovery opens in its own workflow. Only the user can queue it.
export function openVideo(app, id) {
  if (!UUID.test(id)) throw new Error();
  return app.loadApiJson({
    1: { class_type: "TopazAPIRetrieveVideo", inputs: { request_id: id, filename_prefix: "video/topaz" } },
  }, "Retrieve " + id.slice(0, 8));
}

export function openImages(app, ids) {
  if (!ids.length || ids.some(id => typeof id !== "string" || !/^[A-Za-z0-9_-]+$/.test(id))) throw new Error();
  const value = ids.join("\n");
  // Leave room for the toolbar and an actual preview when importing from a panned workflow.
  return app.loadGraphData({
    version: 0.4, last_node_id: 2, last_link_id: 1, config: {}, groups: [],
    extra: { ds: { scale: 1, offset: [0, 0] } },
    nodes: [
      {
        id: 1, type: "TopazAPIRetrieveImage", pos: [140, 175], size: [430, 200], flags: {}, order: 0, mode: 0,
        inputs: [{ name: "mask", type: "MASK", link: null, shape: 7 }],
        outputs: [{ name: "image", type: "IMAGE", links: [1] }, { name: "report", type: "STRING", links: null },
          { name: "metadata", type: "STRING", links: null }],
        properties: { cnr_id: "topaz-api" }, widgets_values: [value, false],
        widgets_values_named: { process_id: value, crop_to_fill: false },
      },
      {
        id: 2, type: "PreviewImage", pos: [660, 175], size: [320, 320], flags: {}, order: 1, mode: 0,
        inputs: [{ name: "images", type: "IMAGE", link: 1 }], outputs: [], properties: {}, widgets_values: [],
      },
    ],
    links: [[1, 1, 0, 2, 0, "IMAGE"]],
  }, true, true, "Retrieve " + ids[0].slice(0, 8));
}

function canRetrieveImage(job) {
  return job.kind === "image" && ["pending", "queued", "processing", "complete"].includes(job.status);
}

function labelSelection(pick, position) {
  pick.textContent = position ? "Deselect #" + position : "Select for batch";
  pick.setAttribute("aria-pressed", String(!!position));
}

function element(tag, text = "", className = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = className;
  return el;
}

function button(label, handler) {
  const el = element("button", label);
  el.type = "button";
  el.onclick = handler;
  return el;
}

function summary(job) {
  const line = element("summary");
  const title = element("div");
  title.append(element("strong", job.model), element("small", date(job.created)));
  const media = element("div");
  media.append(element("span", job.kind === "video" ? "Video" : "Image"),
    element("small", size(job.delivered_width || job.width, job.delivered_height || job.height)));
  const cost = element("div", "", "cost");
  const n = job.credits ?? estimate(job);
  cost.append(element("span", n === "Unknown" ? n : n + (Number(n) === 1 ? " credit" : " credits")),
    element("small", job.credits == null ? "Estimated" : "Reported"));
  line.append(title, media, element("span", states[job.status], "state " + group(job)), cost);
  return line;
}

function details(job, panel) {
  const content = element("section");
  const identifier = element("div", "", "identifier");
  const copy = (label, name, text) => button(label, async () => {
    try {
      await navigator.clipboard.writeText(text);
      panel.say(name + " copied.");
    } catch {
      panel.say("Select the text and copy it manually.");
    }
  });
  identifier.append(element("code", job.id), copy("Copy ID", "ID", job.id));
  const facts = element("dl");
  function fact(name, value) {
    facts.append(element("dt", name), element("dd", value));
  }
  fact("Updated", date(job.updated));
  fact("Requested", size(job.width, job.height));
  if (job.delivered_width) fact("Delivered", size(job.delivered_width, job.delivered_height));
  fact("Estimated credits", estimate(job));
  if (job.credits != null) fact("Reported credits", job.credits);
  if (job.settings) fact("Settings", describe(job.settings));
  if (job.filename) fact("Last saved as", job.filename);
  if (job.expires) fact(expired(job) ? "Download expired" : "Download expires", date(job.expires));
  const actions = element("div", "", "actions");
  actions.append(button("Refresh status", () => panel.request({ action: "refresh", seq: job.seq })));
  if (job.kind === "video") {
    if (group(job) === "active" && job.status !== "canceling") {
      actions.append(button("Review cancellation…", () => reviewCancellation(job.id, false, panel.reload)));
    }
    if (group(job) !== "stopped" && !expired(job) && !["requested", "accepted", "canceling"].includes(job.status)) {
      actions.append(button("Open Retrieve Video", () => panel.retrieve("video", [job.id])));
    }
  } else if (canRetrieveImage(job)) {
    actions.append(button("Open Retrieve Image", () => panel.retrieve("image", [job.id])));
    if (job.status === "complete") {
      const png = button("Download PNG", () => panel.request({ action: "download", seq: job.seq }, job.id));
      png.title = "Download the file from Topaz. For transparency, open Retrieve Image and connect the original mask.";
      actions.append(png);
    }
    const pick = button("", () => panel.toggle(job.seq));
    labelSelection(pick, [...panel.selected].indexOf(job.seq) + 1);
    pick.className = "pick";
    actions.append(pick);
  }
  if (job.settings) actions.append(copy("Copy settings", "Settings", settingsList(job)));
  const remove = button("Remove…", () => panel.confirm([job.seq]));
  remove.className = "remove";
  actions.append(remove);
  content.append(identifier, facts, actions);
  return content;
}

function download(blob, id) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "topaz-" + id + ".png";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

function showHistory(showUsage = false) {
  if (document.querySelector("dialog.topaz-history[open]")) return;
  const opener = document.activeElement;
  const dialog = element("dialog", "", "topaz-history");
  dialog.setAttribute("aria-labelledby", "topaz-history-title");
  dialog.innerHTML = markup;
  const find = selector => dialog.querySelector(selector);
  const list = find(".jobs"), search = find("input"), kind = find(".kind"), status = find(".status"), days = find(".days");
  const controller = new AbortController();
  let jobs = [], limit = pageSize, busy = false;
  let retention, updateUsage;
  const selected = new Set();
  const usageNotice = (message, loading) => {
    find(".usage-hint").textContent = (retention && message) || "Check your Topaz account for final charges.";
    if (!retention) {
      find(".empty-heading").textContent = loading || !message ? "" : "Job history unavailable";
      find(".usage-message").textContent = message;
    }
  };
  const say = (message, loading = false) => {
    find(".notice").textContent = message;
    if (showUsage) usageNotice(message, loading);
  };
  const reload = () => request({ action: "list" });

  function updateHeader() {
    const scope = showUsage ? "Local history for this profile and key. " : "";
    find(".retention").textContent = scope + (retention ?
      (showUsage ? "Up to " : "Last known status for up to ") + retention.limit + " jobs over " + retention.days + " days." : "");
  }

  function switchView() {
    dialog.classList.toggle("show-usage", showUsage);
    find("#topaz-history-title").textContent = showUsage ? "Topaz credit usage" : "Topaz job history";
    find(".switch").textContent = showUsage ? "Job history" : "Credit usage";
    find(".reload").textContent = showUsage ? "Reload" : "Reload list";
    find(".history-view").hidden = find(".clear").hidden = find(".count").hidden = showUsage;
    find(".usage-view").hidden = find(".export").hidden = find(".usage-hint").hidden = !showUsage;
    find(".notice").hidden = showUsage;
    updateHeader();
    if (showUsage && !updateUsage) {
      updateUsage = createUsage(find(".usage-view"), find(".export"));
      updateUsage(jobs, retention?.days);
    }
    if (showUsage) usageNotice(retention && !busy ? "" : find(".notice").textContent, busy);
  }

  function setHistory(data) {
    jobs = data?.jobs ?? [];
    retention = data && { days: data.days, limit: data.limit };
    updateHeader();
    updateUsage?.(jobs, retention?.days);
    render();
  }

  function updateSelection() {
    const active = new Map(jobs.filter(canRetrieveImage).map(job => [job.seq, job]));
    for (const seq of selected) if (!active.has(seq)) selected.delete(seq);
    const order = [...selected];
    for (const row of list.querySelectorAll("details")) {
      const position = order.indexOf(Number(row.dataset.seq)) + 1;
      row.classList.toggle("selected", !!position);
      const pick = row.querySelector(".pick");
      if (pick) labelSelection(pick, position);
    }
    const batch = find(".batch");
    batch.replaceChildren();
    if (!selected.size) return;
    const images = order.map(seq => active.get(seq));
    const delivered = new Set(images.filter(j => j.delivered_width).map(j => size(j.delivered_width, j.delivered_height)));
    const open = button("Open batch (" + images.length + ")", () => retrieve("image", images.map(j => j.id)));
    open.disabled = delivered.size > 1;
    const note = open.disabled ? "Delivered sizes differ. Select matching images." :
      "Images must match in size. Selection order sets batch order.";
    batch.append(element("span", note), button("Clear selection", () => { selected.clear(); updateSelection(); }), open);
  }

  function toggle(seq) {
    if (selected.has(seq)) selected.delete(seq);
    else selected.add(seq);
    updateSelection();
  }

  function render() {
    const opened = new Set([...list.querySelectorAll("details[open]")].map(row => row.dataset.seq));
    const scroll = list.scrollTop;
    const filtered = jobs.filter(job => matches(job, search.value, kind.value, status.value, days.value));
    find(".count").textContent = filtered.length + " of " + jobs.length + (jobs.length === 1 ? " job" : " jobs");
    list.replaceChildren();
    if (!filtered.length) {
      list.append(element("p", jobs.length ? "No matching jobs. Try another search or filter." :
        "Image and video jobs will appear here when you run an upscale. Estimates are excluded."));
    }
    for (const job of filtered.slice(0, limit)) {
      const row = element("details");
      row.dataset.seq = String(job.seq);
      row.append(summary(job));
      row.ontoggle = () => {
        if (row.open && !row.querySelector("section")) {
          row.append(details(job, { say, request, reload, retrieve, confirm, selected, toggle }));
        }
      };
      row.open = opened.has(row.dataset.seq);
      list.append(row);
    }
    if (filtered.length > limit) {
      list.append(button("Show more", () => {
        limit += pageSize;
        render();
        list.querySelectorAll("summary")[limit - pageSize]?.focus();
      }));
    }
    list.scrollTop = scroll;
    updateSelection();
    find(".clear").disabled = busy || !jobs.length;
  }

  function confirm(rows, all = false) {
    const ask = find(".confirm");
    const keep = button("Keep history", () => ask.close());
    const remove = button(all ? "Clear history" : "Remove entry", () => {
      ask.close();
      return request({ action: "remove", rows });
    });
    remove.className = "danger";
    const actions = element("div", "", "actions");
    actions.append(keep, remove);
    ask.replaceChildren(element("h3", all ? "Clear this job history?" : "Remove this job from history?"),
      element("p", "This removes local records for this profile and key. Topaz jobs, saved files and the browser’s recent video list stay intact."), actions);
    ask.showModal();
    keep.focus();
  }

  async function retrieve(media, ids) {
    if (busy) return;
    try {
      const { app } = window.comfyAPI.app;
      const loaded = media === "image" ? await openImages(app, ids) : await openVideo(app, ids[0]);
      if (loaded === false) throw new Error();
      dialog.close();
    } catch {
      const name = media === "image" ? "Retrieve Image" : "Retrieve Video";
      say("Couldn't open " + name + ". Copy the ID into a separate " + name + " workflow.");
    }
  }

  async function request(body, id) {
    if (busy || !dialog.open) return;
    busy = true;
    const action = body.action;
    const active = document.activeElement;
    const focus = active?.closest("details")?.dataset.seq;
    const reloading = active === find(".reload");
    const messages = { list: "Loading history…", refresh: "Checking with Topaz…", remove: "Removing entries…", download: "Downloading image…" };
    say(messages[action], true);
    if (reloading) find("#topaz-history-title").focus({ preventScroll: true });
    find("fieldset").disabled = true;
    find(".switch").disabled = true;
    try {
      const response = await window.comfyAPI.api.api.fetchApi("/topaz-api/history", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: controller.signal,
      });
      if (response.ok && action === "download") {
        if (response.headers.get("Content-Type") !== "image/png") throw new Error();
        const blob = await response.blob();
        if (dialog.open) download(blob, id);
        say("Image sent to browser downloads.");
        return;
      }
      const data = await response.json();
      if (!dialog.open) return;
      if (!response.ok) {
        if (action === "list" || ["disabled", "key"].includes(data.error)) setHistory(null);
        say(Object.hasOwn(errors, data.error) ? errors[data.error] : errors.unavailable);
        return;
      }
      if (!Array.isArray(data.jobs)) throw new Error();
      setHistory(data);
      say(action === "refresh" ? "Status updated." : action === "remove" ? "History updated." : "");
    } catch {
      if (dialog.open) {
        if (action === "list") setHistory(null);
        say("Couldn't reach job history. Check the ComfyUI connection and reload.");
      }
    } finally {
      find("fieldset").disabled = find(".switch").disabled = busy = false;
      find(".clear").disabled = !jobs.length;
      // Disabling a focused control drops focus onto the page. Only restore
      // it if the user hasn't moved elsewhere while waiting for the host.
      if (dialog.open && document.activeElement === find("#topaz-history-title")) {
        const target = reloading || !retention ? find(".reload") : showUsage ? find(".period") : search;
        target.focus();
      } else if (focus && dialog.open) {
        const row = [...list.querySelectorAll("details")].find(r => r.dataset.seq === focus);
        (row?.querySelector("summary") || search).focus({ preventScroll: true });
      }
    }
  }

  function filter() {
    limit = pageSize;
    list.scrollTop = 0;
    render();
  }
  kind.onchange = status.onchange = days.onchange = search.oninput = filter;
  find(".switch").onclick = () => { showUsage = !showUsage; switchView(); };
  switchView();
  find(".close").onclick = () => dialog.close();
  find(".reload").onclick = reload;
  find(".clear").onclick = () => confirm(jobs.map(job => job.seq), true);
  dialog.addEventListener("close", () => {
    controller.abort();
    dialog.remove();
    if (document.activeElement === document.body) {
      // ComfyUI removes the Help item when the menu closes.
      const target = opener?.isConnected && opener !== document.body ? opener : document.querySelector('button[aria-label="Menu"]');
      target?.focus({ preventScroll: true });
    }
  }, { once: true });
  document.body.append(dialog);
  dialog.showModal();
  find("#topaz-history-title").focus({ preventScroll: true });
  return reload();
}

const markup = `
  <style>
    .topaz-history,.topaz-history .confirm {
      position:fixed; inset:0; margin:auto; box-sizing:border-box; width:min(760px,95vw);
      color:var(--input-text,#eee); background:var(--comfy-menu-bg,#222); padding:20px;
      font:14px/1.45 system-ui; font-variant-numeric:tabular-nums; overflow-wrap:anywhere;
      border:1px solid var(--border-color,#555); border-radius:12px; box-shadow:0 16px 56px #0005 }
    .topaz-history::backdrop,.topaz-history .confirm::backdrop { background:#0007 }
    .topaz-history [hidden] { display:none !important }
    .topaz-history .switch { font-size:13px; flex:none }
    .topaz-history .usage-hint { flex:1 1 170px; font-size:13px; opacity:.84 }
    .topaz-history.show-usage[open] { display:flex; flex-direction:column; height:min(792px,calc(100dvh - 32px)) }
    .topaz-history.show-usage > fieldset { display:flex; flex-direction:column; flex:1 0 auto }
    .topaz-history.show-usage .retention { min-height:19px; flex:none; margin-top:4px }
    .topaz-history.show-usage footer { margin-top:12px }
    .topaz-history.show-usage footer .export:enabled { background:var(--input-text,#eee);
      color:var(--comfy-menu-bg,#222); border-color:transparent; font-weight:600 }
    .topaz-history.show-usage :is(input,select,button:not(.close)) {
      border-color:color-mix(in srgb,currentColor 52%,var(--comfy-menu-bg,#222)) }
    .topaz-history .confirm { width:min(410px,92vw) }
    .topaz-history header,.topaz-history footer,.topaz-history .filters,.topaz-history .identifier,
    .topaz-history .actions { display:flex; align-items:center; gap:8px }
    .topaz-history h2,.topaz-history h3 { margin:0 auto 0 0; font:600 18px/1.3 system-ui; text-wrap:balance }
    ${titleMark(".topaz-history h2")}
    .topaz-history :is(input,button,select) { padding:6px 10px; min-height:44px; min-width:0; font:inherit;
      touch-action:manipulation; box-sizing:border-box;
      border-radius:6px; color:inherit; border:1px solid var(--border-color,#666); background:var(--comfy-input-bg,#333) }
    .topaz-history :is(button,select,summary) { cursor:pointer }
    .topaz-history .select-wrap { position:relative; display:grid; min-width:0 }
    @media (forced-colors:none) {
      .topaz-history .select-wrap select { appearance:none; padding-inline:12px 34px; text-overflow:ellipsis }
      .topaz-history .select-wrap::after {
        content:""; pointer-events:none; position:absolute; top:50%; inset-inline-end:14px;
        width:8px; height:8px; box-sizing:border-box; border:solid currentColor; border-width:0 2px 2px 0;
        transform:translateY(-70%) rotate(45deg); opacity:.8 }
      .topaz-history .select-wrap:has(:disabled)::after { opacity:.5 }
    }
    @media (hover:hover) and (pointer:fine) {
      .topaz-history :is(button:enabled:not([aria-disabled=true]),summary):hover { background:var(--comfy-input-bg-hover,#8883) }
      .topaz-history.show-usage footer .export:enabled:hover { opacity:.86 }
      .topaz-history button.danger:enabled:hover { background:#98242a }
    }
    @media (pointer:coarse) {
      .topaz-history :is(input,select) { font-size:16px }
    }
    .topaz-history :is(input:not([type=range]),select,button):is(:disabled,[aria-disabled=true]) { opacity:.65; cursor:default }
    .topaz-history :focus-visible { outline:2px solid currentColor; outline-offset:-3px }
    .topaz-history h2:focus-visible { outline-offset:2px }
    .topaz-history .close { font-size:22px; background:none; border:0; padding:0; min-width:44px }
    .topaz-history fieldset { margin:0; padding:0; border:none; min-width:0 }
    .topaz-history .filters { margin:16px 0 12px; flex-wrap:wrap }
    .topaz-history input { flex:1 1 200px }
    .topaz-history .jobs { max-height:52vh; overflow:auto; overscroll-behavior:contain; border-block:1px solid #8885 }
    .topaz-history .jobs > p { margin:38px 10px; text-align:center }
    .topaz-history .jobs > button { display:block; margin:12px auto }
    .topaz-history details + details { border-top:1px solid #8884 }
    .topaz-history summary { list-style:none; display:grid; align-items:center; gap:14px;
      grid-template-columns:minmax(0,1.55fr) 1fr 1fr .85fr 14px; padding:12px 8px }
    .topaz-history summary::-webkit-details-marker { display:none }
    .topaz-history summary::after { content:""; width:7px; height:7px; border:solid currentColor;
      border-width:0 1.5px 1.5px 0; transform:rotate(-45deg); opacity:.8 }
    .topaz-history [open]>summary::after { transform:rotate(45deg) }
    .topaz-history small,.topaz-history dt,.topaz-history .retention,.topaz-history .count {
      display:block; font-size:12px; opacity:.78 }
    .topaz-history .cost { text-align:right }
    .topaz-history .cost span { white-space:nowrap }
    .topaz-history .state { display:flex; align-items:center; gap:7px; font-size:13px }
    .topaz-history .state::before { content:""; width:7px; height:7px; flex:none; border-radius:50%; background:#df9952 }
    .topaz-history .state.complete::before { background:#39b67f }
    .topaz-history .state.active::before { background:#58a6ec }
    .topaz-history details[open] { background:#8881 }
    .topaz-history details.selected { box-shadow:inset 3px 0 #58a6ec }
    .topaz-history .pick[aria-pressed=true] { border-color:#58a6ec; background:#58a6ec30 }
    .topaz-history .batch:not(:empty) { display:flex; gap:8px; align-items:center; flex-wrap:wrap;
      font-size:13px; margin:12px 0 }
    .topaz-history .batch span { flex:1 1 220px }
    .topaz-history section { padding:0 10px 14px }
    .topaz-history .identifier { flex-wrap:wrap; user-select:text; font-size:13px }
    .topaz-history dl { display:grid; grid-template-columns:auto 1fr; gap:4px 16px; margin:12px 0 16px; align-items:baseline }
    .topaz-history dd { margin:0; user-select:text; font-size:13px }
    .topaz-history .actions { flex-wrap:wrap; font-size:13px }
    .topaz-history .remove,.topaz-history .danger { margin-left:auto }
    .topaz-history button.danger { color:#fff; background:#b32d34; border-color:#b32d34 }
    .topaz-history footer { margin-top:14px; flex-wrap:wrap; font-size:13px }
    .topaz-history footer span { margin-right:auto }
    .topaz-history .notice:not(:empty),.topaz-history .retention { margin-top:8px; font-size:13px }
    @media (max-width:620px) {
      .topaz-history { padding:12px }
      .topaz-history input { flex-basis:100% }
      .topaz-history .filters .select-wrap { flex:auto }
      .topaz-history summary { grid-template-columns:1.4fr 1fr 14px; gap:5px 8px }
      .topaz-history summary::after { grid-area:1/3/3 }
      .topaz-history .cost { text-align:left; font-size:13px }
      .topaz-history .cost small { font-size:11px }
      .topaz-history .jobs { max-height:42vh }
      .topaz-history.show-usage .usage-hint { flex-basis:100% }
    }
    @media (max-width:450px) {
      .topaz-history.show-usage .retention { min-height:2.9em }
    }
    @media (max-width:370px) {
      .topaz-history header { gap:4px }
      .topaz-history h2 { font-size:16px }
      .topaz-history .switch { padding-inline:6px }
    }
  </style>
  <header>
    <h2 id="topaz-history-title" tabindex="-1" autofocus>Topaz job history</h2>
    <button type="button" class="switch">Credit usage</button>
    <button type="button" class="close" aria-label="Close">×</button>
  </header>
  <div class="retention"></div>
  <fieldset>
    <div class="history-view">
      <div class="filters">
        <input type="search" placeholder="Search model, settings, date or ID" aria-label="Search jobs">
        <span class="select-wrap">
          <select class="kind" aria-label="Media type"><option value="">All media</option><option value="image">Images</option><option value="video">Videos</option></select>
        </span>
        <span class="select-wrap">
          <select class="days" aria-label="Submission dates"><option value="">All dates</option><option value="1">Today</option><option value="7">Last 7 days</option></select>
        </span>
        <span class="select-wrap">
          <select class="status" aria-label="Status"><option value="">All statuses</option><option value="active">In progress</option><option value="complete">Complete</option><option value="stopped">Stopped or expired</option></select>
        </span>
      </div>
      <div class="jobs"></div>
      <div class="batch"></div>
    </div>
    <div class="usage-view" hidden></div>
    <footer>
      <span class="count"></span>
      <button type="button" class="clear" disabled>Clear history…</button>
      <span class="usage-hint" role="status" hidden></span>
      <button type="button" class="export" disabled hidden>Export CSV</button>
      <button type="button" class="reload">Reload list</button>
    </footer>
  </fieldset>
  <div class="notice" role="status"></div>
  <dialog class="confirm" aria-label="Confirm removal from history"></dialog>`;

window.comfyAPI.app.app.registerExtension({
  name: "TopazAPI.History",
  commands: [
    { id: command, label: "Topaz API: Job history", function: () => showHistory() },
    { id: usageCommand, label: "Topaz API: Credit usage", function: () => showHistory(true) },
  ],
  menuCommands: [{ path: ["Help"], commands: [command, usageCommand] }],
});
