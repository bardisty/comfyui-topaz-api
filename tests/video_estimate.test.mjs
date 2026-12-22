import test from "node:test";
import assert from "node:assert/strict";

let Box;
const api = {};
globalThis.window = { comfyAPI: { app: { app: { registerExtension() {} } }, api: { api } } };
globalThis.HTMLElement = class {
  style = {};
  append() {}
  setAttribute(name, value) { this[name] = value; }
  replaceChildren(...rows) {
    this.children = rows;
    this.textContent = rows.map(row => row.textContent).join("");
  }
};
globalThis.document = { head: new HTMLElement(), createElement: () => new HTMLElement() };
globalThis.customElements = { get() {}, define(_, ctor) { Box = ctor; } };
const { previewData } = await import("../web/video_estimate.js");
const { infoData, VideoInfo } = await import("../web/video_info.js");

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

const details = {
  source: { width: 1280, height: 720, fps: 23.97602, frames: 120, duration: 5.005, size: 12e6, codec: "h264",
    audio: true, audio_label: "AAC" },
  output: { width: 2560, height: 1440, fps: 48, frames: 240, duration: 5.005, audio_label: "Copy" },
};
const reply = (value = details) => ({ ok: true, json: async () => value });

test("automatic info uses only local metadata and output settings, even with a private prompt", async () => {
  const { node } = graph();
  node.widgets[0].value = "Astra 2 (creative)";
  const prompt = { name: "model.prompt", value: "sensitive description" };
  node.widgets.push(prompt);
  const requests = [];
  api.fetchApi = async (path, options) => {
    requests.push([path, options.method, JSON.parse(options.body)]);
    return reply();
  };
  const info = new VideoInfo(node);
  await info.refresh();
  assert.deepEqual(requests, [["/topaz-api/video/info", "POST", {
    file: "clip.MP4", settings: { model: "Astra 2 (creative)", prompted: true, resolution: "4K (2160p)",
      interpolation: "Apollo", fps: 48, slowmo: 1, encoder: "H265 10-bit" },
  }]]);
  assert.equal(info.rows[1][1].textContent, "23.976 fps");
  assert.equal(info.rows[2][2].textContent, "≈ 240");
  assert.equal(info.rows[4][1].textContent, "AAC");
  assert.equal(info.rows[4][2].textContent, "Copy");
  assert.equal(info.details.textContent, "MP4   12.00 MB   H264");
  prompt.value = "another description";
  node.widgets[1].value = 5;
  await info.refresh();
  assert.equal(requests.length, 1);
  prompt.value = "  ";
  await info.refresh();
  assert.equal(requests[1][2].settings.prompted, false);
  node.widgets.find(w => w.name === "interpolation.slowmo").value = 3;
  await info.refresh();
  assert.equal(requests[2][2].settings.slowmo, 3);
});

test("source only for linked output controls, no inspection of generated video or unready loaders", () => {
  const { node, source } = graph();
  node.inputs.push({ name: "interpolation.fps", link: 0 });
  assert.deepEqual(infoData(node), { file: "clip.MP4" });
  assert.equal(previewData(node), null);
  for (const value of ["clip.mov", "clip.mkv", "clip.webm", "clip.avi", "clip.m4v"]) {
    source.widgets[0].value = value;
    assert.deepEqual(infoData(node), { file: value });
    assert.equal(previewData(node), null);
  }
  for (const changes of [{ mode: 2 }, { isUploading: true }, { comfyClass: "CreateVideo" },
                         { inputs: [{ name: "file", link: 2 }] }, { widgets: [{ name: "file", value: "movie.txt" }] }]) {
    node.getInputNode = () => ({ ...source, ...changes });
    assert.equal(infoData(node), null);
  }
});

