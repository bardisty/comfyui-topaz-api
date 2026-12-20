import { daysAgo, localDay, modelName, summarize, usageCSV } from "./credit_usage.js";

const count = (n, noun) => n.toLocaleString() + " " + noun + (n === 1 ? "" : "s");
const reported = row => row.reports ? row.reported.toLocaleString() : "—";
const estimated = row => !row.estimates ? "—" : row.low.toLocaleString() +
  (row.high === row.low ? "" : "–" + row.high.toLocaleString());
const shortDate = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });

function element(tag, text, className = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = className;
  return el;
}

function renderChart(find, daily) {
  // Only the visual scale needs floating point. Keep exact amounts in every label.
  const peak = Math.max(...daily.map(row => Math.max(Number(row.high), Number(row.reported))));
  const step = 10 ** Math.floor(Math.log10(peak || 1));
  const top = Math.ceil((peak || 1) / step) * step;
  const axis = find(".ticks");
  axis.replaceChildren(...[top, top / 2, 0].map(n => element("span", n.toLocaleString(undefined, { notation: "compact" }))));
  const plot = find(".plot");
  plot.replaceChildren();
  const lastActive = daily.findLastIndex(row => row.jobs > 0);
  // Center labels in five even intervals for longer date ranges.
  const labels = new Set(Array.from({ length: 5 }, (_, i) => Math.floor((i + 0.5) * daily.length / 5)));
  let selected;
  const buttons = daily.map((row, index) => {
    const date = shortDate.format(new Date(row.date + "T12:00:00"));
    const label = [date, count(row.jobs, "job"), reported(row) + " reported", estimated(row) + " estimated"];
    const button = element("button", "");
    button.type = "button";
    button.tabIndex = -1;
    button.setAttribute("aria-label", label.join(", "));
    for (const [color, amount] of [["reported", row.reported], ["estimated", row.high]]) {
      const bar = element("span", "", color);
      bar.style.height = (Number(amount) * 100 / top) + "%";
      button.append(bar);
    }
    if (daily.length <= 7 || labels.has(index)) {
      button.append(element("span", date, "day-label"));
    }
    function select() {
      if (selected === button) return;
      if (selected) {
        selected.tabIndex = -1;
        selected.setAttribute("aria-pressed", "false");
      }
      selected = button;
      button.tabIndex = 0;
      button.setAttribute("aria-pressed", "true");
      find(".day-detail").replaceChildren(...label.map(text => element("span", text)));
    }
    button.onpointerenter = button.onfocus = button.onclick = select;
    button.onkeydown = event => {
      const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: daily.length - 1 }[event.key];
      if (next == null) return;
      event.preventDefault();
      buttons[next]?.focus();
    };
    plot.append(button);
    if (index === lastActive) select();
    return button;
  });
}

function renderModels(body, models) {
  body.replaceChildren();
  for (const row of models) {
    const tr = element("tr", "");
    const name = element("th", row.model);
    name.scope = "row";
    name.append(element("small", row.kind === "image" ? "Image" : "Video"));
    tr.append(name, element("td", row.jobs), element("td", reported(row)), element("td", estimated(row)));
    body.append(tr);
  }
}

function exportCSV(rows, from, to) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([usageCSV(rows)], { type: "text/csv;charset=utf-8" }));
  link.download = "topaz-credits-" + from + "-" + to + ".csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

