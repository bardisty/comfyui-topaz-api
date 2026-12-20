// Use the browser's calendar, as in job history. Build consecutive days at
// local noon so daylight saving changes don't skip or repeat a date.
export function localDay(date) {
  const pad = n => String(n).padStart(2, "0");
  return [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join("-");
}

export function daysAgo(now, count) {
  const date = new Date(now);
  date.setDate(date.getDate() - count);
  return localDay(date);
}

export const modelName = job => job.model || "Unknown model";
const amount = n => Number.isSafeInteger(n) && n >= 0;

function totals() {
  return { jobs: 0, images: 0, reports: 0, estimates: 0, unknown: 0, reported: 0n, low: 0n, high: 0n };
}

function add(row, job) {
  row.jobs++;
  if (job.kind === "image") row.images++;
  // Never include both the quote and the reported charge. Zero is a real
  // report, and a single-valued video estimate is still an estimate.
  if (job.kind === "image" && amount(job.credits)) {
    row.reports++;
    row.reported += BigInt(job.credits);
  } else if (amount(job.low) && amount(job.high) && job.high >= job.low) {
    row.estimates++;
    row.low += BigInt(job.low);
    row.high += BigInt(job.high);
  } else row.unknown++;
}

function bucket(map, key, fields) {
  if (!map.has(key)) map.set(key, { ...fields, ...totals() });
  return map.get(key);
}

export function summarize(jobs, { from, to, kind, model }) {
  const total = totals(), daily = new Map(), models = new Map(), breakdown = new Map();
  const day = new Date(from + "T12:00:00"), end = new Date(to + "T12:00:00");
  for (; day <= end; day.setDate(day.getDate() + 1)) {
    const date = localDay(day);
    daily.set(date, { date, ...totals() });
  }
  let excluded = 0;
  // History has one record per media type and Topaz ID. Retrieving an
  // existing job updates that row without moving its original submission day.
  for (const job of jobs) {
    if ((kind && job.kind !== kind) || (model && modelName(job) !== model)) continue;
    const date = localDay(new Date(job.created));
    if (!daily.has(date)) continue;
    if (job.status !== "complete" && !job.completed) {
      excluded++;
      continue;
    }
    const fields = { kind: job.kind, model: modelName(job) };
    const key = job.kind + "/" + fields.model;
    add(total, job);
    add(daily.get(date), job);
    add(bucket(models, key, fields), job);
    add(bucket(breakdown, date + "/" + key, { date, ...fields }), job);
  }
  return {
    total, excluded, daily: [...daily.values()],
    models: [...models.values()].sort((a, b) => b.jobs - a.jobs || a.model.localeCompare(b.model)),
    breakdown: [...breakdown.values()].sort((a, b) => a.date.localeCompare(b.date) || a.model.localeCompare(b.model)),
  };
}

function csvText(text) {
  const safe = /^\s*[=+@-]/.test(text) ? "'" + text : text;
  return '"' + safe.replaceAll('"', '""') + '"';
}

export function usageCSV(breakdown) {
  const lines = ["Submission date,Media,Model,Completed jobs,Reported jobs,Reported credits,Estimated jobs,Estimated min,Estimated max,Unknown cost jobs"];
  for (const row of breakdown) {
    lines.push([row.date, csvText(row.kind), csvText(row.model), row.jobs, row.reports, row.reports ? row.reported : "",
      row.estimates, row.estimates ? row.low : "", row.estimates ? row.high : "", row.unknown].join(","));
  }
  return lines.join("\r\n") + "\r\n";
}
