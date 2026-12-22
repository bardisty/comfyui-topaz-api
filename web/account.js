import { titleMark } from "./branding.js";

const { app } = window.comfyAPI.app;
const command = "TopazAPI.CheckAccount";
const nodes = new Set(["TopazAPIImageUpscale", "TopazAPIRetrieveImage", "TopazAPIVideoUpscale", "TopazAPIRetrieveVideo"]);
const label = "Check API key & balance";

const messages = {
  missing: ["No API key found", "Put your key in topaz_api_key.txt in the ComfyUI user folder, or set TOPAZ_API_KEY and restart ComfyUI."],
  misnamed: ["Rename the key file", "Its name must be exactly topaz_api_key.txt. Windows can hide a second .txt. Turn on file name extensions in Explorer to see it."],
  misplaced: ["Move the key file", "topaz_api_key.txt is inside the default folder. Move it up one folder. ComfyUI can serve files in default to browsers."],
  unreadable: ["Cannot read the key file", "Check file permissions and save topaz_api_key.txt as UTF-8."],
  malformed: ["Check the key format", "Use just the key on a single line, without spaces or a label."],
  rejected: ["Topaz rejected the key", "Check for a copying error or a revoked key. Replace it on the ComfyUI host."],
  forbidden: ["Access denied", "Topaz denied access to the balance. Check the account’s API permissions."],
  rate_limited: ["Too many requests", "Wait a moment before checking again."],
  timeout: ["Topaz took too long to respond", "Check the host’s connection and try again."],
  unavailable: ["Couldn’t verify the key", "The credit balance is unavailable. Try again later."],
  offline: ["Couldn’t reach ComfyUI", "Check the server connection and refresh ComfyUI after updating the node pack."],
  hidden: ["API key verified", "This ComfyUI host hides credit balances."],
  ok: ["API key verified", ""],
};

const isCredit = value => Number.isSafeInteger(value) && value >= 0;

function render(dialog, data) {
  const find = selector => dialog.querySelector(selector);
  let status = data.status;
  if (!Object.hasOwn(messages, status) || (status === "ok" && !isCredit(data.available_credits))) status = "unavailable";
  const [heading, message] = messages[status];
  const verified = status === "ok" || status === "hidden";
  const source = data.source === "TOPAZ_API_KEY" ? "TOPAZ_API_KEY environment variable"
    : data.source === "topaz_api_key.txt" ? "topaz_api_key.txt in the ComfyUI user folder" : "";
  find("strong").textContent = heading;
  find("strong").className = verified ? "verified" : "warning";
  find(".source").textContent = source;
  find(".message").textContent = status === "ok" && data.available_credits === 0
    ? "No credits available for new jobs." : message;
  if (status === "ok") {
    const list = find("dl");
    for (const [field, name] of [["available_credits", "Available"], ["reserved_credits", "Reserved"], ["total_credits", "Total"]]) {
      if (!isCredit(data[field])) continue;
      const term = document.createElement("dt");
      term.textContent = name;
      const value = document.createElement("dd");
      value.textContent = data[field].toLocaleString();
      list.append(term, value);
    }
    const checked = new Date();
    find("time").dateTime = checked.toISOString();
    find("time").textContent = "Checked at " + checked.toLocaleTimeString();
    find("section").hidden = false;
  }
}

async function check(dialog, signal) {
  const refresh = dialog.querySelector(".refresh");
  if (refresh.getAttribute("aria-disabled") === "true") return;
  // Keep focus and the Refresh button's position while clearing the old balance.
  refresh.setAttribute("aria-disabled", "true");
  const details = dialog.querySelector('[role="status"]');
  details.style.minHeight = details.offsetHeight + "px";
  const status = dialog.querySelector("strong");
  status.textContent = "Checking with Topaz…";
  status.className = "";
  dialog.querySelector(".source").textContent = "";
  dialog.querySelector(".message").textContent = "";
  dialog.querySelector("section").hidden = true;
  dialog.querySelector("dl").replaceChildren();
  try {
    const response = await window.comfyAPI.api.api.fetchApi("/topaz-api/account/check", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal,
    });
    const result = response.ok ? await response.json() : { status: "offline" };
    if (dialog.open) render(dialog, result);
  } catch {
    if (dialog.open) render(dialog, { status: "offline" });
  } finally {
    details.style.minHeight = "";
    refresh.setAttribute("aria-disabled", "false");
  }
}

