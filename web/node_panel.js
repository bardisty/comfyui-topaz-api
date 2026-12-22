// One compact, theme-aware surface for DOM widgets on both ComfyUI canvases.
const styles = `
  .topaz-node-panel {
    display:block; box-sizing:border-box; width:100%; flex:none; align-self:flex-start; border-radius:6px;
    background:var(--comfy-input-bg,#222); color:var(--input-text,#ddd);
    font:13px/18px system-ui; font-variant-numeric:tabular-nums;
    overflow-wrap:anywhere; overflow-y:auto; overscroll-behavior:contain; scrollbar-width:thin;
    user-select:text; -webkit-font-smoothing:antialiased }
  .topaz-node-panel .panel-body { display:grid; grid-template-columns:minmax(0,1fr); gap:8px;
    box-sizing:border-box; width:100%; padding:10px; text-align:left }
  .topaz-node-panel [hidden] { display:none !important }
  .topaz-node-panel :is(button,input) { box-sizing:border-box; min-width:0; min-height:44px;
    color:inherit; font:inherit; font-variant-numeric:inherit; border-radius:6px;
    background:var(--comfy-menu-bg,#333); border:1px solid var(--border-color,#777);
    border-color:color-mix(in srgb,currentColor 58%,var(--comfy-input-bg,#222)); touch-action:manipulation }
  .topaz-node-panel button { padding:6px 12px; cursor:pointer; font-weight:600 }
  .topaz-node-panel button:disabled { opacity:.65; cursor:default }
  .topaz-node-panel button[aria-disabled=true] { cursor:wait }
  .topaz-node-panel button:enabled:not([aria-disabled=true]):active { box-shadow:inset 0 0 0 2px currentColor }
  .topaz-node-panel:focus-visible,.topaz-node-panel :focus-visible { outline:2px solid currentColor; outline-offset:-3px }
  @media (hover:hover) and (pointer:fine) {
    .topaz-node-panel button:enabled:not([aria-disabled=true]):hover { border-color:currentColor }
  }
  .topaz-node-panel .warning {
    border-inline-start:3px solid currentColor; padding-inline-start:8px; font-weight:600;
    color:color-mix(in srgb,currentColor 76%,#ffa600) }
  .topaz-node-panel .estimate-summary { display:grid; gap:2px; white-space:pre-wrap }
  .topaz-node-panel .estimate-summary strong { font-size:14px; line-height:18px; text-wrap:pretty }
  .topaz-node-panel .source-inputs { display:flex; align-items:end; gap:8px }
  .topaz-node-panel .source-inputs label { display:grid; gap:4px; flex:1; min-width:0; font-size:12px }
  .topaz-node-panel .source-inputs input { padding:6px; width:100%; font-size:14px }
  @media (pointer:coarse) {
    .topaz-node-panel .source-inputs input { font-size:16px }
  }
  .topaz-node-panel .source-inputs input[aria-invalid=true] { border:2px solid currentColor }
  .topaz-node-panel table { width:100%; table-layout:fixed; border-collapse:collapse; font:inherit; color:inherit }
  .topaz-node-panel :is(th,td) { text-align:right; padding:1px 0 1px 6px; vertical-align:top }
  .topaz-node-panel th { font-weight:600 }
  .topaz-node-panel th:first-child { text-align:left; padding-left:0 }
  .topaz-node-panel th[scope=row] { font-weight:400; opacity:.84 }
  .topaz-node-panel th[scope=col] { padding-bottom:5px; border-bottom:1px solid var(--border-color,#666) }
  .topaz-node-panel tr:nth-child(2) > * { padding-top:5px }
  .topaz-node-panel .file-details { margin-top:4px; white-space:pre-wrap; opacity:.84 }
  .topaz-node-panel .quote-actions { display:flex; gap:8px }
  .topaz-node-panel .estimate-button { flex:1 }
  .topaz-node-panel .estimate-button:enabled { background:var(--input-text,#ddd); color:var(--comfy-menu-bg,#222) }
  @media (hover:hover) and (pointer:fine) {
    .topaz-node-panel .estimate-button:enabled:not([aria-disabled=true]):hover { opacity:.88 }
  }
  .topaz-node-panel .quote-text,.topaz-node-panel .report-text { white-space:pre-wrap }
  .topaz-node-panel .steps { display:grid; gap:4px; font-weight:600 }
  .topaz-node-panel .steps > div { display:flex; justify-content:space-between; gap:12px }
  .topaz-node-panel .step-time { flex:none; white-space:pre; font-weight:400; opacity:.84 }
  .topaz-node-panel .quote-text .headline { font-size:14px; font-weight:600 }
  .topaz-node-panel .report-text { font:12px/18px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace }
  .topaz-node-panel .report-text button { margin-top:8px; font:600 13px/18px system-ui }
  .topaz-node-panel .report-text .warning,.topaz-node-panel .quote-text .warning { margin-block:3px }
`;

