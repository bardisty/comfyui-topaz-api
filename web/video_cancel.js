import { titleMark } from "./branding.js";
import { linked } from "./video_info.js";
import { UUID } from "./video_jobs.js";

const label = "Review cancellation…";
const states = {
  accepted: "Waiting for upload", queued: "Queued", initializing: "Initializing",
  preprocessing: "Preprocessing", processing: "Processing", postprocessing: "Postprocessing",
};
const messages = {
  invalid: "Select a recent request or paste its Topaz video request ID before reviewing cancellation.",
  connected: "The request ID is connected to another node. Use a separate Retrieve Video node and paste the ID.",
  disabled: "This ComfyUI host has disabled video cancellation.",
  key: "Check the Topaz API key on the ComfyUI host.",
  denied: "This account cannot access the request. Check the Topaz API permissions.",
  missing: "Topaz could not find this job. Check the request ID and account.",
  requested: "This is an unaccepted quote. There is no render to cancel.",
  complete: "The video is complete. Use Retrieve Video to download it.",
  failed: "The job failed and cannot be canceled.",
  unavailable: "Topaz cannot cancel this request. It may have finished or failed.",
  canceling: "Topaz is already canceling this job or has canceled it. Check Topaz for final charges.",
  canceled: "Topaz has already canceled this job. Check Topaz for final charges.",
  submitted: "Topaz accepted the cancellation request. Check Topaz for final charges and refunds.",
  declined: "Topaz declined cancellation. Refresh to check the job again.",
  busy: "Another review or cancellation is in progress. Refresh in a moment.",
  expired: "This review expired or was replaced. Refresh to check the latest estimate.",
  rate_limited: "Too many requests. Wait a moment before refreshing.",
  estimate: "Could not verify the estimate. No cancellation was sent. Try refreshing.",
  unconfirmed: "Could not confirm cancellation. The job may still be running and incurring charges. Check Topaz before trying again.",
};

function validEstimate(data) {
  const numbers = [data.progress, data.creditsReserved, data.creditsToCommit, data.creditsToRefund];
  return Object.hasOwn(states, data.status) && typeof data.confirmation === "string" && data.confirmation.length > 0
    && numbers.every(n => Number.isSafeInteger(n) && n >= 0) && data.progress <= 100
    && data.creditsToCommit + data.creditsToRefund === data.creditsReserved;
}

