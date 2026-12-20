import { titleMark } from "./branding.js";
import { PresetError, PresetLibrary } from "./presets.js";
import { downloadPreset, editPreset, settingsText } from "./preset_editor.js";

const { app } = window.comfyAPI.app;
const guides = new Map();
const widget = (node, name) => node.widgets?.find(w => w.name === name);

function linked(node, name) {
  return node.inputs?.some((input, i) =>
    (input.name === name || input.name?.startsWith(name + ".")) &&
    (node.isInputConnected ? node.isInputConnected(i) : input.link != null));
}

// Switching a dynamic combo removes its child inputs. Never disconnect an
// upstream node or assume a linked setting matches the local value.
export function selection(node, choice) {
  if (choice.error) return { error: choice.error };
  const model = widget(node, "model");
  if (!model?.options?.values?.includes(choice.model)) {
    return { error: "This model is unavailable. Refresh ComfyUI after updating the pack." };
  }
  if (linked(node, "model")) {
    return { error: "A model setting is connected. Disconnect it before switching models." };
  }
  const changes = {};
  if (choice.model !== model.value) changes.model = choice.model;
  if (choice.allowed_interpolation || choice.start_interpolation) {
    const motion = widget(node, "interpolation");
    if (!motion || linked(node, "interpolation")) {
      return { error: "Set interpolation directly on this node to use this choice." };
    }
    if (choice.allowed_interpolation && !choice.allowed_interpolation.includes(motion.value)) {
      const allowed = new Intl.ListFormat("en", { type: "disjunction" }).format(choice.allowed_interpolation);
      return { error: "Set interpolation to " + allowed + " before choosing this model." };
    }
    if (choice.start_interpolation && motion.value === "off") {
      if (!motion.options?.values?.includes(choice.start_interpolation)) {
        return { error: "Choose an interpolation model on the node first." };
      }
      changes.interpolation = choice.start_interpolation;
    }
  }
  for (const [key, value] of Object.entries(choice.settings ?? {})) {
    const name = "model." + key;
    const control = widget(node, name);
    if (!changes.model && !control) {
      return { error: "A preset control is missing. Refresh ComfyUI after updating the pack." };
    }
    if (changes.model || control.value !== value) changes[name] = value;
  }
  return Object.keys(changes).length ? { changes } : {};
}

function setControl(node, name, value) {
  const control = widget(node, name);
  const previous = control.value;
  control.value = value;
  control.callback?.(value, app.canvas, node, app.canvas?.graph_mouse, {});
  node.onWidgetChanged?.(name, value, previous, control);
}

function apply(node, changes) {
  // Dynamic combos build their children when the model changes. Resolve the
  // new controls after that callback, keeping the whole edit in one undo step.
  const graph = node.graph;
  const previous = node.widgets.filter(w => w.name === "model" || w.name?.startsWith("model."))
    .map(w => [w.name, w.value]);
  graph?.beforeChange?.();
  graph?.canvasAction?.(canvas => canvas.emitBeforeChange?.());
  try {
    if (changes.model) setControl(node, "model", changes.model);
    const rest = Object.entries(changes).filter(([name]) => name !== "model");
    if (rest.some(([name]) => !widget(node, name))) {
      for (const [name, value] of previous) {
        if (widget(node, name)) setControl(node, name, value);
      }
      return false;
    }
    for (const [name, value] of rest) setControl(node, name, value);
    return true;
  } finally {
    graph?.afterChange?.();
    graph?.canvasAction?.(canvas => canvas.emitAfterChange?.());
    node.setDirtyCanvas?.(true, true);
  }
}

function presetTip(settings) {
  const values = Object.entries(settings).filter(([, value]) => value !== 0)
    .map(([name, value]) => name === "parameters" ? value : name.replaceAll("_", " ") + " " + value);
  if (Object.values(settings).includes(0)) values.push("other model sliders 0");
  return values.join(", ") + ".";
}

