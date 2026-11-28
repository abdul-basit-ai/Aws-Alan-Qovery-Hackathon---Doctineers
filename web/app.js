"use strict";

const $ = (id) => document.getElementById(id);
const state = { token: "", connected: false, connecting: false, capabilities: {}, documents: [], selected: null, extraction: null, matching: null, selectionVersion: 0, sessionVersion: 0, chatVersion: 0, tab: "overview", uploading: false, chatting: false, loadingSelection: false, refreshing: false, queue: [], pendingDelete: null, deleting: false, clearingExtractions: null, chatController: null, extractionJob: null, artifactDownload: null, assessment: null, assessmentVersion: 0, answering: false, controllers: new Set() };
const statusLabels = { awaiting_extraction: "Awaiting extraction", extracted: "Extracted", matched: "Evidence matched" };
const assistantIntroduction = $("chat-messages").firstElementChild.cloneNode(true);

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function showNotice(message = "", tone = "error") {
  $("notice-message").textContent = message;
  $("notice").hidden = !message;
  $("notice").dataset.tone = tone;
}

function friendlyError(error) { return error.message || "Something went wrong. Please try again."; }

async function request(path, options = {}) {
  const { asBlob = false, controller = new AbortController(), ...init } = options;
  state.controllers.add(controller);
  const timeout = setTimeout(() => controller.abort("timeout"), path.endsWith("/chat") ? 65000 : 45000);
  const headers = new Headers(init.headers || {});
  if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
  try {
    const response = await fetch(`/api/v1${path}`, { ...init, headers, signal: controller.signal, cache: "no-store" });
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
    return await (asBlob ? response.blob() : response.json());
  } catch (error) {
    if (controller.signal.aborted) {
      const failure = new Error(controller.signal.reason === "timeout" ? "The request timed out. Refresh to check whether it completed before trying again." : "Request cancelled.");
      failure.cancelled = controller.signal.reason !== "timeout";
      throw failure;
    }
    if (error instanceof TypeError) throw new Error("Cannot reach the workspace. Check your connection, then retry.");
    throw error;
  } finally {
    clearTimeout(timeout);
    state.controllers.delete(controller);
  }
}

function switchPanel(panel, focus = false) {
  if (!["documents", "workspace", "assistant"].includes(panel)) return;
  document.body.dataset.mobilePanel = panel;
  for (const button of document.querySelectorAll("[data-panel-switch]")) button.setAttribute("aria-pressed", String(button.dataset.panelSwitch === panel));
  if (focus) {
    const target = panel === "documents" ? $("document-search") : panel === "assistant" ? $("chat-input") : $("document-title");
    if (!target.disabled && target.offsetParent !== null) target.focus({ preventScroll: true });
  }
}

function claudeConfigured() { return typeof state.capabilities.claude === "boolean" ? state.capabilities.claude : state.capabilities.bedrock === true; }

function selectedDocumentExtracting() { return Boolean(state.selected && state.extractionJob?.documentId === state.selected.id); }

function updateChatAvailability() {
  const configured = state.connected && claudeConfigured();
  const provider = state.capabilities.llm_provider || (state.capabilities.bedrock === true ? "bedrock" : null);
  const providerName = provider === "gateway" ? "Hackathon gateway" : provider === "bedrock" ? "Amazon Bedrock" : "Model provider";
  const hasContext = Boolean(state.selected && state.extraction);
  const extracting = selectedDocumentExtracting();
  const resetting = Boolean(state.clearingExtractions);
  $("agent-status").textContent = !state.connected ? "Not connected" : configured ? "Ready when you are" : "Awaiting configuration";
  $("model-provider").textContent = provider === "gateway" || provider === "bedrock" ? `Claude via ${providerName}` : "Claude document assistant";
  $("chat-availability").textContent = !state.connected ? "Connect your workspace to ask Mo a question." : !configured ? "Claude is awaiting model configuration." : extracting ? "Extracting this PDF. Document questions will be available when the saved results are refreshed." : state.loadingSelection ? "Loading this document's saved context..." : state.chatting ? "Mo is working on your question. Clear this conversation to cancel." : hasContext ? "Answers use saved extraction. Each question is independent." : state.selected ? "General questions only: this PDF has not been extracted and is not sent to Mo." : "Ask a general question, or select an extracted document for context.";
  $("chat-context-label").textContent = hasContext ? "DOCUMENT CONTEXT" : "GENERAL MODE";
  $("chat-context").textContent = hasContext ? state.selected.filename : state.selected ? `${state.selected.filename} · PDF not included` : "No document attached";
  $("chat-input").placeholder = hasContext ? "What would you like to understand about this document?" : "Ask a general question (no PDF context)...";
  $("chat-input").disabled = !configured || state.chatting || state.loadingSelection || extracting || resetting;
  $("send-button").disabled = !configured || state.chatting || state.loadingSelection || extracting || resetting || !$("chat-input").value.trim();
  $("clear-chat-button").disabled = !$("chat-messages").querySelector(".chat-message") && !$("chat-input").value;
  $("chat-character-count").textContent = `${$("chat-input").value.length.toLocaleString()} / ${$("chat-input").maxLength.toLocaleString()}`;
  const prompts = hasContext ? [
    ["Summarize this document", "Summarize the extracted document in plain language, citing the relevant page numbers."],
    ["Explain the observations", "Explain the observations in this extraction and identify what the document does not establish."],
    ["Questions for my clinician", "Based only on this extraction, what clarifying questions could I ask my clinician?"]
  ] : [
    ["How does this workspace work?", "Explain how document intake, extraction and guideline matching fit together in this workspace."],
    ["Prepare my documents", "What should I check before uploading a medical PDF for extraction?"],
    ["Understand source references", "Why do extracted observations need a source page and a supporting quote?"]
  ];
  for (const [index, button] of [...document.querySelectorAll(".prompt-button")].entries()) {
    const prompt = prompts[index % prompts.length];
    if (button.firstElementChild) button.firstElementChild.textContent = prompt[0];
    else button.textContent = prompt[0];
    button.dataset.prompt = prompt[1];
    button.disabled = !configured || state.chatting || state.loadingSelection || extracting || resetting;
  }
}

function setConnection(connected, label) {
  state.connected = connected;
  $("connection-label").textContent = label;
  $("connection-dot").classList.toggle("connected", connected);
  $("connection-button").setAttribute("aria-label", `Workspace connection: ${label}`);
  $("collect-status").textContent = connected ? `${state.documents.length} document${state.documents.length === 1 ? "" : "s"} collected` : "Connect to begin";
  $("refresh-button").disabled = !connected || state.refreshing || state.uploading || Boolean(state.clearingExtractions);
  $("file-input").disabled = !connected || state.uploading || state.refreshing || Boolean(state.extractionJob) || Boolean(state.clearingExtractions);
  $("welcome-upload").disabled = $("file-input").disabled;
  $("drop-zone").setAttribute("aria-disabled", String($("file-input").disabled));
  $("retry-connection-button").disabled = state.connecting;
  $("delete-button").disabled = !connected || state.deleting || state.loadingSelection || selectedDocumentExtracting() || Boolean(state.clearingExtractions);
  $("download-button").disabled = !connected || state.loadingSelection || Boolean(state.clearingExtractions);
  updateChatAvailability();
  updateExtractionControls();
}

