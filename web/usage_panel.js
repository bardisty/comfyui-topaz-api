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
  const plot = find(".plot"), slider = find(".day-slider");
  const previous = find(".previous-day"), next = find(".next-day");
  const last = daily.length - 1;
  const dates = daily.map(row => shortDate.format(new Date(row.date + "T12:00:00")));
  // Keep a few well-spaced ticks on small screens, even for a full month.
  const countLabels = daily.length <= 7 ? daily.length : 5;
  const labels = Array.from({ length: countLabels }, (_, i) => Math.floor((i + 0.5) * daily.length / countLabels));
  const columns = daily.map((row, index) => {
    const column = element("div", "", "day");
    for (const [color, amount] of [["reported", row.reported], ["estimated", row.high]]) {
      const bar = element("span", "", color);
      bar.style.height = (Number(amount) * 100 / top) + "%";
      column.append(bar);
    }
    const tick = labels.indexOf(index);
    if (tick !== -1) {
      const sparse = countLabels > 4 && tick % 2;
      column.append(element("span", dates[index], sparse ? "day-label minor" : "day-label"));
    }
    return column;
  });
  plot.replaceChildren(...columns);

  // One native range control covers the whole plot, even with 31 narrow bars.
  // The thumb spans one column so the first and last days have full hit areas.
  slider.hidden = previous.hidden = next.hidden = last === 0;
  slider.max = String(last);
  slider.style.setProperty("--day-width", (100 / daily.length) + "%");
  let selected;
  function select(index, announce = false) {
    if (index < 0 || index > last || index === selected) return;
    if (selected != null) columns[selected].className = "day";
    selected = index;
    columns[index].className = "day current";
    const row = daily[index];
    const label = [dates[index], count(row.jobs, "job"), reported(row) + " reported", estimated(row) + " estimated"];
    slider.value = String(index);
    slider.setAttribute("aria-valuetext", [dates[index], label[1],
      row.reports ? label[2] : "No reported credits", row.estimates ? label[3] : "No estimate"].join(", "));
    previous.setAttribute("aria-disabled", String(index === 0));
    next.setAttribute("aria-disabled", String(index === last));
    const detail = find(".day-detail");
    detail.setAttribute("aria-live", announce ? "polite" : "off");
    detail.replaceChildren(...label.map(text => element("span", text)));
  }
  previous.onclick = () => select(selected - 1, true);
  next.onclick = () => select(selected + 1, true);
  slider.oninput = () => select(Number(slider.value));
  slider.onpointermove = event => {
    // Let the native control handle taps and dragging. Incidental mouse motion
    // must not change the day a keyboard user is reading.
    if (event.pointerType !== "mouse" || event.buttons ||
        slider.matches(":disabled, :focus-visible") || previous.matches(":focus-visible") || next.matches(":focus-visible")) return;
    const { left, width } = slider.getBoundingClientRect();
    select(Math.floor((event.clientX - left) * daily.length / width));
  };
  select(daily.findLastIndex(row => row.jobs > 0));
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
    const heading = find(".empty-heading"), reset = find(".reset-filters");
    heading.textContent = "";
    reset.hidden = true;
    message.textContent = "";
    results.hidden = exportButton.disabled = true;
    exportButton.onclick = null;
    find(".controls").disabled = !days;
    if (!days) return; // The shared dialog supplies the loading or error message.
    const now = new Date();
    const today = localDay(now);
    const earliest = localDay(new Date(now.getTime() - days * 86400000));
    const custom = period.value === "custom";
    find(".dates").hidden = !custom;
    start.min = end.min = earliest;
    start.max = end.max = today;
    const from = custom ? start.value : period.value === "all" ? earliest : daysAgo(now, Number(period.value || 7) - 1);
    const to = custom ? end.value : today;
    const invalid = from.length !== 10 || to.length !== 10 || from < earliest || to > today || from > to;
    start.setAttribute("aria-invalid", String(invalid));
    end.setAttribute("aria-invalid", String(invalid));
    if (invalid) {
      heading.textContent = "Check your date range";
      message.textContent = "Choose dates within your history, with the start on or before the end.";
      reset.hidden = false;
      return;
    }
    const { total, excluded, daily, models, breakdown } = summarize(jobs, { from, to, kind: kind.value, model: model.value });
    if (!total.jobs) {
      heading.textContent = !jobs.length ? "No jobs in local history yet" :
        excluded ? "No confirmed completions" : "No matching jobs";
      message.textContent = !jobs.length ? "Your first completed image or video upscale will appear here." :
        excluded ? "Check the status of individual jobs in Job history." : "Try another date range, media type or model.";
      reset.hidden = !jobs.length || (period.value === "all" && !kind.value && !model.value);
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
    const unknown = !total.reports && !total.estimates;
    find(".trend").hidden = unknown;
    find(".unpriced").hidden = !unknown;
    if (!unknown) renderChart(find, daily);
    renderModels(find("tbody"), models);
    const notes = [];
    if (total.unknown) notes.push(count(total.unknown, "completed job") + " without credit data.");
    if (excluded) notes.push("Excluded " + count(excluded, "job") + " without confirmed completion.");
    message.textContent = notes.join(" ");
  }

  kind.onchange = () => { refreshModels(); render(); };
  period.onchange = model.onchange = start.oninput = end.oninput = render;
  find(".reset-filters").onclick = () => {
    period.value = "all";
    kind.value = model.value = "";
    start.value = start.min;
    end.value = end.max;
    refreshModels();
    render();
    period.focus();
  };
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
    .topaz-history .usage-view {
      --actual:color-mix(in srgb,#16b997 70%,currentColor);
      --quote:color-mix(in srgb,#ff9304 65%,currentColor);
      --rule:1px solid color-mix(in srgb,currentColor 18%,transparent);
      display:flex; flex-direction:column; flex:1 0 auto; margin-top:16px }
    .usage-view .selectors,.usage-view .dates { display:grid; gap:8px; margin-bottom:12px }
    .usage-view .selectors { grid-template-columns:repeat(3,minmax(0,1fr)) }
    .usage-view .dates { grid-template-columns:repeat(2,minmax(0,1fr)) }
    .usage-view .dates label { display:grid; grid-template-columns:auto minmax(0,1fr); align-items:center; gap:8px }
    .usage-view .dates input { width:100% }
    .usage-view .usage-results { display:flex; flex-direction:column; flex:1 0 auto }
    .usage-view .metrics { display:grid; grid-template-columns:repeat(3,minmax(0,1fr));
      padding:16px 0; border-block:var(--rule); user-select:text }
    .usage-view .metrics > div { padding:0 16px; font-size:14px }
    .usage-view .metrics > div:first-child { padding-left:0 }
    .usage-view .metrics > div + div { border-left:var(--rule) }
    .usage-view strong { display:block; font:600 28px/1.35 system-ui; font-variant-numeric:tabular-nums }
    .usage-view .reported { background:var(--actual) }
    .usage-view .estimated { background:repeating-linear-gradient(135deg,transparent 0 3px,
      color-mix(in srgb,currentColor 28%,transparent) 3px 4.5px),var(--quote) }
    .usage-view .metrics i { display:inline-block; width:11px; height:11px; border-radius:2px; margin-right:6px }
    .usage-view .chart-heading { display:flex; align-items:baseline; gap:8px; margin:16px 0 }
    .topaz-history .usage-view h3 { font-size:15px }
    .usage-view .chart { display:flex; gap:12px; font-size:12px; margin:0 4px 28px 0 }
    .usage-view .ticks { display:flex; flex-direction:column; justify-content:space-between;
      text-align:right; line-height:0; opacity:.78; user-select:none }
    .usage-view .chart-track { flex:1; position:relative; min-width:0 }
    .usage-view .plot { display:flex; height:104px; border-block:var(--rule); user-select:none;
      background:linear-gradient(transparent 49.5%,#8884 49.5% 50.5%,transparent 50.5%) }
    .usage-view .day { flex:1; min-width:0; position:relative; display:flex; align-items:end;
      justify-content:center; gap:min(4%,3px); border-radius:4px 4px 0 0 }
    .usage-view .day.current:not(:only-child) { background:color-mix(in srgb,currentColor 8%,transparent) }
    .usage-view .day.current:not(:only-child)::after { content:""; position:absolute; inset:auto 0 -1px;
      background:currentColor; height:2px; border-radius:1px }
    .usage-view .day > span:not(.day-label) { width:36%; max-width:22px; border-radius:3px 3px 0 0 }
    .usage-view .day-label { position:absolute; top:calc(100% + 4px); white-space:nowrap; opacity:.8 }
    .topaz-history .day-slider { position:absolute; inset:0; width:100%; height:100%; margin:0; padding:0;
      opacity:0; appearance:none; border:0; cursor:crosshair; touch-action:pan-y pinch-zoom }
    .usage-view .day-slider::-webkit-slider-thumb { appearance:none; width:var(--day-width); height:100% }
    .usage-view .day-slider::-moz-range-thumb { width:var(--day-width); height:100%; border:none }
    .usage-view .chart-track:has(:focus-visible) { outline:2px solid currentColor; outline-offset:2px; border-radius:4px }
    .usage-view .day-nav { display:flex; align-items:center; gap:8px; margin:4px 0 8px }
    .topaz-history .day-nav button { display:grid; place-items:center; width:44px; flex:none; background:none }
    .usage-view .day-nav button::before { content:""; width:9px; height:9px; border:solid currentColor;
      border-width:0 1.5px 1.5px 0; transform:rotate(-45deg); margin-right:4px }
    .usage-view button.previous-day::before { transform:rotate(135deg); margin:0 0 0 4px }
    .usage-view .day-detail { display:grid; grid-template-columns:1fr 1fr 1.25fr 1.5fr; gap:4px 8px;
      text-align:center; flex:1; font-size:14px; user-select:text; align-items:center; min-height:44px }
    .usage-view .day-detail span:first-child { font-weight:600 }
    .usage-view .model-table { min-height:116px; flex:1 1 0px; overflow:auto; border-block:var(--rule);
      scrollbar-width:thin; user-select:text }
    .usage-view table { width:100%; font:inherit; font-size:13px; border-spacing:0; table-layout:fixed }
    .usage-view :is(th,td) { text-align:right; padding:7px 8px; vertical-align:middle }
    .usage-view :is(th,td):last-child { padding-right:4px }
    .usage-view th { font-weight:500 }
    .usage-view th:first-child { text-align:left; width:40%; padding-left:4px }
    .usage-view thead th { position:sticky; top:0; background:var(--comfy-menu-bg,#222); z-index:1; font-weight:600 }
    .usage-view tbody :is(th,td) { border-top:var(--rule) }
    .usage-view th small { display:inline; font-weight:400; margin-left:8px }
    .usage-view .usage-feedback { padding-top:12px; font-size:13px; min-height:31px }
    .usage-view .usage-results[hidden] + .usage-feedback,.usage-view .unpriced {
      display:flex; flex-direction:column; justify-content:center; align-items:center; gap:8px;
      flex:1; min-height:150px; padding:24px 8px; text-align:center; text-wrap:balance; font-size:14px }
    .usage-view .usage-results[hidden] + .usage-feedback { border-block:var(--rule) }
    .usage-view .usage-message { max-width:68ch }
    .usage-view .empty-heading:not(:empty),.usage-view .unpriced h3 { margin:0; font-size:18px }
    .usage-view .empty-heading:empty { display:none }
    .usage-view .reset-filters { margin-top:8px }
    @media (min-width:621px) and (max-height:820px) {
      .topaz-history.show-usage { padding:12px 16px }
      .topaz-history .usage-view { margin-top:12px }
      .usage-view .metrics { padding:10px 0 }
      .usage-view .chart-heading { margin:10px 0 12px }
      .usage-view .plot { height:80px }
    }
    @media (max-width:620px) {
      .usage-view .selectors { grid-template-columns:repeat(2,minmax(0,1fr)) }
      .usage-view .selectors .model-filter { grid-column:1/-1 }
      .usage-view .dates { grid-template-columns:1fr }
      .usage-view .dates label { grid-template-columns:3em minmax(0,1fr) }
      .usage-view .metrics { grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px 0; padding:12px 0 }
      .usage-view .metrics > div { padding:0 0 0 10px; font-size:13px }
      .usage-view .metrics .jobs-metric { display:flex; align-items:baseline; flex-wrap:wrap; gap:4px 8px;
        border:0; grid-column:1/-1; padding:0 }
      .usage-view .jobs-metric small { margin-left:auto }
      .usage-view .jobs-metric strong { font-size:16px }
      .usage-view strong { font-size:22px }
      .usage-view .chart-heading { display:block }
      .usage-view .chart { font-size:11px }
      .usage-view .minor { display:none }
      .usage-view .day-detail { font-size:13px; grid-template-columns:1fr 1fr }
      .usage-view .model-table { flex:auto; max-height:48vh }
      .usage-view table { font-size:12px }
      .usage-view :is(th,td) { padding:6px 3px }
      .usage-view th:first-child { width:32% }
      .usage-view th:nth-child(2) { width:14% }
      .usage-view th small { display:block; margin-left:0 }
    }
    @media (max-width:370px) {
      .usage-view .selectors { grid-template-columns:1fr }
      .usage-view .metrics > div { font-size:12px }
      .usage-view .metrics i { width:8px; height:8px; margin-right:4px }
      .usage-view .day-detail { grid-template-columns:1fr; gap:0 }
    }
  </style>
  <fieldset class="controls" aria-label="Filter credit usage">
    <div class="selectors">
      <span class="select-wrap">
        <select class="period" aria-label="Submission dates">
          <option value="1">Today</option><option value="7" selected>Last 7 days</option>
          <option value="all">All history</option><option value="custom">Custom dates</option>
        </select>
      </span>
      <span class="select-wrap">
        <select class="media" aria-label="Media type"><option value="">All media</option><option value="image">Images</option><option value="video">Videos</option></select>
      </span>
      <span class="select-wrap model-filter">
        <select class="model" aria-label="Model"><option value="">All models</option></select>
      </span>
    </div>
    <div class="dates" hidden>
      <label>From <input class="start" type="date"></label><label>To <input class="end" type="date"></label>
    </div>
  </fieldset>
  <div class="usage-results" hidden>
    <div class="metrics">
      <div><i class="reported"></i>Reported credits<strong class="report-total"></strong><small class="report-count"></small></div>
      <div><i class="estimated"></i>Estimated credits<strong class="estimate-total"></strong><small class="estimate-count"></small></div>
      <div class="jobs-metric">Completed jobs<strong class="job-total"></strong><small class="media-count"></small></div>
    </div>
    <div class="trend">
      <div class="chart-heading"><h3>Daily credits</h3><small>Local submission dates. Bars use upper estimates.</small></div>
      <div class="chart">
        <div class="ticks" aria-hidden="true"></div>
        <div class="chart-track">
          <div class="plot" aria-hidden="true"></div>
          <input type="range" class="day-slider" min="0" step="1" aria-label="Daily credits by submission date">
        </div>
      </div>
      <div class="day-nav">
        <button type="button" class="previous-day" aria-label="Previous day"></button>
        <div class="day-detail" aria-atomic="true"></div>
        <button type="button" class="next-day" aria-label="Next day"></button>
      </div>
    </div>
    <div class="unpriced" hidden>
      <h3>Credit amounts unavailable</h3>
      <span>These jobs completed without a reported cost or an estimate.</span>
    </div>
    <div class="model-table" tabindex="0" role="region" aria-label="Model breakdown">
      <table aria-label="Completed jobs and credits by model">
        <thead><tr><th>Model</th><th>Jobs</th><th>Reported</th><th>Estimated</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>
  <div class="usage-feedback">
    <h3 class="empty-heading"></h3>
    <div class="usage-message" role="status"></div>
    <button type="button" class="reset-filters" hidden>Show all history</button>
  </div>`;
