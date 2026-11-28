"use strict";

const $ = (id) => document.getElementById(id);
const state = { token: "", connected: false, capabilities: {}, documents: [], selected: null, extraction: null, matching: null, selectionVersion: 0, sessionVersion: 0, tab: "overview", uploading: false, chatting: false };
const statusLabels = { awaiting_extraction: "Awaiting extraction", extracted: "Extracted", matched: "Evidence matched" };
const assistantIntroduction = $("chat-messages").firstElementChild.cloneNode(true);

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function showNotice(message = "") {
  $("notice").textContent = message;
  $("notice").hidden = !message;
}

function friendlyError(error) {
  return error.message || "Something went wrong. Please try again.";
}

async function request(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), path.endsWith("/chat") ? 100000 : 45000);
  const headers = new Headers(options.headers || {});
  if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
  try {
    const response = await fetch(`/api/v1${path}`, { ...options, headers, signal: controller.signal, cache: "no-store" });
    if (!response.ok) {
      let message = response.status === 401 || response.status === 403 ? "Connect with a valid workspace API token." : `The request failed (${response.status}).`;
      try {
        const payload = await response.json();
        if (typeof payload.detail === "string") message = payload.detail;
        else if (Array.isArray(payload.detail)) message = payload.detail.map((item) => item.msg || "Invalid input").join("; ");
      } catch {}
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    if (response.status === 204) return null;
    if (options.asBlob) return response.blob();
    return response.json();
  } catch (error) {
    if (error.name === "AbortError") throw new Error("The request timed out. Refresh to check whether it completed before trying again.");
    if (error instanceof TypeError) throw new Error("Cannot reach the workspace. Check that the API is running and try again.");
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

function setConnection(connected, label) {
  state.connected = connected;
  $("connection-label").textContent = label;
  $("connection-dot").classList.toggle("connected", connected);
  $("collect-status").textContent = connected ? "Ready for documents" : "Connect to begin";
  $("refresh-button").disabled = !connected;
  $("file-input").disabled = !connected || state.uploading;
  $("welcome-upload").disabled = !connected || state.uploading;
  updateChatAvailability();
}

function claudeConfigured() {
  return typeof state.capabilities.claude === "boolean" ? state.capabilities.claude : state.capabilities.bedrock === true;
}

function updateChatAvailability() {
  const configured = state.connected && claudeConfigured();
  const provider = state.capabilities.llm_provider || (state.capabilities.bedrock === true ? "bedrock" : null);
  const providerName = provider === "gateway" ? "Hackathon gateway" : provider === "bedrock" ? "Amazon Bedrock" : "Model provider";
  $("agent-status").textContent = !state.connected ? "Not connected" : configured ? `${providerName} configured` : "Awaiting configuration";
  $("model-provider").textContent = provider === "gateway" || provider === "bedrock" ? `Claude via ${providerName}` : "Claude document assistant";
  $("chat-availability").textContent = !state.connected ? "Connect to the workspace to use Mo." : configured ? "Model access is checked when you send a message." : "Claude is awaiting model configuration.";
  $("chat-input").disabled = !configured || state.chatting;
  $("send-button").disabled = !configured || state.chatting;
  $("chat-context").textContent = state.selected ? state.extraction ? state.selected.filename : `${state.selected.filename} · No extracted context yet` : "No document selected";
}

function clearWorkspace() {
  state.documents = [];
  state.selected = null;
  state.extraction = null;
  state.matching = null;
  state.capabilities = {};
  state.selectionVersion += 1;
  $("chat-messages").replaceChildren(assistantIntroduction.cloneNode(true));
  $("chat-input").value = "";
  $("document-title").textContent = "";
  $("document-meta").textContent = "";
  for (const name of ["overview", "extraction", "matching"]) $(`panel-${name}`).replaceChildren();
  $("file-input").value = "";
  $("upload-status").textContent = "";
  $("extract-status").textContent = "Awaiting integration";
  $("match-status").textContent = "Awaiting integration";
  renderDocuments();
  renderSelected();
}

async function connect() {
  const version = ++state.sessionVersion;
  clearWorkspace();
  setConnection(false, "Connecting");
  showNotice();
  try {
    const [capabilities, payload] = await Promise.all([request("/capabilities"), request("/documents")]);
    if (version !== state.sessionVersion) return;
    state.capabilities = capabilities;
    state.documents = payload.documents;
    setConnection(true, "Connected");
    $("extract-status").textContent = capabilities.extraction ? "Connected" : "Awaiting integration";
    $("match-status").textContent = capabilities.matching ? "Connected" : "Awaiting integration";
    renderDocuments();
    if (state.documents.length) await selectDocument(state.documents[0].id);
  } catch (error) {
    if (version !== state.sessionVersion) return;
    setConnection(false, "Connect workspace");
    showNotice(friendlyError(error));
    renderDocuments();
  }
}

function renderDocuments() {
  const list = $("document-list");
  list.replaceChildren();
  $("document-count").textContent = state.documents.length;
  if (!state.documents.length) {
    list.append(node("p", "empty-list", state.connected ? "No documents yet. Add a PDF to start building the patient story." : "Connect to view your documents."));
    return;
  }
  for (const document of state.documents) {
    const button = node("button", `document-card${state.selected?.id === document.id ? " selected" : ""}`);
    button.type = "button";
    button.setAttribute("aria-pressed", String(state.selected?.id === document.id));
    button.title = document.filename;
    button.append(node("span", "file-icon", "PDF"));
    const content = node("span", "document-card-content");
    content.append(node("strong", "", document.filename), node("small", "", statusLabels[document.status] || document.status));
    button.append(content);
    button.addEventListener("click", () => selectDocument(document.id));
    list.append(button);
  }
}

async function optionalResult(path) {
  try {
    return await request(path);
  } catch (error) {
    if (error.status === 404) return null;
    throw error;
  }
}

async function selectDocument(id) {
  const version = ++state.selectionVersion;
  const session = state.sessionVersion;
  state.selected = state.documents.find((document) => document.id === id) || null;
  state.extraction = null;
  state.matching = null;
  renderDocuments();
  renderSelected(true);
  showNotice();
  try {
    const [document, extraction, matching] = await Promise.all([request(`/documents/${encodeURIComponent(id)}`), optionalResult(`/documents/${encodeURIComponent(id)}/extraction`), optionalResult(`/documents/${encodeURIComponent(id)}/matching`)]);
    if (version !== state.selectionVersion || session !== state.sessionVersion) return;
    state.selected = document;
    state.extraction = extraction;
    state.matching = matching;
    state.documents = state.documents.map((entry) => entry.id === id ? document : entry);
    renderDocuments();
    renderSelected();
  } catch (error) {
    if (version !== state.selectionVersion || session !== state.sessionVersion) return;
    showNotice(friendlyError(error));
    renderSelected(false, "Results could not be loaded. Refresh to try again.");
  }
}

function formatSize(bytes) {
  return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function card(title, description, status, statusClass = "") {
  const element = node("section", "result-card");
  if (status) element.append(node("span", `status-tag ${statusClass}`, status));
  element.append(node("h3", "", title));
  if (description) element.append(node("p", "", description));
  return element;
}

function renderSelected(loading = false, errorMessage = "") {
  $("welcome-panel").hidden = !!state.selected;
  $("document-panel").hidden = !state.selected;
  updateChatAvailability();
  if (!state.selected) return;
  const document = state.selected;
  $("document-title").textContent = document.filename;
  const date = new Date(document.created_at);
  $("document-meta").textContent = `${formatSize(document.size_bytes)} · Added ${Number.isNaN(date.getTime()) ? "recently" : date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`;
  for (const name of ["overview", "extraction", "matching"]) $( `panel-${name}`).replaceChildren();
  if (loading || errorMessage) {
    for (const name of ["overview", "extraction", "matching"]) $(`panel-${name}`).append(card(loading ? "Loading document…" : "Unable to load results", errorMessage || "Retrieving saved results from your workspace."));
    return;
  }
  const overview = $("panel-overview");
  const metrics = node("div", "metric-grid");
  for (const [value, label] of [[document.page_count ?? "—", "Pages"], [state.extraction?.observations?.length ?? "—", "Observations"], [state.matching?.recommendations?.length ?? "—", "Recommendations"]]) {
    const metric = node("div", "metric");
    metric.append(node("strong", "", value), node("span", "", label));
    metrics.append(metric);
  }
  overview.append(metrics);
  overview.append(card("Document received", "The original PDF is stored and ready for your extraction workflow.", "Upload complete", "success"));
  overview.append(card(state.extraction ? "Extraction available" : "Next: extract the patient story", state.extraction ? "Extracted pages and observations are available in the Extracted data tab. Each observation retains its source page and quote." : "This document is waiting for the extraction integration. No clinical information has been inferred. Refresh after your team submits results.", state.extraction ? "Results received" : "Awaiting extraction", state.extraction ? "success" : "pending"));
  if (document.error) overview.append(card("Processing notice", document.error, "Needs attention", "pending"));
  renderExtraction();
  renderMatching();
}

function renderExtraction() {
  const panel = $("panel-extraction");
  const extraction = state.extraction;
  if (!extraction) {
    panel.append(card("The details will appear here", "When extraction is connected, this view will show the document’s text and structured observations, with source references.", "Awaiting extraction", "pending"));
    return;
  }
  if (extraction.warnings?.length) {
    const warnings = card("Extraction notes", "Review these notes before using the extracted information.", "Review needed", "pending");
    for (const warning of extraction.warnings) warnings.append(node("p", "", warning));
    panel.append(warnings);
  }
  const observations = card("Structured observations", extraction.observations.length ? "Values as supplied by the extraction workflow." : "No structured observations were included in this extraction.");
  for (const item of extraction.observations) {
    const row = node("div", "observation-row");
    const heading = node("div", "observation-heading");
    heading.append(node("strong", "", item.name), node("span", "", `${item.value}${item.unit ? ` ${item.unit}` : ""}`));
    row.append(heading, node("blockquote", "source-quote", `Page ${item.source_page} · “${item.source_quote}”`));
    observations.append(row);
  }
  panel.append(observations);
  for (const page of extraction.pages) {
    const detail = node("details", "page-details");
    detail.append(node("summary", "", `Page ${page.page} · Extracted text`), node("pre", "source-text", page.text || "No text was supplied for this page."));
    panel.append(detail);
  }
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

function renderMatching() {
  const panel = $("panel-matching");
  if (!state.matching) {
    panel.append(card("Connect the evidence", "Your team’s guideline matching results will appear here after extraction. Critical recommendations remain pending clinical review.", "Awaiting guideline results", "pending"));
    return;
  }
  if (!state.matching.recommendations.length) {
    panel.append(card("No recommendations supplied", "The matching workflow returned no recommendations. This does not establish that all preventive care is up to date.", "Results received", "success"));
  }
  for (const recommendation of state.matching.recommendations) {
    const result = card(recommendation.title, recommendation.rationale, recommendation.critical ? "Critical · Clinical review pending" : "Non-critical · Informational", recommendation.critical ? "critical" : "success");
    const evidence = node("ul", "evidence-list");
    for (const source of recommendation.evidence) {
      const item = node("li");
      item.append(node("strong", "", source.guideline_id), node("div", "", source.citation));
      const url = source.source_url && safeUrl(source.source_url);
      if (url) {
        const link = node("a", "", "View guideline source ↗");
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        item.append(link);
      }
      evidence.append(item);
    }
    result.append(evidence);
    panel.append(result);
  }
}

function selectTab(name, focus = false) {
  state.tab = name;
  for (const tab of document.querySelectorAll("[data-tab]")) {
    const active = tab.dataset.tab === name;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    $(`panel-${tab.dataset.tab}`).hidden = !active;
    if (active && focus) tab.focus();
  }
}

async function refreshDocuments() {
  const session = state.sessionVersion;
  $("refresh-button").disabled = true;
  showNotice();
  try {
    const payload = await request("/documents");
    if (session !== state.sessionVersion) return;
    state.documents = payload.documents;
    if (state.selected && state.documents.some((item) => item.id === state.selected.id)) await selectDocument(state.selected.id);
    else if (state.documents.length) await selectDocument(state.documents[0].id);
    else {
      state.selected = null;
      state.extraction = null;
      state.matching = null;
      state.selectionVersion += 1;
      renderSelected();
    }
    renderDocuments();
  } catch (error) {
    if (session === state.sessionVersion) showNotice(friendlyError(error));
  } finally {
    $("refresh-button").disabled = !state.connected;
  }
}

async function uploadFile(file) {
  if (!file || state.uploading || !state.connected) return;
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    showNotice("Choose a PDF document to upload.");
    return;
  }
  if (!file.size) {
    showNotice("This file is empty. Choose a PDF with content.");
    return;
  }
  const session = state.sessionVersion;
  state.uploading = true;
  $("drop-zone").classList.add("busy");
  $("file-input").disabled = true;
  $("welcome-upload").disabled = true;
  $("upload-status").textContent = "Uploading document…";
  showNotice();
  const data = new FormData();
  data.append("file", file);
  try {
    const document = await request("/documents", { method: "POST", body: data });
    if (session !== state.sessionVersion) return;
    state.documents.unshift(document);
    $("upload-status").textContent = "Uploaded. Ready for the extraction workflow.";
    selectTab("overview");
    await selectDocument(document.id);
  } catch (error) {
    if (session !== state.sessionVersion) return;
    $("upload-status").textContent = "Upload was not confirmed.";
    showNotice(friendlyError(error));
  } finally {
    state.uploading = false;
    $("drop-zone").classList.remove("busy");
    $("file-input").disabled = !state.connected;
    $("welcome-upload").disabled = !state.connected;
    $("file-input").value = "";
  }
}

async function deleteDocument() {
  const selected = state.selected;
  if (!selected || !window.confirm(`Delete “${selected.filename}” and its saved extraction and matching results?`)) return;
  const session = state.sessionVersion;
  $("delete-button").disabled = true;
  try {
    await request(`/documents/${encodeURIComponent(selected.id)}`, { method: "DELETE" });
    if (session !== state.sessionVersion) return;
    await refreshDocuments();
  } catch (error) {
    if (session === state.sessionVersion) showNotice(friendlyError(error));
  } finally {
    $("delete-button").disabled = false;
  }
}

async function downloadDocument() {
  const selected = state.selected;
  if (!selected) return;
  const session = state.sessionVersion;
  $("download-button").disabled = true;
  try {
    const blob = await request(`/documents/${encodeURIComponent(selected.id)}/file`, { asBlob: true });
    if (session !== state.sessionVersion) return;
    const url = URL.createObjectURL(blob);
    const link = node("a");
    link.href = url;
    link.download = selected.filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    if (session === state.sessionVersion) showNotice(friendlyError(error));
  } finally {
    $("download-button").disabled = false;
  }
}

function addMessage(role, text, label) {
  $("chat-messages").querySelector(".assistant-intro")?.remove();
  const message = node("div", `chat-message ${role}`);
  message.append(node("span", "message-label", label), node("span", "", text));
  $("chat-messages").append(message);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
  return message;
}

async function sendMessage(event) {
  event.preventDefault();
  const message = $("chat-input").value.trim();
  if (!message || state.chatting || !state.connected || !claudeConfigured()) return;
  const session = state.sessionVersion;
  const contextId = state.extraction ? state.selected?.id : null;
  const contextName = contextId ? state.selected.filename : "No document context";
  state.chatting = true;
  updateChatAvailability();
  addMessage("user", message, `YOU · ${contextName}`);
  $("chat-input").value = "";
  const pending = addMessage("pending", "Reading your question…", "MO");
  try {
    const response = await request("/agent/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message, document_id: contextId }) });
    if (session !== state.sessionVersion) return;
    pending.remove();
    addMessage("assistant", response.reply, "MO · CLAUDE");
  } catch (error) {
    if (session !== state.sessionVersion) return;
    pending.remove();
    addMessage("error", friendlyError(error), "MESSAGE NOT COMPLETED");
    $("chat-input").value = message;
  } finally {
    state.chatting = false;
    updateChatAvailability();
    if (session === state.sessionVersion) $("chat-input").focus();
  }
}

$("connection-button").addEventListener("click", () => $("connection-dialog").showModal());
$("close-connection").addEventListener("click", () => $("connection-dialog").close());
$("connection-form").addEventListener("submit", (event) => {
  event.preventDefault();
  state.token = $("api-token").value.trim();
  $("api-token").value = "";
  $("connection-dialog").close();
  connect();
});
$("disconnect-button").addEventListener("click", () => {
  state.sessionVersion += 1;
  state.token = "";
  $("api-token").value = "";
  clearWorkspace();
  setConnection(false, "Connect workspace");
  $("extract-status").textContent = "Awaiting integration";
  $("match-status").textContent = "Awaiting integration";
  $("upload-status").textContent = "";
  showNotice();
  $("connection-dialog").close();
});
$("file-input").addEventListener("change", (event) => uploadFile(event.target.files[0]));
$("welcome-upload").addEventListener("click", () => $("file-input").click());
$("refresh-button").addEventListener("click", refreshDocuments);
$("delete-button").addEventListener("click", deleteDocument);
$("download-button").addEventListener("click", downloadDocument);
$("chat-form").addEventListener("submit", sendMessage);
$("chat-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    $("chat-form").requestSubmit();
  }
});
for (const tab of document.querySelectorAll("[data-tab]")) {
  tab.addEventListener("click", () => selectTab(tab.dataset.tab));
  tab.addEventListener("keydown", (event) => {
    const tabs = ["overview", "extraction", "matching"];
    const index = tabs.indexOf(state.tab);
    if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      const next = event.key === "Home" ? 0 : event.key === "End" ? 2 : (index + (event.key === "ArrowRight" ? 1 : -1) + 3) % 3;
      selectTab(tabs[next], true);
    }
  });
}
for (const name of ["dragenter", "dragover"]) $("drop-zone").addEventListener(name, (event) => {
  event.preventDefault();
  if (state.connected) $("drop-zone").classList.add("drag-over");
});
for (const name of ["dragleave", "drop"]) $("drop-zone").addEventListener(name, (event) => {
  event.preventDefault();
  $("drop-zone").classList.remove("drag-over");
});
$("drop-zone").addEventListener("drop", (event) => {
  if (event.dataTransfer.files.length > 1) {
    showNotice("Add one PDF at a time so each document can be tracked separately.");
    return;
  }
  uploadFile(event.dataTransfer.files[0]);
});
connect();
