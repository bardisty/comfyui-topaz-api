import { PresetError, withPrompt } from "./presets.js";

export function settingsText({ settings }) {
  const values = Object.entries(settings).filter(([key]) => key !== "prompt").map(([key, value]) => {
    const label = key.replaceAll("_", " ");
    return label + " " + (typeof value === "boolean" ? (value ? "on" : "off") : value);
  });
  return values.length ? values.join(", ") : "Model only";
}

export function downloadPreset(library, item) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(library.encode(item));
  link.download = `topaz-${library.kind}-${item.name.replace(/[^\p{L}\p{N}_-]+/gu, "-")}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

const titles = {
  save: "Save current settings", update: "Update preset from node", rename: "Rename preset",
  duplicate: "Duplicate preset", remove: "Delete preset", import: "Import preset", export: "Export preset",
};

export function editPreset(parent, action, item, previous, commit) {
  const editor = document.createElement("dialog");
  editor.className = "preset-editor";
  editor.setAttribute("aria-labelledby", "preset-editor-title");
  editor.innerHTML = `
    <form>
      <h2 id="preset-editor-title"></h2>
      <p class="question"></p>
      <label class="name">Preset name<input type="text" maxlength="80" required autocomplete="off"></label>
      <div class="summary"><strong></strong><div class="tip"></div></div>
      <label class="include"><input type="checkbox"><span></span></label>
      <div class="prompt"></div>
      <div role="alert"></div>
      <div class="actions"><button type="button">Cancel</button><button type="submit"></button></div>
    </form>`;
  const find = selector => editor.querySelector(selector);
  find("h2").textContent = titles[action];
  const question = find(".question");
  if (action === "remove") question.textContent = `Delete “${item.name}” from this profile? Saved workflows stay unchanged.`;
  else if (action === "update") question.textContent = `Replace “${previous.name}” (${previous.model}) with these settings?`;
  else if (action === "export") question.textContent = `Download “${item.name}” as JSON?`;
  else if (action === "import") question.textContent = "Import saves a new preset. Review it before applying it to the node.";
  else if (action === "save") question.textContent = "Save the model and its controls to your ComfyUI profile.";
  else question.hidden = true;

  const naming = ["save", "rename", "duplicate", "import"].includes(action);
  const name = find(".name input");
  find(".name").hidden = name.disabled = !naming;
  name.value = action === "duplicate" ? item.name.slice(0, 75) + " copy" : item.name;
  find("strong").textContent = item.model;
  find(".tip").textContent = settingsText(item);
  const include = find(".include input");
  const offer = item.settings.prompt && action !== "rename" && action !== "remove";
  find(".include").hidden = !offer;
  const prompt = find(".prompt");
  prompt.hidden = true;
  if (offer) {
    find(".include span").textContent = action === "export" ? "Include prompt in the downloaded file"
      : "Include prompt in this profile (visible to anyone using it)";
    include.onchange = () => {
      prompt.textContent = include.checked ? item.settings.prompt : "";
      prompt.hidden = !include.checked;
    };
  }
  if (action === "update" && previous.settings.prompt) {
    question.textContent += offer ? " Include the current prompt to replace the saved one, or leave it unchecked to remove it."
      : " This will remove the saved prompt.";
  }
  const submit = find('[type="submit"]');
  const cancel = find('[type="button"]');
  submit.className = action === "remove" ? "danger" : "apply";
  submit.textContent = action === "save" ? "Save preset" : titles[action].split(" ")[0];
  cancel.onclick = () => editor.close();
  editor.addEventListener("cancel", event => { if (submit.disabled) event.preventDefault(); });
  editor.addEventListener("close", () => editor.remove(), { once: true });
  find("form").onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = cancel.disabled = true;
    const result = withPrompt(item, action === "rename" || include.checked);
    if (naming) result.name = name.value.trim();
    try {
      await commit(result);
      editor.close();
    } catch (error) {
      find('[role="alert"]').textContent = error instanceof PresetError ? error.message :
        "Could not save presets. Check the ComfyUI connection and user directory.";
      submit.disabled = cancel.disabled = false;
    }
  };
  parent.append(editor);
  editor.showModal();
  if (naming) {
    name.focus();
    name.select();
  }
}