function resetChat() {
  state.chatVersion += 1;
  state.chatController?.abort("context-change");
  state.chatController = null;
  state.chatting = false;
  $("chat-messages").replaceChildren(assistantIntroduction.cloneNode(true));
  $("chat-input").value = "";
  updateChatAvailability();
}

function clearWorkspace() {
  for (const controller of state.controllers) controller.abort("workspace-change");
  Object.assign(state, { documents: [], selected: null, extraction: null, matching: null, capabilities: {}, uploading: false, loadingSelection: false, refreshing: false, deleting: false, pendingDelete: null, clearingExtractions: null, extractionJob: null, artifactDownload: null, assessment: null, answering: false, queue: [] });
  state.selectionVersion += 1;
  state.assessmentVersion += 1;
  renderAssessment();
  $("delete-dialog").close();
  $("clear-extractions-dialog").close();
  $("cancel-delete-button").disabled = false;
  $("refresh-button").textContent = "Refresh";
  resetChat();
  $("document-title").textContent = "";
  $("document-meta").textContent = "";
  for (const name of ["overview", "extraction", "matching"]) $(`panel-${name}`).replaceChildren();
  $("file-input").value = "";
  $("upload-status").textContent = "";
  $("extract-status").textContent = "Awaiting integration";
  $("match-status").textContent = "Awaiting integration";
  $("document-search").value = "";
  $("document-filter").value = "all";
  renderQueue();
  renderDocuments();
  renderSelected();
}

function reportError(error) {
  if (error.cancelled) return;
  if (error.status === 401 || error.status === 403) {
    state.sessionVersion += 1;
    clearWorkspace();
    setConnection(false, "Reconnect workspace");
  }
  showNotice(friendlyError(error));
}

async function connect() {
  const version = ++state.sessionVersion;
  clearWorkspace();
  state.connecting = true;
  setConnection(false, "Connecting...");
  showNotice();
  try {
    const [capabilities, payload] = await Promise.all([request("/capabilities"), request("/documents")]);
    if (version !== state.sessionVersion) return;
    state.capabilities = capabilities;
    state.documents = payload.documents;
    setConnection(true, "Connected");
    $("extract-status").textContent = capabilities.extraction ? "Ready to extract" : "Awaiting integration";
    $("match-status").textContent = capabilities.assessment ? "Prevention rules active" : capabilities.matching ? "Connected" : "Awaiting integration";
    const welcomeNote = document.querySelector(".welcome-note");
    if (welcomeNote) welcomeNote.textContent = capabilities.extraction ? "Upload a PDF to extract its contents automatically. Review the sources before guideline matching." : "Extraction and guideline matching are awaiting integration.";
    renderDocuments();
    loadAssessment();
    if (state.documents.length) await selectDocument(state.documents[0].id);
  } catch (error) {
    if (version !== state.sessionVersion || error.cancelled) return;
    setConnection(false, error.status === 401 ? "Connect workspace" : "Connection unavailable");
    showNotice(`${friendlyError(error)} Open connection settings to retry.`);
    renderDocuments();
  } finally {
    if (version === state.sessionVersion) {
      state.connecting = false;
      $("retry-connection-button").disabled = false;
    }
  }
}

function renderDocuments() {
  const list = $("document-list");
  list.replaceChildren();
  const query = $("document-search").value.trim().toLocaleLowerCase();
  const filter = $("document-filter").value;
  const documents = state.documents.filter((item) => item.filename.toLocaleLowerCase().includes(query) && (filter === "all" || item.status === filter));
  $("document-count").textContent = state.documents.length;
  $("document-results-count").textContent = query || filter !== "all" ? `${documents.length} of ${state.documents.length} shown` : `${state.documents.length} document${state.documents.length === 1 ? "" : "s"}`;
  $("clear-search-button").hidden = !query && filter === "all";
  $("collect-status").textContent = state.connected ? `${state.documents.length} document${state.documents.length === 1 ? "" : "s"} collected` : "Connect to begin";
  updateClearExtractionsControls();
  if (!documents.length) {
    list.append(node("p", "empty-list", !state.connected ? "Connect to view your documents." : state.documents.length ? "No documents match these filters. Try a different name or clear the filters." : "Your library starts here. Add a PDF to begin."));
    return;
  }
  for (const item of documents) {
    const button = node("button", `document-card${state.selected?.id === item.id ? " selected" : ""}`);
    button.type = "button";
    button.dataset.documentId = item.id;
    button.dataset.status = item.status;
    button.setAttribute("aria-pressed", String(state.selected?.id === item.id));
    button.title = item.filename;
    button.append(node("span", "file-icon", "PDF"));
    const content = node("span", "document-card-content");
    content.append(node("strong", "", item.filename), node("small", "", statusLabels[item.status] || item.status), node("span", "document-size", formatSize(item.size_bytes)));
    button.append(content);
    button.addEventListener("click", () => { switchPanel("workspace"); selectDocument(item.id, true); });
    list.append(button);
  }
}

async function optionalResult(path) {
  try { return await request(path); } catch (error) { if (error.status === 404) return null; throw error; }
}

async function selectDocument(id, focus = false) {
  if (state.clearingExtractions) return false;
  const version = ++state.selectionVersion;
  const session = state.sessionVersion;
  state.selected = state.documents.find((item) => item.id === id) || null;
  state.extraction = null;
  state.matching = null;
  state.loadingSelection = true;
  resetChat();
  renderDocuments();
  renderSelected(true);
  setConnection(state.connected, $("connection-label").textContent);
  try {
    const [item, extraction, matching] = await Promise.all([request(`/documents/${encodeURIComponent(id)}`), optionalResult(`/documents/${encodeURIComponent(id)}/extraction`), optionalResult(`/documents/${encodeURIComponent(id)}/matching`)]);
    if (version !== state.selectionVersion || session !== state.sessionVersion) return;
    state.selected = item;
    state.extraction = extraction;
    state.matching = matching;
    state.documents = state.documents.map((entry) => entry.id === id ? item : entry);
    renderDocuments();
    renderSelected();
    if (focus) { $("document-title").tabIndex = -1; $("document-title").focus({ preventScroll: true }); }
    return true;
  } catch (error) {
    if (version !== state.selectionVersion || session !== state.sessionVersion) return;
    reportError(error);
    renderSelected(false, "Saved results could not be loaded. Use Refresh to try again.");
    return false;
  } finally {
    if (version === state.selectionVersion && session === state.sessionVersion) {
      state.loadingSelection = false;
      setConnection(state.connected, $("connection-label").textContent);
      $("document-panel").setAttribute("aria-busy", "false");
    }
  }
}