function showGuide(node, definition) {
  if (document.querySelector("dialog.topaz-guide[open]")) return;
  const choices = definition.topaz_guide;
  const video = node.comfyClass === "TopazAPIVideoUpscale";
  const dialog = document.createElement("dialog");
  dialog.className = "topaz-guide";
  dialog.setAttribute("aria-labelledby", "topaz-guide-title");
  dialog.innerHTML = `
    <style>
      dialog.topaz-guide, .topaz-guide .preset-editor { position:fixed; inset:0; margin:auto; padding:0; width:min(650px,94vw);
        max-height:92dvh; box-sizing:border-box; background:var(--comfy-menu-bg,#222);
        border:1px solid var(--border-color,#555); border-radius:12px; box-shadow:0 14px 52px #0005;
        color:var(--input-text,#eee); font:14px/1.4 system-ui; overflow-wrap:anywhere }
      .topaz-guide[open] { display:flex; flex-direction:column }
      .topaz-guide::backdrop,.topaz-guide .preset-editor::backdrop { background:#0006 }
      .topaz-guide [hidden] { display:none !important }
      .topaz-guide header { padding:18px 20px 12px }
      .topaz-guide h2 { margin:0 0 4px; font:600 19px/1.3 system-ui }
      ${titleMark(".topaz-guide h2")}
      .topaz-guide .current,.topaz-guide .tip,.topaz-guide [role=status] { font-size:13px; opacity:.85 }
      .topaz-guide .choices { overflow-y:auto; overscroll-behavior:contain; padding:3px 16px; min-height:85px }
      .topaz-guide h3 { margin:12px 0 4px; padding:12px 12px 3px; font:600 14px/1.4 system-ui;
        border-top:1px solid var(--border-color,#555) }
      .topaz-guide .choices label { display:flex; gap:10px; padding:10px 12px; border-radius:8px;
        cursor:pointer; border:1px solid transparent }
      .topaz-guide .choices label:hover { background:var(--comfy-input-bg,#333) }
      .topaz-guide .choices label:has(:checked) { background:color-mix(in srgb,currentColor 8%,transparent);
        border-color:color-mix(in srgb,currentColor 48%,transparent) }
      .topaz-guide .choices label:has(:focus-visible) { outline:2px solid currentColor }
      .topaz-guide .choices label:has(:focus-visible) input { outline:none }
      .topaz-guide input { margin:3px 0 0; width:14px; height:14px; flex:none; accent-color:var(--p-primary-color,#5497df) }
      .topaz-guide .info { flex:1 }
      .topaz-guide .row { display:flex; flex-wrap:wrap; justify-content:space-between; gap:0 12px }
      .topaz-guide .tip,.topaz-guide .cost { display:block; margin-top:3px }
      .topaz-guide .cost { font-size:12px; font-variant-numeric:tabular-nums; font-weight:600 }
      .topaz-guide footer { padding:12px 20px 18px }
      .topaz-guide [role=status] { min-height:2.8em }
      .topaz-guide .warning { font-weight:600 }
      .topaz-guide .actions { display:flex; justify-content:flex-end; gap:8px; margin-top:12px }
      .topaz-guide .modes { margin-top:12px; display:flex; flex-wrap:wrap; gap:4px }
      .topaz-guide .modes button { padding:5px 12px; font-size:13px; border-color:transparent }
      .topaz-guide .modes [aria-pressed=true] { border-color:var(--border-color,#666); background:var(--comfy-input-bg,#333) }
      .topaz-guide button { padding:7px 16px; font:600 14px system-ui; cursor:pointer;
        color:inherit; background:none; border-radius:6px; border:1px solid var(--border-color,#666) }
      .topaz-guide .apply { background:var(--input-text,#eee); color:var(--comfy-menu-bg,#222) }
      .topaz-guide button:disabled { opacity:.45; cursor:default }
      .topaz-guide button:enabled:hover { opacity:.85 }
      .topaz-guide .tools { display:flex; align-items:center; flex-wrap:wrap; gap:6px; margin-top:14px }
      .topaz-guide .tools button { padding:5px 10px; font-size:13px }
      .topaz-guide .manage { margin:0 0 12px; border-top:1px solid var(--border-color,#555); padding-top:12px }
      .topaz-guide .manage .remove { margin-left:auto }
      .topaz-guide .empty { padding:15px 12px; text-align:center; opacity:.85 }
      .topaz-guide .preset-editor { padding:20px; width:min(458px,94vw) }
      .topaz-guide .name { display:block; margin-top:16px }
      .topaz-guide .name input { display:block; margin-top:6px; width:100%; padding:9px; height:auto;
        border:1px solid var(--border-color,#666); box-sizing:border-box; border-radius:6px;
        font:inherit; color:inherit; background:var(--comfy-input-bg,#333) }
      .topaz-guide .summary { background:var(--comfy-input-bg,#333); margin:14px 0; padding:12px; border-radius:6px }
      .topaz-guide .include { display:flex; gap:8px; font-size:13px; cursor:pointer }
      .topaz-guide .prompt { display:block; margin-top:6px; white-space:pre-wrap; max-height:7em; overflow:auto;
        font:13px/1.4 system-ui; user-select:text }
      .topaz-guide [role=alert]:not(:empty) { margin-top:10px; font-weight:600 }
      .topaz-guide .danger { background:#ad3030; color:white }
    </style>
    <header>
      <h2 id="topaz-guide-title">Choose ${video ? "a video" : "an image"} model</h2>
      <div class="current"></div>
      <div class="modes" role="group" aria-label="Choose by model or preset">
        <button class="models">Models</button><button class="presets">Presets</button><button class="mine">My Presets</button>
      </div>
      <div class="tools create" hidden>
        <button class="save">Save current settings</button><button class="import">Import JSON</button>
        <input class="file" type="file" accept=".json,application/json" hidden>
      </div>
    </header>
    <div class="choices" role="radiogroup" aria-label="What do you want to do?"></div>
    <footer>
      <div class="tools manage" hidden>
        <button class="update">Update from node</button><button class="rename">Rename</button>
        <button class="duplicate">Duplicate</button><button class="export">Export JSON</button>
        <button class="remove">Delete</button>
      </div>
      <div role="status" aria-live="polite"></div>
      <div class="actions"><button class="cancel">Cancel</button><button class="apply">Apply model</button></div>
    </footer>`;
  const find = selector => dialog.querySelector(selector);
  const current = widget(node, "model")?.value;
  find(".current").textContent = linked(node, "model") ? "A model setting is connected"
    : current ? "Current model is " + current : "Choose a goal below";
  const confirm = find(".apply");
  const status = find('[role="status"]');
  const presets = choices.flatMap(choice => (choice.presets ?? []).map(preset => ({
    model: choice.model, allowed_interpolation: choice.allowed_interpolation,
    goal: preset.goal, settings: preset.settings, tip: presetTip(preset.settings),
  })));
  let selected;

  function preview() {
    if (!selected) return;
    const { changes, error } = selection(node, selected);
    if (selected.item) {
      for (const action of ["rename", "duplicate", "export"]) find("." + action).disabled = !!selected.error;
    }
    confirm.disabled = !changes;
    status.className = error ? "warning" : "";
    if (!changes) {
      status.textContent = error || (selected.settings ? "These settings are already applied." : "This model is already selected.");
      return;
    }
    const notes = [];
    if (changes.model) notes.push("Switching models can reset prompts and sliders.");
    if ("model.prompt" in changes) notes.push("Applying will set the saved prompt.");
    else if (selected.item && !changes.model && widget(node, "model.prompt")?.value) notes.push("Your current prompt stays in place.");
    if (selected.settings && !selected.item) notes.push("You can edit these settings after applying.");
    if (changes.interpolation) notes.push("Enables " + changes.interpolation + ". Check the target fps.");
    notes.push(video ? "Estimate credits again before running." : "Output size and credit limit stay the same.");
    status.textContent = notes.join(" ");
    return changes;
  }

  const costs = widget(node, "credit_estimate")?.modelCosts?.();
  function addChoice(choice) {
    if (choice.section) {
      const heading = document.createElement("h3");
      heading.textContent = choice.section;
      find(".choices").append(heading);
    }
    const label = document.createElement("label");
    label.innerHTML = `
      <input type="radio" name="topaz-goal">
      <span class="info">
        <span class="row"><strong></strong><span class="model"></span></span>
        <span class="tip"></span>
      </span>`;
    label.querySelector("strong").textContent = choice.goal;
    label.querySelector(".model").textContent = choice.model;
    label.querySelector(".tip").textContent = choice.tip;
    if (choice.settings?.prompt) {
      const prompt = document.createElement("span");
      prompt.className = "prompt";
      prompt.textContent = "Prompt: " + choice.settings.prompt;
      label.querySelector(".info").append(prompt);
    }
    if (costs?.[choice.model]) {
      const cost = document.createElement("span");
      cost.className = "cost";
      cost.textContent = costs[choice.model];
      label.querySelector(".info").append(cost);
    }
    const input = label.querySelector("input");
    input.checked = choice === selected;
    if (input.checked) input.autofocus = true;
    input.onchange = () => {
      selected = choice;
      preview();
    };
    find(".choices").append(label);
    return label;
  }

  function showList(list, preferred) {
    selected = list.find(c => preferred && c.item === preferred)
      ?? list.find(c => c.model === current && !c.error && !selection(node, c).changes)
      ?? list.find(c => c.model === current) ?? list[0];
    find(".choices").replaceChildren();
    const labels = list.map(addChoice);
    preview();
    if (!dialog.open) dialog.showModal();
    labels[list.indexOf(selected)].scrollIntoView?.({ block: "nearest" });
  }

  let library, items;
  function showSaved(preferred) {
    status.className = "";
    find(".create").hidden = false;
    find(".manage").hidden = !items.length;
    if (!items.length) {
      selected = undefined;
      confirm.disabled = true;
      find(".choices").innerHTML = '<div class="empty">Save your first preset or import one from a JSON file.</div>';
      status.textContent = "Presets are saved to this ComfyUI profile. They never queue a job.";
      return;
    }
    showList(items.map(item => {
      try {
        return { ...library.choice(item), item, tip: settingsText(item) };
      } catch (error) {
        return { item, model: item.model, goal: item.name, tip: "Unavailable", error: error.message };
      }
    }), preferred);
  }

  function warn(error) {
    status.className = "warning";
    status.textContent = error instanceof PresetError ? error.message : "Could not read presets. Check the ComfyUI user directory.";
  }

  async function switchTab(mode) {
    for (const tab of ["models", "presets", "mine"]) find("." + tab).setAttribute("aria-pressed", String(mode === tab));
    find(".manage").hidden = find(".create").hidden = true;
    confirm.textContent = mode === "models" ? "Apply model" : "Apply preset";
    find(".cancel").textContent = mode === "mine" ? "Close" : "Cancel";
    library = undefined;
    if (mode !== "mine") return showList(mode === "models" ? choices : presets);
    selected = undefined;
    confirm.disabled = true;
    find(".choices").replaceChildren();
    status.className = "";
    status.textContent = "Loading presets…";
    const request = library = new PresetLibrary(video ? "video" : "image", definition, window.comfyAPI.api.api);
    try {
      const saved = await request.read();
      if (request !== library || !dialog.open) return;
      items = saved;
      showSaved();
    } catch (error) {
      if (request === library && dialog.open) warn(error);
    }
  }

  async function manage(action, file) {
    const active = library;
    const previous = ["update", "rename", "remove"].includes(action) ? selected.item : null;
    let item;
    try {
      if (action === "save" || action === "update") {
        if (linked(node, "model")) throw new PresetError("Disconnect linked model settings before saving a preset.");
        item = active.capture(node);
        if (previous) item.name = previous.name;
      } else if (action === "import") {
        item = await active.importFile(file);
        if (active !== library || !dialog.open) return;
      } else item = selected.item;
      if (action === "export" && !item.settings.prompt) return downloadPreset(active, item);
    } catch (error) {
      return warn(error);
    }
    editPreset(dialog, action, item, previous, async result => {
      if (action === "export") return downloadPreset(active, result);
      items = await active.edit(items, previous, action === "remove" ? null : result);
      showSaved(result);
      const message = action === "remove" ? "Preset deleted." : action === "import" ? "Preset imported." : "Preset saved.";
      status.textContent = message + " " + status.textContent;
    });
  }

  find(".presets").hidden = !presets.length;
  for (const tab of ["models", "presets", "mine"]) find("." + tab).onclick = () => switchTab(tab);
  for (const action of ["save", "update", "rename", "duplicate", "export", "remove"]) {
    find("." + action).onclick = () => manage(action);
  }
  const file = find(".file");
  find(".import").onclick = () => file.click();
  file.onchange = () => {
    if (file.files[0]) manage("import", file.files[0]);
    file.value = "";
  };
  find(".cancel").onclick = () => dialog.close();
  confirm.onclick = () => {
    const changes = preview();
    if (!changes) return;
    if (apply(node, changes)) dialog.close();
    else {
      status.textContent = "A model control is missing. Refresh ComfyUI after updating the pack.";
      confirm.disabled = true;
    }
  };
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  document.body.append(dialog);
  switchTab("models");
}

app.registerExtension({
  name: "TopazAPI.ModelGuide",
  beforeRegisterNodeDef(_type, data) {
    const definition = data.input?.required?.model?.[1];
    if (definition?.topaz_guide?.length) guides.set(data.name, definition);
  },
  nodeCreated(node) {
    const definition = guides.get(node.comfyClass);
    if (!definition) return;
    const button = node.addWidget("button", "Help me choose a model", null, () => showGuide(node, definition), { serialize: false });
    button.serialize = false;
  },
});
