import test from "node:test";
import assert from "node:assert/strict";
import { attachReview, reviewButton, reviewCancellation } from "../web/video_cancel.js";

const id = "9ae61710-6a10-4b77-8cde-31acb71e574d";
const quote = { status: "processing", progress: 30, creditsReserved: 10, creditsToCommit: 3, creditsToRefund: 7, confirmation: "first" };
const reply = (data, ok = true) => ({ ok, json: async () => data });
let dialog;
const api = {};
globalThis.window = { comfyAPI: { api: { api } } };
class Element extends EventTarget {
  fields = {};
  style = {};
  querySelector(name) { return this.fields[name] ??= new Element(); }
  setAttribute() {}
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatchEvent(new Event("close")); }
  remove() { this.removed = true; }
  focus() { this.focused = true; }
}
globalThis.document = {
  createElement: () => new Element(),
  body: { append(el) { dialog = el; } },
  querySelector: () => dialog?.open ? dialog : null,
};
const field = name => dialog.querySelector(name);
const click = name => field(name).onclick({ detail: 1 });
test.afterEach(() => dialog?.close());

test("a live report only previews on click and Keep job never sends a cancellation", async () => {
  const calls = [];
  api.fetchApi = async (path, args) => {
    calls.push([path, args.method, JSON.parse(args.body)]);
    return reply(quote);
  };
  const button = reviewButton(id);
  assert.equal(calls.length, 0);
  await button.onclick();
  assert.equal(field("code").textContent, id);
  assert.equal(field("span").textContent, "30%");
  assert.deepEqual([".reserved", ".charge", ".refund"].map(name => field(name).textContent),
    ["10 credits", "3 credits", "7 credits"]);
  assert.equal(field(".close").textContent, "Keep job");
  assert.ok(field(".close").focused);
  await click(".close");
  assert.ok(dialog.removed);
  assert.deepEqual(calls, [["/topaz-api/video/cancel-estimate", "POST", { request_id: id }]]);
});

test("a confirmed cancellation is reflected on the specific live report", async () => {
  const button = reviewButton(id);
  const other = reviewButton("8" + id.slice(1));
  api.fetchApi = async path => reply(path.endsWith("estimate") ? quote : { status: "submitted" });
  await button.onclick();
  assert.ok(!button.disabled);
  await click(".confirm");
  assert.ok(button.disabled && !other.disabled);
  assert.equal(button.textContent, "Cancellation requested");
});

test("terminal review results refresh history and only label canceled jobs as canceled", async () => {
  for (const status of ["complete", "failed", "canceled"]) {
    const changes = [];
    api.fetchApi = async () => reply({ status });
    await reviewCancellation(id, false, state => changes.push(state));
    assert.deepEqual(changes, [status]);
    assert.ok(field(".confirm").hidden);
    dialog.close();
    const button = reviewButton(id);
    await button.onclick();
    assert.equal(button.textContent, "Video " + status);
    assert.ok(button.disabled);
    dialog.close();
  }
});

test("Retrieve Video requires a literal ID and a separate confirmation for each revised estimate", async () => {
  const calls = [];
  const revised = { ...quote, creditsToCommit: 4, creditsToRefund: 6, confirmation: "second", changed: true };
  const responses = [quote, revised, { status: "submitted" }];
  api.fetchApi = async (path, args) => {
    calls.push([path, JSON.parse(args.body)]);
    return reply(responses.shift());
  };
  const fieldId = { name: "request_id", value: "" };
  const input = { name: "request_id" };
  const widget = {};
  attachReview({ widgets: [fieldId], inputs: [input], addWidget(type, name, value, handler, options) {
    assert.equal(type, "button");
    assert.equal(options.serialize, false);
    widget.callback = handler;
    return widget;
  } });
  assert.equal(widget.serialize, false);
  await widget.callback();
  assert.match(field("p").textContent, /paste/);
  dialog.close();
  fieldId.value = " " + id.toUpperCase() + " ";
  input.link = 0;
  await widget.callback();
  assert.match(field("p").textContent, /connected/);
  dialog.close();
  assert.equal(calls.length, 0);
  input.link = null;
  await widget.callback();
  fieldId.value = "other";
  await click(".confirm");
  assert.equal(field(".charge").textContent, "4 credits");
  assert.match(field(".notice").textContent, /changed/);
  assert.equal(calls.length, 2);
  await click(".confirm");
  assert.match(field("p").textContent, /accepted/);
  assert.ok(field(".confirm").hidden);
  assert.deepEqual(calls, [
    ["/topaz-api/video/cancel-estimate", { request_id: id }],
    ["/topaz-api/video/cancel", { request_id: id, confirmation: "first" }],
    ["/topaz-api/video/cancel", { request_id: id, confirmation: "second" }],
  ]);
});

test("refresh clears the previous confirmation even when the estimate becomes invalid", async () => {
  for (const data of [{ ...quote, creditsReserved: 9 }, { ...quote, creditsToCommit: "3" },
    { ...quote, confirmation: "" }, { status: "canceled" }, { status: "requested" }, { status: "private" }]) {
    const responses = [quote, data];
    api.fetchApi = async () => reply(responses.shift());
    await reviewCancellation(id);
    await click(".refresh");
    assert.ok(field("section").hidden && field(".confirm").hidden);
    assert.doesNotMatch(field("p").textContent, /private/);
    await click(".confirm");
    assert.equal(responses.length, 0);
    dialog.close();
  }
});

test("double click and lost confirmation do not issue another cancellation", async () => {
  let reject, count = 0;
  api.fetchApi = async () => ++count === 1 ? reply(quote) : new Promise((_, fail) => { reject = fail; });
  await reviewCancellation(id);
  const pending = click(".confirm");
  assert.ok(field(".close").disabled);
  await click(".confirm");
  await click(".refresh");
  await reviewCancellation(id);
  assert.equal(count, 2);
  reject(new Error("private"));
  await pending;
  assert.match(field("p").textContent, /may still be running/);
  assert.doesNotMatch(field("p").textContent, /private/);
  assert.ok(field(".confirm").hidden && !field(".close").disabled);
  await click(".confirm");
  assert.equal(count, 2);
});

test("a late estimate cannot reopen a closed dialog or replace the next review", async () => {
  let resolve;
  api.fetchApi = () => new Promise(done => { resolve = done; });
  const first = reviewCancellation(id);
  dialog.close();
  api.fetchApi = async () => reply({ error: "disabled" }, false);
  await reviewCancellation(id);
  resolve(reply(quote));
  await first;
  assert.match(field("p").textContent, /disabled/);
  assert.ok(field(".confirm").hidden);
});