test("new selections, disconnects and failed reads cannot show stale metadata", async () => {
  const { node, source } = graph();
  const info = new VideoInfo(node);
  const pending = [];
  api.fetchApi = (_, { signal }) => new Promise(resolve => pending.push({ resolve, signal }));
  const first = info.refresh();
  source.widgets[0].value = "other.mp4";
  const second = info.refresh();
  assert.ok(pending[0].signal.aborted);
  pending[1].resolve(reply({ source: { ...details.source, estimated: true, size: 100e9 }, warning: "Check the model." }));
  await second;
  pending[0].resolve(reply());
  await first;
  assert.equal(info.rows[2][1].textContent, "≈ 120");
  assert.equal(info.rows[2][2].textContent, "—");
  assert.match(info.warning.textContent, /100 GB.*Check the model/);
  assert.equal(info.warning.hidden, false);
  assert.equal(info.warning.role, "status");
  source.widgets[0].value = "bad.mp4";
  const third = info.refresh();
  assert.equal(info.rows[2][1].textContent, "—");
  assert.equal(info.warning.textContent, "");
  assert.equal(info.warning.hidden, true);
  pending[2].resolve({ ok: false, json: async () => ({ error: "private path" }) });
  await third;
  assert.match(info.details.textContent, /unavailable/);
  assert.doesNotMatch(info.details.textContent, /private/);
  source.widgets[0].value = "loading.mp4";
  const last = info.refresh();
  info.clear();
  pending[3].resolve(reply());
  await last;
  assert.ok(pending[3].signal.aborted);
  assert.equal(info.rows[0][1].textContent, "—");
});

test("large MP4s use automatic uploads and only the prepared MP4 has a size limit", async () => {
  const { node, source } = graph();
  const info = new VideoInfo(node);
  for (const [file, size, label] of [["clip.mp4", 500e6, "500.00 MB"], ["large.MP4", 1.2e9, "1.20 GB"],
                                     ["convert.mov", 105e9, "105.00 GB"]]) {
    source.widgets[0].value = file;
    api.fetchApi = async () => reply({ ...details, source: { ...details.source, size } });
    await info.refresh();
    assert.ok(info.details.textContent.includes(label));
    assert.equal(info.warning.textContent, "");
  }
});

test("refresh rereads a replaced file and clears its quote without asking Topaz again", async () => {
  const { node } = graph();
  const calls = [];
  api.fetchApi = async path => {
    calls.push(path);
    return path.endsWith("/info") ? reply() : reply({ report: "Topaz estimate: 4 credits" });
  };
  const box = new Box();
  box.init(node);
  box.connectedCallback();
  try {
    await box.request();
    assert.match(box.message.textContent, /4 credits/);
    box.info.reload.onclick();
    assert.doesNotMatch(box.message.textContent, /4 credits/);
    assert.deepEqual(calls, ["/topaz-api/video/info", "/topaz-api/video/estimate", "/topaz-api/video/info"]);
  } finally {
    box.disconnectedCallback();
  }
});

test("video button sends only the file selection and quote inputs on explicit click", async () => {
  const { node } = graph();
  const requests = [];
  api.fetchApi = async (path, options) => {
    requests.push([path, options.method, JSON.parse(options.body)]);
    return { ok: true, json: async () => ({ report: "Topaz estimate: 3–7 credits\nExpected: 4K", cost: [3, 7] }) };
  };
  const box = new Box();
  box.init(node);
  box.refresh();
  assert.deepEqual(requests, []);
  await box.button.onclick();
  assert.deepEqual(requests, [["/topaz-api/video/estimate", "POST", {
    file: "clip.MP4", model: { model: "Starlight 2.7", sharpness: 4 }, resolution: "4K (2160p)",
    interpolation: { interpolation: "Apollo", fps: 48, slowmo: 1 }, encoder: "H265 10-bit",
    compression: "Low",
  }]]);
  assert.match(box.message.textContent, /Over max_credits \(6\)/);
  assert.deepEqual(box.message.children.map(row => row.className), ["headline", "warning", undefined]);
  assert.equal(box.message["aria-live"], "polite");
  node.widgets[1].value = 3;
  box.refresh();
  assert.doesNotMatch(box.message.textContent, /Over max_credits/);
  assert.ok(box.cap.hidden);
  assert.equal(requests.length, 1);
});