function formatSize(bytes) { return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`; }

function card(title, description, status, statusClass = "") {
  const element = node("section", "result-card");
  if (status) element.append(node("span", `status-tag ${statusClass}`, status));
  element.append(node("h3", "", title));
  if (description) element.append(node("p", "", description));
  return element;
}

function extractionActions() {
  const actions = node("div", "document-actions");
  if (state.capabilities.extraction === true) {
    const extract = node("button", state.extraction ? "secondary-button" : "primary-button", state.extraction ? "Re-extract PDF" : "Extract PDF");
    extract.type = "button";
    extract.dataset.action = "extract-pdf";
    extract.addEventListener("click", extractDocument);
    actions.append(extract);
  }
  if (state.extraction) {
    const download = node("button", "secondary-button", "Download extracted JSON");
    download.type = "button";
    download.dataset.action = "download-extracted-json";
    download.addEventListener("click", downloadExtractedJson);
    actions.append(download);
  }
  return actions;
}

function updateExtractionControls() {
  for (const button of document.querySelectorAll('[data-action="extract-pdf"]')) {
    button.disabled = !state.connected || state.loadingSelection || state.deleting || state.uploading || Boolean(state.extractionJob) || Boolean(state.clearingExtractions);
    button.textContent = selectedDocumentExtracting() ? "Extracting PDF..." : state.extractionJob ? "Another PDF is extracting..." : state.uploading ? "Batch processing..." : state.extraction ? "Re-extract PDF" : "Extract PDF";
  }
  for (const button of document.querySelectorAll('[data-action="download-extracted-json"]')) {
    button.disabled = !state.connected || state.loadingSelection || selectedDocumentExtracting() || Boolean(state.artifactDownload) || Boolean(state.clearingExtractions);
    button.textContent = state.artifactDownload?.documentId === state.selected?.id ? "Preparing JSON..." : "Download extracted JSON";
  }
  updateClearExtractionsControls();
}

function renderSelected(loading = false, errorMessage = "") {
  $("welcome-panel").hidden = !!state.selected;
  $("document-panel").hidden = !state.selected;
  updateChatAvailability();
  if (!state.selected) return;
  const item = state.selected;
  $("document-title").textContent = item.filename;
  const date = new Date(item.created_at);
  $("document-meta").textContent = `${formatSize(item.size_bytes)} · ${statusLabels[item.status] || item.status} · Added ${Number.isNaN(date.getTime()) ? "recently" : date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`;
  for (const name of ["overview", "extraction", "matching"]) $(`panel-${name}`).replaceChildren();
  $("document-panel").setAttribute("aria-busy", String(loading));
  if (loading || errorMessage) {
    for (const name of ["overview", "extraction", "matching"]) $(`panel-${name}`).append(card(loading ? "Opening your document..." : "Unable to load results", errorMessage || "Retrieving the saved source and results."));
    return;
  }
  const overview = $("panel-overview");
  const metrics = node("div", "metric-grid");
  for (const [value, label] of [[item.page_count ?? "—", "Source pages"], [state.extraction?.observations?.length ?? "—", "Observations"], [state.matching?.recommendations?.length ?? "—", "Recommendations"]]) {
    const metric = node("div", "metric");
    metric.append(node("strong", "", value), node("span", "", label));
    metrics.append(metric);
  }
  overview.append(metrics, card("Your source is received", "The original PDF is stored in this workspace and available to download.", "Upload complete", "success"));
  const next = card(state.extraction ? "The patient story, with its sources" : "Next up: extraction", state.extraction ? "Explore saved observations and jump straight to the page behind each finding." : state.capabilities.extraction === true ? "Extract this PDF's text and source-linked observations. This local step does not call Claude or generate clinical recommendations." : "Your document is waiting for the extraction workflow. No clinical information has been inferred. Refresh after your team submits results.", state.extraction ? "Extraction received" : "Awaiting extraction", state.extraction ? "success" : "pending");
  if (state.extraction) {
    const action = node("button", "secondary-button", "Explore extracted data");
    action.type = "button";
    action.addEventListener("click", () => selectTab("extraction", true));
    next.append(action);
  }
  next.append(extractionActions());
  if (state.extraction && state.capabilities.extraction === true) next.append(node("p", "small muted", "Re-extraction replaces saved extraction and clears previous guideline matching results."));
  overview.append(next);
  if (state.matching) {
    const count = state.matching.recommendations.filter((entry) => entry.critical).length;
    overview.append(card("Guideline results received", count ? `${count} critical recommendation${count === 1 ? " requires" : "s require"} clinical review. Open Evidence & recommendations to inspect supporting sources.` : "Open Evidence & recommendations to review the matching results and cited sources.", count ? "Clinical review pending" : "Evidence available", count ? "critical" : "success"));
  }
  if (item.error) overview.append(card("Processing notice", item.error, "Needs attention", "pending"));
  renderExtraction();
  renderMatching();
  updateExtractionControls();
}

function jumpToSource(pageNumber) {
  selectTab("extraction");
  const detail = $(`source-page-${pageNumber}`);
  if (!detail) return;
  detail.open = true;
  detail.classList.add("highlight-source");
  detail.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth", block: "center" });
  detail.querySelector("summary").focus({ preventScroll: true });
  setTimeout(() => detail.classList.remove("highlight-source"), 2200);
}

function renderExtraction() {
  const panel = $("panel-extraction");
  const extraction = state.extraction;
  if (!extraction) {
    const empty = card("The details will appear here", state.capabilities.extraction === true ? "Choose Extract PDF to read this document locally and save its source-linked results. Scanned pages that need OCR are reported explicitly." : "Saved text, structured observations and exact source references will appear when extraction results arrive.", "Awaiting extraction", "pending");
    empty.append(extractionActions());
    panel.append(empty);
    return;
  }
  const tools = card("Keep a reusable copy", "Download the full extraction artifact, including the available page text, tables, metadata and structured fields.");
  tools.append(extractionActions());
  if (state.capabilities.extraction === true) tools.append(node("p", "small muted", "Re-extracting replaces these saved results and clears earlier guideline matches."));
  panel.append(tools);
  if (extraction.warnings?.length) {
    const warnings = card("Before you use these results", "Review the extraction notes below.", "Review needed", "pending");
    for (const warning of extraction.warnings) warnings.append(node("p", "", warning));
    panel.append(warnings);
  }
  const observations = card("Structured observations", extraction.observations.length ? "Values supplied by the extraction workflow. Follow a source to see the original extracted text." : "No structured observations were included in this extraction.");
  for (const item of extraction.observations) {
    const row = node("div", "observation-row");
    const heading = node("div", "observation-heading");
    heading.append(node("strong", "", item.name), node("span", "", `${item.value}${item.unit ? ` ${item.unit}` : ""}`));
    const jump = node("button", "source-jump", `View source · Page ${item.source_page} ↗`);
    jump.type = "button";
    jump.dataset.sourcePage = String(item.source_page);
    jump.addEventListener("click", () => jumpToSource(item.source_page));
    row.append(heading, node("blockquote", "source-quote", `“${item.source_quote}”`), jump);
    observations.append(row);
  }
  panel.append(observations);
  for (const page of extraction.pages) {
    const detail = node("details", "page-details");
    detail.id = `source-page-${page.page}`;
    detail.append(node("summary", "", `Page ${page.page} · Extracted text`), node("pre", "source-text", page.text || "No text was supplied for this page."));
    panel.append(detail);
  }
}

function safeUrl(value) {
  try { const url = new URL(value); return ["https:", "http:"].includes(url.protocol) ? url.href : null; } catch { return null; }
}

function renderMatching() {
  const panel = $("panel-matching");
  if (!state.matching) {
    panel.append(card("Connect the evidence", "Your team's guideline results will appear here after extraction. Critical recommendations remain pending clinical review.", "Awaiting guideline results", "pending"));
    return;
  }
  if (!state.matching.recommendations.length) panel.append(card("No recommendations supplied", "The matching workflow returned no recommendations. This does not establish that all preventive care is up to date.", "Results received", "success"));
  for (const recommendation of state.matching.recommendations) {
    const result = card(recommendation.title, recommendation.rationale, recommendation.critical ? "Critical · Clinical review pending" : "Non-critical · Informational", recommendation.critical ? "critical" : "success");
    const evidence = node("ul", "evidence-list");
    for (const source of recommendation.evidence) {
      const item = node("li");
      item.append(node("strong", "", source.guideline_id), node("div", "", source.citation));
      const url = source.source_url && safeUrl(source.source_url);
      if (url) {
        const link = node("a", "", "View guideline source ↗");
        Object.assign(link, { href: url, target: "_blank", rel: "noopener noreferrer" });
        item.append(link);
      }
      evidence.append(item);
    }
    result.append(evidence);
    panel.append(result);
  }
}

const assessmentTags = {
  action_recommended: ["Action · Physician review pending", "critical"],
  needs_information: ["Information needed", "pending"],
  completed: ["Completed", "success"],
  not_indicated: ["Not indicated", "success"]
};
const answerLabels = { yes: "Yes", no: "No", unknown: "Not sure" };

function assessmentAvailable() { return state.connected && state.capabilities.assessment === true; }

async function loadAssessment() {
  if (!assessmentAvailable()) { renderAssessment(); return; }
  const session = state.sessionVersion;
  const version = ++state.assessmentVersion;
  try {
    const result = await request("/assessment");
    if (session !== state.sessionVersion || version !== state.assessmentVersion) return;
    state.assessment = result;
    renderAssessment();
  } catch (error) {
    if (session !== state.sessionVersion || version !== state.assessmentVersion || error.cancelled) return;
    if (error.status === 401 || error.status === 403) reportError(error);
    else renderAssessment(friendlyError(error));
  }
}

async function answerQuestion(patientKey, questionId, answer) {
  if (state.answering || !assessmentAvailable()) return;
  const session = state.sessionVersion;
  state.answering = true;
  renderAssessment();
  try {
    const result = await request(`/assessment/patients/${encodeURIComponent(patientKey)}/answers/${encodeURIComponent(questionId)}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ answer }) });
    if (session !== state.sessionVersion) return;
    state.assessmentVersion += 1;
    state.assessment = result;
  } catch (error) {
    if (session === state.sessionVersion) reportError(error);
  } finally {
    if (session === state.sessionVersion) { state.answering = false; renderAssessment(); }
  }
}

