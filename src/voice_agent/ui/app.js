/* Interactive Dual-UI Client for the real LangGraph Home Appliance Voice Agent */

const NODE_IDS = ["calling_agent", "detail_agent", "rag_node", "decision_agent", "human_handoff"];
const EDGE_IDS = [
  "edge-start-calling",
  "edge-calling-detail",
  "edge-calling-decision",
  "edge-detail-rag",
  "edge-detail-decision",
  "edge-rag-decision",
  "edge-decision-handoff",
  "edge-decision-end",
  "edge-handoff-end",
];

const ui = {
  state: null,
  selectedVisitId: "VIS-001",
  busy: false,
  selectedRecord: null,
  liveSteps: [],
  phonePhase: "idle", // idle | ringing | awaiting_reply | completed
  phoneMessages: [],
  pendingCall: null,
  lastCustomMessage: "",
  injectFailure: false,
};

// ---------------- HELPERS ----------------
function $(id) {
  return document.getElementById(id);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function getSpeed() {
  return $("speedSelect")?.value || "normal";
}

function showToast(msg, tone = "info") {
  const el = $("toastBar");
  if (!el) return;
  el.textContent = msg;
  el.className = "toast-bar" + (tone === "error" ? " toast-error" : tone === "success" ? " toast-success" : "");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 4500);
}

function statusBadgeClass(status) {
  if (!status) return "badge-slate";
  if (["confirmed", "promoted", "answered"].includes(status)) return "badge-emerald";
  if (["escalated_urgent", "P0_URGENT", "P1_SAFETY", "error"].includes(status)) return "badge-red";
  if (["needs_details", "cancelled", "cancelled_retracted", "human_handoff", "wrong_key_retry", "no_answer_retry", "P2_CLARIFY", "P3_BILLING", "P3_CALLBACK", "waiting"].includes(status)) return "badge-amber";
  if (["dnd_opt_out", "P4_COMPLIANCE", "skipped_dnd"].includes(status)) return "badge-slate";
  if (["waitlist_promoted"].includes(status)) return "badge-purple";
  return "badge-blue";
}

function toneToBadge(tone) {
  if (tone === "emerald") return "badge-emerald";
  if (tone === "red") return "badge-red";
  if (tone === "amber") return "badge-amber";
  if (tone === "purple") return "badge-purple";
  if (tone === "blue") return "badge-blue";
  return "badge-slate";
}

function setBusy(busy, label = null) {
  ui.busy = busy;
  const indicator = $("liveIndicator");
  const txt = $("liveIndicatorText");
  if (busy) {
    indicator.className = "live-indicator running";
    txt.textContent = label || "Executing LangGraph…";
  } else if (ui.phonePhase === "awaiting_reply") {
    indicator.className = "live-indicator waiting";
    txt.textContent = "Paused: Awaiting Customer Reply";
  } else if (ui.phonePhase === "dtmf_retry") {
    indicator.className = "live-indicator waiting";
    txt.textContent = "Paused: Retry Invalid DTMF Key";
  } else if (ui.phonePhase === "needs_details") {
    indicator.className = "live-indicator waiting";
    txt.textContent = "Paused: Asking for Missing Details";
  } else if (ui.phonePhase === "offering_alternatives") {
    indicator.className = "live-indicator waiting";
    txt.textContent = "Paused: Customer Picking Open Slot";
  } else {
    indicator.className = "live-indicator";
    txt.textContent = "Standby";
  }
  ["btnWaitlist", "btnRunBatch", "btnReset", "visitSelect", "btnWaitlistInner"].forEach((id) => {
    const el = $(id);
    if (el) el.disabled = busy;
  });
  renderPhoneControls();
  renderPresets();
}

function getSelectedVisit() {
  if (!ui.state) return null;
  return ui.state.visits.find((v) => v.visit_id === ui.selectedVisitId) || ui.state.visits[0] || null;
}

// ---------------- GRAPH RENDERING ----------------
function resetDag() {
  NODE_IDS.forEach((id) => {
    const node = $(`node-${id}`);
    if (node) node.setAttribute("class", "dag-node");
    const st = $(`nst-${id}`);
    if (st) st.textContent = "idle";
  });
  const endNode = $("node-END");
  if (endNode) endNode.setAttribute("class", "dag-node");
  EDGE_IDS.forEach((id) => {
    const edge = $(id);
    if (!edge) return;
    edge.setAttribute("class", "dag-edge");
    edge.setAttribute("marker-end", "url(#arr-muted)");
  });
  $("activePathHint").textContent = "Waiting for customer interaction…";
}

function setNodeVisual(nodeId, state, statusText = null) {
  const el = $(`node-${nodeId}`);
  if (!el) return;
  el.setAttribute("class", `dag-node state-${state}`);
  if (statusText !== null) {
    const st = $(`nst-${nodeId}`);
    if (st) st.textContent = statusText;
  }
}

function setEdgeVisual(edgeId, color) {
  const el = $(edgeId);
  if (!el) return;
  if (color === "skipped") {
    el.setAttribute("class", "dag-edge skipped");
    el.setAttribute("marker-end", "url(#arr-muted)");
    return;
  }
  el.setAttribute("class", `dag-edge active-${color}`);
  el.setAttribute("marker-end", `url(#arr-${color})`);
}

function applyStepsToDag(steps, options = {}) {
  resetDag();
  const { pendingDetail = false, errorInfo = null, completed = false } = options;
  if (!steps.length && !pendingDetail && !errorInfo) return;

  const seen = new Map();
  steps.forEach((s) => seen.set(s.node, s));

  setEdgeVisual("edge-start-calling", "blue");

  if (seen.has("calling_agent")) {
    const s = seen.get("calling_agent").summary || {};
    const outcome = s.outcome || s.event || "done";
    const isHalt = ["wrong_key", "no_answer", "dnd_opt_out"].includes(outcome);
    setNodeVisual("calling_agent", isHalt ? "escalated" : "done", outcome);
    if (s.route_next === "detail_agent") {
      setEdgeVisual("edge-calling-detail", "blue");
      if (pendingDetail) {
        setNodeVisual("detail_agent", "waiting", "waiting reply…");
        $("activePathHint").textContent = "calling_agent → detail_agent (waiting for customer reply)";
      }
    } else if (s.route_next === "decision_agent") {
      setEdgeVisual("edge-calling-decision", "amber");
      setEdgeVisual("edge-calling-detail", "skipped");
      setEdgeVisual("edge-detail-rag", "skipped");
      setEdgeVisual("edge-detail-decision", "skipped");
      setEdgeVisual("edge-rag-decision", "skipped");
      setNodeVisual("detail_agent", "skipped", "skipped");
      setNodeVisual("rag_node", "skipped", "skipped");
    }
  }

  if (seen.has("detail_agent")) {
    const s = seen.get("detail_agent").summary || {};
    const flag = s.safety_hazard ? "HAZARD!" : s.do_not_call ? "DND!" : (s.language || "done");
    setNodeVisual("detail_agent", s.safety_hazard ? "error" : "done", flag);
    if (s.route_next === "rag_node") {
      setEdgeVisual("edge-detail-rag", "blue");
    } else if (s.route_next === "decision_agent") {
      setEdgeVisual("edge-detail-decision", "green");
      setEdgeVisual("edge-detail-rag", "skipped");
      setEdgeVisual("edge-rag-decision", "skipped");
      setNodeVisual("rag_node", "skipped", "no question");
    }
  }

  if (errorInfo && errorInfo.node === "detail_agent") {
    setNodeVisual("detail_agent", "error", "504 ERROR");
    $("activePathHint").textContent = `FAILED at detail_agent (${errorInfo.type})`;
    return;
  }

  if (seen.has("rag_node")) {
    const s = seen.get("rag_node").summary || {};
    setNodeVisual("rag_node", s.answered ? "done" : "escalated", s.answered ? `hit (${s.top_score})` : `abstain (${s.top_score})`);
    setEdgeVisual("edge-rag-decision", s.answered ? "green" : "amber");
  }

  if (seen.has("decision_agent")) {
    const s = seen.get("decision_agent").summary || {};
    const isUrgent = s.decision_status === "escalated_urgent";
    const isNeedsDetails = s.decision_status === "needs_details";
    const isHandoff = Boolean(s.human_handoff);
    if (isNeedsDetails) {
      setNodeVisual("decision_agent", "waiting", "needs details…");
      setEdgeVisual("edge-decision-handoff", "skipped");
      setEdgeVisual("edge-decision-end", "skipped");
      $("activePathHint").textContent = `Awaiting missing: ${(s.missing_fields || []).join(", ")}`;
    } else {
      setNodeVisual("decision_agent", isUrgent ? "error" : isHandoff ? "escalated" : "done", s.decision_status || "done");
      if (s.route_next === "human_handoff") {
        setEdgeVisual("edge-decision-handoff", isUrgent ? "red" : "amber");
        setEdgeVisual("edge-decision-end", "skipped");
      } else if (s.route_next === "end") {
        setEdgeVisual("edge-decision-end", "green");
        setEdgeVisual("edge-decision-handoff", "skipped");
        setEdgeVisual("edge-handoff-end", "skipped");
        setNodeVisual("human_handoff", "skipped", "not needed");
      }
    }
  }

  if (seen.has("human_handoff")) {
    const s = seen.get("human_handoff").summary || {};
    const isP0 = s.priority === "P0_URGENT";
    setNodeVisual("human_handoff", isP0 ? "error" : "escalated", s.priority || "ticket");
    setEdgeVisual("edge-handoff-end", isP0 ? "red" : "amber");
  }

  if (completed) {
    setNodeVisual("END", "done");
    const pathNames = ["START", ...steps.map((s) => s.node), "END"].join(" → ");
    $("activePathHint").textContent = pathNames;
  }
}