test("changing max_credits keeps the quote and rechecks it without another request", async () => {
  const { node } = graph();
  const limit = node.widgets.find(w => w.name === "max_credits");
  let quotes = 0;
  api.fetchApi = async () => {
    quotes++;
    return reply({ report: "Topaz estimate: 3–7 credits\nExpected: 4K", cost: [3, 7] });
  };
  const box = new Box();
  box.init(node);
  await box.request();
  assert.match(box.message.textContent, /Over max_credits \(6\)/);
  assert.equal(box.cap.textContent, "Set max_credits to 7");
  limit.value = 0;
  box.refresh();
  assert.match(box.message.textContent, /3–7 credits/);
  assert.doesNotMatch(box.message.textContent, /Over/);
  assert.equal(box.cap.hidden, false);
  box.cap.onclick();
  assert.equal(limit.value, 7);
  assert.equal(box.cap.hidden, true);
  assert.match(box.message.textContent, /3–7 credits/);
  node.inputs.push({ name: "max_credits", link: 4 });
  box.refresh();
  assert.equal(box.button.disabled, false);
  assert.match(box.message.textContent, /3–7 credits/);
  assert.equal(box.cap.hidden, true);
  assert.equal(quotes, 1);
  api.fetchApi = async () => reply({ report: "Topaz estimate: unavailable", cost: null });
  await box.request();
  assert.equal(box.cap.hidden, true);
});

