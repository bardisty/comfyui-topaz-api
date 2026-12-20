// The automatic preview talks only to ComfyUI. Keep the quote and its prompt
// out of this path, even when the file is eligible for a Topaz estimate.
export function linked(node, index) {
  return node.isInputConnected ? node.isInputConnected(index) : node.inputs[index].link != null;
}

export function loadedFile(node) {
  const i = node.inputs?.findIndex(input => input.name === "video");
  if (!(i >= 0) || !linked(node, i)) return null;
  const source = node.getInputNode(i);
  if (source?.comfyClass !== "LoadVideo" || source.mode || source.isUploading) return null;
  if (source.inputs?.some((_, j) => linked(source, j))) return null;
  const file = source.widgets?.find(w => w.name === "file")?.value;
  return typeof file === "string" && /\.(mp4|mov|m4v|mkv|webm|avi)$/i.test(file) ? file : null;
}

const fields = new Set(["model", "model.prompt", "resolution", "output_width", "output_height", "encoder", "interpolation",
  "interpolation.fps", "interpolation.slowmo", "audio", "render_range", "render_range.start_seconds",
  "render_range.duration_seconds"]);

export function infoData(node, file = loadedFile(node)) {
  if (!file) return null;
  if (node.inputs.some((input, i) => fields.has(input.name) && linked(node, i))) return { file };
  const settings = {};
  for (const { name, value } of node.widgets ?? []) {
    if (!fields.has(name)) continue;
    if (name === "model.prompt") settings.prompted = typeof value === "string" && !!value.trim();
    else if (name.startsWith("render_range")) (settings.render_range ??= {})[name.replace("render_range.", "")] = value;
    else settings[name.replace("interpolation.", "")] = value;
  }
  return { file, settings };
}

function fileSize(bytes) {
  if (bytes < 1000) return bytes + " B";
  if (bytes < 1e6) return (bytes / 1000).toFixed(1) + " kB";
  if (bytes < 1e9) return (bytes / 1e6).toFixed(2) + " MB";
  return (bytes / 1e9).toFixed(2) + " GB";
}

function values(meta, expected) {
  if (!meta) return ["—", "—", "—", "—", "—"];
  return [
    meta.width + " × " + meta.height,
    meta.fps ? Number(meta.fps.toFixed(3)) + " fps" : "—",
    meta.frames ? (expected || meta.estimated ? "≈ " : "") + meta.frames.toLocaleString() : "—",
    meta.duration ? meta.duration.toFixed(2) + " s" : "—",
    meta.audio_label ?? "—",
  ];
}

export class VideoInfo {
  constructor(node, refresh) {
    this.node = node;
    const panel = this.element = document.createElement("div");
    panel.style.cssText = "flex:none;user-select:text";
    const table = document.createElement("table");
    table.setAttribute("aria-label", "Source and expected video");
    table.style.cssText = "width:100%;font:inherit;color:inherit;border-collapse:collapse;table-layout:fixed";
    this.rows = ["Video info", "Resolution", "Frame rate", "Frames", "Duration", "Audio"].map((name, i) => {
      const row = document.createElement("tr");
      const cells = [name, "Source", "Expected"].map((text, j) => {
        const cell = document.createElement(i && j ? "td" : "th");
        cell.style.cssText = "padding:0;text-align:" + (j ? "right" : "left") + ";font-weight:" + (i ? 400 : 600);
        if (!i) {
          cell.scope = "col";
          cell.style.paddingBottom = "3px";
          cell.style.borderBottom = "1px solid var(--border-color,#555)";
          cell.textContent = text;
        } else if (!j) {
          cell.scope = "row";
          cell.style.opacity = ".8";
          cell.textContent = text;
        }
        if (i === 1) cell.style.paddingTop = "3px";
        row.append(cell);
        return cell;
      });
      table.append(row);
      return cells;
    }).slice(1);
    const footer = document.createElement("div");
    footer.style.cssText = "display:flex;align-items:center;gap:5px;justify-content:space-between;margin-top:4px";
    this.details = document.createElement("span");
    this.details.style.cssText = "overflow:hidden;text-overflow:ellipsis;white-space:pre;opacity:.85";
    this.reload = document.createElement("button");
    this.reload.type = "button";
    this.reload.textContent = "Refresh";
    this.reload.title = "Read the file again on the ComfyUI host and clear the previous quote.";
    this.reload.onclick = refresh;
    this.reload.style.cssText = "padding:1px 0 1px 5px;color:inherit;font:inherit;text-decoration:underline;" +
      "text-underline-offset:2px;cursor:pointer;background:none;border:0";
    footer.append(this.details, this.reload);
    this.warning = document.createElement("div");
    this.warning.style.cssText = "color:var(--p-yellow-400,#f5c542);max-height:48px;overflow-y:auto";
    this.warning.setAttribute("role", "status");
    panel.append(table, footer, this.warning);
  }

  display(source, output, details, warning = "") {
    const a = values(source, false);
    const b = values(output, true);
    this.rows.forEach((row, i) => {
      row[1].textContent = a[i];
      row[2].textContent = b[i];
    });
    this.details.textContent = this.details.title = details;
    this.warning.textContent = warning;
  }

  clear() {
    this.controller?.abort();
    this.controller = null;
    this.body = undefined;
  }

  async refresh(file) {
    const data = infoData(this.node, file);
    const body = data && JSON.stringify(data);
    if (this.body === body) return;
    this.clear();
    this.body = body;
    this.reload.hidden = !data;
    const settings = data?.settings;
    this.rows[0][0].textContent = settings?.output_width || settings?.output_height ? "Custom size" : "Resolution";
    if (!data) {
      this.display(null, null, "Connect a supported file from Load Video.");
      return;
    }
    this.display(null, null, "Reading video info locally…");
    const controller = this.controller = new AbortController();
    try {
      const response = await window.comfyAPI.api.api.fetchApi("/topaz-api/video/info", {
        method: "POST", headers: { "Content-Type": "application/json" }, body, signal: controller.signal,
      });
      const { source, output, warning } = await response.json();
      if (controller.signal.aborted) return;
      if (JSON.stringify(infoData(this.node)) !== body) return this.refresh();
      if (!response.ok || !source) throw Error();
      const format = data.file.split(".").pop().toUpperCase();
      const details = [format, fileSize(source.size), source.codec?.toUpperCase()].filter(Boolean).join("   ");
      const notices = [];
      if (format === "MP4" && source.size >= 100e9 && settings?.render_range?.render_range !== "Test clip") {
        notices.push("Topaz requires an MP4 under 100 GB.");
      }
      if (warning) notices.push(warning);
      else if (!data.settings) notices.push("A connected setting determines the output at run time.");
      this.display(source, output, details, notices.join(" "));
    } catch {
      if (!controller.signal.aborted) this.display(null, null, "Video info unavailable. Check Load Video.");
    }
  }
}