// ---------------- NDJSON STREAMING ----------------
async function streamNdjson(url, body, handlers = {}) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, speed: getSpeed() }),
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let doneResult = null;

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buffer.indexOf("\n")) !== -1) {
      const line = buffer.slice(0, idx).trim();
      buffer = buffer.slice(idx + 1);
      if (!line) continue;
      const evt = JSON.parse(line);
      if (evt.type === "done") {
        doneResult = evt.result;
      } else if (evt.type === "server_error") {
        throw new Error(evt.error || "Server error");
      } else if (handlers.onEvent) {
        handlers.onEvent(evt);
      }
    }
  }
  return doneResult;
}

// ---------------- API ACTIONS ----------------
async function fetchState() {
  const res = await fetch("/api/state");
  if (!res.ok) throw new Error(`Failed to load state: ${res.status}`);
  ui.state = await res.json();
  if (!ui.state.visits.some((v) => v.visit_id === ui.selectedVisitId)) {
    ui.selectedVisitId = ui.state.visits[0]?.visit_id || "";
  }
  renderAll();
}

async function handleReceiveCall() {
  if (ui.busy) return;
  const visit = getSelectedVisit();
  if (!visit) return;

  ui.liveSteps = [];
  ui.selectedRecord = null;
  ui.phoneMessages = [];
  resetDag();
  setBusy(true, `Dialing ${visit.visit_id}…`);

  try {
    const result = await streamNdjson(
      "/api/call/start",
      { visit_id: visit.visit_id },
      {
        onEvent(evt) {
          if (evt.type === "node_update") {
            ui.liveSteps.push(evt.step);
            applyStepsToDag(ui.liveSteps);
            renderLiveTraceFromSteps(ui.liveSteps, null);
          }
        },
      }
    );
    ui.state = result.state;
    if (result.phase === "ringing") {
      ui.phonePhase = "ringing";
      ui.pendingCall = result.pending_call;
      ui.phoneMessages = [
        { role: "system", label: "Call Connected", text: `Outbound confirmation call to ${visit.customer_name} (${visit.visit_id})` },
        { role: "agent", label: "Calling Agent (IVR)", text: result.pending_call.greeting },
      ];
      $("activePathHint").textContent = "Ringing customer — waiting for DTMF keypress or no_answer";
      setNodeVisual("calling_agent", "waiting", "awaiting key…");
      setEdgeVisual("edge-start-calling", "blue");
      renderAll();
    } else if (result.phase === "completed") {
      finishCompletedRecord(result.record);
      showToast(`DND suppression triggered for ${visit.customer_name} (${visit.visit_id}) — outbound call blocked.`, "info");
    }
  } catch (err) {
    showToast(`Call error: ${err.message}`, "error");
  } finally {
    setBusy(false);
  }
}

async function handleDtmf(answered, dtmfInput, earlyMessage = "") {
  if (ui.busy) return;
  const visit = getSelectedVisit();
  if (!visit) return;

  if (!answered) {
    ui.phoneMessages.push({ role: "system", label: "No Answer", text: "Customer did not pick up (voicemail / ring out)." });
  } else if (earlyMessage) {
    ui.phoneMessages.push({ role: "customer", label: "Customer (Verbal)", text: earlyMessage });
  } else {
    ui.phoneMessages.push({ role: "dtmf", label: "", text: `Pressed key: ${dtmfInput}` });
  }
  renderPhoneTranscript();

  setBusy(true, answered ? `Routing DTMF ${dtmfInput || "DND"}…` : "Handling no_answer…");
  try {
    const result = await streamNdjson(
      "/api/call/dtmf",
      { visit_id: visit.visit_id, answered, dtmf_input: dtmfInput, early_message: earlyMessage },
      {
        onEvent(evt) {
          if (evt.type === "run_started") {
            ui.liveSteps = [];
          } else if (evt.type === "node_update") {
            ui.liveSteps.push(evt.step);
            applyStepsToDag(ui.liveSteps, { pendingDetail: false });
            renderLiveTraceFromSteps(ui.liveSteps, null);
          }
        },
      }
    );
    ui.state = result.state;
    if (result.phase === "awaiting_reply") {
      ui.phonePhase = "awaiting_reply";
      ui.pendingCall = result.pending_call;
      ui.liveSteps = [result.step];
      if (result.pending_call.transcript?.length) {
        rebuildPhoneTranscriptFromRecord({ transcript: result.pending_call.transcript });
      } else {
        ui.phoneMessages.push({ role: "agent", label: "Calling Agent", text: result.pending_call.agent_prompt });
      }
      applyStepsToDag(ui.liveSteps, { pendingDetail: true });
      renderLiveTraceFromSteps(ui.liveSteps, null);
      renderAll();
    } else if (result.phase === "dtmf_retry") {
      applyOutcomePhase("dtmf_retry", result.pending_call, result.record);
      showToast(
        `Invalid key '${result.pending_call.last_invalid_key}' saved (Attempt ${result.pending_call.attempt_number - 1}/${result.pending_call.max_dtmf_retries}). Press 1, 2, or 3 to retry.`,
        "info"
      );
    } else {
      finishCompletedRecord(result.record);
    }
  } catch (err) {
    showToast(`DTMF error: ${err.message}`, "error");
  } finally {
    setBusy(false);
  }
}

async function handleReply(message) {
  if (ui.busy) return;
  const cleanMsg = (message || "").trim();
  if (!cleanMsg) {
    showToast("Please pick a pre-decided reply or type a message first.", "error");
    return;
  }
  const visit = getSelectedVisit();
  if (!visit) return;

  ui.phoneMessages.push({ role: "customer", label: "Customer Reply", text: cleanMsg });
  renderPhoneTranscript();

  const existingCalling = ui.liveSteps.find((s) => s.node === "calling_agent");
  const injectFailure = ui.injectFailure ? "detail_llm_timeout" : null;
  setBusy(true, injectFailure ? "Simulating 504 timeout…" : "Running Detail → RAG → Decision…");

  try {
    const result = await streamNdjson(
      "/api/call/reply",
      {
        visit_id: ui.pendingCall?.visit?.visit_id || visit.visit_id,
        dtmf_input: ui.pendingCall?.dtmf_input || "1",
        customer_message: cleanMsg,
        inject_failure: injectFailure,
      },
      {
        onEvent(evt) {
          if (evt.type === "run_started") {
            ui.liveSteps = existingCalling ? [existingCalling] : [];
          } else if (evt.type === "node_update") {
            if (evt.step.node === "detail_agent") {
              setNodeVisual("detail_agent", "running", "extracting…");
            }
            ui.liveSteps.push(evt.step);
            applyStepsToDag(ui.liveSteps);
            renderLiveTraceFromSteps(ui.liveSteps, null);
          } else if (evt.type === "node_error") {
            applyStepsToDag(ui.liveSteps, { errorInfo: evt.error });
            renderLiveTraceFromSteps(ui.liveSteps, evt.error);
          }
        },
      }
    );
    ui.state = result.state;
    applyOutcomePhase(result.phase, result.pending_call, result.record);
    if (result.record.error) {
      showToast(`Simulated failure triggered at detail_agent: ${result.record.error.message}`, "error");
    } else if (result.phase === "needs_details") {
      showToast("Agent asked follow-up question for missing details — reply on the phone to complete booking.", "info");
    } else if (result.phase === "offering_alternatives") {
      showToast("Open alternative slots are available — click one on the phone to book or leave with coordinator.", "info");
    }
  } catch (err) {
    showToast(`Reply error: ${err.message}`, "error");
  } finally {
    setBusy(false);
  }
}

