// Only the chosen ID goes into the workflow. The picker stays local to this browser and ComfyUI user.
const WEEK = 7 * 24 * 60 * 60 * 1000;
export const UUID = /^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i;
const storageKey = () => "TopazAPI.videoRequests:" + window.comfyAPI.api.api.user;
const changed = new EventTarget();

function write(jobs) {
  try {
    if (jobs.length) localStorage.setItem(storageKey(), JSON.stringify(jobs));
    else localStorage.removeItem(storageKey());
  } catch {
    // Storage can be disabled. The ID is still shown on the node and logged by ComfyUI.
  }
}

export function recent() {
  try {
    const jobs = JSON.parse(localStorage.getItem(storageKey()) || "[]");
    const valid = jobs.filter(j => UUID.test(j?.id) && Number.isSafeInteger(j.width) && Number.isSafeInteger(j.height)
      && Number.isSafeInteger(j.time) && j.time > Date.now() - WEEK && j.time <= Date.now()).slice(0, 20);
    if (jobs.length !== valid.length) write(valid);
    return valid;
  } catch {
    return [];
  }
}

export function remember({ request_id: id, width, height }) {
  if (!UUID.test(id) || !Number.isSafeInteger(width) || !Number.isSafeInteger(height)) return;
  const other = recent().filter(j => j.id !== id);
  write([{ id, width, height, time: Date.now() }, ...other.slice(0, 19)]);
  changed.dispatchEvent(new Event("change"));
}

export function attachPicker(node) {
  const select = document.createElement("select");
  select.style.cssText = "width:100%;height:30px;padding:0 6px;font:12px system-ui;border-radius:6px;" +
    "color:var(--input-text,#ddd);background:var(--comfy-input-bg,#222);border:1px solid var(--border-color,#666)";
  select.setAttribute("aria-label", "Recent Topaz video requests in this browser");
  function refresh() {
    const jobs = recent();
    select.replaceChildren(new Option(jobs.length ? "Choose a recent request…" : "No recent requests. Paste an ID above.", ""));
    for (const { id, time, width, height } of jobs) {
      const date = new Date(time).toLocaleString();
      const option = new Option(date + "   " + width + "×" + height + "   " + id.slice(0, 8) + "…", id);
      option.title = id;
      select.append(option);
    }
    if (jobs.length) select.append(new Option("Clear recent requests from this browser", "clear"));
  }
  select.onchange = () => {
    const id = select.value;
    select.value = "";
    if (id === "clear") {
      write([]);
      changed.dispatchEvent(new Event("change"));
      return;
    }
    const field = node.widgets.find(w => w.name === "request_id");
    if (!field || !UUID.test(id)) return;
    node.graph?.beforeChange?.();
    field.value = id;
    field.callback?.(id);
    node.graph?.afterChange?.();
    node.setDirtyCanvas?.(true, true);
  };
  refresh();
  changed.addEventListener("change", refresh);
  const removed = node.onRemoved;
  node.onRemoved = function () {
    changed.removeEventListener("change", refresh);
    removed?.apply(this, arguments);
  };
  const widget = node.addDOMWidget("recent_requests", "topaz_recent_requests", select, {
    serialize: false, hideOnZoom: false, getMinHeight: () => 32, getMaxHeight: () => 32,
  });
  widget.serialize = false;
  const [w, h] = node.computeSize();
  node.setSize([Math.max(w, node.size[0], 430), Math.max(h, node.size[1])]);
}
