import test from "node:test";
import assert from "node:assert/strict";
import { daysAgo, localDay, summarize, usageCSV } from "../web/credit_usage.js";

process.env.TZ = "America/Los_Angeles";
const period = { from: "2026-03-07", to: "2026-03-09" };
const image = { kind: "image", model: "Standard 2", status: "complete", low: 2, high: 2,
  created: Date.parse("2026-03-08T12:00:00"), updated: Date.parse("2026-04-02T12:00:00") };
const video = { ...image, kind: "video", model: "Proteus + Apollo", low: 5, high: 7 };

test("each completed job contributes a report or an estimate or an unknown, never both prices", () => {
  const { total, daily, models, breakdown } = summarize([
    { ...image, credits: 0 }, { ...image, credits: 4 }, { ...image, credits: null },
    { ...image, low: null, high: null }, { ...video, credits: 42 }, { ...video, low: 1, high: 1 },
  ], period);
  assert.deepEqual(total, {
    jobs: 6, images: 4, reports: 2, estimates: 3, unknown: 1, reported: 4n, low: 8n, high: 10n,
  });
  assert.deepEqual(daily.map(row => row.jobs), [0, 6, 0]);
  assert.deepEqual(models.map(row => [row.model, row.jobs]), [["Standard 2", 4], ["Proteus + Apollo", 2]]);
  assert.equal(breakdown.length, 2);
  assert.ok(breakdown.every(row => row.date === "2026-03-08"));
});

test("only known completions count after expiry, even when every other job has an estimate", () => {
  const statuses = ["requested", "accepted", "submitted", "queued", "processing", "canceled", "failed", "expired", "deleted"];
  const jobs = statuses.map(status => ({ ...video, status, completed: 0 }));
  jobs.push({ ...video, status: "expired", completed: 1 }, { ...image, status: "deleted", completed: 1, credits: 0 });
  const { total, excluded } = summarize(jobs, period);
  assert.equal(excluded, statuses.length);
  assert.equal(total.jobs, 2);
  assert.equal(total.reports, 1);
  assert.equal(total.high, 7n);
  assert.equal(summarize(jobs, { ...period, kind: "image" }).excluded, 0);
});

test("inclusive local submission dates handle midnight, both DST transitions and days with no jobs", () => {
  const start = Date.parse("2026-03-07T00:00:00");
  const beyond = Date.parse("2026-03-10T00:00:00");
  const jobs = [start - 1, start, beyond - 1, beyond].map(created => ({ ...image, created }));
  const { daily } = summarize(jobs, period);
  assert.deepEqual(daily.map(row => [row.date, row.jobs]), [["2026-03-07", 1], ["2026-03-08", 0], ["2026-03-09", 1]]);
  assert.equal(localDay(new Date("2026-03-10T06:59:59Z")), "2026-03-09");
  assert.equal(daysAgo(new Date("2026-03-09T00:15:00"), 1), "2026-03-08");
  assert.equal(daysAgo(new Date("2026-11-01T23:45:00"), 1), "2026-10-31");
  const fall = summarize([], { from: "2026-10-31", to: "2026-11-02" });
  assert.deepEqual(fall.daily.map(row => row.date), ["2026-10-31", "2026-11-01", "2026-11-02"]);
});

test("filters and rollups keep media distinct, aggregate model names exactly and retain missing models", () => {
  const jobs = [image, { ...video, model: image.model }, video, { ...video, model: null }];
  assert.equal(summarize(jobs, period).models.length, 4);
  assert.equal(summarize(jobs, { ...period, model: image.model }).models.length, 2);
  assert.equal(summarize(jobs, { ...period, model: image.model, kind: "video" }).total.high, 7n);
  assert.equal(summarize(jobs, { ...period, model: "Proteus" }).total.jobs, 0);
  assert.equal(summarize(jobs, { ...period, model: "Unknown model" }).total.jobs, 1);
});

test("totals remain exact above the safe integer limit and invalid costs remain unknown", () => {
  const n = Number.MAX_SAFE_INTEGER;
  const { total } = summarize([
    { ...image, credits: n }, { ...image, credits: 2 }, { ...video, low: n, high: n }, video,
    { ...video, high: 2 }, { ...video, low: -1 }, { ...video, low: 1.5 }, { ...video, high: n + 1 },
  ], period);
  assert.equal(total.reported, BigInt(n) + 2n);
  assert.equal(total.high, BigInt(n) + 7n);
  assert.equal(total.unknown, 4);
});

test("CSV groups by date, media and model, escapes text and leaves absent amounts blank", () => {
  const jobs = [
    { ...image, id: "private", filename: "private.png", credits: 0 }, { ...image, low: null },
    { ...video, model: '=SUM(1,2)"', created: Date.parse("2026-03-09T01:00:00") },
    { ...video, model: '=SUM(1,2)"', created: Date.parse("2026-03-09T02:00:00") },
  ];
  const csv = usageCSV(summarize(jobs, period).breakdown);
  assert.deepEqual(csv.split("\r\n").slice(1), [
    '2026-03-08,"image","Standard 2",2,1,0,0,,,1',
    '2026-03-09,"video","\'=SUM(1,2)""",2,0,,2,10,14,0',
    "",
  ]);
  assert.doesNotMatch(csv, /private/);
});