let installed = false;

export function panelBody(box, label) {
  if (!installed) {
    const sheet = document.createElement("style");
    sheet.textContent = styles;
    document.head.append(sheet);
    installed = true;
  }
  box.className = "topaz-node-panel";
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", label);
  box.onwheel = event => {
    if (box.scrollHeight > box.clientHeight) event.stopPropagation();
  };
  const body = document.createElement("div");
  body.className = "panel-body";
  box.append(body);
  return body;
}

// Measure the natural content height, not the zoomed canvas rectangle. A
// capped panel stays keyboard-scrollable without moving the canvas behind it.
export function addPanelWidget(node, name, type, box, body, { min, max, margin, minWidth = 0, getValue }) {
  const vue = window.comfyAPI.app.app.extensionManager?.setting?.get?.("Comfy.VueNodes.Enabled");
  let height = min;
  const slot = () => height + (vue ? 0 : 2 * margin);
  function size(h) {
    height = h;
    box.style.height = box.style.minHeight = box.style.maxHeight = h + "px";
  }
  size(min);
  const widget = node.addDOMWidget(name, type, box, {
    serialize: false, hideOnZoom: false, margin, getMinHeight: slot, getMaxHeight: slot,
    ...(getValue && { getValue, setValue: () => {} }),
  });
  widget.serialize = false;
  if (!vue) {
    const [w, h] = node.computeSize();
    node.setSize([Math.max(minWidth, node.size[0], w), Math.max(node.size[1], h)]);
  }
  let addedHeight = 0;
  const observer = new ResizeObserver(() => {
    if (!body.offsetHeight) return;
    const next = Math.min(max, Math.max(min, body.offsetHeight));
    box.tabIndex = body.offsetHeight > max ? 0 : -1;
    if (next === height) return;
    const delta = next - height;
    size(next);
    // Nodes 2.0 handles layout. On classic, give back only the space this
    // panel added, even if the user had already made the node taller.
    if (!vue) {
      const [w, h] = node.computeSize();
      const shrink = Math.min(addedHeight, Math.max(0, -delta));
      const target = Math.max(h, node.size[1] - shrink);
      addedHeight += target - node.size[1];
      node.setSize([Math.max(node.size[0], w), target]);
    }
    node.setDirtyCanvas?.(true, true);
  });
  observer.observe(body);
  return widget;
}

// Style only warning lines. The raw output remains available unchanged on the node.
export function renderLines(container, text) {
  container.replaceChildren(...text.split("\n").map(line => {
    const row = document.createElement("div");
    row.textContent = line;
    if (!line) row.append(document.createElement("br"));
    if (line.startsWith("WARNING")) row.className = "warning";
    else if (line.startsWith("Topaz estimate:")) row.className = "headline";
    return row;
  }));
}

export function setControl(node, name, value) {
  const { app } = window.comfyAPI.app;
  const control = node.widgets?.find(w => w.name === name);
  const previous = control.value;
  control.value = value;
  control.callback?.(value, app.canvas, node, app.canvas?.graph_mouse, {});
  node.onWidgetChanged?.(name, value, previous, control);
}

// Keep several edits in one undo step on both canvases.
export function undoStep(node, edit) {
  const graph = node.graph;
  graph?.beforeChange?.();
  graph?.canvasAction?.(canvas => canvas.emitBeforeChange?.());
  try {
    return edit();
  } finally {
    graph?.afterChange?.();
    graph?.canvasAction?.(canvas => canvas.emitAfterChange?.());
    node.setDirtyCanvas?.(true, true);
  }
}
