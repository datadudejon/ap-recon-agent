const $ = (id) => document.getElementById(id);

let currentResponse = null;
let currentItem = null;
let selectedFile = null;
let queueSeq = 0;
let queue = [];
let busy = false;
let confirming = false;
let stageBusy = false;
let sendBusy = false;
let batchStageBusy = false;
let currentBatchLabels = null;
let currentOriginalInvoice = null;
let progressStarted = 0;
let progressTimer = null;
let scanShowTimer = null;

// ---------- helpers ----------
function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
function money(n, cur) {
  if (n === null || n === undefined || n === "" || isNaN(Number(n))) return "—";
  return `${cur || ""} ${Number(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

// ---------- verdict mapping ----------
const STATUS_VERDICT = {
  "Exact Match": { label: "PAY", tone: "tone-pay", icon: "✓", title: "Safe to pay", reason: "The invoice matches the purchase order and the delivery record." },
  "Partial Match": { label: "REVIEW", tone: "tone-review", icon: "!", title: "Needs a quick check", reason: "Matched by vendor name only. Confirm the purchase order before paying." },
  "No Matching PO Found": { label: "REVIEW", tone: "tone-review", icon: "!", title: "No purchase order found", reason: "No purchase order matches this invoice. An approver should confirm before payment." },
  "Amount Mismatch": { label: "HOLD", tone: "tone-hold", icon: "✕", title: "Do not pay yet", reason: "The invoice does not match the purchase order or the delivery record." },
  "Possible Duplicate": { label: "HOLD", tone: "tone-hold", icon: "✕", title: "Possible duplicate", reason: "This invoice, or a near-identical one, was already processed. Do not pay twice." },
};
const STATUS_TONE = {
  "Exact Match": "tone-pay",
  "Partial Match": "tone-review",
  "No Matching PO Found": "tone-review",
  "Amount Mismatch": "tone-hold",
  "Possible Duplicate": "tone-hold",
};

function verdictInfo(res) {
  const base = STATUS_VERDICT[res.status] || { label: "REVIEW", tone: "tone-review", icon: "!", title: res.status || "Needs review", reason: "" };
  let reason = base.reason;
  const discs = res.discrepancies || [];
  if (discs.length) {
    const notes = discs.map((d) => d.note || `${d.field}: ${d.invoice_value} vs ${d.po_value}`).filter(Boolean);
    if (notes.length) reason = notes.join(" ");
  }
  if (res.extraction_warnings && res.extraction_warnings.length) {
    reason += " Some extracted fields looked uncertain. Double-check them.";
  }
  return { ...base, reason };
}

// ---------- navigation ----------
const PAGE_META = {
  inbox: ["Inbox", "Review incoming invoices and decide what to pay."],
  pos: ["Purchase orders", "What was ordered and agreed with each vendor."],
  grn: ["Delivery receipts", "What the warehouse says actually arrived."],
  log: ["Reconciliation log", "Every reviewed and confirmed invoice."],
  outbox: ["Outbox", "Messages the agent prepared and sent on your behalf."],
  payments: ["Payments", "Invoices staged for payment after approval."],
  approvals: ["Approvals", "Approval requests routed to the right person."],
  memory: ["Memory", "Corrections learned from your reviews."],
};
const navItems = document.querySelectorAll(".nav-item");
navItems.forEach((item) => item.addEventListener("click", () => switchTab(item.dataset.tab)));

function switchTab(name) {
  navItems.forEach((n) => n.classList.toggle("active", n.dataset.tab === name));
  ["inbox", "pos", "grn", "log", "outbox", "payments", "approvals", "memory"].forEach((n) => $(`tab-${n}`).classList.toggle("hidden", n !== name));
  const meta = PAGE_META[name] || ["", ""];
  $("page-title").textContent = meta[0];
  $("page-subtitle").textContent = meta[1];
  if (name === "pos") loadPos();
  if (name === "grn") loadGrns();
  if (name === "log") loadLog();
  if (name === "outbox") loadOutbox();
  if (name === "payments") loadPayments();
  if (name === "approvals") loadApprovals();
  if (name === "memory") loadMemory();
}

// ---------- file upload ----------
const dz = $("dropzone");
const fileInput = $("file-input");
dz.addEventListener("click", () => fileInput.click());
dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("drag"); });
dz.addEventListener("dragleave", () => dz.classList.remove("drag"));
dz.addEventListener("drop", (e) => {
  e.preventDefault();
  dz.classList.remove("drag");
  if (e.dataTransfer.files.length) handleFile(e.dataTransfer.files[0]);
});
fileInput.addEventListener("change", () => { if (fileInput.files.length) handleFile(fileInput.files[0]); });
function handleFile(file) {
  selectedFile = file;
  $("file-name").textContent = file.name;
  $("btn-reconcile").disabled = busy;
}
$("btn-reconcile").addEventListener("click", () => { if (selectedFile && !busy) reconcileFile(selectedFile); });

// ---------- busy state & live progress ----------
const STAGE_ICONS = {
  extract: '<svg viewBox="0 0 16 16"><path d="M4 2.5h5l3 3v8H4z"/><path d="M9 2.5v3h3"/></svg>',
  extracted: '<svg viewBox="0 0 16 16"><rect x="3.5" y="2.5" width="9" height="11" rx="1.5"/><path d="M5.8 8l1.6 1.6L10.6 6.3"/></svg>',
  review: '<svg viewBox="0 0 16 16"><circle cx="7" cy="7" r="3.6"/><path d="M9.8 9.8 13 13"/></svg>',
  agent: '<svg viewBox="0 0 16 16"><path d="M8 2.5 3.5 7.5h3.2L5.8 13.5 12.5 7h-3.4z"/></svg>',
  verify: '<svg viewBox="0 0 16 16"><path d="M8 2.2 12.7 4v3.6c0 2.7-2 4.8-4.7 6-2.7-1.2-4.7-3.3-4.7-6V4z"/><path d="M5.8 8l1.5 1.5 3-3"/></svg>',
  critic: '<svg viewBox="0 0 16 16"><path d="M2.5 8c1.6-2.7 3.6-4 5.5-4s3.9 1.3 5.5 4c-1.6 2.7-3.6 4-5.5 4s-3.9-1.3-5.5-4z"/><circle cx="8" cy="8" r="1.5"/></svg>',
  done: '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="5.5"/><path d="M5.6 8.2 7.3 9.9 10.4 6.6"/></svg>',
  batch: '<svg viewBox="0 0 16 16"><path d="M3.5 4.5h9M3.5 8h9M3.5 11.5h6"/><circle cx="13" cy="11.5" r="1"/></svg>',
};
const PENDING_ICON = '<svg viewBox="0 0 16 16"><path d="M8 2.5a5.5 5.5 0 1 1-5.5 5.5"/></svg>';

function stageIcon(stage) {
  return STAGE_ICONS[stage] || STAGE_ICONS.agent;
}

function setBusy(state) {
  busy = state;
  $("btn-reconcile").disabled = state || !selectedFile;
  document.querySelectorAll(".sample-btn").forEach((b) => (b.disabled = state));
}

function setSamplesVisible(visible) {
  const card = $("samples-card");
  if (card) card.classList.toggle("hidden", !visible);
}

function showScanVisual() {
  if (scanShowTimer) clearTimeout(scanShowTimer);
  scanShowTimer = setTimeout(() => {
    scanShowTimer = null;
    if (!busy) return;
    const sv = $("scan-visual");
    const sp = $("progress-spinner");
    if (sv) sv.classList.remove("hidden");
    if (sp) sp.classList.add("hidden");
  }, 350);
}

function hideScanVisual() {
  if (scanShowTimer) { clearTimeout(scanShowTimer); scanShowTimer = null; }
  const sv = $("scan-visual");
  const sp = $("progress-spinner");
  if (sv) sv.classList.add("hidden");
  if (sp) sp.classList.remove("hidden");
}

function elapsedLabel() {
  const s = Math.max(0, Math.floor((Date.now() - progressStarted) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function removePending() {
  const p = $("progress-pending");
  if (p) p.remove();
}

function showPending() {
  const log = $("progress-log");
  if (!log || $("progress-pending")) return;
  const li = document.createElement("li");
  li.id = "progress-pending";
  li.className = "pending";
  li.innerHTML = `<span class="p-icon">${PENDING_ICON}</span><span class="p-detail">Working<span class="dots"><i></i><i></i><i></i></span></span><span class="p-time"></span>`;
  log.appendChild(li);
  log.scrollTop = log.scrollHeight;
}

function startProgress() {
  $("review").classList.add("hidden");
  $("batch-summary").classList.add("hidden");
  setSamplesVisible(false);
  $("progress").classList.remove("hidden");
  $("progress-log").innerHTML = "";
  $("progress-text").textContent = "Working on the invoice…";
  hideScanVisual();
  progressStarted = Date.now();
  const timer = $("progress-timer");
  if (timer) timer.textContent = "0:00";
  if (progressTimer) clearInterval(progressTimer);
  progressTimer = setInterval(() => {
    const t = $("progress-timer");
    if (t) t.textContent = elapsedLabel();
  }, 250);
  showPending();
}

function appendProgress(detail, stage) {
  if (!detail) return;
  if (stage === "extract") showScanVisual();
  if (stage === "extracted") hideScanVisual();
  const log = $("progress-log");
  if (!log) return;
  removePending();
  const li = document.createElement("li");
  li.className = stage || "";
  li.innerHTML = `<span class="p-icon">${stageIcon(stage)}</span><span class="p-detail">${escapeHtml(detail)}</span><span class="p-time">${escapeHtml(elapsedLabel())}</span>`;
  log.appendChild(li);
  while (log.children.length > 40) log.removeChild(log.firstChild);
  showPending();
  log.scrollTop = log.scrollHeight;
}

function stopProgress() {
  if (progressTimer) clearInterval(progressTimer);
  progressTimer = null;
  hideScanVisual();
  removePending();
  $("progress").classList.add("hidden");
}

function showStartState() {
  currentResponse = null;
  currentItem = null;
  $("review").classList.add("hidden");
  $("batch-summary").classList.add("hidden");
  setSamplesVisible(true);
  window.scrollTo({ top: 0, behavior: "smooth" });
}

// ---------- reconcile (streaming) ----------
async function streamReconcile(url, options, label) {
  if (busy) return;
  setBusy(true);
  startProgress();
  try {
    const res = await fetch(url, options);
    if (!res.ok || !res.body) {
      let msg = "Request failed";
      try { const e = await res.json(); msg = e.detail || msg; } catch (e) { /* ignore */ }
      throw new Error(msg);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalEvent = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let nl;
      while ((nl = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, nl).trim();
        buffer = buffer.slice(nl + 1);
        if (!line) continue;
        let evt;
        try { evt = JSON.parse(line); } catch (e) { continue; }
        if (evt.result) {
          finalEvent = evt;
        } else if (evt.stage === "error") {
          throw new Error(evt.detail || "Reconciliation failed");
        } else {
          appendProgress(evt.detail, evt.stage);
        }
      }
    }
    if (!finalEvent) throw new Error("No result received");
    stopProgress();
    receiveResult(finalEvent.result, label);
  } catch (err) {
    stopProgress();
    if (currentResponse) $("review").classList.remove("hidden");
    else setSamplesVisible(true);
    alert("Error: " + err.message);
  } finally {
    setBusy(false);
  }
}

async function reconcileFile(file) {
  const form = new FormData();
  form.append("file", file);
  await streamReconcile("/api/reconcile-stream", { method: "POST", body: form }, file.name);
}

async function reconcileSample(name) {
  await streamReconcile(
    "/api/reconcile-sample-stream?name=" + encodeURIComponent(name),
    { method: "POST" },
    name
  );
}

// ---------- autonomous inbox run ----------
async function runBatch() {
  if (busy) return;
  setBusy(true);
  startProgress();
  $("progress-text").textContent = "Planning the run…";
  try {
    const res = await fetch("/api/batch/run-stream", { method: "POST" });
    if (!res.ok || !res.body) {
      let msg = "Request failed";
      try { const e = await res.json(); msg = e.detail || msg; } catch (e) { /* ignore */ }
      throw new Error(msg);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let summary = null;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let nl;
      while ((nl = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, nl).trim();
        buffer = buffer.slice(nl + 1);
        if (!line) continue;
        let evt;
        try { evt = JSON.parse(line); } catch (e) { continue; }
        if (evt.stage === "error") throw new Error(evt.detail || "Batch run failed");
        if (evt.stage === "batch_plan") {
          $("progress-text").textContent = "Planning the run…";
          appendProgress(evt.detail, "review");
        } else if (evt.stage === "batch_start") {
          $("progress-text").textContent = `Running the inbox · ${evt.index} of ${evt.total}`;
          appendProgress(evt.detail, "batch");
        } else if (evt.stage === "batch_result") {
          upsertQueueItem(evt.result, evt.label);
        } else if (evt.stage === "batch_summary") {
          summary = evt.summary;
        } else {
          const prefix = evt.title ? evt.title + " · " : "";
          appendProgress(prefix + evt.detail, evt.stage);
        }
      }
    }
    stopProgress();
    renderQueue();
    refreshStats();
    if (summary) renderBatchSummary(summary);
  } catch (err) {
    stopProgress();
    if (currentResponse) $("review").classList.remove("hidden");
    else setSamplesVisible(true);
    alert("Error: " + err.message);
  } finally {
    setBusy(false);
  }
}

function renderBatchSummary(summary) {
  $("batch-summary").classList.remove("hidden");
  const total = summary.total || 0;
  $("batch-subtitle").textContent = `${total} invoice${total === 1 ? "" : "s"} reviewed`;
  $("batch-total").textContent = total;
  $("batch-ready").textContent = summary.ready || 0;
  $("batch-review").textContent = summary.review || 0;
  $("batch-hold").textContent = summary.hold || 0;

  const groups = {};
  (summary.items || []).forEach((it) => {
    if (it.status === "Exact Match") return;
    (groups[it.status] = groups[it.status] || []).push(it);
  });
  const order = ["Possible Duplicate", "Amount Mismatch", "Partial Match", "No Matching PO Found"];
  const parts = order.filter((s) => groups[s]).map((s) => `
    <div class="batch-group">
      <div class="batch-group-title">${escapeHtml(s)} · ${groups[s].length}</div>
      <ul>${groups[s].map((it) =>
        `<li>${escapeHtml(it.vendor || "Unknown vendor")} · ${escapeHtml(it.invoice_number || "")} · ${escapeHtml(money(it.amount, it.currency))}</li>`
      ).join("")}</ul>
    </div>`);
  $("batch-groups").innerHTML = parts.length
    ? parts.join("")
    : `<p class="muted">All invoices matched cleanly.</p>`;
  currentBatchLabels = new Set((summary.items || []).map((it) => it.name));
  $("btn-batch-stage").disabled = (summary.ready || 0) === 0;
  $("batch-result").textContent = "";
  $("batch-summary").scrollIntoView({ behavior: "smooth", block: "start" });
}

$("btn-batch-stage").addEventListener("click", async () => {
  if (batchStageBusy) return;
  const readyItems = queue.filter((it) =>
    it.data.result &&
    it.data.result.status === "Exact Match" &&
    (!currentBatchLabels || currentBatchLabels.has(it.label))
  );
  if (!readyItems.length) {
    $("batch-result").textContent = "No ready invoices to stage.";
    return;
  }
  batchStageBusy = true;
  $("btn-batch-stage").disabled = true;
  let staged = 0;
  let already = 0;
  let failed = 0;
  for (const it of readyItems) {
    const inv = it.data.invoice;
    const res = it.data.result;
    try {
      const r = await fetch("/api/actions/stage-payment", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          invoice_number: inv.invoice_number,
          vendor_name: inv.vendor_name,
          amount: inv.total_amount,
          currency: inv.currency,
          po_number: res.matched_po ? res.matched_po.po_number : null,
          due_date: inv.due_date,
          status: res.status,
        }),
      });
      const d = await r.json();
      if (d.status === "staged") staged += 1;
      else if (d.status === "duplicate") already += 1;
      else failed += 1;
    } catch (e) {
      failed += 1;
    }
  }
  $("batch-result").textContent = `${staged} payment${staged === 1 ? "" : "s"} scheduled${already ? `, ${already} already staged` : ""}${failed ? `, ${failed} failed` : ""}.`;
  loadPayments();
  batchStageBusy = false;
  $("btn-batch-stage").disabled = false;
});

function upsertQueueItem(data, label) {
  let item = queue.find((q) => q.label === label);
  if (item) {
    item.data = data;
    item.confirmed = false;
    item.originalInvoice = JSON.parse(JSON.stringify(data.invoice));
    queue = queue.filter((q) => q !== item);
  } else {
    item = {
      id: ++queueSeq,
      label,
      data,
      confirmed: false,
      originalInvoice: JSON.parse(JSON.stringify(data.invoice)),
    };
  }
  queue.unshift(item);
  return item;
}

function receiveResult(data, label) {
  const item = upsertQueueItem(data, label);
  currentItem = item;
  renderQueue();
  renderReview(data);
  refreshStats();
}

// ---------- samples ----------
async function loadSamples() {
  try {
    const res = await fetch("/api/samples");
    const d = await res.json();
    const el = $("sample-list");
    const samples = d.samples || [];
    if (!samples.length) {
      el.innerHTML = `<p class="muted">No sample invoices found.</p>`;
      return;
    }
    el.innerHTML = samples.map((s, idx) => {
      const num = (s.name.match(/^(\d+)/) || [])[1] || String(idx + 1);
      const name = s.name.replace(/\.png$/i, "").replace(/^\d+[_-]?/, "").replace(/_/g, " ");
      return `<button class="sample-btn" data-name="${escapeHtml(s.name)}" title="${escapeHtml(s.label)}">
        <span class="sample-dot">${escapeHtml(num)}</span>
        <span class="sample-name">${escapeHtml(name)}</span>
      </button>`;
    }).join("");
    el.querySelectorAll(".sample-btn").forEach((b) =>
      b.addEventListener("click", () => reconcileSample(b.dataset.name))
    );
  } catch (e) { /* ignore */ }
}

// ---------- queue ----------
function renderQueue() {
  const el = $("queue-list");
  const countEl = $("queue-count");
  const navCount = $("nav-inbox-count");
  if (navCount) navCount.textContent = String(queue.length);
  if (countEl) countEl.textContent = queue.length ? `${queue.length} in this session` : "";

  if (!queue.length) {
    el.innerHTML = `<div class="empty-state">
      <div class="empty-title">No invoices processed yet</div>
      <div class="empty-sub">Drop one or pick a sample to see it in action.</div>
    </div>`;
    return;
  }
  el.innerHTML = queue.map((it) => {
    const info = verdictInfo(it.data.result);
    const inv = it.data.invoice;
    return `
      <div class="queue-item" data-id="${it.id}">
        <div class="q-main">
          <div class="q-title">${escapeHtml(inv.vendor_name || it.label)}</div>
          <div class="q-sub">${escapeHtml(inv.invoice_number || "")} · ${escapeHtml(money(inv.total_amount, inv.currency))}</div>
        </div>
        <div class="q-right">
          <span class="chip ${info.tone}">${escapeHtml(info.label)}</span>
          ${it.confirmed ? `<span class="q-logged">Logged</span>` : ""}
        </div>
      </div>`;
  }).join("");
  el.querySelectorAll(".queue-item").forEach((node) => {
    node.addEventListener("click", () => {
      const id = Number(node.dataset.id);
      const it = queue.find((q) => q.id === id);
      if (it) {
        currentItem = it;
        renderReview(it.data);
        if (it.confirmed) markLogged();
      }
    });
  });
}

// ---------- review ----------
function renderReview(data) {
  currentResponse = data;
  $("review").classList.remove("hidden");
  $("batch-summary").classList.add("hidden");
  setSamplesVisible(false);

  const res = data.result;
  const inv = data.invoice || res.invoice;
  currentOriginalInvoice = currentItem && currentItem.originalInvoice
    ? JSON.parse(JSON.stringify(currentItem.originalInvoice))
    : JSON.parse(JSON.stringify(inv));
  const info = verdictInfo(res);

  const banner = $("verdict-banner");
  banner.className = "verdict-banner " + info.tone;
  $("verdict-icon").textContent = info.icon;
  $("verdict-badge").textContent = info.label;
  $("verdict-title").textContent = info.title;
  $("verdict-reason").textContent = info.reason;
  $("verdict-amount").textContent = money(inv.total_amount, inv.currency);

  const vendorEl = $("workspace-vendor");
  if (vendorEl) vendorEl.textContent = inv.vendor_name || "Invoice";
  const wmEl = $("workspace-meta");
  if (wmEl) {
    const bits = [];
    if (inv.invoice_number) bits.push(inv.invoice_number);
    if (res.matched_po && res.matched_po.po_number) bits.push(`PO ${res.matched_po.po_number}`);
    if (inv.invoice_date) bits.push(inv.invoice_date);
    wmEl.textContent = bits.join("  ·  ");
  }

  const metaBits = [];
  if (res.matched_po) metaBits.push(`Checked against ${res.matched_po.po_number}`);
  const rcptCount = (res.delivery_receipts || []).length;
  if (res.matched_po) {
    metaBits.push(rcptCount ? `${rcptCount} delivery note${rcptCount === 1 ? "" : "s"}` : "no delivery note on file");
  }
  if (res.extraction_warnings && res.extraction_warnings.length) metaBits.push("some fields need a look");
  if (res.memory_notes && res.memory_notes.length) metaBits.push(...res.memory_notes);
  $("verdict-meta").textContent = metaBits.join("  ·  ");

  renderInvoiceFields(inv);
  renderPO(res.matched_po);
  renderThreeWay(inv, res);
  renderReasonSummary(res);
  renderDiscrepancies(res.discrepancies);
  $("draft-message").value = res.draft_message || "";
  renderAdvanced(res);

  const isPay = res.status === "Exact Match";
  $("btn-confirm").disabled = false;
  $("btn-confirm").textContent = "Log review";
  $("btn-confirm").classList.remove("primary");
  if ($("action-result")) $("action-result").textContent = "";
  if ($("btn-stage")) {
    $("btn-stage").disabled = !isPay;
    $("btn-stage").classList.toggle("primary", isPay);
    $("btn-stage").title = isPay ? "" : "Only invoices that match the PO and delivery note can be staged.";
  }
  if ($("btn-send")) $("btn-send").classList.toggle("primary", !isPay);
  $("review").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderInvoiceFields(inv) {
  const fields = [
    ["vendor_name", "Vendor name"],
    ["invoice_number", "Invoice number"],
    ["po_number", "PO number"],
    ["invoice_date", "Invoice date"],
    ["due_date", "Due date"],
    ["currency", "Currency"],
    ["total_amount", "Total amount"],
  ];
  $("invoice-fields").innerHTML = fields.map(([k, label]) => `
    <div class="field-row">
      <label>${label}</label>
      <input class="${k === "invoice_number" || k === "po_number" ? "mono" : ""}" data-invoice="${k}" value="${escapeHtml(String(inv[k] ?? ""))}" />
    </div>`).join("");
}

function renderPO(po) {
  if (!po) {
    $("po-fields").innerHTML = `<p class="muted">No matching purchase order found.</p>`;
    return;
  }
  const fields = [
    ["po_number", "PO number"],
    ["vendor_name", "Vendor"],
    ["expected_amount", "Expected amount"],
    ["currency", "Currency"],
    ["status", "Status"],
    ["requestor", "Requestor"],
    ["po_date", "PO date"],
  ];
  $("po-fields").innerHTML = fields.map(([k, label]) => `
    <div class="field-row">
      <label>${label}</label>
      <input class="${k === "po_number" ? "mono" : ""}" value="${escapeHtml(String(po[k] ?? ""))}" readonly />
    </div>`).join("");
}

function renderThreeWay(inv, res) {
  const po = res.matched_po;
  const receipts = res.delivery_receipts || [];
  const ordered = po ? Number(po.expected_amount) : null;
  const received = receipts.length ? receipts.reduce((a, g) => a + Number(g.received_amount || 0), 0) : null;
  const billed = Number(inv.total_amount);
  const cur = inv.currency || "NGN";
  const tol = ordered ? Math.abs(ordered) * 0.01 : 0;

  const deltaFor = (val, ref, refName) => {
    if (val === null || val === undefined || ref === null || ref === undefined) return { text: "", cls: "" };
    const d = val - ref;
    if (Math.abs(d) <= Math.max(1, tol)) return { text: `Matches ${refName}`, cls: "ok" };
    const amt = money(Math.abs(d), cur);
    return { text: d < 0 ? `${amt} less than ${refName}` : `${amt} more than ${refName}`, cls: "flag" };
  };

  const recDelta = deltaFor(received, ordered, "the PO");
  const billRef = ordered !== null ? ordered : received;
  const billRefName = ordered !== null ? "the PO" : "the delivery note";
  const billDelta = deltaFor(billed, billRef, billRefName);

  const boxes = [
    {
      label: "Ordered",
      value: ordered,
      sub: po ? po.po_number : "No purchase order",
      cls: "",
      delta: { text: "", cls: "" },
    },
    {
      label: "Received",
      value: received,
      sub: receipts.length ? `${receipts.length} delivery note${receipts.length > 1 ? "s" : ""}` : "Not recorded",
      cls: recDelta.cls,
      delta: recDelta,
    },
    {
      label: "Billed",
      value: billed,
      sub: inv.invoice_number || "",
      cls: billDelta.cls,
      delta: billDelta,
    },
  ];

  $("three-way").innerHTML = boxes.map((b) => `
    <div class="tw-box ${b.cls}">
      <div class="tw-label">${escapeHtml(b.label)}</div>
      <div class="tw-value">${escapeHtml(money(b.value, cur))}</div>
      <div class="tw-sub">${escapeHtml(b.sub)}</div>
      ${b.delta.text ? `<div class="tw-delta ${b.delta.cls}">${escapeHtml(b.delta.text)}</div>` : ""}
    </div>`).join("");
}

function renderReasonSummary(res) {
  const bits = [];
  if (res.reasoning) bits.push(`<div class="reason-text">${escapeHtml(res.reasoning)}</div>`);
  const v = res.verification;
  if (v && v.issues && v.issues.length) {
    bits.push(`<div class="reason-warn">${escapeHtml(v.issues.join(" "))}</div>`);
  }
  $("reason-summary").innerHTML = bits.length ? bits.join("") : `<p class="muted">No additional notes.</p>`;
}

function renderDiscrepancies(discs) {
  const el = $("discrepancy-list");
  if (!discs || !discs.length) {
    el.innerHTML = `<li class="muted">No discrepancies found.</li>`;
    return;
  }
  el.innerHTML = discs.map((d) => `
    <li>
      <span class="field-name">${escapeHtml(String(d.field || "").replace(/_/g, " "))}</span>
      <div class="vals">Invoice: ${escapeHtml(d.invoice_value)} · PO: ${escapeHtml(d.po_value)}</div>
      <div class="vals">${escapeHtml(d.note || "")}</div>
    </li>`).join("");
}

function renderAdvanced(res) {
  const parts = [];
  const v = res.verification;
  if (v) {
    const notes = (v.notes || []).map((n) => `<li>${escapeHtml(n)}</li>`).join("");
    const issues = (v.issues || []).map((i) => `<li>${escapeHtml(i)}</li>`).join("");
    parts.push(`<div class="adv-block"><h4>Automatic checks</h4>
      <div>Verified result: <strong>${escapeHtml(v.authoritative_status)}</strong></div>
      <div>Agent proposed: ${escapeHtml(v.agent_proposed_status || "none")}</div>
      <div>Both agree: ${v.agrees_with_agent ? "yes" : "no"}</div>
      ${notes ? `<ul>${notes}</ul>` : ""}${issues ? `<ul>${issues}</ul>` : ""}</div>`);
  }
  if (res.plan && res.plan.length) {
    const revisions = Math.max(0, (res.plan_history || []).length - 1);
    parts.push(`<div class="adv-block"><h4>Investigation plan${revisions ? ` (${revisions} revision${revisions > 1 ? "s" : ""})` : ""}</h4>
      <ul>${res.plan.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul></div>`);
  }
  if (res.critique) {
    const c = res.critique;
    parts.push(`<div class="adv-block"><h4>Second-opinion check</h4>
      <div>${c.message_ok ? "Message looks good." : "Message was flagged."} ${c.reasoning_sound ? "Reasoning checks out." : "Reasoning was questioned."}${c.revised ? " The message was rewritten to match the verified result." : ""}</div>
      ${(c.issues || []).length ? `<ul>${c.issues.map((i) => `<li>${escapeHtml(i)}</li>`).join("")}</ul>` : ""}</div>`);
  }
  if (res.extraction_warnings && res.extraction_warnings.length) {
    parts.push(`<div class="adv-block"><h4>Extraction warnings</h4>
      <ul>${res.extraction_warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}</ul></div>`);
  }
  $("advanced-body").innerHTML = parts.length ? parts.join("") : `<p class="muted">No further details.</p>`;
}

// ---------- confirm & log ----------
$("btn-confirm").addEventListener("click", async () => {
  if (!currentResponse || confirming) return;
  confirming = true;
  $("btn-confirm").disabled = true;
  document.querySelectorAll("[data-invoice]").forEach((input) => {
    const key = input.dataset.invoice;
    let val = input.value;
    if (key === "total_amount") val = parseFloat(val) || 0;
    currentResponse.invoice[key] = val;
  });
  currentResponse.result.draft_message = $("draft-message").value;

  try {
    const res = await fetch("/api/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        invoice: currentResponse.invoice,
        result: currentResponse.result,
        original_invoice: currentOriginalInvoice,
      }),
    });
    if (!res.ok) throw new Error("Logging failed");
    const d = await res.json();
    markLogged();
    if (currentItem) {
      currentItem.confirmed = true;
      currentItem.originalInvoice = JSON.parse(JSON.stringify(currentResponse.invoice));
      renderQueue();
    }
    if (d.learned && d.learned.length) {
      const alias = d.learned.find((l) => l.type === "vendor_alias");
      actionMessage(alias
        ? `Saved vendor name correction: "${alias.from}" will be treated as "${alias.to}" next time.`
        : `${d.learned.length} correction${d.learned.length === 1 ? "" : "s"} saved for future runs.`);
    }
    refreshStats();
    loadLog();
  } catch (err) {
    alert("Error logging: " + err.message);
    $("btn-confirm").disabled = false;
  } finally {
    confirming = false;
  }
});
function markLogged() {
  $("btn-confirm").disabled = true;
  $("btn-confirm").textContent = "Logged";
  $("btn-confirm").classList.remove("primary");
}

// ---------- agent actions ----------
function actionMessage(text) {
  const el = $("action-result");
  if (el) el.textContent = text;
}

$("btn-stage").addEventListener("click", async () => {
  if (!currentResponse || stageBusy) return;
  const inv = currentResponse.invoice;
  const res = currentResponse.result;
  if (res.status !== "Exact Match") {
    actionMessage("Only invoices that match the PO and delivery note can be staged.");
    return;
  }
  stageBusy = true;
  $("btn-stage").disabled = true;
  try {
    const r = await fetch("/api/actions/stage-payment", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        invoice_number: inv.invoice_number,
        vendor_name: inv.vendor_name,
        amount: inv.total_amount,
        currency: inv.currency,
        po_number: res.matched_po ? res.matched_po.po_number : null,
        due_date: inv.due_date,
        status: res.status,
      }),
    });
    const d = await r.json();
    if (d.status === "staged") {
      actionMessage(d.payment && d.payment.pay_date
        ? `Payment scheduled for ${d.payment.pay_date}.`
        : "Payment scheduled.");
      loadPayments();
    } else if (d.status === "duplicate") {
      actionMessage("Payment already staged for this invoice.");
    } else {
      actionMessage(d.reason || "Could not stage payment.");
    }
  } catch (e) {
    actionMessage("Could not stage payment.");
  } finally {
    stageBusy = false;
    $("btn-stage").disabled = currentResponse.result.status !== "Exact Match";
  }
});

$("btn-send").addEventListener("click", async () => {
  if (!currentResponse || sendBusy) return;
  const inv = currentResponse.invoice;
  const res = currentResponse.result;
  const body = ($("draft-message").value || res.draft_message || "").trim();
  if (!body) {
    actionMessage("There is no message to send.");
    return;
  }
  sendBusy = true;
  $("btn-send").disabled = true;
  try {
    const kind = res.status === "Exact Match" ? "approval" : "exception";
    const r = await fetch("/api/actions/send-message", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        invoice_number: inv.invoice_number,
        vendor_name: inv.vendor_name,
        body: body,
        channel: "auto",
        kind: kind,
        recipient: "",
        amount: inv.total_amount,
        currency: inv.currency,
        po_number: res.matched_po ? res.matched_po.po_number : null,
        due_date: inv.due_date,
        requestor: res.matched_po && res.matched_po.requestor ? res.matched_po.requestor : "",
        verdict: res.status,
      }),
    });
    const d = await r.json();
    if (d.status === "sent" || d.status === "recorded") {
      const target = d.recipient ? ` to ${d.recipient}` : "";
      if (d.approval) {
        actionMessage(`Approval request ${d.status === "sent" ? "sent" : "recorded"}${target}.`);
        loadApprovals();
      } else {
        actionMessage(d.status === "sent" ? `Message sent${target}.` : "Message recorded in the outbox.");
      }
      loadOutbox();
    } else if (d.status === "duplicate") {
      actionMessage("This message was already sent for this invoice.");
    } else {
      actionMessage(d.reason || "Could not send the message.");
    }
  } catch (e) {
    actionMessage("Could not send the message.");
  } finally {
    sendBusy = false;
    $("btn-send").disabled = false;
  }
});

$("btn-copy").addEventListener("click", async () => {
  const ta = $("draft-message");
  try {
    await navigator.clipboard.writeText(ta.value);
  } catch (e) {
    ta.select();
    document.execCommand("copy");
  }
  const label = $("copy-label");
  if (label) {
    label.textContent = "Copied";
    setTimeout(() => (label.textContent = "Copy"), 1400);
  }
});

// ---------- stats from log ----------
async function refreshStats() {
  try {
    const res = await fetch("/api/recon-log");
    const d = await res.json();
    const entries = d.entries || [];
    const today = new Date().toISOString().slice(0, 10);
    const todays = entries.filter((e) => (e.timestamp || "").slice(0, 10) === today);
    const pay = todays.filter((e) => e.status === "Exact Match").length;
    $("stat-today").textContent = String(todays.length);
    $("stat-pay").textContent = String(pay);
    $("stat-hold").textContent = String(todays.length - pay);
  } catch (e) { /* ignore */ }
}

// ---------- tables ----------
async function loadPos() {
  try {
    const res = await fetch("/api/pos");
    const d = await res.json();
    const rows = d.purchase_orders || [];
    $("pos-table").innerHTML =
      `<thead><tr><th>Vendor</th><th>PO number</th><th class="num">Expected amount</th><th>Status</th><th>Requestor</th><th>Notes</th></tr></thead><tbody>` +
      rows.map((p) => `<tr>
        <td>${escapeHtml(p.vendor_name)}</td>
        <td class="mono">${escapeHtml(p.po_number)}</td>
        <td class="num">${escapeHtml(money(p.expected_amount, p.currency))}</td>
        <td>${escapeHtml(p.status)}</td>
        <td>${escapeHtml(p.requestor || "")}</td>
        <td>${escapeHtml(p.notes || "")}</td></tr>`).join("") +
      `</tbody>`;
  } catch (e) { /* ignore */ }
}

async function loadGrns() {
  try {
    const res = await fetch("/api/grns");
    const d = await res.json();
    const rows = d.delivery_receipts || [];
    $("grn-table").innerHTML =
      `<thead><tr><th>Vendor</th><th>GRN number</th><th>PO number</th><th>Received date</th><th class="num">Quantity</th><th class="num">Value</th><th>Notes</th></tr></thead><tbody>` +
      rows.map((g) => `<tr>
        <td>${escapeHtml(g.vendor_name || "")}</td>
        <td class="mono">${escapeHtml(g.grn_number)}</td>
        <td class="mono">${escapeHtml(g.po_number)}</td>
        <td class="mono">${escapeHtml(g.received_date || "")}</td>
        <td class="num">${escapeHtml(String(g.received_quantity ?? ""))}</td>
        <td class="num">${escapeHtml(money(g.received_amount, g.currency))}</td>
        <td>${escapeHtml(g.notes || "")}</td></tr>`).join("") +
      `</tbody>`;
  } catch (e) { /* ignore */ }
}

async function loadLog() {
  try {
    const res = await fetch("/api/recon-log");
    const d = await res.json();
    const rows = d.entries || [];
    if (!rows.length) {
      $("log-table").innerHTML = `<tbody><tr><td class="muted">No logged reconciliations yet.</td></tr></tbody>`;
      return;
    }
    $("log-table").innerHTML =
      `<thead><tr><th>Vendor</th><th>Invoice number</th><th class="num">Amount</th><th>PO</th><th>Status</th><th>Logged at</th></tr></thead><tbody>` +
      rows.map((r) => {
        const when = String(r.timestamp || "").slice(0, 16).replace("T", " ");
        const tone = STATUS_TONE[r.status] || "tone-review";
        return `<tr>
          <td>${escapeHtml(r.vendor_name || "")}</td>
          <td class="mono">${escapeHtml(r.invoice_number || "")}</td>
          <td class="num">${escapeHtml(money(r.invoice_amount, r.currency))}</td>
          <td class="mono">${escapeHtml(r.matched_po || "")}</td>
          <td><span class="chip ${tone}">${escapeHtml(r.status || "")}</span></td>
          <td class="mono">${escapeHtml(when)}</td></tr>`;
      }).join("") +
      `</tbody>`;
  } catch (e) { /* ignore */ }
}

async function loadOutbox() {
  try {
    const res = await fetch("/api/outbox");
    const d = await res.json();
    const rows = d.entries || [];
    if (!rows.length) {
      $("outbox-table").innerHTML = `<tbody><tr><td class="muted">No messages yet. Send one from a review.</td></tr></tbody>`;
      return;
    }
    $("outbox-table").innerHTML =
      `<thead><tr><th>When</th><th>Invoice</th><th>Vendor</th><th>Recipient</th><th>Channel</th><th>Type</th><th>Status</th><th>Message</th></tr></thead><tbody>` +
      rows.map((r) => {
        const when = String(r.timestamp || "").slice(0, 16).replace("T", " ");
        const body = String(r.body || "");
        const snippet = body.replace(/\s+/g, " ").slice(0, 80);
        const tone = r.status === "failed" ? "tone-hold" : (r.status === "sent" ? "tone-pay" : "tone-review");
        return `<tr>
          <td class="mono">${escapeHtml(when)}</td>
          <td class="mono">${escapeHtml(r.invoice_number || "")}</td>
          <td>${escapeHtml(r.vendor_name || "")}</td>
          <td>${escapeHtml(r.recipient || "")}</td>
          <td>${escapeHtml(r.channel || "")}</td>
          <td>${escapeHtml(r.kind || "")}</td>
          <td><span class="chip ${tone}">${escapeHtml(r.status || "")}</span></td>
          <td title="${escapeHtml(body)}">${escapeHtml(snippet)}${body.length > 80 ? "…" : ""}</td>
        </tr>`;
      }).join("") +
      `</tbody>`;
  } catch (e) { /* ignore */ }
}

async function loadPayments() {
  try {
    const res = await fetch("/api/payments");
    const d = await res.json();
    const rows = d.entries || [];
    if (!rows.length) {
      $("payments-table").innerHTML = `<tbody><tr><td class="muted">No payments staged yet.</td></tr></tbody>`;
      return;
    }
    $("payments-table").innerHTML =
      `<thead><tr><th>When</th><th>Invoice</th><th>Vendor</th><th class="num">Amount</th><th>PO</th><th>Status</th><th>Pay date</th></tr></thead><tbody>` +
      rows.map((r) => {
        const when = String(r.timestamp || "").slice(0, 16).replace("T", " ");
        const tone = r.status === "Failed" ? "tone-hold" : "tone-review";
        return `<tr>
          <td class="mono">${escapeHtml(when)}</td>
          <td class="mono">${escapeHtml(r.invoice_number || "")}</td>
          <td>${escapeHtml(r.vendor_name || "")}</td>
          <td class="num">${escapeHtml(money(r.amount, r.currency))}</td>
          <td class="mono">${escapeHtml(r.po_number || "")}</td>
          <td><span class="chip ${tone}">${escapeHtml(r.status || "")}</span></td>
          <td class="mono">${escapeHtml(r.pay_date || "")}</td>
        </tr>`;
      }).join("") +
      `</tbody>`;
  } catch (e) { /* ignore */ }
}

async function loadApprovals() {
  try {
    const res = await fetch("/api/approvals");
    const d = await res.json();
    const rows = d.entries || [];
    if (!rows.length) {
      $("approvals-table").innerHTML = `<tbody><tr><td class="muted">No approval requests yet. Send a message from a review to request approval.</td></tr></tbody>`;
      return;
    }
    $("approvals-table").innerHTML =
      `<thead><tr><th>When</th><th>Invoice</th><th>Vendor</th><th class="num">Amount</th><th>Approver</th><th>Status</th><th></th></tr></thead><tbody>` +
      rows.map((r) => {
        const when = String(r.timestamp || "").slice(0, 16).replace("T", " ");
        const tone = r.status === "Approved" ? "tone-pay" : (r.status === "Rejected" ? "tone-hold" : "tone-review");
        const acts = r.status === "Pending"
          ? `<div class="table-actions"><button class="btn small" data-approve="${escapeHtml(r.invoice_number)}">Approve</button><button class="btn small" data-reject="${escapeHtml(r.invoice_number)}">Reject</button></div>`
          : "";
        const approver = r.approver
          ? `${escapeHtml(r.approver)}${r.approver_email ? ` <span class="mono">${escapeHtml(r.approver_email)}</span>` : ""}`
          : "";
        return `<tr>
          <td class="mono">${escapeHtml(when)}</td>
          <td class="mono">${escapeHtml(r.invoice_number || "")}</td>
          <td>${escapeHtml(r.vendor_name || "")}</td>
          <td class="num">${escapeHtml(money(r.amount, r.currency))}</td>
          <td>${approver}</td>
          <td><span class="chip ${tone}">${escapeHtml(r.status || "")}</span></td>
          <td>${acts}</td>
        </tr>`;
      }).join("") +
      `</tbody>`;
    $("approvals-table").querySelectorAll("[data-approve]").forEach((b) =>
      b.addEventListener("click", () => decideApproval(b.dataset.approve, "Approved"))
    );
    $("approvals-table").querySelectorAll("[data-reject]").forEach((b) =>
      b.addEventListener("click", () => decideApproval(b.dataset.reject, "Rejected"))
    );
  } catch (e) { /* ignore */ }
}

async function decideApproval(invoiceNumber, decision) {
  try {
    const r = await fetch("/api/approvals/decide", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ invoice_number: invoiceNumber, decision: decision }),
    });
    const d = await r.json();
    if (!r.ok) {
      $("approvals-result").textContent = d.detail || "Could not record the decision.";
      return;
    }
    if (decision === "Approved") {
      if (d.staged && d.staged.status === "staged") $("approvals-result").textContent = "Approved and payment scheduled.";
      else if (d.staged && d.staged.status === "duplicate") $("approvals-result").textContent = "Approved. Payment was already staged.";
      else $("approvals-result").textContent = "Approved.";
    } else {
      $("approvals-result").textContent = "Rejected.";
    }
    loadApprovals();
    loadPayments();
  } catch (e) {
    $("approvals-result").textContent = "Could not record the decision.";
  }
}

async function loadMemory() {
  try {
    const res = await fetch("/api/memory");
    const d = await res.json();
    const aliases = d.aliases || [];
    if (!aliases.length) {
      $("memory-alias-table").innerHTML = `<tbody><tr><td class="muted">No vendor corrections learned yet. Correct a vendor name during review and confirm it.</td></tr></tbody>`;
    } else {
      $("memory-alias-table").innerHTML =
        `<thead><tr><th>When</th><th>Extracted name</th><th>Treated as</th><th>Invoice</th></tr></thead><tbody>` +
        aliases.map((a) => {
          const when = String(a.learned_at || "").slice(0, 16).replace("T", " ");
          return `<tr>
            <td class="mono">${escapeHtml(when)}</td>
            <td>${escapeHtml(a.from || "")}</td>
            <td>${escapeHtml(a.to || "")}</td>
            <td class="mono">${escapeHtml(a.invoice_number || "")}</td>
          </tr>`;
        }).join("") +
        `</tbody>`;
    }
    const corr = d.corrections || [];
    if (!corr.length) {
      $("memory-log-table").innerHTML = `<tbody><tr><td class="muted">No field corrections yet.</td></tr></tbody>`;
    } else {
      $("memory-log-table").innerHTML =
        `<thead><tr><th>When</th><th>Invoice</th><th>Field</th><th>Was</th><th>Now</th></tr></thead><tbody>` +
        corr.map((c) => {
          const when = String(c.timestamp || "").slice(0, 16).replace("T", " ");
          return `<tr>
            <td class="mono">${escapeHtml(when)}</td>
            <td class="mono">${escapeHtml(c.invoice_number || "")}</td>
            <td>${escapeHtml(String(c.field || "").replace(/_/g, " "))}</td>
            <td>${escapeHtml(String(c.was ?? ""))}</td>
            <td>${escapeHtml(String(c.now ?? ""))}</td>
          </tr>`;
        }).join("") +
        `</tbody>`;
    }
  } catch (e) { /* ignore */ }
}

$("btn-reload").addEventListener("click", async () => {
  try {
    await fetch("/api/reload", { method: "POST" });
    loadPos();
  } catch (e) { /* ignore */ }
});
$("btn-refresh-log").addEventListener("click", loadLog);
$("btn-refresh-outbox").addEventListener("click", loadOutbox);
$("btn-refresh-payments").addEventListener("click", loadPayments);
$("btn-refresh-memory").addEventListener("click", loadMemory);
$("btn-refresh-approvals").addEventListener("click", loadApprovals);

const btnNew = $("btn-new");
if (btnNew) btnNew.addEventListener("click", showStartState);
const btnRunBatch = $("btn-run-batch");
if (btnRunBatch) btnRunBatch.addEventListener("click", runBatch);
const btnBatchNew = $("btn-batch-new");
if (btnBatchNew) btnBatchNew.addEventListener("click", showStartState);

// ---------- init ----------
loadSamples();
refreshStats();
loadPos();
loadGrns();
loadLog();
loadOutbox();
loadPayments();
loadApprovals();
loadMemory();