// Only explicit clicks open the dialog. The frozen ID and one-use confirmation
// never become node inputs, including when the graph changes behind the dialog.
export function reviewCancellation(value, connected = false, onStatus) {
  if (document.querySelector("dialog.topaz-cancel[open]")) return;
  const id = typeof value === "string" ? value.trim().toLowerCase() : "";
  const dialog = document.createElement("dialog");
  dialog.className = "topaz-cancel";
  dialog.setAttribute("aria-labelledby", "topaz-cancel-title");
  dialog.innerHTML = `
    <style>
      dialog.topaz-cancel { position:fixed; inset:0; margin:auto; width:min(422px,94vw); padding:20px;
        box-sizing:border-box; overflow-wrap:anywhere; font:14px/1.45 system-ui; font-variant-numeric:tabular-nums;
        color:var(--input-text,#eee); background:var(--comfy-menu-bg,#222);
        border:1px solid var(--border-color,#555); border-radius:12px; box-shadow:0 14px 52px #0005 }
      .topaz-cancel::backdrop { background:#0007 }
      .topaz-cancel h2 { font:600 18px/1.3 system-ui; margin:0 0 6px }
      ${titleMark(".topaz-cancel h2")}
      .topaz-cancel code { font-size:12px; opacity:.8; user-select:text }
      .topaz-cancel section { margin-top:16px; background:var(--comfy-input-bg,#333); padding:13px 15px; border-radius:8px }
      .topaz-cancel header,.topaz-cancel footer { display:flex; gap:8px; justify-content:space-between; align-items:center }
      .topaz-cancel header { padding-bottom:10px; border-bottom:1px solid var(--border-color,#555) }
      .topaz-cancel dl { display:grid; grid-template-columns:1fr auto; gap:6px 12px; margin:10px 0 0 }
      .topaz-cancel dd { text-align:right; margin:0 }
      .topaz-cancel dd:nth-of-type(2) { font-weight:650 }
      .topaz-cancel p { margin:14px 0 0 }
      .topaz-cancel .notice:not(:empty) { margin-top:14px; font-weight:600 }
      .topaz-cancel footer { margin-top:20px; flex-wrap:wrap; justify-content:flex-end }
      .topaz-cancel button { font:inherit; color:inherit; cursor:pointer; padding:6px 12px; border-radius:6px;
        border:1px solid var(--border-color,#666); background:var(--comfy-input-bg,#333) }
      .topaz-cancel .refresh { margin-right:auto; background:none }
      .topaz-cancel .confirm { background:#b32d34; color:white; border-color:#b32d34; font-weight:600 }
      .topaz-cancel button:enabled:hover { filter:brightness(1.16) }
      .topaz-cancel button:disabled { opacity:.6; cursor:wait }
    </style>
    <h2 id="topaz-cancel-title">Review video cancellation</h2>
    <code></code>
    <div role="status" aria-live="polite" aria-atomic="true">
      <div class="notice"></div>
      <section hidden>
        <header><strong></strong><span></span></header>
        <dl>
          <dt>Reserved</dt><dd class="reserved"></dd>
          <dt>Estimated charge</dt><dd class="charge"></dd>
          <dt>Estimated refund</dt><dd class="refund"></dd>
        </dl>
      </section>
      <p></p>
    </div>
    <footer>
      <button class="refresh" hidden>Refresh</button>
      <button class="close" autofocus>Close</button>
      <button class="confirm" hidden>Cancel Topaz job</button>
    </footer>`;
  const find = selector => dialog.querySelector(selector);
  const close = find(".close"), refresh = find(".refresh"), confirm = find(".confirm");
  let token, pending = false;

  function showMessage(code) {
    find("p").textContent = messages[code];
    refresh.hidden = !["expired", "estimate", "declined", "busy", "rate_limited", "unconfirmed", "requested"].includes(code);
  }

  async function request(cancel = false) {
    if (pending || !dialog.open || (cancel && !token)) return;
    pending = true;
    const body = { request_id: id };
    if (cancel) body.confirmation = token;
    token = null;
    close.disabled = cancel;
    close.textContent = "Close";
    refresh.hidden = confirm.hidden = find("section").hidden = true;
    find(".notice").textContent = "";
    find("p").textContent = cancel ? "Rechecking credits and requesting cancellation…" : "Checking with Topaz…";
    const fallback = cancel ? "unconfirmed" : "estimate";
    try {
      const action = cancel ? "cancel" : "cancel-estimate";
      const response = await window.comfyAPI.api.api.fetchApi("/topaz-api/video/" + action, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
        signal: AbortSignal.timeout(35000),
      });
      const data = await response.json();
      if (!dialog.open) return;
      if (!response.ok || !validEstimate(data)) {
        const code = response.ok ? data.status : data.error;
        showMessage(Object.hasOwn(messages, code) ? code : fallback);
        if (response.ok && ["submitted", "canceling", "canceled", "complete", "failed"].includes(code)) onStatus?.(code);
        return;
      }
      token = data.confirmation;
      find("strong").textContent = states[data.status];
      find("span").textContent = data.progress + "%";
      for (const [name, n] of [["reserved", data.creditsReserved], ["charge", data.creditsToCommit], ["refund", data.creditsToRefund]]) {
        find("." + name).textContent = n.toLocaleString() + (n === 1 ? " credit" : " credits");
      }
      if (cancel) find(".notice").textContent = "The estimate changed. Review the new amounts before confirming again.";
      find("p").textContent = "Canceling stops this job on Topaz and cannot be undone. Final charges may change as processing continues.";
      close.textContent = "Keep job";
      refresh.hidden = confirm.hidden = find("section").hidden = false;
    } catch {
      if (dialog.open) showMessage(fallback);
    } finally {
      pending = close.disabled = false;
      if (dialog.open) close.focus();
    }
  }

  close.onclick = () => dialog.close();
  refresh.onclick = () => request();
  confirm.onclick = event => { if (event.detail < 2) return request(true); };
  dialog.oncancel = event => { if (close.disabled) event.preventDefault(); };
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  document.body.append(dialog);
  dialog.showModal();
  if (connected || !UUID.test(id)) return showMessage(connected ? "connected" : "invalid");
  find("code").textContent = id;
  return request();
}

export function attachReview(node) {
  const button = node.addWidget("button", label, null, () => {
    const i = node.inputs?.findIndex(input => input.name === "request_id");
    const id = node.widgets.find(w => w.name === "request_id")?.value;
    return reviewCancellation(id, i >= 0 && linked(node, i));
  }, { serialize: false });
  button.serialize = false;
}

export function reviewButton(id) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.onclick = () => reviewCancellation(id, false, status => {
    const labels = { complete: "Video complete", failed: "Video failed", canceled: "Video canceled" };
    button.textContent = labels[status] ?? "Cancellation requested";
    button.disabled = true;
  });
  return button;
}