async function handleRunPreset(caseNumber) {
  if (ui.busy) return;
  const fresh = $("chkFreshPreset").checked;
  const tc = ui.state.presets.find((p) => p.case_number === caseNumber);
  if (!tc) return;

  ui.selectedVisitId = tc.visit_id;
  ui.liveSteps = [];
  ui.selectedRecord = null;
  ui.phoneMessages = [
    { role: "system", label: `Test Case ${caseNumber}`, text: tc.title },
  ];
  resetDag();
  setBusy(true, `Running Case ${caseNumber}…`);

  try {
    const result = await streamNdjson(
      "/api/preset/run",
      { case_number: caseNumber, use_fresh_snapshot: fresh },
      {
        onEvent(evt) {
          if (evt.type === "node_update") {
            ui.liveSteps.push(evt.step);
            applyStepsToDag(ui.liveSteps);
            renderLiveTraceFromSteps(ui.liveSteps, null);
          }
        },
      }
    );
    ui.state = result.state;
    applyOutcomePhase(result.phase, result.pending_call, result.record);
    showToast(`Test Case ${caseNumber}: ${result.record.decision_status}`, "success");
  } catch (err) {
    showToast(`Preset error: ${err.message}`, "error");
  } finally {
    setBusy(false);
  }
}

async function handleRunBatch() {
  if (ui.busy) return;
  ui.liveSteps = [];
  ui.selectedRecord = null;
  ui.phoneMessages = [{ role: "system", label: "Batch Simulation", text: "Resetting DB & running all 10 visits + 4 waitlist customers…" }];
  resetDag();
  setBusy(true, "Running 10-visit batch…");

  try {
    const result = await streamNdjson(
      "/api/batch/run",
      {},
      {
        onEvent(evt) {
          if (evt.type === "run_started") {
            ui.liveSteps = [];
            ui.selectedVisitId = evt.visit_id;
            $("liveIndicatorText").textContent = `Running ${evt.visit_id}…`;
          } else if (evt.type === "node_update") {
            ui.liveSteps.push(evt.step);
            applyStepsToDag(ui.liveSteps);
          } else if (evt.type === "batch_progress") {
            ui.selectedRecord = evt.record;
            rebuildPhoneTranscriptFromRecord(evt.record);
            renderPhoneTranscript();
            renderTraceRecord(evt.record);
            applyStepsToDag(evt.record.node_steps || [], { completed: true });
            $("liveIndicatorText").textContent = `Batch ${evt.done}/${evt.total}: ${evt.record.visit_id}`;
          }
        },
      }
    );
    ui.state = result.state;
    ui.phonePhase = "completed";
    renderAll();
    switchTab("schedule");
    const promoted = (result.waitlist_outcomes || []).filter((w) => w.status === "promoted").length;
    showToast(`Batch complete: ${result.records_count} visits run, ${promoted}/4 waitlist promoted, 0 double bookings.`, "success");
  } catch (err) {
    showToast(`Batch error: ${err.message}`, "error");
  } finally {
    setBusy(false);
  }
}

