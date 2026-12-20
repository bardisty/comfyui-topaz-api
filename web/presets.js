// The same model schema drives capture, import and validation before applying.
// Never serialize the node, its top-level widgets or its connections.
export class PresetError extends Error {}

const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
const only = (value, keys) => object(value) && Object.keys(value).every(key => keys.includes(key));
const maxFile = 64 * 1024;
const nameKey = name => name.normalize().toLowerCase();

function valid(value, [type, info]) {
  switch (type) {
    case "BOOLEAN": return typeof value === "boolean";
    case "COMBO": return info.options.includes(value);
    case "INT": case "FLOAT":
      return Number.isFinite(value) && (type !== "INT" || Number.isInteger(value)) &&
        value >= info.min && value <= info.max;
    default: return false;
  }
}

function checkName(name) {
  if (typeof name !== "string" || !name.trim() || name.trim() !== name || name.length > 80 || /[\x00-\x1f]/.test(name)) {
    throw new PresetError("Enter a preset name of 1 to 80 characters.");
  }
}

function checkRecord(item) {
  if (!only(item, ["name", "model", "settings"]) || typeof item.model !== "string" || !object(item.settings)) {
    throw new PresetError("Invalid Topaz preset.");
  }
  checkName(item.name);
}

export function withPrompt(item, include) {
  const settings = { ...item.settings };
  if (!include) delete settings.prompt;
  return { name: item.name, model: item.model, settings };
}

export class PresetLibrary {
  constructor(kind, definition, api) {
    this.kind = kind;
    this.definition = definition;
    this.api = api;
    this.profile = api.user;
    this.path = `topaz-api/${kind}-presets.json`;
  }

  fields(model) {
    const fields = this.definition.options.find(o => o.key === model)?.inputs?.required;
    if (!fields) throw new PresetError("This model is unavailable. Check the installed node pack.");
    return fields;
  }

  validate(item) {
    checkRecord(item);
    const fields = this.fields(item.model);
    const settings = item.settings;
    if (Object.keys(settings).some(key => !Object.hasOwn(fields, key))) {
      throw new PresetError("This preset includes an unknown model setting.");
    }
    for (const [key, spec] of Object.entries(fields)) {
      if (key === "prompt" && spec[0] === "STRING") {
        if (!Object.hasOwn(settings, key) || typeof settings[key] === "string") continue;
      } else if (Object.hasOwn(settings, key) && valid(settings[key], spec)) continue;
      throw new PresetError("Missing or invalid value for " + key + ".");
    }
    return item;
  }

  capture(node) {
    const value = name => node.widgets.find(w => w.name === name)?.value;
    const model = value("model");
    const settings = {};
    for (const key of Object.keys(this.fields(model))) {
      const current = value("model." + key);
      if (key !== "prompt" || current) settings[key] = current;
    }
    return this.validate({ name: model, model, settings });
  }

  choice(item) {
    this.validate(item);
    return { goal: item.name, model: item.model, settings: item.settings,
      allowed_interpolation: this.definition.topaz_preset_interpolation?.[item.model] };
  }

  async importFile(file) {
    if (file.size > maxFile) throw new PresetError("Choose a preset JSON file of 64 KB or less.");
    let data;
    try { data = JSON.parse(await file.text()); }
    catch { throw new PresetError("Could not read this file as JSON."); }
    if (!only(data, ["version", "kind", "preset"]) || data.version !== 1 || data.kind !== this.kind) {
      throw new PresetError(`Choose a Topaz ${this.kind} preset exported from My Presets.`);
    }
    return this.validate(data.preset);
  }

  // Keep saved presets within the import limit so they can be shared later.
  encode(item) {
    const json = JSON.stringify({ version: 1, kind: this.kind, preset: this.validate(item) }, null, 2);
    const blob = new Blob([json], { type: "application/json" });
    if (blob.size > maxFile) throw new PresetError("Preset exceeds 64 KB. Shorten the prompt or leave it out.");
    return blob;
  }

  async read() {
    if (this.api.user !== this.profile) throw new PresetError("Profile changed. Reopen the model guide.");
    const response = await this.api.getUserData(this.path, { cache: "no-store" });
    if (this.api.user !== this.profile) throw new PresetError("Profile changed. Reopen the model guide.");
    if (response.status === 404) return [];
    if (!response.ok) throw new PresetError("Could not load presets. Reopen My Presets to retry.");
    const data = await response.json();
    if (this.api.user !== this.profile) throw new PresetError("Profile changed. Reopen the model guide.");
    if (!only(data, ["version", "kind", "presets"]) || data.version !== 1 || data.kind !== this.kind ||
        !Array.isArray(data.presets)) throw new PresetError("Unrecognized preset library. Check " + this.path + ".");
    // An older model may no longer exist. Keep the other presets usable and allow deletion.
    data.presets.forEach(checkRecord);
    return data.presets;
  }

  async edit(items, previous, replacement) {
    const next = items.filter(item => item !== previous);
    if (replacement) {
      this.encode(replacement);
      if (next.some(item => nameKey(item.name) === nameKey(replacement.name))) {
        throw new PresetError("A preset already has that name. Choose another.");
      }
      next.push(replacement);
    }
    next.sort((a, b) => a.name.localeCompare(b.name));
    if (this.api.user !== this.profile) throw new PresetError("Profile changed. Reopen the model guide.");
    // Compare against the exact list this editor opened, inside the host's write lock.
    const response = await this.api.fetchApi("/topaz-api/presets/" + this.kind, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expected: items, presets: next }),
    });
    if (this.api.user !== this.profile) throw new PresetError("Profile changed. Reopen the model guide.");
    if (response.status === 409) throw new PresetError("Presets changed. Reopen My Presets before editing.");
    if (!response.ok) throw new PresetError("Could not save presets. Check the ComfyUI user directory.");
    return next;
  }
}
