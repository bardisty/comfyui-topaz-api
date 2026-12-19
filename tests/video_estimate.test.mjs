import test from "node:test";
import assert from "node:assert/strict";

let Box;
const api = {};
globalThis.window = { comfyAPI: { app: { app: { registerExtension() {} } }, api: { api } } };
globalThis.HTMLElement = class {
  style = {};
  append() {}
  setAttribute() {}
};
globalThis.document = { createElement: () => new HTMLElement() };
globalThis.customElements = { get() {}, define(_, ctor) { Box = ctor; } };
const { previewData } = await import("../web/video_estimate.js");

function graph() {
  const source = { comfyClass: "LoadVideo", widgets: [{ name: "file", value: "clip.MP4" }] };
  const node = {
    inputs: [{ name: "video", link: 1 }, { name: "model.sharpness" }],
    getInputNode: () => source,
    widgets: Object.entries({
      model: "Starlight 2.7", "model.sharpness": 4, resolution: "4K (2160p)",
      interpolation: "Apollo", "interpolation.fps": 48, "interpolation.slowmo": 1,
      encoder: "H265 10-bit", compression: "Low", filename_prefix: "private",
      max_credits: 6, estimate_only: false, report: "old job",
    }).map(([name, value]) => ({ name, value })),
  };
  return { source, node };
}

test("video button sends only the file selection and quote inputs on explicit click", async () => {
  const { node } = graph();
  const requests = [];
  api.fetchApi = async (path, options) => {
    requests.push([path, options.method, JSON.parse(options.body)]);
    return { ok: true, json: async () => ({ report: "Topaz estimate: 3–7 credits\nWARNING Over limit" }) };
  };
  const box = new Box();
  box.init(node);
  box.refresh();
  assert.deepEqual(requests, []);
  await box.button.onclick();
  assert.deepEqual(requests, [["/topaz-api/video/estimate", "POST", {
    file: "clip.MP4", model: { model: "Starlight 2.7", sharpness: 4 }, resolution: "4K (2160p)",
    interpolation: { interpolation: "Apollo", fps: 48, slowmo: 1 }, encoder: "H265 10-bit",
    compression: "Low", max_credits: 6,
  }]]);
  assert.match(box.message.textContent, /Over limit/);
  node.widgets[1].value = 3;
  box.refresh();
  assert.doesNotMatch(box.message.textContent, /Over limit/);
  assert.equal(requests.length, 1);
});

test("runtime inputs, uploads and non-MP4s need queued estimate_only", () => {
  const { node, source } = graph();
  node.isInputConnected = () => true;
  assert.equal(previewData(node), null);
  node.isInputConnected = i => i === 0;
  for (const changes of [{ mode: 4 }, { isUploading: true }, { comfyClass: "CreateVideo" },
                         { inputs: [{ name: "file", link: 1 }] }, { widgets: [{ name: "file", value: "a.mov" }] }]) {
    node.getInputNode = () => ({ ...source, ...changes });
    const box = new Box();
    box.init(node);
    assert.equal(box.button.disabled, true);
    assert.match(box.message.textContent, /estimate_only/);
  }
});

test("a slow response cannot overwrite a later quote or submit twice", async () => {
  const { node, source } = graph();
  const pending = [];
  api.fetchApi = () => new Promise(resolve => pending.push(report => resolve({ ok: true, json: () => ({ report }) })));
  const box = new Box();
  box.init(node);
  const first = box.request();
  await box.request();
  assert.equal(pending.length, 1);
  source.widgets[0].value = "new.mp4";
  box.refresh();
  const second = box.request();
  pending[1]("new quote");
  await second;
  pending[0]("old quote");
  await first;
  assert.equal(box.message.textContent, "new quote");
  assert.equal(box.button.disabled, false);
});
