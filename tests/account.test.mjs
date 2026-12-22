import test from "node:test";
import assert from "node:assert/strict";

let extension, dialog;
const api = {};
globalThis.window = { comfyAPI: { api: { api }, app: { app: { registerExtension(e) { extension = e; } } } } };

class Element extends EventTarget {
  fields = {};
  children = [];
  style = {};
  offsetHeight = 0;
  attributes = new Map();
  querySelector(name) { return this.fields[name] ??= new Element(); }
  setAttribute(name, value) { this.attributes.set(name, value); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  append(...items) { this.children.push(...items); }
  replaceChildren() { this.children = []; }
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatchEvent(new Event("close")); }
  remove() { this.removed = true; }
}

globalThis.document = {
  createElement: () => new Element(),
  body: { append(el) { dialog = el; } },
  querySelector: () => dialog?.open ? dialog : null,
};
await import("../web/account.js");
const open = extension.commands[0].function;
const field = name => dialog.querySelector(name);
const refresh = () => field(".refresh").onclick();
const counts = () => field("dl").children.map(el => el.textContent);
const reply = data => ({ ok: true, json: async () => data });

test("the Help command and non-serialized node buttons check only on demand", async () => {
  const calls = [];
  api.fetchApi = async (path, init) => {
    calls.push([path, init]);
    return reply({ status: "ok", source: "TOPAZ_API_KEY", available_credits: 8, reserved_credits: 4, total_credits: 12 });
  };
  assert.deepEqual(extension.menuCommands, [{ path: ["Help"], commands: [extension.commands[0].id] }]);
  extension.nodeCreated({ comfyClass: "LoadImage" });
  for (const comfyClass of ["TopazAPIImageUpscale", "TopazAPIRetrieveImage", "TopazAPIVideoUpscale", "TopazAPIRetrieveVideo"]) {
    const button = {};
    extension.nodeCreated({ comfyClass, addWidget(type, text, value, click, options) {
      assert.equal(type, "button");
      assert.equal(value, null);
      assert.equal(click, open);
      assert.equal(options.serialize, false);
      return button;
    } });
    assert.equal(button.serialize, false);
  }
  assert.equal(calls.length, 0);
  await open();
  assert.equal(calls.length, 1);
  const [path, init] = calls[0];
  assert.equal(path, "/topaz-api/account/check");
  assert.equal(init.method, "POST");
  assert.equal(init.body, undefined);
  assert.deepEqual(init.headers, { "Content-Type": "application/json" });
  assert.equal(field("strong").textContent, "API key verified");
  assert.equal(field(".source").textContent, "TOPAZ_API_KEY environment variable");
  const checked = new Date(field("time").dateTime);
  assert.equal(field("time").textContent, "Checked at " + checked.toLocaleTimeString());
  assert.deepEqual(counts(), ["Available", "8", "Reserved", "4", "Total", "12"]);
  field(".close").onclick();
  assert.equal(dialog.removed, true);
});

test("refresh clears stale counts and distinguishes zero, hidden, rejected and unavailable", async () => {
  let data = { status: "ok", source: "topaz_api_key.txt", available_credits: 0 };
  api.fetchApi = async () => reply(data);
  await open();
  assert.equal(field("strong").textContent, "API key verified");
  assert.equal(field(".source").textContent, "topaz_api_key.txt in the ComfyUI user folder");
  assert.deepEqual(counts(), ["Available", "0"]);
  assert.match(field(".message").textContent, /No credits available/);
  for (const [status, heading] of [["hidden", /verified/], ["rejected", /rejected/], ["missing", /No API key/], ["misnamed", /Rename/], ["misplaced", /Move/],
                                   ["timeout", /too long/], ["ok", /Couldn’t verify/], ["unexpected", /Couldn’t verify/]]) {
    data = { status, source: "private", available_credits: "private", error: "private" };
    await refresh();
    assert.match(field("strong").textContent, heading);
    assert.equal(field(".source").textContent, "");
    assert.doesNotMatch(field(".message").textContent, /private/);
    assert.deepEqual(counts(), []);
    assert.equal(field("section").hidden, true);
  }
  api.fetchApi = async () => { throw Error("private"); };
  await refresh();
  assert.match(field("strong").textContent, /ComfyUI/);
  dialog.close();
});

test("refresh keeps the control in place and focusable without showing stale credits", async () => {
  api.fetchApi = async () => reply({ status: "ok", available_credits: 9 });
  await open();
  const details = field('[role="status"]');
  details.offsetHeight = 160;
  let finish;
  api.fetchApi = () => new Promise(resolve => { finish = resolve; });
  const pending = refresh();
  assert.equal(details.style.minHeight, "160px");
  assert.ok(field("section").hidden);
  assert.deepEqual(counts(), []);
  assert.equal(field(".refresh").getAttribute("aria-disabled"), "true");
  assert.ok(!field(".refresh").disabled);
  finish(reply({ status: "ok", available_credits: 7 }));
  await pending;
  assert.equal(details.style.minHeight, "");
  assert.equal(field(".refresh").getAttribute("aria-disabled"), "false");
  assert.deepEqual(counts(), ["Available", "7"]);
  dialog.close();
});

test("one check at a time, closing discards a late response", async () => {
  const pending = [];
  api.fetchApi = (_, { signal }) => new Promise(resolve => pending.push({ resolve, signal }));
  const first = open();
  await refresh();
  await open();
  assert.equal(pending.length, 1);
  assert.equal(field(".refresh").getAttribute("aria-disabled"), "true");
  dialog.close();
  assert.equal(pending[0].signal.aborted, true);
  const second = open();
  pending[1].resolve(reply({ status: "ok", available_credits: 1 }));
  await second;
  pending[0].resolve(reply({ status: "ok", available_credits: 99 }));
  await first;
  assert.deepEqual(counts(), ["Available", "1"]);
  dialog.close();
});