async function handleFillWaitlist() {
  if (ui.busy) return;
  setBusy(true, "Promoting waitlist…");
  try {
    const res = await fetch("/api/waitlist/fill", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const data = await res.json();
    ui.state = data.state;
    const promoted = (data.outcomes || []).filter((w) => w.status === "promoted").length;
    renderAll();
    switchTab("schedule");
    showToast(`Waitlist run complete: ${promoted} promoted, ${(data.outcomes || []).length - promoted} still waiting/skipped.`, "success");
  } catch (err) {
    showToast(`Waitlist error: ${err.message}`, "error");
  } finally {
    setBusy(false);
  }
}

async function handleReset() {
  if (ui.busy) return;
  setBusy(true, "Resetting sandbox…");
  try {
    const res = await fetch("/api/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const data = await res.json();
    ui.state = data.state;
    ui.pendingCall = null;
    ui.phonePhase = "idle";
    ui.phoneMessages = [];
    ui.liveSteps = [];
    ui.selectedRecord = null;
    resetDag();
    renderAll();
    showToast("Sandbox reset to 10 fresh scheduled visits + 4 waiting-list customers.", "info");
  } catch (err) {
    showToast(`Reset error: ${err.message}`, "error");
  } finally {
    setBusy(false);
  }
}

async function handleCancelPending() {
  await fetch("/api/call/cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  ui.pendingCall = null;
  ui.phonePhase = "idle";
  ui.phoneMessages = [];
  ui.liveSteps = [];
  resetDag();
  renderAll();
}

function rebuildPhoneTranscriptFromRecord(record) {
  const turns = record.transcript || [];
  ui.phoneMessages = turns.map((t) => {
    if (t.speaker === "customer_dtmf") return { role: "dtmf", label: "", text: t.text };
    if (t.speaker === "customer") return { role: "customer", label: "Customer", text: t.text };
    if (t.speaker === "rag_lookup") return { role: "rag", label: "RAG Knowledge Base", text: t.text };
    if (t.speaker === "system") return { role: "system", label: "System", text: t.text };
    const isUrgent = record.decision_status === "escalated_urgent" && t.text.includes("SAFETY ALERT");
    return { role: isUrgent ? "agent-urgent" : "agent", label: isUrgent ? "SAFETY ESCALATION" : "Voice Agent", text: t.text };
  });
  if (record.error) {
    ui.phoneMessages.push({ role: "agent-urgent", label: "Agent Error", text: record.error.message });
  }
}

function applyOutcomePhase(phase, pendingCall, record) {
  ui.selectedRecord = record;
  ui.liveSteps = record.node_steps || [];
  rebuildPhoneTranscriptFromRecord(record);

  if (phase === "needs_details") {
    ui.pendingCall = pendingCall;
    ui.phonePhase = "needs_details";
    applyStepsToDag(ui.liveSteps, { errorInfo: null, completed: false });
  } else if (phase === "dtmf_retry") {
    ui.pendingCall = pendingCall;
    ui.phonePhase = "dtmf_retry";
    applyStepsToDag(ui.liveSteps, { errorInfo: null, completed: false });
    setNodeVisual("calling_agent", "waiting", "retry key…");
  } else if (phase === "offering_alternatives") {
    ui.pendingCall = pendingCall;
    ui.phonePhase = "offering_alternatives";
    applyStepsToDag(ui.liveSteps, { errorInfo: null, completed: false });
  } else {
    ui.pendingCall = null;
    ui.phonePhase = "completed";
    applyStepsToDag(ui.liveSteps, { errorInfo: record.error || null, completed: !record.error });
  }
  renderAll();
}

function finishCompletedRecord(record) {
  applyOutcomePhase("completed", null, record);
}

// ---------------- RENDERING ----------------
function renderAll() {
  if (!ui.state) return;
  renderHeaderAndMetrics();
  renderVisitPicker();
  renderPhoneHeader();
  renderPhoneTranscript();
  renderPhoneControls();
  renderPresets();
  renderTrace();
  renderScheduleTab();
  renderHandoffsTab();
  renderDbTab();
  renderHistoryTab();
}

function renderHeaderAndMetrics() {
  const { config, metrics } = ui.state;
  $("badgeLlm").textContent = `LLM: ${config.llm_provider}`;
  $("badgeDb").textContent = `DB: ${config.db_backend}`;
  $("badgeDate").textContent = `Date: ${config.service_date}`;

  $("mCallsRun").textContent = String(metrics.calls_run);
  $("mConfirmed").textContent = String(metrics.confirmed);
  $("mPromoted").textContent = `${metrics.waitlist_promoted} / ${ui.state.waiting_list.length}`;
  $("mHandoffs").textContent = String(metrics.human_handoffs);
  $("mDnd").textContent = String(metrics.dnd_customers);
  $("mDouble").textContent = String(metrics.double_bookings);
  $("mDouble").className = "metric-val " + (metrics.double_bookings === 0 ? "text-emerald" : "text-red");

  $("handoffTabCount").textContent = String(metrics.human_handoffs);
  $("historyTabCount").textContent = String(ui.state.history.length);
}

function renderVisitPicker() {
  const sel = $("visitSelect");
  const prev = ui.selectedVisitId;
  sel.innerHTML = ui.state.visits
    .map((v) => {
      const dnd = v.do_not_call ? " [DND]" : "";
      return `<option value="${escapeHtml(v.visit_id)}">${escapeHtml(v.visit_id)} — ${escapeHtml(v.customer_name)} (${escapeHtml(v.appliance_type)}, ${escapeHtml(v.scheduled_slot)}) · ${escapeHtml(v.status)}${dnd}</option>`;
    })
    .join("");
  sel.value = prev;

  const visit = getSelectedVisit();
  if (!visit) {
    $("visitMeta").innerHTML = "";
    return;
  }
  const chips = [
    `<span class="badge ${statusBadgeClass(visit.status)}">${escapeHtml(visit.status)}</span>`,
    `<span class="badge badge-slate">${escapeHtml(visit.appliance_type)}</span>`,
    `<span class="badge badge-blue">${escapeHtml(visit.scheduled_slot)}</span>`,
    `<span class="badge badge-slate">Tech: ${escapeHtml(visit.assigned_technician_id || "Released")}</span>`,
  ];
  if (visit.do_not_call) {
    chips.push(`<span class="badge badge-red">DO NOT CALL ACTIVE</span>`);
  }
  $("visitMeta").innerHTML = chips.join("");
}

function renderPhoneHeader() {
  const visit = getSelectedVisit();
  const pill = $("callStatePill");
  const hangup = $("btnHangup");

  if (ui.phonePhase === "ringing") {
    pill.textContent = "Ringing (Step A)";
    pill.className = "status-pill ringing";
    hangup.classList.remove("hidden");
    $("callerName").textContent = visit ? `${visit.customer_name} (${visit.visit_id})` : "Incoming Call";
    $("callerSub").textContent = "HomeRepair Support · Press 1 / 2 / 3 / Invalid / No Answer";
    $("callerAvatar").textContent = (visit?.customer_name || "C").slice(0, 2).toUpperCase();
  } else if (ui.phonePhase === "dtmf_retry") {
    const doneTry = Math.max(1, (ui.pendingCall?.attempt_number || 2) - 1);
    const maxTry = ui.pendingCall?.max_dtmf_retries || 2;
    pill.textContent = `Retry (${doneTry}/${maxTry})`;
    pill.className = "status-pill waiting";
    hangup.classList.remove("hidden");
    $("callerName").textContent = visit ? `${visit.customer_name} (${visit.visit_id})` : "Retry Input";
    $("callerSub").textContent = `Saved '${ui.pendingCall?.last_invalid_key}' · Press 1, 2, or 3 to continue`;
    $("callerAvatar").textContent = (visit?.customer_name || "C").slice(0, 2).toUpperCase();
  } else if (ui.phonePhase === "awaiting_reply") {
    pill.textContent = "Speaking (Step B)";
    pill.className = "status-pill waiting";
    hangup.classList.remove("hidden");
    $("callerName").textContent = visit ? `${visit.customer_name} (${visit.visit_id})` : "Active Call";
    $("callerSub").textContent = `DTMF ${ui.pendingCall?.dtmf_input || ""} accepted · Pick customer reply`;
    $("callerAvatar").textContent = (visit?.customer_name || "C").slice(0, 2).toUpperCase();
  } else if (ui.phonePhase === "needs_details") {
    pill.textContent = "Follow-Up Needed";
    pill.className = "status-pill waiting";
    hangup.classList.remove("hidden");
    const missing = (ui.pendingCall?.expected_fields || []).join(", ");
    $("callerName").textContent = visit ? `${visit.customer_name} (${visit.visit_id})` : "Active Call";
    $("callerSub").textContent = `Waiting for: ${missing || "remaining details"}`;
    $("callerAvatar").textContent = (visit?.customer_name || "C").slice(0, 2).toUpperCase();
  } else if (ui.phonePhase === "offering_alternatives") {
    pill.textContent = "Pick Open Slot";
    pill.className = "status-pill waiting";
    hangup.classList.remove("hidden");
    $("callerName").textContent = visit ? `${visit.customer_name} (${visit.visit_id})` : "Active Call";
    $("callerSub").textContent = "Choose an open timing below or let coordinator call";
    $("callerAvatar").textContent = (visit?.customer_name || "C").slice(0, 2).toUpperCase();
  } else if (ui.phonePhase === "completed") {
    const rec = ui.selectedRecord;
    const isUrgent = rec?.decision_status === "escalated_urgent" || Boolean(rec?.error);
    pill.textContent = rec ? rec.decision_status : "Ended";
    pill.className = "status-pill " + (isUrgent ? "urgent" : "completed");
    hangup.classList.add("hidden");
    $("callerName").textContent = visit ? `${visit.customer_name} (${visit.visit_id})` : "Call Ended";
    $("callerSub").textContent = rec ? `Outcome: ${rec.call_outcome} · Handoff: ${rec.human_handoff ? "Yes" : "No"}` : "Call complete";
    $("callerAvatar").textContent = (visit?.customer_name || "C").slice(0, 2).toUpperCase();
  } else {
    pill.textContent = "Idle";
    pill.className = "status-pill";
    hangup.classList.add("hidden");
    $("callerName").textContent = "HomeRepair Support";
    $("callerSub").textContent = visit ? `Ready to call ${visit.customer_name} · ${visit.scheduled_slot}` : "Select a visit";
    $("callerAvatar").textContent = "HR";
  }
}

function renderPhoneTranscript() {
  const box = $("phoneTranscript");
  if (!ui.phoneMessages.length) {
    box.innerHTML = `
      <div class="empty-phone">
        <div class="empty-phone-icon">📞</div>
        <p>Click <strong>Receive Confirmation Call</strong> below to perform as the customer step-by-step, or launch any of the <strong>8 Test Cases</strong> underneath.</p>
      </div>`;
    return;
  }
  box.innerHTML = ui.phoneMessages
    .map((m) => {
      const lbl = m.label ? `<span class="bubble-who">${escapeHtml(m.label)}</span>` : "";
      return `<div class="bubble ${escapeHtml(m.role)}">${lbl}${escapeHtml(m.text)}</div>`;
    })
    .join("");
  box.scrollTop = box.scrollHeight;
}

function renderPhoneControls() {
  const wrap = $("phoneControls");
  if (!wrap || !ui.state) return;
  const visit = getSelectedVisit();
  const disabledAttr = ui.busy ? "disabled" : "";

  if (ui.phonePhase === "idle") {
    const dndNote = visit?.do_not_call
      ? `<div class="step-banner" style="background:#fef2f2;border-color:#fecaca;color:#991b1b;">⚠️ Customer is flagged Do Not Call — clicking Receive Call will demonstrate live DND suppression!</div>`
      : "";
    wrap.innerHTML = `
      ${dndNote}
      <button class="cta-receive" id="btnReceiveCall" ${disabledAttr}>
        📞 Receive Confirmation Call (${escapeHtml(visit?.visit_id || "")})
      </button>
    `;
    $("btnReceiveCall").addEventListener("click", handleReceiveCall);
    return;
  }

  if (ui.phonePhase === "ringing" || ui.phonePhase === "dtmf_retry") {
    const isRetry = ui.phonePhase === "dtmf_retry";
    const doneTry = Math.max(1, (ui.pendingCall?.attempt_number || 2) - 1);
    const maxTry = ui.pendingCall?.max_dtmf_retries || 2;
    const banner = isRetry
      ? `<div class="step-banner" style="background:#fffbeb;border-color:#fde68a;color:#92400e;">Invalid key '${escapeHtml(ui.pendingCall?.last_invalid_key)}' saved (Attempt ${doneTry}/${maxTry}) · Please press a valid key:</div>`
      : `<div class="step-banner">Step A · Choose your customer response:</div>`;
    wrap.innerHTML = `
      ${banner}
      <div class="dtmf-grid">
        <button class="dtmf-btn tone-emerald" data-dtmf="1" ${disabledAttr}><strong>Press 1 — Confirm</strong><span>Proceed to share details</span></button>
        <button class="dtmf-btn tone-amber" data-dtmf="3" ${disabledAttr}><strong>Press 3 — Reschedule</strong><span>Pick new slot / vague time</span></button>
        <button class="dtmf-btn tone-red" data-dtmf="2" ${disabledAttr}><strong>Press 2 — Cancel</strong><span>Frees slot for waitlist</span></button>
        <button class="dtmf-btn tone-slate" data-dtmf="7" ${disabledAttr}><strong>Press 7 — Invalid Key</strong><span>${isRetry ? "Try invalid again (max retries)" : "Case 1 · wrong_key_retry"}</span></button>
        <button class="dtmf-btn" data-noanswer="1" ${disabledAttr}><strong>Don't Answer</strong><span>Case 2 · no_answer_retry</span></button>
        <button class="dtmf-btn tone-slate" data-earlydnd="1" ${disabledAttr}><strong>Say "Do Not Call"</strong><span>Immediate verbal DND</span></button>
      </div>
      <details class="keypad-details">
        <summary>Or press any other dialpad key (0–9, *, #)</summary>
        <div class="keypad-mini">
          ${["1","2","3","4","5","6","7","8","9","*","0","#"].map((k) => `<button type="button" data-dtmf="${k}" ${disabledAttr}>${k}</button>`).join("")}
        </div>
      </details>
      ${isRetry ? `<div style="margin-top:7px;"><button type="button" class="btn btn-sm btn-outline" style="width:100%;" id="btnKeepCallback" ${disabledAttr}>End Call (Keep Callback Ticket)</button></div>` : ""}
    `;
    wrap.querySelectorAll("[data-dtmf]").forEach((btn) => {
      btn.addEventListener("click", () => handleDtmf(true, btn.dataset.dtmf));
    });
    wrap.querySelector("[data-noanswer]")?.addEventListener("click", () => handleDtmf(false, null));
    wrap.querySelector("[data-earlydnd]")?.addEventListener("click", () => handleDtmf(true, null, "Do not call me again."));
    wrap.querySelector("#btnKeepCallback")?.addEventListener("click", async () => {
      await fetch("/api/call/cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      ui.pendingCall = null;
      ui.phonePhase = "completed";
      if (ui.selectedRecord) {
        applyStepsToDag(ui.selectedRecord.node_steps || [], { completed: true });
      }
      renderAll();
      showToast("Ended call with wrong_key callback ticket saved.", "info");
    });
    return;
  }

  if (ui.phonePhase === "awaiting_reply") {
    const groups = new Map();
    const replies = ui.state.predecided_replies || [];
    const dynamicOpen = (ui.state.open_slot_replies_by_visit || {})[visit?.visit_id] || [];

    replies.forEach((r) => {
      if (!groups.has(r.group)) groups.set(r.group, []);
      groups.get(r.group).push(r);
    });

    let html = `<div class="step-banner">Step B · Click a pre-decided customer reply (or type below):</div><div class="reply-scroll">`;

    if (dynamicOpen.length) {
      html += `<div class="reply-group-title">Live Open Slots for ${escapeHtml(visit?.appliance_type || "")}</div>`;
      dynamicOpen.forEach((o, i) => {
        html += `
          <button type="button" class="reply-btn" data-msg="${escapeHtml(o.message)}" ${disabledAttr}>
            <span>
              <span class="reply-btn-label">${escapeHtml(o.label)}</span>
              <span class="reply-btn-sub">${escapeHtml(o.message)}</span>
            </span>
            <span class="badge badge-emerald">open</span>
          </button>`;
      });
    }

    for (const [groupName, items] of groups.entries()) {
      html += `<div class="reply-group-title">${escapeHtml(groupName)}</div>`;
      items.forEach((item) => {
        html += `
          <button type="button" class="reply-btn" data-msg="${escapeHtml(item.message)}" ${disabledAttr}>
            <span>
              <span class="reply-btn-label">${escapeHtml(item.label)}</span>
              <span class="reply-btn-sub">${escapeHtml(item.message)}</span>
            </span>
            <span class="badge ${toneToBadge(item.tag_tone)}">${escapeHtml(item.tag)}</span>
          </button>`;
      });
    }

    html += `</div>
      <div class="custom-reply">
        <div class="custom-reply-row">
          <input type="text" id="customReplyInput" placeholder="Optional: type EN / Hindi / Hinglish reply…" value="${escapeHtml(ui.lastCustomMessage)}" />
          <button type="button" class="btn btn-sm btn-primary" id="btnSendCustom" ${disabledAttr}>Send</button>
        </div>
        <label class="inject-toggle">
          <input type="checkbox" id="chkInjectFail" ${ui.injectFailure ? "checked" : ""} />
          <span>Simulate 504 LLM timeout at <code>detail_agent</code></span>
        </label>
      </div>`;
    wrap.innerHTML = html;

    wrap.querySelectorAll(".reply-btn").forEach((btn) => {
      btn.addEventListener("click", () => handleReply(btn.dataset.msg));
    });
    const inp = $("customReplyInput");
    inp.addEventListener("input", () => { ui.lastCustomMessage = inp.value; });
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") handleReply(inp.value);
    });
    $("btnSendCustom").addEventListener("click", () => handleReply(inp.value));
    $("chkInjectFail").addEventListener("change", (e) => { ui.injectFailure = e.target.checked; });
    return;
  }

  if (ui.phonePhase === "needs_details") {
    const missing = ui.pendingCall?.expected_fields || [];
    const altSlots = ui.pendingCall?.alternative_slots || [];
    const landmarks = ui.state.quick_landmarks || [];
    const probs = (ui.state.quick_problems_by_appliance || {})[visit?.appliance_type] || [];

    const labelMap = {
      appliance_problem: "problem",
      address_landmark: "address landmark",
      preferred_slot: "time slot",
    };
    const missingReadable = missing.map((m) => labelMap[m] || m).join(", ");
    let html = `<div class="step-banner" style="background:#fffbeb;border-color:#fde68a;color:#92400e;">Follow-up · Share missing: <strong>${escapeHtml(missingReadable)}</strong></div><div class="reply-scroll">`;

    if (missing.includes("appliance_problem") && probs.length) {
      html += `<div class="reply-group-title">${escapeHtml(visit?.appliance_type || "")} Problem</div>`;
      probs.forEach((p) => {
        html += `<button type="button" class="reply-btn" data-msg="${escapeHtml(p.message)}" ${disabledAttr}><span><span class="reply-btn-label">${escapeHtml(p.label)}</span></span><span class="badge badge-blue">problem</span></button>`;
      });
    }

    if (missing.includes("address_landmark")) {
      html += `<div class="reply-group-title">Nearby Address Landmark</div>`;
      landmarks.forEach((lm) => {
        html += `<button type="button" class="reply-btn" data-msg="${escapeHtml(lm.message)}" ${disabledAttr}><span><span class="reply-btn-label">${escapeHtml(lm.label)}</span><span class="reply-btn-sub">${escapeHtml(lm.message)}</span></span><span class="badge badge-blue">landmark</span></button>`;
      });
    }

    if (missing.includes("preferred_slot")) {
      html += `<div class="reply-group-title">Live Open Time Slots (${escapeHtml(visit?.appliance_type || "")})</div>`;
      altSlots.forEach((s) => {
        const isCurrent = s.time_slot === visit?.scheduled_slot;
        const msg = isCurrent ? `Same slot works — ${s.time_slot}` : `Please book ${s.time_slot}`;
        html += `<button type="button" class="reply-btn alt-slot" data-msg="${escapeHtml(msg)}" ${disabledAttr}><span><span class="reply-btn-label">${isCurrent ? "Keep " : "Book "}${escapeHtml(s.time_slot)} (${escapeHtml(s.technician_name)})</span></span><span class="badge badge-emerald">${isCurrent ? "current" : "open"}</span></button>`;
      });
      html += `<button type="button" class="reply-btn" data-msg="Please book 11 to 1 PM" ${disabledAttr}><span><span class="reply-btn-label">Try 11:00–13:00 (test full slot)</span></span><span class="badge badge-amber">Case 5</span></button>`;
      html += `<button type="button" class="reply-btn" data-msg="Come sometime after lunch, maybe" ${disabledAttr}><span><span class="reply-btn-label">Sometime after lunch, maybe</span></span><span class="badge badge-amber">Case 4</span></button>`;
    }

    html += `<div class="reply-group-title">Or Override / Change Mind</div>
      <button type="button" class="reply-btn" data-msg="Actually, I will not be home tomorrow." ${disabledAttr}><span><span class="reply-btn-label">Actually, I will not be home</span></span><span class="badge badge-amber">cancel</span></button>
      <button type="button" class="reply-btn" data-msg="Do not call me again." ${disabledAttr}><span><span class="reply-btn-label">Do not call me again</span></span><span class="badge badge-slate">DND</span></button>
    </div>
      <div class="custom-reply">
        <div class="custom-reply-row">
          <input type="text" id="customReplyInput" placeholder="Type ${escapeHtml(missingReadable)} in EN / Hindi / Hinglish…" />
          <button type="button" class="btn btn-sm btn-primary" id="btnSendCustom" ${disabledAttr}>Send</button>
        </div>
      </div>`;
    wrap.innerHTML = html;

    wrap.querySelectorAll(".reply-btn").forEach((btn) => {
      btn.addEventListener("click", () => handleReply(btn.dataset.msg));
    });
    const inp = $("customReplyInput");
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") handleReply(inp.value);
    });
    $("btnSendCustom").addEventListener("click", () => handleReply(inp.value));
    return;
  }

  if (ui.phonePhase === "offering_alternatives") {
    const altSlots = ui.pendingCall?.alternative_slots || [];
    let html = `<div class="step-banner" style="background:#fffbeb;border-color:#fde68a;color:#92400e;">Pick an open alternative timing below to finish booking:</div><div class="reply-scroll">`;
    altSlots.forEach((s) => {
      const msg = `Okay, please book ${s.time_slot}`;
      html += `
        <button type="button" class="reply-btn alt-slot" data-msg="${escapeHtml(msg)}" ${disabledAttr}>
          <span>
            <span class="reply-btn-label">Book ${escapeHtml(s.time_slot)} (${escapeHtml(s.technician_name)})</span>
            <span class="reply-btn-sub">Click to confirm this open slot &amp; complete booking</span>
          </span>
          <span class="badge badge-emerald">open</span>
        </button>`;
    });
    html += `</div>
      <div class="after-actions" style="margin-top:8px;">
        <button type="button" class="btn btn-outline" id="btnLeaveHandoff" ${disabledAttr}>Leave with Coordinator</button>
        <button type="button" class="btn btn-ghost" id="btnCancelVisitAlt" ${disabledAttr}>Cancel Visit</button>
      </div>`;
    wrap.innerHTML = html;

    wrap.querySelectorAll("[data-msg]").forEach((btn) => {
      btn.addEventListener("click", () => handleReply(btn.dataset.msg));
    });
    $("btnLeaveHandoff").addEventListener("click", async () => {
      await fetch("/api/call/cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      ui.pendingCall = null;
      ui.phonePhase = "completed";
      if (ui.selectedRecord) {
        applyStepsToDag(ui.selectedRecord.node_steps || [], { completed: true });
      }
      renderAll();
      showToast("Left open with human coordinator (handoff ticket remains active).", "info");
    });
    $("btnCancelVisitAlt").addEventListener("click", () => handleDtmf(true, "2"));
    return;
  }

  // completed
  wrap.innerHTML = `
    <div class="after-actions">
      <button class="btn btn-primary" id="btnCallAgain" ${disabledAttr}>Call Same Visit Again</button>
      <button class="btn btn-outline" id="btnNextVisit" ${disabledAttr}>Next Visit &rarr;</button>
    </div>
  `;
  $("btnCallAgain").addEventListener("click", handleReceiveCall);
  $("btnNextVisit").addEventListener("click", () => {
    const visits = ui.state.visits;
    const idx = visits.findIndex((v) => v.visit_id === ui.selectedVisitId);
    ui.selectedVisitId = visits[(idx + 1) % visits.length].visit_id;
    ui.phonePhase = "idle";
    ui.phoneMessages = [];
    ui.liveSteps = [];
    resetDag();
    renderAll();
  });
}

function renderPresets() {
  const grid = $("presetsGrid");
  if (!grid || !ui.state) return;
  const dis = ui.busy ? "disabled" : "";
  grid.innerHTML = ui.state.presets
    .map((tc) => `
      <button type="button" class="preset-btn" data-case="${tc.case_number}" ${dis}>
        <span class="preset-num">Case ${tc.case_number} · ${escapeHtml(tc.visit_id)}</span>
        <span class="preset-title">${escapeHtml(tc.title)}</span>
        <span class="preset-desc">${escapeHtml(tc.summary)}</span>
      </button>
    `)
    .join("");
  grid.querySelectorAll("[data-case]").forEach((btn) => {
    btn.addEventListener("click", () => handleRunPreset(Number(btn.dataset.case)));
  });
}

function renderLiveTraceFromSteps(steps, errorInfo) {
  const container = $("traceContent");
  if (!steps.length && !errorInfo) return;
  const parts = [];
  if (errorInfo) {
    parts.push(`
      <div class="decision-banner tone-red">
        <div class="decision-banner-top">
          <h4>Node Failure: ${escapeHtml(errorInfo.node)} (${escapeHtml(errorInfo.type)})</h4>
          <span class="badge badge-red">ERROR</span>
        </div>
        <p class="decision-reason">${escapeHtml(errorInfo.message)}</p>
      </div>`);
  }
  parts.push(`<div class="info-card full"><div class="info-card-head"><strong>Live Node Execution Feed</strong><span class="badge badge-blue">Streaming</span></div><div class="step-feed">`);
  steps.forEach((s) => {
    const sum = s.summary || {};
    parts.push(`
      <div class="step-item">
        <div class="step-item-left">
          <span class="badge badge-blue">${escapeHtml(s.node)}</span>
          <strong>${escapeHtml(sum.event || "updated")}</strong>
          ${sum.route_next ? `<span class="badge badge-slate">&rarr; ${escapeHtml(sum.route_next)}</span>` : ""}
        </div>
        <span class="step-item-meta">${escapeHtml(s.duration_ms)} ms</span>
      </div>`);
  });
  parts.push(`</div></div>`);
  container.innerHTML = parts.join("");
}

function renderTrace() {
  if (ui.selectedRecord) {
    renderTraceRecord(ui.selectedRecord);
    return;
  }
  if (ui.liveSteps.length) {
    renderLiveTraceFromSteps(ui.liveSteps, null);
    return;
  }
  $("traceContent").innerHTML = `
    <div class="empty-panel">
      Start a call on the left or click one of the <strong>8 Test Cases</strong> to watch the real LangGraph nodes fire live here — complete with <code>ExtractedDetails</code> JSON, RAG similarity scores, slot booking decisions, and handoff tickets.
    </div>`;
}

function renderTraceRecord(rec) {
  const container = $("traceContent");
  const dec = rec.decision_result || {};
  const calling = rec.calling_result || {};
  const ext = rec.extracted_details;
  const rag = rec.rag_result;
  const ticket = rec.handoff_ticket;

  const tone = rec.error || rec.decision_status === "escalated_urgent"
    ? "tone-red"
    : rec.decision_status === "confirmed"
      ? "tone-emerald"
      : rec.decision_status === "dnd_opt_out"
        ? "tone-slate"
        : "tone-amber";

  const alts = (dec.alternative_slots || []).map((a) => `${a.time_slot} (${a.technician_name})`).join(", ");

  let html = `
    <div class="decision-banner ${tone}">
      <div class="decision-banner-top">
        <h4>${escapeHtml(rec.visit_id)} · ${escapeHtml(rec.customer_name)} &rarr; <code>${escapeHtml(rec.decision_status)}</code></h4>
        <div>
          <span class="badge ${statusBadgeClass(rec.call_outcome)}">outcome: ${escapeHtml(rec.call_outcome)}</span>
          ${rec.human_handoff ? `<span class="badge ${statusBadgeClass(rec.handoff_priority)}">Handoff: ${escapeHtml(rec.handoff_priority || "Yes")}</span>` : `<span class="badge badge-emerald">Automated</span>`}
          ${rec.slot_freed ? `<span class="badge badge-purple">Slot Freed</span>` : ""}
        </div>
      </div>
      <p class="decision-reason"><strong>1-line reason:</strong> ${escapeHtml(rec.decision_reason || "—")}</p>
      ${alts ? `<p class="decision-reason" style="margin-top:4px;"><strong>Alternatives offered:</strong> ${escapeHtml(alts)}</p>` : ""}
    </div>

    <div class="trace-grid">
      <div class="info-card">
        <div class="info-card-head"><strong>1. Calling Agent (Task 1)</strong><span class="badge ${statusBadgeClass(calling.call_outcome)}">${escapeHtml(calling.call_outcome || "—")}</span></div>
        <div class="kv-grid">
          <div class="kv-row"><span class="kv-k">Answered</span><span class="kv-v">${calling.answered ? "Yes" : "No"}</span></div>
          <div class="kv-row"><span class="kv-k">DTMF Input</span><span class="kv-v">${escapeHtml(calling.raw_dtmf_input ?? "—")}</span></div>
          <div class="kv-row"><span class="kv-k">Retry Flag</span><span class="kv-v">${calling.retry_required ? "Yes" : "No"}</span></div>
          <div class="kv-row"><span class="kv-k">Free Slot</span><span class="kv-v">${calling.free_slot ? "Yes" : "No"}</span></div>
        </div>
      </div>

      <div class="info-card">
        <div class="info-card-head"><strong>3. Decision Agent (Task 3)</strong><span class="badge ${statusBadgeClass(dec.decision_status)}">${escapeHtml(dec.decision_status || (rec.error ? "error" : "—"))}</span></div>
        <div class="kv-grid">
          <div class="kv-row"><span class="kv-k">Technician</span><span class="kv-v">${escapeHtml(dec.assigned_technician_id || "—")}</span></div>
          <div class="kv-row"><span class="kv-k">Assigned Slot</span><span class="kv-v">${escapeHtml(dec.assigned_slot || "—")}</span></div>
          <div class="kv-row"><span class="kv-k">Category</span><span class="kv-v">${escapeHtml(dec.handoff_category || "—")}</span></div>
          <div class="kv-row"><span class="kv-k">Call ID</span><span class="kv-v" style="font-size:10.5px;">${escapeHtml(rec.call_id)}</span></div>
        </div>
      </div>
  `;

  if (ext) {
    html += `
      <div class="info-card full">
        <div class="info-card-head">
          <strong>2. Detail Agent — Extracted JSON (Task 2)</strong>
          <div>
            <span class="badge badge-blue">lang: ${escapeHtml(ext.language)}</span>
            <span class="badge badge-slate">conf: ${escapeHtml(ext.confidence)}</span>
            ${ext.safety_hazard ? `<span class="badge badge-red">SAFETY HAZARD</span>` : ""}
            ${ext.do_not_call ? `<span class="badge badge-red">DND</span>` : ""}
            ${ext.slot_ambiguous ? `<span class="badge badge-amber">Ambiguous Slot</span>` : ""}
          </div>
        </div>
        <pre class="json-block">${escapeHtml(JSON.stringify(ext, null, 2))}</pre>
      </div>`;
  }

  if (rag) {
    html += `
      <div class="info-card full">
        <div class="info-card-head">
          <strong>2b. RAG Knowledge Lookup</strong>
          <div>
            <span class="badge ${rag.answered ? "badge-emerald" : "badge-amber"}">${rag.answered ? "GROUNDED ANSWER" : "ABSTAINED → HUMAN"}</span>
            <span class="badge badge-slate">score: ${escapeHtml(rag.top_score)} / min ${escapeHtml(ui.state.config.rag_min_score)}</span>
          </div>
        </div>
        <div class="kv-grid" style="grid-template-columns: 1fr;">
          <div class="kv-row"><span class="kv-k">Question</span><span class="kv-v">${escapeHtml(rag.question)}</span></div>
          <div class="kv-row"><span class="kv-k">Answer</span><span class="kv-v">${escapeHtml(rag.answer)}</span></div>
          <div class="kv-row"><span class="kv-k">Sources</span><span class="kv-v">${escapeHtml((rag.sources || []).join(" · ") || "None")}</span></div>
        </div>
      </div>`;
  }

  if (ticket) {
    html += `
      <div class="info-card full" style="border-color:${ticket.priority === "P0_URGENT" ? "#f87171" : "#fcd34d"};background:${ticket.priority === "P0_URGENT" ? "#fef2f2" : "#fffbeb"};">
        <div class="info-card-head">
          <strong>4. Human Handoff Ticket: <code>${escapeHtml(ticket.ticket_id)}</code></strong>
          <span class="badge ${statusBadgeClass(ticket.priority)}">${escapeHtml(ticket.priority)} · ${escapeHtml(ticket.category)}</span>
        </div>
        <div class="kv-grid" style="grid-template-columns:1fr;">
          <div class="kv-row"><span class="kv-k">Summary</span><span class="kv-v">${escapeHtml(ticket.summary)}</span></div>
          <div class="kv-row"><span class="kv-k">Recommended Action</span><span class="kv-v">${escapeHtml(ticket.recommended_action)}</span></div>
        </div>
      </div>`;
  }

  html += `
      <div class="info-card full">
        <div class="info-card-head"><strong>Node-by-Node Execution Trace</strong><span class="badge badge-slate">${(rec.node_steps || []).length} nodes</span></div>
        <div class="step-feed">
          ${(rec.node_steps || []).map((s) => `
            <div class="step-item">
              <div class="step-item-left">
                <span class="badge badge-blue">${escapeHtml(s.node)}</span>
                <strong>${escapeHtml(s.summary?.event || "update")}</strong>
                ${s.summary?.route_next ? `<span class="badge badge-slate">&rarr; ${escapeHtml(s.summary.route_next)}</span>` : ""}
              </div>
              <span class="step-item-meta">${escapeHtml(s.duration_ms)} ms</span>
            </div>
          `).join("")}
        </div>
      </div>
    </div>`;

  container.innerHTML = html;
}

function renderScheduleTab() {
  const { technicians, slot_matrix, waiting_list, final_schedule } = ui.state;
  const headerCols = technicians
    .map((t) => `<th>${escapeHtml(t.technician_id)} · ${escapeHtml(t.name)}<br/><span style="font-weight:500;font-size:10px;color:#64748b;">${escapeHtml(t.skills.join(", "))}</span></th>`)
    .join("");

  const matrixRows = slot_matrix
    .map((row) => {
      const capBadge = row.is_full
        ? `<span class="slot-full-tag">${row.occupied}/${row.capacity} FULL</span>`
        : `<span class="slot-open-tag">${row.occupied}/${row.capacity} Open</span>`;
      const tds = row.cells
        .map((c) => {
          if (c.state === "free") {
            return `<td><div class="matrix-cell mc-free"><strong>Available</strong><span>${escapeHtml(c.reason)}</span></div></td>`;
          }
          return `<td><div class="matrix-cell mc-${escapeHtml(c.state)}" title="${escapeHtml(c.reason)}"><strong>${escapeHtml(c.ref)} · ${escapeHtml(c.customer_name)}</strong><span>${escapeHtml(c.appliance_type)} · ${escapeHtml(c.state)}</span></div></td>`;
        })
        .join("");
      return `<tr><td><strong>${escapeHtml(row.time_slot)}</strong><br/>${capBadge}</td>${tds}</tr>`;
    })
    .join("");

  $("slotMatrixWrap").innerHTML = `<div class="table-scroll"><table class="data-table"><thead><tr><th>Time Slot</th>${headerCols}</tr></thead><tbody>${matrixRows}</tbody></table></div>`;

  const wlRows = waiting_list
    .map((w) => `
      <tr>
        <td><strong>${escapeHtml(w.waitlist_id)}</strong> (P${escapeHtml(w.priority)})</td>
        <td>${escapeHtml(w.customer_name)}</td>
        <td>${escapeHtml(w.appliance_type)}</td>
        <td>${escapeHtml(w.preferred_slot)}${w.flexible_slots?.length ? `<br/><span style="color:#64748b;font-size:10px;">flex: ${escapeHtml(w.flexible_slots.join(", "))}</span>` : ""}</td>
        <td><span class="badge ${statusBadgeClass(w.status)}">${escapeHtml(w.status)}</span></td>
        <td>${w.assigned_tech_id ? `${escapeHtml(w.assigned_tech_id)} / ${escapeHtml(w.assigned_slot)}` : "—"}</td>
        <td>${escapeHtml(w.reason || "Pending waitlist run")}</td>
      </tr>`)
    .join("");
  $("waitlistWrap").innerHTML = `<div class="table-scroll"><table class="data-table"><thead><tr><th>ID</th><th>Customer</th><th>Appliance</th><th>Preferred Slot</th><th>Status</th><th>Assigned</th><th>1-Line Reason</th></tr></thead><tbody>${wlRows}</tbody></table></div>`;

  if (!final_schedule.length) {
    $("finalScheduleWrap").innerHTML = `<div class="empty-panel">No confirmed or waitlist-promoted rows committed yet.</div>`;
  } else {
    const fsRows = final_schedule
      .map((r) => `
        <tr>
          <td><strong>${escapeHtml(r.technician_id)}</strong> (${escapeHtml(r.technician_name)})</td>
          <td><code>${escapeHtml(r.time_slot)}</code></td>
          <td><span class="badge ${statusBadgeClass(r.entry_type)}">${escapeHtml(r.entry_type)}</span></td>
          <td>${escapeHtml(r.booking_ref)}</td>
          <td>${escapeHtml(r.customer_name)}</td>
          <td>${escapeHtml(r.appliance_type)}</td>
          <td>${escapeHtml(r.decision_reason)}</td>
        </tr>`)
      .join("");
    $("finalScheduleWrap").innerHTML = `<div class="table-scroll"><table class="data-table"><thead><tr><th>Technician</th><th>Slot</th><th>Type</th><th>Ref</th><th>Customer</th><th>Appliance</th><th>Reason</th></tr></thead><tbody>${fsRows}</tbody></table></div>`;
  }
}

function renderHandoffsTab() {
  const list = ui.state.human_handoffs || [];
  if (!list.length) {
    $("handoffsWrap").innerHTML = `<div class="empty-panel">No human handoff tickets yet. Try Case 1, 2, 3, 4, 5, 6, 7, or 8!</div>`;
    return;
  }
  const rows = list
    .map((h) => `
      <tr class="clickable" data-callid="${escapeHtml(h.call_id)}">
        <td><span class="badge ${statusBadgeClass(h.handoff_priority)}">${escapeHtml(h.handoff_priority || "—")}</span></td>
        <td><strong>${escapeHtml(h.visit_id)}</strong><br/><span style="font-size:10px;color:#64748b;">${escapeHtml(h.call_id)}</span></td>
        <td><code>${escapeHtml(h.handoff_category || "—")}</code></td>
        <td><span class="badge ${statusBadgeClass(h.decision_status)}">${escapeHtml(h.decision_status)}</span></td>
        <td>${escapeHtml(h.decision_reason)}</td>
      </tr>`)
    .join("");
  $("handoffsWrap").innerHTML = `<div class="table-scroll"><table class="data-table"><thead><tr><th>Priority</th><th>Visit / Call</th><th>Category</th><th>Decision</th><th>Reason</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  $("handoffsWrap").querySelectorAll("tr.clickable").forEach((tr) => {
    tr.addEventListener("click", () => selectHistoryByCallId(tr.dataset.callid));
  });
}

function renderDbTab() {
  const rows = ui.state.visits
    .map((v) => `
      <tr class="clickable" data-vid="${escapeHtml(v.visit_id)}">
        <td><strong>${escapeHtml(v.visit_id)}</strong></td>
        <td>${escapeHtml(v.customer_name)}</td>
        <td>${escapeHtml(v.appliance_type)}</td>
        <td><code>${escapeHtml(v.scheduled_slot)}</code></td>
        <td>${escapeHtml(v.assigned_technician_id || "—")}</td>
        <td><span class="badge ${statusBadgeClass(v.status)}">${escapeHtml(v.status)}</span></td>
        <td>${v.do_not_call ? `<span class="badge badge-red">true</span>` : `<span class="badge badge-slate">false</span>`}</td>
        <td>${escapeHtml(v.issue_summary || v.notes || "—")}</td>
      </tr>`)
    .join("");
  $("visitsTableWrap").innerHTML = `<div class="table-scroll"><table class="data-table"><thead><tr><th>Visit</th><th>Customer</th><th>Appliance</th><th>Slot</th><th>Tech</th><th>Status</th><th>DND</th><th>Issue / Notes</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  $("visitsTableWrap").querySelectorAll("tr.clickable").forEach((tr) => {
    tr.addEventListener("click", () => {
      ui.selectedVisitId = tr.dataset.vid;
      ui.phonePhase = "idle";
      ui.phoneMessages = [];
      renderVisitPicker();
      renderPhoneHeader();
      renderPhoneTranscript();
      renderPhoneControls();
    });
  });

  const mongoObj = ui.selectedRecord?.mongo_docs || null;
  $("mongoDocsBlock").textContent = mongoObj
    ? JSON.stringify(mongoObj, null, 2)
    : JSON.stringify({ note: "Run any call to inspect its MongoDB transcript, extracted_json, and agent_decision_logs documents." }, null, 2);
}

function renderHistoryTab() {
  const list = ui.state.history || [];
  if (!list.length) {
    $("historyWrap").innerHTML = `<div class="empty-panel">No calls run in this session yet.</div>`;
    return;
  }
  const rows = list
    .map((h) => `
      <tr class="clickable" data-callid="${escapeHtml(h.call_id)}">
        <td><strong>${escapeHtml(h.visit_id)}</strong></td>
        <td>${escapeHtml(h.customer_name)}</td>
        <td><code>${escapeHtml(h.answered ? (h.dtmf_input ?? "verbal") : "no_answer")}</code></td>
        <td><span class="badge ${statusBadgeClass(h.decision_status)}">${escapeHtml(h.decision_status)}</span></td>
        <td>${h.human_handoff ? `<span class="badge ${statusBadgeClass(h.handoff_priority)}">${escapeHtml(h.handoff_priority || "Yes")}</span>` : `<span class="badge badge-emerald">No</span>`}</td>
        <td>${escapeHtml(h.decision_reason || "—")}</td>
      </tr>`)
    .join("");
  $("historyWrap").innerHTML = `<div class="table-scroll"><table class="data-table"><thead><tr><th>Visit</th><th>Customer</th><th>Input</th><th>Decision</th><th>Handoff</th><th>1-Line Reason</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  $("historyWrap").querySelectorAll("tr.clickable").forEach((tr) => {
    tr.addEventListener("click", () => selectHistoryByCallId(tr.dataset.callid));
  });
}

function selectHistoryByCallId(callId) {
  const found = (ui.state.history || []).find((h) => h.call_id === callId);
  if (!found) return;
  ui.selectedVisitId = found.visit_id;
  finishCompletedRecord(found);
  switchTab("trace");
}

function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tabName));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${tabName}`));
}