export function createUsage(container, exportButton) {
  container.innerHTML = markup;
  const find = selector => container.querySelector(selector);
  const period = find(".period"), kind = find(".media"), model = find(".model");
  const start = find(".start"), end = find(".end");
  let jobs = [], days;

  function refreshModels() {
    const previous = model.value;
    const names = new Set(jobs.filter(job => !kind.value || job.kind === kind.value).map(modelName));
    const all = element("option", "All models");
    all.value = "";
    model.replaceChildren(all, ...[...names].sort().map(name => element("option", name)));
    model.value = names.has(previous) ? previous : "";
  }

  function render() {
    const message = find(".usage-message");
    const results = find(".usage-results");
    message.textContent = "";
    results.hidden = exportButton.disabled = true;
    exportButton.onclick = null;
    if (!days) return;
    const now = new Date();
    const today = localDay(now);
    const earliest = localDay(new Date(now.getTime() - days * 86400000));
    const custom = period.value === "custom";
    find(".dates").hidden = !custom;
    start.min = end.min = earliest;
    start.max = end.max = today;
    const from = custom ? start.value : period.value === "all" ? earliest : daysAgo(now, Number(period.value || 7) - 1);
    const to = custom ? end.value : today;
    if (from.length !== 10 || to.length !== 10 || from < earliest || to > today || from > to) {
      message.textContent = "Choose dates within your history, with the start on or before the end.";
      return;
    }
    const { total, excluded, daily, models, breakdown } = summarize(jobs, { from, to, kind: kind.value, model: model.value });
    if (!total.jobs) {
      message.textContent = !jobs.length ? "No jobs in local history yet. Run an upscale to see credit usage." :
        excluded ? "No confirmed completions. Check the status of individual jobs in Job history." :
          "No matching jobs. Try another date range, media type or model.";
      return;
    }
    results.hidden = exportButton.disabled = false;
    exportButton.onclick = () => exportCSV(breakdown, from, to);
    find(".report-total").textContent = reported(total);
    find(".estimate-total").textContent = estimated(total);
    find(".job-total").textContent = total.jobs.toLocaleString();
    find(".report-count").textContent = count(total.reports, "job");
    find(".estimate-count").textContent = count(total.estimates, "job");
    find(".media-count").textContent = count(total.images, "image") + ", " + count(total.jobs - total.images, "video");
    renderChart(find, daily);
    renderModels(find("tbody"), models);
    const notes = [];
    if (total.unknown) notes.push(count(total.unknown, "completed job") + " without credit data.");
    if (excluded) notes.push("Excluded " + count(excluded, "job") + " without confirmed completion.");
    message.textContent = notes.join(" ");
  }

  kind.onchange = () => { refreshModels(); render(); };
  period.onchange = model.onchange = start.oninput = end.oninput = render;
  return (entries, retentionDays) => {
    jobs = entries;
    days = retentionDays;
    if (!start.value && !end.value) {
      const now = new Date();
      start.value = daysAgo(now, 6);
      end.value = localDay(now);
    }
    refreshModels();
    render();
  };
}