function evidenceItem(evidence) {
  const item = node("li");
  if (evidence.source === "patient_answer") {
    item.append(node("strong", "", "Patient answer to Mo"), node("div", "", `${answerLabels[evidence.answer] || evidence.answer} · ${new Date(evidence.answered_at).toLocaleString()}`));
    return item;
  }
  item.append(node("strong", "", `${evidence.filename} · page ${evidence.source_page}${evidence.date ? ` · ${evidence.date}` : ""}`), node("blockquote", "source-quote", evidence.source_quote));
  if (state.documents.some((entry) => entry.id === evidence.document_id)) {
    const open = node("button", "source-jump", "Open document");
    open.type = "button";
    open.addEventListener("click", async () => { switchPanel("workspace"); selectTab("extraction"); await selectDocument(evidence.document_id, true); jumpToSource(evidence.source_page); });
    item.append(open);
  }
  return item;
}

function recommendationCard(recommendation) {
  const [label, tone] = assessmentTags[recommendation.status] || [recommendation.status, ""];
  const result = card(recommendation.title, recommendation.rationale, recommendation.critical ? label : label.replace(" · Physician review pending", ""), tone);
  result.dataset.rule = recommendation.id;
  const computed = recommendation.computed || {};
  if (computed.fib4 !== undefined) result.append(node("p", "small muted", `FIB-4 = ${computed.age} × AST ${computed.ast} / (platelets ${computed.platelets} × √ALT ${computed.alt}) = ${computed.fib4}`));
  if (computed.t_score !== undefined) result.append(node("p", "small muted", `Lowest T-score on the latest densitometry: ${computed.t_score}`));
  const details = node("details", "assessment-criteria");
  details.append(node("summary", "", "Criteria and sources"));
  const list = node("ul", "evidence-list");
  for (const criterion of recommendation.criteria) {
    const item = node("li");
    item.append(node("strong", "", `${criterion.name}: ${criterion.status === "met" ? "found" : criterion.status === "not_met" ? "not present" : "unknown"}`));
    if (criterion.note) item.append(node("div", "", criterion.note));
    if (criterion.evidence.length) {
      const sources = node("ul", "evidence-list");
      for (const evidence of criterion.evidence) sources.append(evidenceItem(evidence));
      item.append(sources);
    }
    list.append(item);
  }
  for (const guideline of recommendation.evidence) {
    const item = node("li");
    item.append(node("strong", "", guideline.guideline_id), node("div", "", guideline.citation));
    list.append(item);
  }
  details.append(list);
  result.append(details);
  return result;
}