function showAccount() {
  if (document.querySelector("dialog.topaz-account[open]")) return;
  const dialog = document.createElement("dialog");
  dialog.className = "topaz-account";
  dialog.setAttribute("aria-labelledby", "topaz-account-title");
  dialog.innerHTML = `
    <style>
      dialog.topaz-account { position:fixed; inset:0; margin:auto; padding:20px; width:min(380px,92vw);
        box-sizing:border-box; color:var(--input-text,#eee); background:var(--comfy-menu-bg,#222);
        border:1px solid var(--border-color,#555); border-radius:12px; box-shadow:0 14px 52px #0005;
        font:14px/1.45 system-ui; font-variant-numeric:tabular-nums; overflow-wrap:anywhere;
        -webkit-font-smoothing:antialiased }
      .topaz-account::backdrop { background:#0006 }
      .topaz-account header,.topaz-account footer { display:flex; align-items:center; justify-content:space-between; gap:12px }
      .topaz-account header { margin:-8px -8px 8px 0 }
      .topaz-account h2 { margin:0; font:600 18px/1.3 system-ui; text-wrap:balance }
      ${titleMark(".topaz-account h2")}
      .topaz-account strong { display:flex; align-items:center; gap:7px }
      .topaz-account strong::before { content:""; width:8px; height:8px; border-radius:50%; background:currentColor }
      .topaz-account .verified::before { background:#39b67f }
      .topaz-account .warning::before { background:#e7a340 }
      .topaz-account .source,.topaz-account time { font-size:12px; opacity:.8 }
      .topaz-account .source:not(:empty) { margin-top:3px }
      .topaz-account .message:not(:empty) { margin-top:12px }
      .topaz-account section { margin-top:18px; padding:12px 14px; border-radius:7px; background:var(--comfy-input-bg,#333) }
      .topaz-account .balance-heading { display:flex; justify-content:space-between; align-items:baseline;
        flex-wrap:wrap; gap:2px 12px }
      .topaz-account h3 { margin:0; font:600 14px/1.45 system-ui }
      .topaz-account dl { display:grid; grid-template-columns:1fr auto; align-items:baseline; gap:4px 16px; margin:4px 0 0 }
      .topaz-account dd { text-align:right; margin:0 }
      .topaz-account dd:first-of-type { font-size:22px; font-weight:600 }
      .topaz-account footer { margin-top:20px }
      .topaz-account :is(a,button) { min-height:44px; box-sizing:border-box; touch-action:manipulation }
      .topaz-account :focus-visible { outline:2px solid currentColor; outline-offset:2px }
      .topaz-account a { display:flex; align-items:center; color:inherit; font-size:13px;
        text-decoration:underline; text-underline-offset:3px }
      .topaz-account button { padding:6px 14px; border-radius:6px; color:inherit; background:var(--comfy-input-bg,#333);
        font:inherit; border:1px solid var(--border-color,#555); cursor:pointer }
      @media (hover:hover) and (pointer:fine) {
        .topaz-account button:not([aria-disabled=true]):hover { background:var(--comfy-input-bg-hover,#8884) }
      }
      .topaz-account button[aria-disabled=true] { opacity:.65; cursor:wait }
      .topaz-account .close { display:grid; place-items:center; min-width:44px; background:none;
        border:0; padding:0; font-size:22px; line-height:1 }
    </style>
    <header><h2 id="topaz-account-title">Topaz API account</h2><button class="close" aria-label="Close">×</button></header>
    <div role="status" aria-live="polite" aria-atomic="true">
      <strong></strong><div class="source"></div>
      <section hidden>
        <div class="balance-heading"><h3>Credits</h3><time></time></div>
        <dl></dl>
      </section>
      <div class="message"></div>
    </div>
    <footer>
      <a href="https://account.topazlabs.com/manage-api" target="_blank" rel="noopener noreferrer">Manage API keys ↗</a>
      <button class="refresh">Refresh</button>
    </footer>`;
  const controller = new AbortController();
  dialog.querySelector(".close").onclick = () => dialog.close();
  dialog.querySelector(".refresh").onclick = () => check(dialog, controller.signal);
  dialog.addEventListener("close", () => {
    controller.abort();
    dialog.remove();
  }, { once: true });
  document.body.append(dialog);
  dialog.showModal();
  return check(dialog, controller.signal);
}

app.registerExtension({
  name: "TopazAPI.Account",
  commands: [{ id: command, label: "Topaz API: Check key and balance", function: showAccount }],
  menuCommands: [{ path: ["Help"], commands: [command] }],
  nodeCreated(node) {
    if (!nodes.has(node.comfyClass)) return;
    const button = node.addWidget("button", label, null, showAccount, { serialize: false });
    button.serialize = false;
  },
});