// ---------------- EVENT WIRING ----------------
function bindEvents() {
  $("visitSelect").addEventListener("change", (e) => {
    ui.selectedVisitId = e.target.value;
    if (ui.phonePhase !== "idle") {
      ui.phonePhase = "idle";
      ui.pendingCall = null;
      ui.phoneMessages = [];
      ui.liveSteps = [];
      resetDag();
    }
    renderVisitPicker();
    renderPhoneHeader();
    renderPhoneTranscript();
    renderPhoneControls();
  });

  $("btnHangup").addEventListener("click", handleCancelPending);
  $("btnRunBatch").addEventListener("click", handleRunBatch);
  $("btnWaitlist").addEventListener("click", handleFillWaitlist);
  $("btnWaitlistInner").addEventListener("click", handleFillWaitlist);
  $("btnReset").addEventListener("click", handleReset);

  $("btnCopyMongo").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("mongoDocsBlock").textContent);
      showToast("MongoDB JSON copied to clipboard.", "success");
    } catch {
      showToast("Clipboard unavailable in this browser context.", "error");
    }
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll(".dag-node[data-node]").forEach((node) => {
    node.addEventListener("click", () => {
      const id = node.dataset.node;
      const desc = ui.state?.node_descriptions?.[id];
      const step = ui.liveSteps.find((s) => s.node === id);
      if (step) {
        $("nodeTooltipTxt").textContent = `${id}: ${step.summary?.event || "done"} — ${desc || ""}`;
        switchTab("trace");
      } else if (desc) {
        $("nodeTooltipTxt").textContent = `${id}: ${desc}`;
      }
    });
  });
}

// ---------------- INIT ----------------
(async function init() {
  bindEvents();
  try {
    await fetchState();
  } catch (err) {
    showToast(`Failed to connect to UI backend: ${err.message}`, "error");
  }
})();