function questionCard(patient) {
  const section = card("Mo needs to know", "Answers are saved for this patient and the check is recomputed immediately.", "Questions for the patient", "pending");
  for (const question of patient.questions) {
    const row = node("div", "assessment-question");
    row.dataset.question = question.id;
    row.append(node("p", "", question.text));
    const choices = node("div", "assessment-choices");
    for (const value of ["yes", "no", "unknown"]) {
      const selected = value === "unknown" ? !question.answer : question.answer === value;
      const button = node("button", `secondary-button${selected ? " selected" : ""}`, answerLabels[value]);
      button.type = "button";
      button.dataset.answer = value;
      button.setAttribute("aria-pressed", String(selected));
      button.disabled = state.answering;
      button.addEventListener("click", () => answerQuestion(patient.patient_key, question.id, value));
      choices.append(button);
    }
    row.append(choices);
    section.append(row);
  }
  return section;
}

function renderAssessment(errorMessage = "") {
  const panel = $("assessment-panel");
  const content = $("assessment-content");
  panel.hidden = !assessmentAvailable();
  content.replaceChildren();
  $("assessment-refresh").disabled = state.answering || !assessmentAvailable();
  if (panel.hidden) return;
  if (errorMessage) { content.append(card("Prevention check unavailable", errorMessage, "Unavailable", "pending")); return; }
  if (!state.assessment) { content.append(node("p", "small muted", "Computing the prevention check...")); return; }
  if (!state.assessment.patients.length) content.append(card("Waiting for an identified patient", "Extract documents that show the patient's name and date of birth. The rules combine every document of the same patient.", "No patient yet", "pending"));
  for (const patient of state.assessment.patients) {
    const identity = patient.identity;
    const header = node("div", "assessment-patient");
    header.append(node("strong", "", identity.name), node("span", "small muted", `${identity.age !== null ? `${identity.age} years · ` : ""}${patient.document_count} document${patient.document_count === 1 ? "" : "s"} combined`));
    content.append(header);
    if (patient.questions.length) content.append(questionCard(patient));
    for (const recommendation of patient.recommendations) content.append(recommendationCard(recommendation));
    if (patient.missing_data.length) {
      const missing = card("Results to request", "These results are not in the documents and cannot be asked to the patient.", "Missing data", "pending");
      const list = node("ul", "evidence-list");
      for (const item of patient.missing_data) list.append(node("li", "", item.item));
      missing.append(list);
      content.append(missing);
    }
  }
  if (state.assessment.unassigned_documents.length) content.append(node("p", "small muted", `${state.assessment.unassigned_documents.length} document(s) without a patient name and date of birth are not included.`));
  content.append(node("p", "small muted assessment-disclaimer", state.assessment.disclaimer));
}

async function extractDocument() {
  const selected = state.selected;
  if (!selected || !state.connected || state.capabilities.extraction !== true || state.extractionJob || state.uploading || state.loadingSelection || state.deleting || state.clearingExtractions) return;
  const job = { documentId: selected.id, filename: selected.filename, session: state.sessionVersion, controller: new AbortController() };
  const queueItem = state.queue.find((item) => item.documentId === selected.id);
  if (queueItem) { queueItem.status = "extracting"; queueItem.error = ""; renderQueue(); }
  state.extractionJob = job;
  resetChat();
  setConnection(true, "Connected");
  showNotice(`Extracting “${job.filename}”. You can keep browsing other documents.`, "info");
  try {
    const extraction = await request(`/documents/${encodeURIComponent(job.documentId)}/extract`, { method: "POST", controller: job.controller });
    if (job.session !== state.sessionVersion || state.extractionJob !== job) return;
    if (queueItem) applyExtractionOutcome(queueItem, extraction);
    let loaded = true;
    if (state.selected?.id === job.documentId) {
      selectTab("extraction");
      loaded = await selectDocument(job.documentId);
    } else {
      const updated = await request(`/documents/${encodeURIComponent(job.documentId)}`);
      if (job.session !== state.sessionVersion || state.extractionJob !== job) return;
      state.documents = state.documents.map((item) => item.id === job.documentId ? updated : item);
      renderDocuments();
    }
    if (job.session !== state.sessionVersion || state.extractionJob !== job) return;
    loadAssessment();
    showNotice(loaded ? `Extraction saved for “${job.filename}”. Review its warnings and source text before using the observations. Previous guideline matches have been cleared.` : `Extraction saved for “${job.filename}”, but its displayed results were not refreshed. Select the document and use Refresh before continuing.`, loaded ? "success" : "info");
  } catch (error) {
    if (job.session !== state.sessionVersion || state.extractionJob !== job || error.cancelled) return;
    if (error.status === 401 || error.status === 403) reportError(error);
    else {
      if (queueItem) { queueItem.status = "extraction-error"; queueItem.error = friendlyError(error); }
      showNotice(`Extraction for “${job.filename}” was not confirmed. ${friendlyError(error)} Refresh the document before retrying.`);
    }
  } finally {
    if (job.session === state.sessionVersion && state.extractionJob === job) {
      state.extractionJob = null;
      renderQueue();
      setConnection(state.connected, $("connection-label").textContent);
    }
  }
}