test("imported paths outside the input folder's top level require estimate_only", async () => {
  const { node, source } = graph();
  const box = new Box();
  box.init(node);
  assert.equal(box.button.disabled, false);
  let calls = 0;
  api.fetchApi = () => { calls++; };
  for (const path of ["clips/shot.mp4", "clips\\shot.mp4", "C:shot.mp4", "bad\0name.mp4", ".mp4"]) {
    source.widgets[0].value = path;
    assert.equal(infoData(node), null);
    assert.equal(previewData(node), null);
    await box.request();
    assert.ok(box.button.disabled);
    assert.match(box.message.textContent, /estimate_only/);
  }
  assert.equal(calls, 0);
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

test("test clips clear full quotes and use local timing until queued with estimate_only", async () => {
  const { node } = graph();
  const range = { name: "render_range", value: "Full video" };
  node.widgets.push(range);
  const box = new Box();
  box.init(node);
  let quotes = 0;
  api.fetchApi = async path => {
    if (path.endsWith("/info")) return reply({ ...details, source: { ...details.source, size: 101e9 } });
    quotes++;
    return reply({ report: "Topaz estimate: 8 credits" });
  };
  await box.request();
  assert.match(box.message.textContent, /8 credits/);
  range.value = "Test clip";
  node.widgets.push({ name: "render_range.start_seconds", value: 2 }, { name: "render_range.duration_seconds", value: 3 });
  await box.request();
  assert.equal(quotes, 1);
  assert.ok(box.button.disabled);
  assert.doesNotMatch(box.message.textContent, /8 credits/);
  assert.match(box.message.textContent, /estimate_only.*clip/);
  assert.deepEqual(infoData(node).settings.render_range, { render_range: "Test clip", start_seconds: 2, duration_seconds: 3 });
  await box.info.refresh();
  assert.equal(box.info.warning.textContent, "");
  node.inputs.push({ name: "render_range.start_seconds", link: 0 });
  assert.deepEqual(infoData(node), { file: "clip.MP4" });
  node.widgets.splice(-2);
  node.inputs.at(-1).name = "render_range";
  assert.equal(previewData(node), null);
  node.inputs.pop();
  range.value = "unknown";
  assert.equal(previewData(node), null);
  range.value = "Full video";
  box.refresh();
  assert.equal(box.button.disabled, false);
  assert.equal(quotes, 1);
});

test("leaving a paid test clip warns about the full render until it is quoted or made an estimate", async () => {
  const { node } = graph();
  const range = { name: "render_range", value: "Full video" };
  const estimateOnly = node.widgets.find(w => w.name === "estimate_only");
  node.widgets.push(range);
  api.fetchApi = async () => reply({ report: "Topaz estimate: 8 credits", cost: [8, 8] });
  const box = new Box();
  const warned = () => {
    box.refresh();
    return box.message.children.some(row => row.className === "warning" && row.textContent.includes("whole video"));
  };
  box.init(node);
  assert.equal(warned(), false);
  range.value = "Test clip";
  assert.equal(warned(), false);
  range.value = "Full video";
  assert.equal(warned(), true);
  estimateOnly.value = true;
  assert.equal(warned(), false);
  estimateOnly.value = false;
  assert.equal(warned(), true);
  await box.request();
  assert.equal(warned(), false);
  assert.match(box.message.textContent, /8 credits/);
  estimateOnly.value = true;
  box.refresh();
  assert.match(box.message.textContent, /8 credits/);
  range.value = "Test clip";
  box.refresh();
  range.value = "Full video";
  assert.equal(warned(), false);
});

test("custom dimensions reach both previews, edits clear quotes and links defer to execution", async () => {
  const { node } = graph();
  const width = { name: "output_width", value: 1920 };
  node.widgets.push(width, { name: "output_height", value: 0 });
  const calls = [];
  api.fetchApi = async (path, options) => {
    calls.push(JSON.parse(options.body));
    return reply({ report: "Topaz estimate: 3 credits" });
  };
  const box = new Box();
  box.init(node);
  assert.equal(infoData(node).settings.output_width, 1920);
  assert.equal(infoData(node).settings.output_height, 0);
  await box.request();
  assert.equal(calls[0].output_width, 1920);
  assert.equal(calls[0].output_height, 0);
  assert.match(box.message.textContent, /3 credits/);
  width.value = 2560;
  box.refresh();
  assert.doesNotMatch(box.message.textContent, /3 credits/);
  assert.equal(infoData(node).settings.output_width, 2560);
  assert.equal(previewData(node).output_width, 2560);
  node.inputs.push({ name: "output_height", link: 0 });
  box.refresh();
  assert.ok(box.button.disabled);
  assert.deepEqual(infoData(node), { file: "clip.MP4" });
  assert.equal(previewData(node), null);
  assert.equal(calls.length, 1);
});

test("audio choices reach both previews, invalidate quotes and respect connected inputs", async () => {
  const { node } = graph();
  const audio = { name: "audio", value: "Convert to AAC" };
  node.widgets.push(audio);
  api.fetchApi = async (_, options) => {
    assert.equal(JSON.parse(options.body).audio, audio.value);
    return reply({ report: "Topaz estimate: 3 credits" });
  };
  const box = new Box();
  box.init(node);
  await box.request();
  assert.match(box.message.textContent, /3 credits/);
  audio.value = "Remove";
  box.refresh();
  assert.doesNotMatch(box.message.textContent, /3 credits/);
  assert.equal(infoData(node).settings.audio, "Remove");
  assert.equal(previewData(node).audio, "Remove");
  node.inputs.push({ name: "audio", link: 0 });
  box.refresh();
  assert.ok(box.button.disabled);
  assert.deepEqual(infoData(node), { file: "clip.MP4" });
});

test("a slow response cannot overwrite a later quote or submit twice", async () => {
  const { node, source } = graph();
  const pending = [];
  api.fetchApi = () => new Promise(resolve => pending.push(report => resolve({ ok: true, json: () => ({ report }) })));
  const box = new Box();
  box.init(node);
  box.message.offsetHeight = 100;
  const first = box.request();
  assert.equal(box.message.style.minHeight, "100px");
  assert.equal(box.button["aria-disabled"], "true");
  assert.equal(box.button.disabled, false);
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
  assert.equal(box.button["aria-disabled"], "false");
  assert.equal(box.message.style.minHeight, "");
});

test("failed quotes show a warning and leave the estimate button ready to retry", async () => {
  const box = new Box();
  box.init(graph().node);
  api.fetchApi = async () => reply({ error: { message: "unexpected response" } });
  await box.request();
  assert.equal(box.message.textContent, "Estimate unavailable.");
  assert.equal(box.message.className, "quote-text warning");
  assert.equal(box.button["aria-disabled"], "false");
  api.fetchApi = async () => reply({ report: "Topaz estimate: 3 credits" });
  await box.request();
  assert.equal(box.message.className, "quote-text");
  assert.match(box.message.textContent, /3 credits/);
});