const markup = `
  <style>
    .topaz-history .usage-view { --actual:#39b699; --quote:#eda244; margin-top:14px }
    .usage-view .controls,.usage-view .dates { display:flex; gap:8px; margin-bottom:10px }
    .usage-view .controls select { flex:1 1 0 }
    .usage-view .dates label { display:flex; align-items:center; flex:1; gap:8px; min-width:0 }
    .usage-view .dates input { width:100% }
    .usage-view .metrics { display:grid; grid-template-columns:repeat(3,minmax(0,1fr));
      padding:14px 0; border-block:1px solid #8885; user-select:text }
    .usage-view .metrics > div { padding:0 14px; font-size:13px }
    .usage-view .metrics > div + div { border-left:1px solid #8885 }
    .usage-view strong { display:block; font:600 26px/1.4 system-ui; font-variant-numeric:tabular-nums }
    .usage-view .reported { background:var(--actual) }
    .usage-view .estimated { background:var(--quote) }
    .usage-view .metrics i { display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:6px }
    .usage-view .chart-heading { display:flex; justify-content:space-between; align-items:baseline; gap:8px; margin:15px 0 }
    .topaz-history .usage-view h3 { font-size:15px }
    .usage-view .chart { display:flex; gap:10px; font-size:12px; margin-right:6px }
    .usage-view .ticks { display:flex; flex-direction:column; justify-content:space-between;
      text-align:right; line-height:0; opacity:.75 }
    .usage-view .plot { flex:1; min-width:0; display:flex; height:104px; border-block:1px solid #8885;
      background:linear-gradient(transparent 49.5%,#8884 49.5% 50.5%,transparent 50.5%) }
    .topaz-history .plot button { flex:1; position:relative; align-items:end; justify-content:center;
      display:flex; gap:min(4%,3px); background:none; border:0; border-radius:4px 4px 0 0; padding:0 }
    .topaz-history .plot button[aria-pressed=true] { background:#8882 }
    .usage-view .plot button > span:not(.day-label) { width:36%; max-width:21px; border-radius:3px 3px 0 0 }
    .usage-view .day-label { position:absolute; top:calc(100% + 5px); white-space:nowrap; opacity:.8 }
    .usage-view .day-detail { display:flex; justify-content:center; flex-wrap:wrap; gap:4px 18px;
      font-size:13px; margin:34px 0 12px; user-select:text }
    .usage-view .day-detail span:first-child { font-weight:600 }
    .usage-view .model-table { max-height:23vh; overflow:auto; border-block:1px solid #8885; user-select:text }
    .usage-view table { width:100%; font:inherit; font-size:13px; border-spacing:0; table-layout:fixed }
    .usage-view :is(th,td) { text-align:right; padding:7px 10px; vertical-align:middle }
    .usage-view th { font-weight:500 }
    .usage-view th:first-child { text-align:left; width:40% }
    .usage-view thead th { position:sticky; top:0; background:var(--comfy-menu-bg,#222); z-index:1 }
    .usage-view tbody :is(th,td) { border-top:1px solid #8884 }
    .usage-view th small { display:inline; font-weight:400; margin-left:8px }
    .usage-view .usage-message:not(:empty) { margin:12px 0; font-size:13px }
    @media (max-width:620px) {
      .usage-view .controls,.usage-view .dates { flex-wrap:wrap }
      .usage-view .controls select { flex-basis:40% }
      .usage-view .dates label { flex-basis:100% }
      .usage-view .metrics > div { padding:0 5px; font-size:12px }
      .usage-view strong { font-size:21px }
      .usage-view .chart-heading { display:block }
      .usage-view .chart { font-size:10px }
      .usage-view .day-detail { font-size:12px; gap:4px 8px }
      .usage-view table { font-size:12px }
      .usage-view :is(th,td) { padding:6px 3px }
      .usage-view th:first-child { width:32% }
      .usage-view th:nth-child(2) { width:14% }
      .usage-view th small { display:block; margin-left:0 }
    }
  </style>
  <div class="controls">
    <select class="period" aria-label="Submission dates">
      <option value="1">Today</option><option value="7" selected>Last 7 days</option>
      <option value="all">All retained history</option><option value="custom">Custom dates</option>
    </select>
    <select class="media" aria-label="Media type"><option value="">All media</option><option value="image">Images</option><option value="video">Videos</option></select>
    <select class="model" aria-label="Model"><option value="">All models</option></select>
  </div>
  <div class="dates" hidden>
    <label>From <input class="start" type="date"></label><label>To <input class="end" type="date"></label>
  </div>
  <div class="usage-results" hidden>
    <div class="metrics">
      <div><i class="reported"></i>Reported credits<strong class="report-total"></strong><small class="report-count"></small></div>
      <div><i class="estimated"></i>Estimated credits<strong class="estimate-total"></strong><small class="estimate-count"></small></div>
      <div>Completed jobs<strong class="job-total"></strong><small class="media-count"></small></div>
    </div>
    <div class="chart-heading"><h3>Daily credits</h3><small>Local submission dates. Bars use upper estimates.</small></div>
    <div class="chart">
      <div class="ticks" aria-hidden="true"></div>
      <div class="plot" role="group" aria-label="Daily amounts. Use left and right arrows to change day."></div>
    </div>
    <div class="day-detail" aria-live="polite"></div>
    <div class="model-table">
      <table aria-label="Completed jobs and credits by model">
        <thead><tr><th>Model</th><th>Jobs</th><th>Reported</th><th>Estimated</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>
  <div class="usage-message" role="status"></div>`;