async function downloadExtractedJson() {
  const selected = state.selected;
  if (!selected || !state.extraction || !state.connected || state.artifactDownload || selectedDocumentExtracting() || state.clearingExtractions) return;
  const download = { documentId: selected.id, filename: selected.filename, session: state.sessionVersion };
  state.artifactDownload = download;
  updateExtractionControls();
  try {
    const artifact = await request(`/documents/${encodeURIComponent(download.documentId)}/artifact`);
    if (download.session !== state.sessionVersion || state.artifactDownload !== download) return;
    const stem = download.filename.replace(/\.pdf$/i, "").replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").trim().slice(0, 120) || "document";
    const blob = new Blob([JSON.stringify(artifact, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = node("a");
    link.href = url;
    link.download = `${stem}.extracted.json`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    if (download.session !== state.sessionVersion || state.artifactDownload !== download || error.cancelled) return;
    if (error.status === 404) showNotice(state.capabilities.extraction === true ? "Full JSON is not available for this saved extraction. If an external worker supplied it, choose Re-extract PDF to create a local artifact." : "Full JSON is not available for this saved extraction. Ask the extraction worker for its full artifact, or enable local PDF extraction.");
    else reportError(error);
  } finally {
    if (download.session === state.sessionVersion && state.artifactDownload === download) {
      state.artifactDownload = null;
      updateExtractionControls();
    }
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
  if (!state.connected || state.refreshing || state.uploading || state.clearingExtractions) return;
  const session = state.sessionVersion;
  const selection = state.selectionVersion;
  state.refreshing = true;
  setConnection(true, "Connected");
  $("refresh-button").disabled = true;
  $("refresh-button").textContent = "Refreshing...";
  try {
    const payload = await request("/documents");
    if (session !== state.sessionVersion) return;
    state.documents = payload.documents;
    if (selection === state.selectionVersion) {
      if (state.selected && state.documents.some((item) => item.id === state.selected.id)) await selectDocument(state.selected.id);
      else if (state.documents.length) await selectDocument(state.documents[0].id);
      else {
        state.selected = null;
        state.extraction = null;
        state.matching = null;
        state.selectionVersion += 1;
        resetChat();
        renderSelected();
      }
    }
    renderDocuments();
    loadAssessment();
  } catch (error) { if (session === state.sessionVersion) reportError(error); }
  finally {
    if (session === state.sessionVersion) {
      state.refreshing = false;
      setConnection(state.connected, $("connection-label").textContent);
      $("refresh-button").textContent = "Refresh";
    }
  }
}

function renderQueue() {
  const queue = $("upload-queue");
  queue.replaceChildren();
  const finished = state.queue.filter((item) => ["success", "review", "extraction-error", "error", "cancelled"].includes(item.status)).length;
  const success = state.queue.filter((item) => item.documentId).length;
  const failed = state.queue.filter((item) => item.status === "error").length;
  const extracted = state.queue.filter((item) => item.status === "success" && item.extracted).length;
  const review = state.queue.filter((item) => item.status === "review").length;
  const extractionFailed = state.queue.filter((item) => item.status === "extraction-error").length;
  const cancelled = state.queue.filter((item) => item.status === "cancelled").length;
  $("upload-progress").max = Math.max(1, state.queue.length);
  $("upload-progress").value = finished;
  $("upload-progress").hidden = !state.queue.length;
  $("upload-summary").textContent = !state.queue.length ? "" : `${state.uploading ? `${finished} of ${state.queue.length} processed · ` : ""}${success} uploaded${extracted ? ` · ${extracted} extracted` : ""}${review ? ` · ${review} need review` : ""}${extractionFailed ? ` · ${extractionFailed} extraction failed` : ""}${failed ? ` · ${failed} upload failed` : ""}${cancelled ? ` · ${cancelled} cancelled` : ""}`;
  $("cancel-queue-button").hidden = !state.queue.some((item) => item.status === "pending");
  $("drop-zone").classList.toggle("busy", state.uploading);
  for (const item of state.queue) {
    const row = node("div", "queue-item");
    row.dataset.state = item.status;
    const label = { pending: "Waiting", uploading: "Uploading...", extracting: "Uploaded · extracting...", success: item.extracted ? "Extracted" : "Uploaded · awaiting extraction", review: "Extracted · review needed", "extraction-error": `Uploaded · extraction failed: ${item.error || "Choose Extract PDF to retry."}`, error: item.error || "Upload failed", cancelled: "Cancelled before upload" }[item.status];
    const result = node("span", `queue-state${["review", "extraction-error"].includes(item.status) ? " pending" : ""}`, label);
    if (item.warnings?.length) result.title = item.warnings.join("\n");
    row.append(node("span", "queue-name", item.name), result);
    queue.append(row);
  }
}

function applyExtractionOutcome(item, extraction) {
  item.extracted = true;
  item.warnings = [...(extraction.warnings || [])];
  if (!extraction.pages?.length || extraction.pages.some((page) => !page.text?.trim())) item.warnings.push("One or more pages have no extracted text. Review the source; OCR may be required.");
  item.status = item.warnings.length ? "review" : "success";
  item.error = "";
  renderQueue();
}

async function extractUploadedItem(item, uploaded, session) {
  const job = { documentId: uploaded.id, filename: uploaded.filename, session, controller: new AbortController() };
  state.extractionJob = job;
  item.status = "extracting";
  if (state.selected?.id === uploaded.id) resetChat();
  renderQueue();
  setConnection(true, "Connected");
  try {
    const extraction = await request(`/documents/${encodeURIComponent(uploaded.id)}/extract`, { method: "POST", controller: job.controller });
    if (session !== state.sessionVersion || state.extractionJob !== job) return;
    applyExtractionOutcome(item, extraction);
    const updated = await request(`/documents/${encodeURIComponent(uploaded.id)}`);
    if (session !== state.sessionVersion || state.extractionJob !== job) return;
    state.documents = state.documents.map((entry) => entry.id === updated.id ? updated : entry);
    renderDocuments();
    loadAssessment();
    if (state.selected?.id === uploaded.id) await selectDocument(uploaded.id);
  } finally {
    if (session === state.sessionVersion && state.extractionJob === job) {
      state.extractionJob = null;
      setConnection(state.connected, $("connection-label").textContent);
    }
  }
}

async function uploadFiles(files) {
  const chosen = [...files];
  if (!chosen.length || !state.connected || state.clearingExtractions) return;
  if (state.extractionJob) { showNotice("A PDF is being extracted. Add files when it finishes.", "info"); return; }
  if (state.refreshing) { showNotice("The library is refreshing. Add files when it finishes.", "info"); return; }
  if (state.uploading) { showNotice("A batch is already uploading. Add more files when it finishes.", "info"); return; }
  if (chosen.length > 20) { showNotice("Choose up to 20 PDFs per batch. No files from this selection were uploaded."); return; }
  const session = state.sessionVersion;
  const selection = state.selectionVersion;
  const conversation = state.chatVersion;
  const selectWhenFinished = !state.selected && !$("chat-messages").querySelector(".chat-message") && !$("chat-input").value;
  state.queue = chosen.map((file) => ({ file, name: file.name, status: "pending", error: "", documentId: null, extracted: false, warnings: [] }));
  state.uploading = true;
  $("file-input").value = "";
  $("upload-status").textContent = state.capabilities.extraction === true ? "Uploading and extracting each PDF in order. Originals are retained if extraction needs attention." : "Uploading one file at a time. Extraction is awaiting integration.";
  showNotice();
  renderQueue();
  setConnection(true, "Connected");
  let lastUploaded = null;
  for (const item of state.queue) {
    if (session !== state.sessionVersion) return;
    if (item.status !== "pending") continue;
    if (!item.file.name.toLowerCase().endsWith(".pdf") || !item.file.size) {
      item.status = "error";
      item.error = item.file.size ? "Not a PDF. Choose a .pdf file." : "This file is empty.";
      item.file = null;
      renderQueue();
      continue;
    }
    item.status = "uploading";
    renderQueue();
    const data = new FormData();
    data.append("file", item.file);
    try {
      const uploaded = await request("/documents", { method: "POST", body: data });
      if (session !== state.sessionVersion) return;
      item.documentId = uploaded.id;
      item.status = "success";
      state.documents = [uploaded, ...state.documents.filter((entry) => entry.id !== uploaded.id)];
      lastUploaded = uploaded;
      renderDocuments();
      if (state.capabilities.extraction === true) await extractUploadedItem(item, uploaded, session);
    } catch (error) {
      if (session !== state.sessionVersion) return;
      item.status = item.extracted ? "review" : item.documentId ? "extraction-error" : "error";
      if (item.extracted) item.warnings.push("Extraction was saved, but refreshing its results was not confirmed. Refresh the document before retrying.");
      item.error = friendlyError(error);
      if (error.status === 401 || error.status === 403) { reportError(error); return; }
    } finally {
      item.file = null;
      if (session === state.sessionVersion) renderQueue();
    }
  }
  if (session !== state.sessionVersion) return;
  state.uploading = false;
  renderQueue();
  setConnection(true, "Connected");
  $("upload-status").textContent = state.capabilities.extraction === true ? "Batch finished. Review the results and source notes. For a failed extraction, select its saved PDF and choose Extract PDF to retry." : "Batch finished. Successful uploads are awaiting extraction.";
  if (lastUploaded && selectWhenFinished && selection === state.selectionVersion && conversation === state.chatVersion && !$("chat-input").value) { selectTab(state.capabilities.extraction === true ? "extraction" : "overview"); await selectDocument(lastUploaded.id); }
}

function cancelPendingUploads() {
  for (const item of state.queue) if (item.status === "pending") { item.status = "cancelled"; item.file = null; }
  renderQueue();
  $("upload-status").textContent = "Pending files cancelled. The current upload and extraction will finish.";
}

function clearExtractionsBusy() {
  return state.uploading || state.refreshing || state.loadingSelection || state.deleting || Boolean(state.extractionJob) || Boolean(state.artifactDownload) || Boolean(state.clearingExtractions);
}

function updateClearExtractionsControls() {
  const busy = clearExtractionsBusy();
  $("clear-extractions-button").disabled = !state.connected || !state.documents.length || busy;
  $("confirm-clear-extractions").disabled = !state.connected || busy;
  $("confirm-clear-extractions").textContent = state.clearingExtractions ? "Clearing data..." : "Clear extracted data";
  $("cancel-clear-extractions").disabled = Boolean(state.clearingExtractions);
  $("clear-extractions-dialog").setAttribute("aria-busy", String(Boolean(state.clearingExtractions)));
}

function openClearExtractionsDialog() {
  if (!state.connected || !state.documents.length || clearExtractionsBusy()) return;
  $("clear-extractions-error").textContent = "";
  $("clear-extractions-error").hidden = true;
  updateClearExtractionsControls();
  $("clear-extractions-dialog").showModal();
  $("cancel-clear-extractions").focus();
}

async function clearExtractions() {
  if (!state.connected || !state.documents.length || clearExtractionsBusy()) return;
  const operation = { session: state.sessionVersion, selectedId: state.selected?.id || null };
  state.clearingExtractions = operation;
  state.selectionVersion += 1;
  state.chatVersion += 1;
  for (const controller of state.controllers) controller.abort("workspace-reset");
  state.chatController = null;
  state.chatting = false;
  $("chat-messages").querySelectorAll(".pending").forEach((message) => message.remove());
  $("clear-extractions-error").hidden = true;
  setConnection(true, "Connected");
  try {
    const result = await request("/extractions", { method: "DELETE" });
    if (operation.session !== state.sessionVersion || state.clearingExtractions !== operation) return;
    if (!Number.isInteger(result.documents_reset) || result.documents_reset < 0) throw new Error("The server did not confirm the reset. Refresh the library to verify its current state.");
    state.documents = state.documents.map((item) => ({ ...item, status: "awaiting_extraction", page_count: null, error: null }));
    state.selected = state.documents.find((item) => item.id === operation.selectedId) || null;
    state.extraction = null;
    state.matching = null;
    state.queue = [];
    $("upload-status").textContent = "";
    $("document-search").value = "";
    $("document-filter").value = "all";
    resetChat();
    renderQueue();
    renderDocuments();
    renderSelected();
    state.clearingExtractions = null;
    $("clear-extractions-dialog").close();
    showNotice(`Extracted data cleared for ${result.documents_reset} document${result.documents_reset === 1 ? "" : "s"}. Original PDFs remain available to extract again. Exported files are unchanged.`, "success");
    await refreshDocuments();
  } catch (error) {
    if (operation.session !== state.sessionVersion || error.cancelled) return;
    if (error.status === 401 || error.status === 403) {
      $("clear-extractions-dialog").close();
      reportError(error);
    } else {
      $("clear-extractions-error").textContent = `No reset was confirmed. ${friendlyError(error)} You can retry, or close this dialog and refresh to check the saved state.`;
      $("clear-extractions-error").hidden = false;
    }
  } finally {
    if (operation.session === state.sessionVersion) {
      if (state.clearingExtractions === operation) state.clearingExtractions = null;
      setConnection(state.connected, $("connection-label").textContent);
      if (!$("clear-extractions-dialog").open && !$("clear-extractions-button").disabled && $("clear-extractions-button").offsetParent !== null) $("clear-extractions-button").focus({ preventScroll: true });
    }
  }
}

function openDeleteDialog() {
  if (!state.selected || state.deleting || selectedDocumentExtracting() || state.clearingExtractions) return;
  state.pendingDelete = { id: state.selected.id, filename: state.selected.filename };
  $("delete-filename").textContent = state.selected.filename;
  $("confirm-delete-button").disabled = false;
  $("confirm-delete-button").textContent = "Delete document";
  $("delete-dialog").showModal();
  $("cancel-delete-button").focus();
}

async function deleteDocument() {
  const selected = state.pendingDelete;
  if (!selected || state.deleting || !state.connected) return;
  const session = state.sessionVersion;
  state.deleting = true;
  updateClearExtractionsControls();
  $("confirm-delete-button").disabled = true;
  $("confirm-delete-button").textContent = "Deleting...";
  $("cancel-delete-button").disabled = true;
  try {
    await request(`/documents/${encodeURIComponent(selected.id)}`, { method: "DELETE" });
    if (session !== state.sessionVersion) return;
    state.documents = state.documents.filter((item) => item.id !== selected.id);
    $("delete-dialog").close();
    state.pendingDelete = null;
    if (state.selected?.id === selected.id) {
      state.selected = null;
      state.extraction = null;
      state.matching = null;
      state.selectionVersion += 1;
      resetChat();
      renderSelected();
      if (state.documents.length) await selectDocument(state.documents[0].id, true);
    }
    renderDocuments();
    loadAssessment();
    showNotice(`“${selected.filename}” and its saved results were deleted.`, "success");
  } catch (error) {
    if (session === state.sessionVersion) { $("delete-dialog").close(); reportError(error); }
  } finally {
    if (session === state.sessionVersion) {
      state.deleting = false;
      $("cancel-delete-button").disabled = false;
      $("confirm-delete-button").disabled = false;
      $("confirm-delete-button").textContent = "Delete document";
      setConnection(state.connected, $("connection-label").textContent);
    }
  }
}

async function downloadDocument() {
  const selected = state.selected;
  if (!selected) return;
  const session = state.sessionVersion;
  const selection = state.selectionVersion;
  $("download-button").disabled = true;
  $("download-button").textContent = "Preparing...";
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
  } catch (error) { if (session === state.sessionVersion) reportError(error); }
  finally {
    if (session === state.sessionVersion && selection === state.selectionVersion) $("download-button").disabled = !state.connected;
    $("download-button").textContent = "Download PDF";
  }
}

function addMessage(role, text, label) {
  $("chat-messages").querySelector(".assistant-intro")?.remove();
  const message = node("div", `chat-message ${role}`);
  message.append(node("span", "message-label", label), node("span", "message-body", text));
  if (role === "assistant") {
    const copy = node("button", "message-copy", "Copy answer");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(text); copy.textContent = "Copied"; }
      catch { copy.textContent = "Select the answer to copy"; }
    });
    message.append(copy);
  }
  $("chat-messages").append(message);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
  return message;
}

async function sendMessage(event) {
  event.preventDefault();
  const message = $("chat-input").value.trim();
  if (!message || state.chatting || state.loadingSelection || selectedDocumentExtracting() || state.clearingExtractions || !state.connected || !claudeConfigured()) return;
  const session = state.sessionVersion;
  const selection = state.selectionVersion;
  const version = ++state.chatVersion;
  const contextId = state.extraction ? state.selected?.id : null;
  const contextName = contextId ? state.selected.filename : "General question · no PDF attached";
  const controller = new AbortController();
  state.chatController = controller;
  state.chatting = true;
  addMessage("user", message, `YOU · ${contextName}`);
  $("chat-input").value = "";
  const pending = addMessage("pending", "Reading your question...", "MO");
  updateChatAvailability();
  try {
    const response = await request("/agent/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message, document_id: contextId }), controller });
    if (session !== state.sessionVersion || selection !== state.selectionVersion || version !== state.chatVersion) return;
    pending.remove();
    addMessage("assistant", response.reply, `MO · ${contextId ? "DOCUMENT ANSWER" : "GENERAL ANSWER"}`);
  } catch (error) {
    if (session !== state.sessionVersion || selection !== state.selectionVersion || version !== state.chatVersion || error.cancelled) return;
    pending.remove();
    if (error.status === 401 || error.status === 403) reportError(error);
    else { addMessage("error", friendlyError(error), "MESSAGE NOT COMPLETED"); $("chat-input").value = message; }
  } finally {
    if (session === state.sessionVersion && version === state.chatVersion) {
      state.chatting = false;
      state.chatController = null;
      updateChatAvailability();
      if (!$("chat-input").disabled) $("chat-input").focus({ preventScroll: true });
    }
  }
}

$("connection-button").addEventListener("click", () => $("connection-dialog").showModal());
$("close-connection").addEventListener("click", () => $("connection-dialog").close());
$("retry-connection-button").addEventListener("click", () => { $("connection-dialog").close(); connect(); });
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
  state.connecting = false;
  $("api-token").value = "";
  clearWorkspace();
  setConnection(false, "Connect workspace");
  showNotice();
  $("connection-dialog").close();
});
$("dismiss-notice").addEventListener("click", () => showNotice());
$("document-search").addEventListener("input", renderDocuments);
$("document-filter").addEventListener("change", renderDocuments);
$("clear-search-button").addEventListener("click", () => { $("document-search").value = ""; $("document-filter").value = "all"; renderDocuments(); $("document-search").focus(); });
$("file-input").addEventListener("change", (event) => uploadFiles(event.target.files));
$("welcome-upload").addEventListener("click", () => $("file-input").click());
$("refresh-button").addEventListener("click", refreshDocuments);
$("assessment-refresh").addEventListener("click", loadAssessment);
$("cancel-queue-button").addEventListener("click", cancelPendingUploads);
$("clear-extractions-button").addEventListener("click", openClearExtractionsDialog);
$("cancel-clear-extractions").addEventListener("click", () => $("clear-extractions-dialog").close());
$("confirm-clear-extractions").addEventListener("click", clearExtractions);
$("clear-extractions-dialog").addEventListener("cancel", (event) => { if (state.clearingExtractions) event.preventDefault(); });
$("clear-extractions-dialog").addEventListener("close", () => {
  if (!state.clearingExtractions && !$("clear-extractions-button").disabled && $("clear-extractions-button").offsetParent !== null) $("clear-extractions-button").focus({ preventScroll: true });
});
$("delete-button").addEventListener("click", openDeleteDialog);
$("cancel-delete-button").addEventListener("click", () => $("delete-dialog").close());
$("confirm-delete-button").addEventListener("click", deleteDocument);
$("delete-dialog").addEventListener("cancel", (event) => { if (state.deleting) event.preventDefault(); });
$("delete-dialog").addEventListener("close", () => { if (!state.deleting) state.pendingDelete = null; });
$("download-button").addEventListener("click", downloadDocument);
$("chat-form").addEventListener("submit", sendMessage);
$("chat-input").addEventListener("input", updateChatAvailability);
$("clear-chat-button").addEventListener("click", () => { resetChat(); if (!$("chat-input").disabled) $("chat-input").focus(); });
$("chat-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("chat-form").requestSubmit(); }
});
for (const button of document.querySelectorAll(".prompt-button")) button.addEventListener("click", () => { $("chat-input").value = button.dataset.prompt; updateChatAvailability(); $("chat-input").focus(); });
for (const button of document.querySelectorAll("[data-panel-switch]")) button.addEventListener("click", () => switchPanel(button.dataset.panelSwitch));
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
$("document-list").addEventListener("keydown", (event) => {
  if (!["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
  const buttons = [...$("document-list").querySelectorAll(".document-card")];
  const index = buttons.indexOf(document.activeElement);
  if (index < 0) return;
  event.preventDefault();
  const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : (index + (event.key === "ArrowDown" ? 1 : -1) + buttons.length) % buttons.length;
  buttons[next].focus();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey && !document.querySelector("dialog[open]") && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) { event.preventDefault(); switchPanel("documents", true); }
});
$("drop-zone").addEventListener("keydown", (event) => {
  if (event.target === $("drop-zone") && ["Enter", " "].includes(event.key)) { event.preventDefault(); if (state.connected && !state.uploading) $("file-input").click(); }
});
for (const name of ["dragenter", "dragover"]) $("drop-zone").addEventListener(name, (event) => { event.preventDefault(); if (state.connected && !state.uploading) $("drop-zone").classList.add("drag-over"); });
for (const name of ["dragleave", "drop"]) $("drop-zone").addEventListener(name, (event) => { event.preventDefault(); $("drop-zone").classList.remove("drag-over"); });
$("drop-zone").addEventListener("drop", (event) => uploadFiles(event.dataTransfer.files));
switchPanel(document.body.dataset.mobilePanel || "workspace");
selectTab("overview");
connect();
