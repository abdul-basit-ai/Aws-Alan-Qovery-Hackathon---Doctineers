"use strict";

const $ = id => document.getElementById(id);
const fields = ["name", "age", "sex", "date_of_birth"];
const state = {user:null,csrf:"",epoch:0,controllers:new Set(),documents:[],dashboard:null,profile:null,baseline:{},dirty:false,selected:null,extraction:null,selection:0,refresh:0,refreshing:false,uploading:false,extracting:null,mutation:false,queue:[],cancelQueue:false,authMode:"login",dialog:null};
const node = (tag, text, className) => { const result = document.createElement(tag); if (text !== undefined) result.textContent = String(text); if (className) result.className = className; return result; };
const button = (text, action, className="text-button") => { const result = node("button",text,className); result.type="button"; result.addEventListener("click",action); return result; };
const human = value => String(value || "Not provided").replaceAll("_"," ");
const initials = name => String(name || "You").trim().split(/\s+/).slice(0,2).map(part=>part[0]).join("").toUpperCase();
const patientPath = path => "/patient" + path;
const fileUrl = (id,page=1) => "/api/v1/patient/documents/" + encodeURIComponent(id) + "/file#page=" + page;
const busy = () => state.uploading || !!state.extracting || state.mutation || state.refreshing;
Object.assign(state,{doctors:[],careDoctor:null,careDirty:false,reviews:[],reviewDrafts:new Map(),doctorRefresh:0,doctorEvidence:null,evidenceRequest:0,polling:false});
const isDoctor = () => state.user?.role==="doctor";
const reviewIdentity = item => item.patient.id+":"+item.recommendation.review_key;

function notice(message,tone="info") { $("notice-text").textContent=message; $("notice").dataset.tone=tone; $("notice").hidden=!message; }
function errorText(error) { return error.name === "AbortError" ? "The request was interrupted. Please try again." : error.message || "Something went wrong. Please try again."; }
async function api(path,options={}) {
  const epoch=state.epoch;
  const controller=new AbortController(); state.controllers.add(controller);
  const headers=new Headers(options.headers || {});
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type","application/json");
  if (options.method && !["GET","HEAD"].includes(options.method) && state.csrf) headers.set("X-CSRF-Token",state.csrf);
  const timer=setTimeout(()=>controller.abort(),path.endsWith("/extract")?120000:45000);
  try {
    const response=await fetch("/api/v1"+path,{...options,headers,credentials:"same-origin",signal:controller.signal});
    if (!response.ok) {
      const data=await response.json().catch(()=>({}));
      if (response.status===401 && (path.startsWith("/patient")||path.startsWith("/doctor")) && epoch===state.epoch) clearSession("Your session expired. Sign in again to continue.");
      const error=new Error(typeof data.detail==="string" ? data.detail : "The request could not be completed ("+response.status+"). Please try again."); error.status=response.status; throw error;
    }
    if (response.status===204) return null;
    return options.blob ? response.blob() : response.json();
  } finally { clearTimeout(timer); state.controllers.delete(controller); }
}
function clearSession(message="") {
  state.epoch++; state.selection++; state.refresh++;
  for(const controller of state.controllers) controller.abort();
  state.controllers.clear();
  Object.assign(state,{user:null,csrf:"",documents:[],dashboard:null,profile:null,baseline:{},dirty:false,selected:null,extraction:null,refreshing:false,uploading:false,extracting:null,mutation:false,queue:[],dialog:null});
  Object.assign(state,{doctors:[],careDoctor:null,careDirty:false,reviews:[],reviewDrafts:new Map(),doctorRefresh:state.doctorRefresh+1,doctorEvidence:null,evidenceRequest:state.evidenceRequest+1,polling:false});
  $("doctor-reviews").replaceChildren();$("doctor-pdf-viewer").src="about:blank";$("doctor-evidence").hidden=true;$("doctor-screen").hidden=true;
  $("care-team-doctor").replaceChildren(node("option","No doctor selected"));$("care-team-doctor").firstChild.value="";
  for(const id of ["doctor-summary","doctor-error","doctor-evidence-title","doctor-evidence-status","care-team-status","care-team-error","care-team-guidance","dismissed-recommendations"])$(id).replaceChildren();
  for(const id of ["doctor-open-pdf","doctor-download-pdf"])$(id).removeAttribute("href");
  $("pdf-viewer").src="about:blank";
  $("app-screen").hidden=true; $("auth-screen").hidden=false;
  $("confirm-dialog").close(); $("auth-password").value="";
  $("confirm-action").disabled=false; $("cancel-confirm").disabled=false;
  $("auth-error").textContent=message; $("auth-error").hidden=!message;
  for(const id of ["recommendations-list","questions-list","document-list","extraction-content","profile-suggestions","upload-queue","dashboard-warnings","profile-warnings"]) $(id).replaceChildren();
  for(const field of fields) $("profile-"+field).value="";
  for(const id of ["account-name","account-initials","profile-display-name","profile-initials","profile-username","document-title","document-meta","confirm-detail","profile-error","profile-save-status"])$(id).textContent="";
  $("viewer-content").hidden=true; $("viewer-empty").hidden=false; $("queue-panel").hidden=true;
  notice("");
}
function setAuthMode(mode) {
  state.authMode=mode; const signup=mode==="signup";
  $("auth-title").textContent=signup?"Start your prevention journey":"Welcome back";
  $("auth-description").textContent=signup?"Create an account and add your records so Mo can identify prevention opportunities.":"Sign in to review your prevention insights and next steps.";
  $("signup-name-group").hidden=!signup; $("signup-name").required=signup; $("password-hint").hidden=!signup;
  $("signup-role-group").hidden=!signup;
  $("auth-password").minLength=signup?4:1; $("auth-password").autocomplete=signup?"new-password":"current-password";
  $("auth-submit").textContent=signup?"Create account":"Sign in";
  $("auth-error").hidden=true;
  document.querySelectorAll("[data-auth-mode]").forEach(item=>{const selected=item.dataset.authMode===mode; item.setAttribute("aria-selected",selected); item.tabIndex=selected?0:-1;});
}
async function activate(session) {
  clearSession(); state.user=session.user; state.csrf=session.csrf_token;
  $("auth-screen").hidden=true; $("app-screen").hidden=false;
  accountName(state.user.name);
  $("patient-navigation").hidden=isDoctor();$("doctor-screen").hidden=!isDoctor();
  for(const name of ["dashboard","documents","profile"])$("view-"+name).hidden=isDoctor()||name!=="dashboard";
  if(isDoctor()){ $("doctor-filter").value="pending";await refreshDoctorInbox(); }
  else {switchTab("dashboard");await refreshWorkspace();}
}
function accountName(name) {
  $("account-name").textContent=name; $("account-initials").textContent=initials(name);
  $("dashboard-greeting").textContent="Your prevention, "+String(name||"").split(" ")[0];
  $("profile-display-name").textContent=name; $("profile-initials").textContent=initials(name); $("profile-username").textContent="@"+state.user.username;
}
function switchTab(tab) {
  if(isDoctor())return;
  for(const name of ["dashboard","documents","profile"]) { const selected=name===tab; $("view-"+name).hidden=!selected; $("tab-"+name).setAttribute("aria-selected",selected); $("tab-"+name).tabIndex=selected?0:-1; }
}
function controls() {
  const locked=busy();
  for(const id of ["reset-button","delete-all-button","profile-delete-all-button","delete-button","extract-button","file-input","refresh-button"]) $(id).disabled=locked || (["reset-button","delete-all-button","profile-delete-all-button"].includes(id)&&!state.documents.length) || (["delete-button","extract-button"].includes(id)&&!state.selected);
  $("drop-zone").setAttribute("aria-disabled",locked);
  $("save-profile").disabled=locked||!state.dirty;
  for(const field of fields)$("profile-"+field).disabled=state.mutation;
  document.querySelectorAll("#profile-suggestions .text-button").forEach(item=>item.disabled=state.mutation);
  document.querySelectorAll(".answer-options button").forEach(item=>item.disabled=locked);
  $("cancel-queue").disabled=!state.uploading||state.cancelQueue;
  $("export-button").disabled=locked||!state.extraction;
  $("care-team-save").disabled=locked||!state.careDirty;
  $("care-team-doctor").disabled=state.mutation;
  $("doctor-refresh").disabled=locked;
  document.querySelectorAll(".review-form button,.review-form select,.review-form textarea").forEach(item=>item.disabled=state.mutation);
  document.querySelectorAll(".review-submit").forEach(item=>item.disabled=locked||item.dataset.stale==="true");
}
function warnings(target,items) { $(target).replaceChildren(...(items||[]).map(value=>node("p",value,"warning-box"))); }
function empty(title,text) { const box=node("div",undefined,"empty-state"); box.append(node("h3",title),node("p",text)); return box; }
async function refreshWorkspace() {
  if (!state.user||isDoctor()) return;
  const epoch=state.epoch, version=++state.refresh; state.refreshing=true; controls(); $("dashboard-loading").hidden=false;
  try {
    const [documents,dashboard,profile,doctors,care]=await Promise.all([api(patientPath("/documents")),api(patientPath("/dashboard")),api(patientPath("/profile")),api(patientPath("/doctors")),api(patientPath("/care-team"))]);
    if(epoch!==state.epoch||version!==state.refresh)return;
    state.documents=documents.documents; state.dashboard=dashboard; state.profile=profile;
    state.doctors=doctors.doctors;state.careDoctor=care.doctor;
    renderLibrary(); renderDashboard(); renderProfile();renderCareTeam();
  } catch(error) { if(epoch===state.epoch&&version===state.refresh) notice(errorText(error)+" Use Refresh to retry.","error"); }
  finally { if(epoch===state.epoch&&version===state.refresh) { state.refreshing=false; $("dashboard-loading").hidden=true; controls(); } }
}
function sourceButton(source,patient=null) {
  const page=Number.isInteger(source.source_page)&&source.source_page>0?source.source_page:1;
  return button((source.filename||"Original PDF")+" · page "+page,()=>patient?openDoctorEvidence(patient,source,page):openDocument(source.document_id,page),"source-link");
}
function criterionMark(status) {
  const mark=node("span",undefined,"criterion-check");
  mark.setAttribute("aria-hidden","true");
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 24 24");
  svg.setAttribute("fill","none");
  svg.setAttribute("stroke","currentColor");
  svg.setAttribute("stroke-width","2.2");
  svg.setAttribute("stroke-linecap","round");
  svg.setAttribute("stroke-linejoin","round");
  const path=document.createElementNS("http://www.w3.org/2000/svg","path");
  path.setAttribute("d",status==="met"?"m5 12 4 4L19 6":status==="not_met"?"m7 7 10 10M17 7 7 17":"M9 8a3 3 0 1 1 5 2.2c-1.2.8-2 1.3-2 3M12 17v.1");
  svg.append(path);mark.append(svg);return mark;
}
function recommendationCard(recommendation,patient=null) {
    const card=node("article",undefined,"recommendation-card");
    const top=node("div",undefined,"recommendation-top"); const severity=["review","information","routine","dismissed"].includes(recommendation.severity)?recommendation.severity:"routine";
    card.dataset.severity=severity;
    top.append(node("span",{review:"Clinical review",information:"More information needed",routine:"Routine",dismissed:"Dismissed"}[severity],"status-badge "+severity),node("span",human(recommendation.status),"muted small"));
    card.append(top,node("p",recommendation.patient_name||"Your records","recommendation-person"),node("h3",recommendation.title),node("p",recommendation.rationale,"recommendation-rationale"));
    if(recommendation.critical) card.append(node("p","Clinical review: "+human(recommendation.review_status||"pending"),"small danger-text"));
    const links=node("div",undefined,"source-links"), linked=new Set(); for(const source of recommendation.sources||[]){const key=source.document_id+":"+source.source_page;if(!linked.has(key)){links.append(sourceButton(source,patient));linked.add(key);}}
    if(links.childNodes.length) card.append(node("p","Supporting documents","source-label"),links);
    const details=node("details",undefined,"recommendation-details"); details.append(node("summary","Why this recommendation?"));
    const guidelines=(recommendation.evidence||[]).filter(evidence=>evidence.citation||evidence.title||evidence.guideline_id).slice().sort((a,b)=>Number(/^\s*FIB-4\s*=/i.test(b.citation||""))-Number(/^\s*FIB-4\s*=/i.test(a.citation||"")));
    if(guidelines.length)details.append(guidelineCitation(guidelines[0]));
    const seenQuotes=new Set();
    const sources=(recommendation.sources||[]).filter(source=>{
      if(!source.source_quote)return false;
      const key=source.document_id+":"+source.source_page+":"+source.source_quote.replace(/\s+/g," ").trim();
      if(seenQuotes.has(key))return false;seenQuotes.add(key);return true;
    }).sort((a,b)=>reportNarrativePriority(b)-reportNarrativePriority(a));
    if(sources.length){const excerpts=node("section",undefined,"report-excerpts");excerpts.append(node("h4","From your reports"));for(const source of sources.slice(0,2))excerpts.append(reportExcerpt(source,patient));details.append(excerpts);}
    const criteria=node("ul",undefined,"criteria-list");
    for(const criterion of recommendation.criteria||[]) {
      const status=["met","not_met"].includes(criterion.status)?criterion.status:"unknown";
      const row=node("li",undefined,"criterion-row");row.dataset.state=status;
      const copy=node("div",undefined,"criterion-copy");
      copy.append(node("strong",criterion.label||criterion.name||criterion.id||"Criterion"),node("p",{met:"Met",not_met:"Not met",unknown:"Not enough information"}[status],"criterion-status"));
      const detail=criterion.detail||criterion.reason||criterion.description||criterion.note;
      if(detail)copy.append(node("p",detail,"criterion-detail"));
      row.append(criterionMark(status),copy);criteria.append(row);
    }
    if(criteria.childNodes.length){const group=node("details",undefined,"explanation-group criteria-group");group.append(node("summary","Review criteria ("+criteria.childNodes.length+")"),criteria);details.append(group);}
    if(sources.length>2){const group=node("details",undefined,"explanation-group additional-evidence");group.append(node("summary","More report evidence ("+(sources.length-2)+")"));for(const source of sources.slice(2))group.append(reportExcerpt(source,patient));details.append(group);}
    if(guidelines.length>1){const group=node("details",undefined,"explanation-group additional-guidelines");group.append(node("summary","More guideline references ("+(guidelines.length-1)+")"));for(const guideline of guidelines.slice(1))group.append(guidelineCitation(guideline));details.append(group);}
    if(recommendation.confidence!==null&&recommendation.confidence!==undefined) details.append(node("p","Reported confidence: "+recommendation.confidence,"confidence-note"));
    card.append(details);
    const feedback=clinicalFeedback(recommendation.clinical_review);if(feedback)card.append(feedback);
    return card;
}
function guidelineCitation(evidence) {
  const paragraph=node("p",evidence.citation||evidence.title||evidence.guideline_id,"guideline-list");
  if(evidence.source_url){try{const url=new URL(evidence.source_url);if(["https:","http:"].includes(url.protocol)){const link=node("a","Read guideline","source-link");link.href=url.href;link.target="_blank";link.rel="noopener noreferrer";paragraph.append(" ",link);}}catch{}}
  return paragraph;
}
function reportNarrativePriority(source) {
  const text=source.source_quote.normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
  return /medicaux|antecedents|medical history|past history|history of/.test(text)?2:/diabete|diabetes|asthme|asthma/.test(text)?1:0;
}
function reportExcerpt(source,patient) {
  const proof=node("div",undefined,"report-excerpt"),quote=source.source_quote,limit=260;
  proof.append(node("blockquote",quote.length>limit?quote.slice(0,limit).trimEnd()+"…":quote,"source-quote"));
  if(quote.length>limit){const full=node("details",undefined,"full-report-quote");full.append(node("summary","Read full report excerpt"),node("blockquote",quote,"source-quote"));proof.append(full);}
  proof.append(sourceButton(source,patient));return proof;
}
function clinicalFeedback(review) {
  if(!review)return null;
  const box=node("section",undefined,"clinical-review-feedback");
  box.append(node("strong",(review.doctor?.name||"Your doctor")+" · "+human(review.decision)),node("p",review.comment));
  const date=new Date(review.reviewed_at);if(!Number.isNaN(date.getTime()))box.append(node("p","Reviewed "+date.toLocaleString(),"muted small"));
  return box;
}
function renderCareGuidance() {
  const target=$("care-team-guidance");target.replaceChildren();
  const doctor=state.dashboard?.care_team?.doctor??state.careDoctor;
  target.append(node("p",doctor?"Your clinical reviews are shared with "+doctor.name+". New decisions appear here automatically.":"Choose a doctor in Profile to review flagged recommendations and their evidence."));
  target.append(button(doctor?"Manage care team":"Choose your doctor",()=>{switchTab("profile");$("care-team-doctor").focus();}));
}
function renderCareTeam() {
  const selected=state.careDirty?$("care-team-doctor").value:state.careDoctor?.id||"";
  const select=$("care-team-doctor");select.replaceChildren();const none=node("option","No doctor selected");none.value="";select.append(none);
  for(const doctor of state.doctors){const option=node("option",doctor.name+" (@"+doctor.username+")");option.value=doctor.id;select.append(option);}
  if(selected&&!state.doctors.some(doctor=>doctor.id===selected)){const option=node("option","Previously selected doctor is unavailable");option.value=selected;option.disabled=true;select.append(option);}
  select.value=selected;
  $("care-team-status").textContent=state.careDirty?"Unsaved care-team change.":state.careDoctor?"Assigned to "+state.careDoctor.name+". Only this doctor can access your clinical review evidence.":"No doctor assigned. Your documents are not shared with a doctor.";
  controls();
}
async function saveCareTeam(event) {
  event.preventDefault();if(busy()||!state.careDirty)return;
  const epoch=state.epoch,doctor_id=$("care-team-doctor").value||null;state.mutation=true;controls();$("care-team-error").hidden=true;
  try {
    const result=await api(patientPath("/care-team"),{method:"PUT",body:JSON.stringify({doctor_id})});
    if(epoch!==state.epoch)return;state.careDoctor=result.doctor;state.careDirty=false;
    if(state.dashboard)state.dashboard.care_team=result;renderCareTeam();renderCareGuidance();await refreshWorkspace();
    notice(result.doctor?"Care team saved. Current critical recommendations are available to "+result.doctor.name+".":"Doctor access removed. Your documents are no longer shared with the previous doctor.");
  } catch(error) {if(epoch===state.epoch){$("care-team-error").textContent=errorText(error)+" Save again to retry.";$("care-team-error").hidden=false;}}
  finally{if(epoch===state.epoch){state.mutation=false;controls();}}
}
function renderDashboard() {
  const data=state.dashboard||{}, summary=data.summary||{};
  $("summary-documents").textContent=summary.documents_total||0; $("summary-extracted").textContent=(summary.documents_extracted||0)+" extracted";
  $("summary-recommendations").textContent=summary.recommendations||0; $("summary-review").textContent=summary.needs_review||0;
  warnings("dashboard-warnings",data.warnings); const list=$("recommendations-list"); list.replaceChildren();
  const dismissed=$("dismissed-recommendations");dismissed.replaceChildren();
  for(const recommendation of data.recommendations||[]) {
    const card=recommendationCard(recommendation);
    (recommendation.status==="dismissed"||recommendation.severity==="dismissed"?dismissed:list).append(card);
  }
  $("dismissed-section").hidden=!dismissed.childNodes.length;
  renderCareGuidance();
  if(!list.childNodes.length)list.append(empty("Your prevention insights will appear here",state.documents.length?"Mo needs extracted information to assess the supported prevention pathways. Extract your reports to start; missing evidence may limit the assessment.":"Start by adding your medical PDFs in Documents. Mo will review them for prevention opportunities and show the evidence behind each insight."));
  const questions=$("questions-list"); questions.replaceChildren();
  for(const question of data.questions||[]) {
    const box=node("div",undefined,"question"); box.append(node("p",question.patient_name||"Your records","question-person"),node("p",question.text));
    const options=node("div",undefined,"answer-options");
    for(const answer of ["yes","no","unknown"]) { const choice=button(answer==="unknown"?"Not sure":answer[0].toUpperCase()+answer.slice(1),()=>saveAnswer(question,answer),"button secondary"); choice.setAttribute("aria-pressed",question.answer===answer); options.append(choice); }
    box.append(options); questions.append(box);
  }
  if(!questions.childNodes.length)questions.append(node("p","Mo has no follow-up questions for you right now.","muted small"));
  const date=new Date(data.generated_at); $("dashboard-updated").textContent=Number.isNaN(date.getTime())?"":"Updated "+date.toLocaleString(); controls();
}
async function refreshDoctorInbox() {
  if(!isDoctor())return;
  const epoch=state.epoch,version=++state.doctorRefresh;state.refreshing=true;controls();$("doctor-loading").hidden=false;$("doctor-error").hidden=true;
  try {
    const data=await api("/doctor/reviews");if(epoch!==state.epoch||version!==state.doctorRefresh)return;
    state.reviews=data.reviews;
    const current=new Set(state.reviews.map(reviewIdentity));for(const key of state.reviewDrafts.keys())if(!current.has(key))state.reviewDrafts.delete(key);
    $("doctor-summary").textContent=(data.summary?.pending||0)+" awaiting review · "+(data.summary?.reviewed||0)+" reviewed";
    if(state.doctorEvidence&&!state.reviews.some(item=>item.patient.id===state.doctorEvidence.patientId&&(item.recommendation.sources||[]).some(source=>source.document_id===state.doctorEvidence.documentId)))closeDoctorEvidence();
    renderDoctorReviews();
  } catch(error) {
    if(epoch===state.epoch&&version===state.doctorRefresh){$("doctor-error").textContent=errorText(error)+" Use Refresh inbox to retry.";$("doctor-error").hidden=false;if([403,404].includes(error.status)){state.reviews=[];state.reviewDrafts.clear();renderDoctorReviews();closeDoctorEvidence();}}
  } finally {if(epoch===state.epoch&&version===state.doctorRefresh){state.refreshing=false;$("doctor-loading").hidden=true;controls();}}
}
function reviewDraft(item) {
  const key=reviewIdentity(item),recommendation=item.recommendation;
  let draft=state.reviewDrafts.get(key);
  if(!draft||!draft.dirty){draft={decision:recommendation.clinical_review?.decision||"critical",comment:recommendation.clinical_review?.comment||"",version:recommendation.evidence_version,dirty:false,stale:false,error:""};state.reviewDrafts.set(key,draft);}
  else if(draft.version!==recommendation.evidence_version)draft.stale=true;
  return draft;
}
function doctorReviewCard(item) {
  const recommendation=item.recommendation,draft=reviewDraft(item),key=reviewIdentity(item);
  const card=recommendationCard(recommendation,item.patient);card.classList.add("doctor-review-card");card.dataset.reviewKey=recommendation.review_key;card.dataset.identity=key;
  card.prepend(node("p",item.patient.name+" · @"+item.patient.username,"doctor-patient-identity"));
  card.append(node("p","Original automated finding: "+human(recommendation.model_status||recommendation.status)+". Evidence and criteria above remain available for your review.","muted small"));
  const form=node("form",undefined,"review-form");form.dataset.identity=key;
  const decisionField=node("label",undefined,"field");decisionField.append(node("span","Your assessment"));
  const decision=node("select");decision.name="decision";
  for(const [value,label] of [["critical","Critical · clinical review needed"],["routine","Routine · recommended, not critical"],["dismissed","Dismissed · wrongly flagged or not needed"]]){const option=node("option",label);option.value=value;decision.append(option);}
  decision.value=draft.decision;decisionField.append(decision);
  const commentField=node("label",undefined,"field");commentField.append(node("span","Comment for the patient"));
  const comment=node("textarea");comment.name="comment";comment.rows=4;comment.maxLength=2000;comment.required=true;comment.value=draft.comment;comment.placeholder="Explain your decision and the next step for the patient.";commentField.append(comment);
  const status=node("p",draft.stale?"The evidence changed. Read the current sources before submitting. Your draft is preserved.":draft.dirty?"Unsaved review draft.":"Your decision and comment will appear on the patient's dashboard.","review-draft-status muted small");status.setAttribute("role","status");
  const error=node("p",draft.error,"inline-error review-error");error.hidden=!draft.error;error.setAttribute("role","alert");
  const submit=node("button",recommendation.clinical_review?"Update review":"Share review with patient","button primary review-submit");submit.type="submit";submit.dataset.stale=String(draft.stale);
  const actions=node("div",undefined,"review-actions");actions.append(submit);
  if(draft.stale)actions.append(button("I have reviewed the latest evidence",()=>{const current=state.reviews.find(entry=>reviewIdentity(entry)===key);if(!current)return;draft.version=current.recommendation.evidence_version;draft.stale=false;draft.error="";card.dataset.signature="";renderDoctorReviews();},"button secondary"));
  const changed=()=>{draft.decision=decision.value;draft.comment=comment.value;draft.dirty=true;status.textContent=draft.stale?"Evidence changed. Review the latest sources before submitting.":"Unsaved review draft.";};
  decision.addEventListener("change",changed);comment.addEventListener("input",changed);
  form.addEventListener("submit",event=>{event.preventDefault();changed();if(!comment.value.trim()){error.textContent="Add a comment explaining your decision.";error.hidden=false;comment.focus();return;}saveDoctorReview(item);});
  form.append(decisionField,commentField,status,error,actions);card.append(form);return card;
}
function renderDoctorReviews() {
  const target=$("doctor-reviews"),filter=$("doctor-filter").value;
  const items=state.reviews.filter(item=>filter==="all"||(filter==="reviewed")===!!item.recommendation.clinical_review);
  const active=document.activeElement,activeKey=active?.closest(".doctor-review-card")?.dataset.identity,activeName=active?.name,start=active?.selectionStart,end=active?.selectionEnd;
  const existing=new Map(Array.from(target.querySelectorAll(".doctor-review-card"),card=>[card.dataset.identity,card]));
  const keys=new Set(items.map(reviewIdentity));for(const child of Array.from(target.children))if(!keys.has(child.dataset.identity))child.remove();
  items.forEach((item,index)=>{
    const key=reviewIdentity(item),draft=reviewDraft(item),signature=JSON.stringify(item)+":"+draft.stale+":"+draft.error;
    let card=existing.get(key);if(!card||card.dataset.signature!==signature){const replacement=doctorReviewCard(item);replacement.dataset.signature=signature;if(card?.isConnected)card.replaceWith(replacement);card=replacement;}
    if(target.children[index]!==card)target.insertBefore(card,target.children[index]||null);
  });
  if(!items.length)target.append(empty(filter==="reviewed"?"No completed reviews yet":"Nothing waiting in this view",state.reviews.length?"Choose another filter to see your other reviews.":"When a patient selects you, their current critical recommendations and supporting documents will appear here."));
  if(activeKey&&activeName){const card=Array.from(target.children).find(item=>item.dataset.identity===activeKey),field=card?.querySelector('[name="'+activeName+'"]');if(field&&field!==document.activeElement){field.focus({preventScroll:true});if(typeof start==="number"&&field.setSelectionRange)field.setSelectionRange(start,end);}}
  controls();
}
async function saveDoctorReview(item) {
  if(busy()||!isDoctor())return;
  const key=reviewIdentity(item),draft=state.reviewDrafts.get(key);if(!draft||draft.stale)return;
  const epoch=state.epoch;state.mutation=true;controls();
  try {
    await api("/doctor/patients/"+encodeURIComponent(item.patient.id)+"/reviews/"+encodeURIComponent(item.recommendation.review_key),{method:"PUT",body:JSON.stringify({decision:draft.decision,comment:draft.comment.trim(),evidence_version:draft.version})});
    if(epoch!==state.epoch)return;state.reviewDrafts.delete(key);await refreshDoctorInbox();notice("Review saved. The patient can now see your decision and comment.");
  } catch(error) {
    if(epoch!==state.epoch)return;
    draft.error=error.status===409?"The evidence changed before this review was saved. Review the latest evidence, then submit again.":errorText(error)+" Your draft is preserved.";
    if(error.status===409){draft.stale=true;await refreshDoctorInbox();}
    else if(error.status===404){await refreshDoctorInbox();notice("This review is no longer available or assigned to you.","error");}
    renderDoctorReviews();
  } finally {if(epoch===state.epoch){state.mutation=false;controls();}}
}
function closeDoctorEvidence() {state.evidenceRequest++;state.doctorEvidence=null;$("doctor-pdf-viewer").src="about:blank";$("doctor-evidence").hidden=true;$("doctor-evidence-title").textContent="";$("doctor-evidence-status").textContent="";$("doctor-open-pdf").removeAttribute("href");$("doctor-download-pdf").removeAttribute("href");}
async function openDoctorEvidence(patient,source,page) {
  if(!isDoctor())return;const epoch=state.epoch,version=++state.evidenceRequest;
  state.doctorEvidence={patientId:patient.id,documentId:source.document_id};
  $("doctor-evidence").hidden=false;$("doctor-evidence-title").textContent=patient.name+" · "+source.filename;$("doctor-evidence-status").textContent="Checking access to the original PDF…";$("doctor-pdf-viewer").src="about:blank";
  const path="/doctor/patients/"+encodeURIComponent(patient.id)+"/documents/"+encodeURIComponent(source.document_id)+"/file";
  try {
    await api(path,{blob:true});if(epoch!==state.epoch||version!==state.evidenceRequest)return;
    $("doctor-pdf-viewer").src="/api/v1"+path+"#page="+page;$("doctor-open-pdf").href="/api/v1"+path+"#page="+page;$("doctor-download-pdf").href="/api/v1"+path+"?download=true";$("doctor-evidence-status").textContent="Original PDF · page "+page;$("doctor-evidence").scrollIntoView({block:"start",behavior:"smooth"});
  } catch(error) {if(epoch===state.epoch&&version===state.evidenceRequest){closeDoctorEvidence();notice(errorText(error)+" Refresh the inbox to check current access.","error");}}
}
async function pollReviews() {
  if(!state.user||document.visibilityState!=="visible"||busy()||state.polling||$("confirm-dialog").open)return;
  const epoch=state.epoch;state.polling=true;
  try {if(isDoctor())await refreshDoctorInbox();else await refreshWorkspace();}
  finally{if(epoch===state.epoch)state.polling=false;}
}
async function saveAnswer(question,answer) {
  if(busy())return; const epoch=state.epoch; state.mutation=true; controls();
  try {const dashboard=await api(patientPath("/assessment/patients/"+encodeURIComponent(question.patient_key)+"/answers/"+encodeURIComponent(question.id)),{method:"PUT",body:JSON.stringify({answer})}); if(epoch!==state.epoch)return; state.dashboard=dashboard;renderDashboard();notice("Your answer is saved and your prevention insights are updated.");}
  catch(error){if(epoch===state.epoch)notice(errorText(error)+" Select your answer again to retry.","error");}
  finally{if(epoch===state.epoch){state.mutation=false;controls();}}
}
function renderLibrary() {
  $("document-count").textContent=state.documents.length; $("library-count").textContent=state.documents.length+" files";
  const query=$("document-search").value.trim().toLowerCase(), list=$("document-list");list.replaceChildren();
  for(const doc of state.documents.filter(item=>item.filename.toLowerCase().includes(query))) {
    const item=button("",()=>openDocument(doc.id),"document-item"); item.setAttribute("aria-pressed",state.selected?.id===doc.id);
    const content=node("span",undefined,"document-item-content");content.append(node("strong",doc.filename),node("span",human(doc.status)+" · "+Math.max(1,Math.round(doc.size_bytes/1024))+" KB"));item.append(node("span","PDF","document-icon"),content);list.append(item);
  }
  if(!list.childNodes.length)list.append(empty(query?"No matching documents":"Your library is empty",query?"Try a different filename.":"Add a PDF to get started."));
}
async function openDocument(id,page=1) {
  if(!state.user)return;switchTab("documents");const epoch=state.epoch,version=++state.selection;
  state.selected=state.documents.find(doc=>doc.id===id)||{id,filename:"Opening document…"};state.extraction=null;
  $("viewer-empty").hidden=true;$("viewer-content").hidden=false;$("viewer-loading").hidden=false;$("pdf-viewer").src="about:blank";$("document-title").textContent=state.selected.filename;$("extraction-content").replaceChildren();renderLibrary();controls();
  try {
    const [doc,extraction]=await Promise.all([api(patientPath("/documents/"+encodeURIComponent(id))),api(patientPath("/documents/"+encodeURIComponent(id)+"/extraction")).catch(error=>{if(error.status===404)return null;throw error;})]);
    if(epoch!==state.epoch||version!==state.selection)return;
    state.selected=doc;state.extraction=extraction;$("document-title").textContent=doc.filename;$("document-meta").textContent=Math.max(1,Math.round(doc.size_bytes/1024))+" KB · "+human(doc.status);
    $("pdf-viewer").src=fileUrl(id,page);$("open-pdf").href=fileUrl(id,page);$("download-pdf").href="/api/v1/patient/documents/"+encodeURIComponent(id)+"/file?download=true";$("pdf-page-label").textContent="Original PDF · page "+page;
    renderExtraction();renderLibrary();$("viewer-content").scrollIntoView({block:"start",behavior:"smooth"});
  }catch(error){if(epoch===state.epoch&&version===state.selection)notice(errorText(error)+" Select the document to retry.","error");}
  finally{if(epoch===state.epoch&&version===state.selection){$("viewer-loading").hidden=true;controls();}}
}
function renderExtraction() {
  const data=state.extraction, content=$("extraction-content");content.replaceChildren();$("extract-button").textContent=data?"Re-extract PDF":"Extract PDF";
  $("extraction-status").textContent=data?((data.warnings||[]).length?"Extracted · source review needed":"Extracted from this PDF"):"No extracted information yet. The original PDF is preserved.";
  if(!data){content.append(node("p","Extract this report so Mo can include its information in your prevention assessment.","muted small"));controls();return;}
  for(const warning of data.warnings||[])content.append(node("p",warning,"warning-box"));
  for(const observation of data.observations||[]) {const row=node("div",undefined,"observation");row.append(node("strong",observation.name),node("span",String(observation.value??"")+" "+(observation.unit||""),"observation-value"),sourceButton({...observation,document_id:state.selected.id,filename:"View source"}));content.append(row);}
  for(const page of data.pages||[]) {const details=node("details",undefined,"extraction-text");details.append(node("summary","Page "+page.page+" · extracted text"),node("pre",page.text||"No readable text detected. Source review or OCR is needed."));content.append(details);}
  controls();
}
function renderProfile() {
  const profile=state.profile;if(!profile)return;
  if(!state.dirty) {for(const field of fields){const value=profile[field]??"";$("profile-"+field).value=value;state.baseline[field]=String(value);}accountName(profile.name||state.user.name);}
  for(const field of fields)$("source-"+field).textContent=profile.field_sources?.[field]==="manual"?"Entered by you":profile.field_sources?.[field]==="document"?"From your documents":"Not provided";
  warnings("profile-warnings",profile.warnings);const target=$("profile-suggestions");target.replaceChildren();
  for(const suggestion of profile.suggestions||[]) {
    if(!fields.includes(suggestion.field))continue;
    const box=node("div",undefined,"suggestion");box.append(node("p",human(suggestion.field),"suggestion-label"),node("strong",suggestion.value,"suggestion-value"),sourceButton(suggestion));
    if(suggestion.source_quote)box.append(node("p",suggestion.source_quote,"muted small"));
    box.append(button("Use value",()=>{$("profile-"+suggestion.field).value=suggestion.value??"";profileChanged();$("profile-"+suggestion.field).focus();notice("Suggested value added to your draft. Save your profile to confirm.");}));target.append(box);
  }
  if(!target.childNodes.length)target.append(node("p","Detected details will appear here after you add and extract your documents.","muted small"));controls();
}
function profileChanged(){state.dirty=fields.some(field=>$("profile-"+field).value!==state.baseline[field]);$("profile-save-status").textContent=state.dirty?"You have unsaved changes.":"Your changes are saved only when you confirm.";controls();}
async function saveProfile(event) {
  event.preventDefault();if(busy()||!state.dirty)return;const epoch=state.epoch,patch={};
  for(const field of fields){const value=$("profile-"+field).value;if(value!==state.baseline[field])patch[field]=field==="age"?(value===""?null:Number(value)):(value||null);}
  state.mutation=true;controls();$("profile-error").hidden=true;
  try{const profile=await api(patientPath("/profile"),{method:"PATCH",body:JSON.stringify(patch)});if(epoch!==state.epoch)return;state.profile=profile;state.dirty=false;state.user.name=profile.name;renderProfile();$("profile-save-status").textContent="Profile saved.";await refreshWorkspace();}
  catch(error){if(epoch===state.epoch){$("profile-error").textContent=errorText(error);$("profile-error").hidden=false;}}
  finally{if(epoch===state.epoch){state.mutation=false;controls();}}
}
function renderQueue(){const target=$("upload-queue");target.replaceChildren();for(const entry of state.queue){const row=node("div",undefined,"queue-item");row.dataset.state=entry.status;row.append(node("span",entry.file.name,"queue-name"),node("span",entry.label,"queue-status"));target.append(row);}const done=state.queue.filter(entry=>!["pending","uploading","extracting"].includes(entry.status)).length;$("queue-panel").hidden=!state.queue.length;const review=state.queue.filter(entry=>entry.status==="review").length,failed=state.queue.filter(entry=>["error","extraction-error"].includes(entry.status)).length;$("queue-summary").textContent=done+" of "+state.queue.length+" processed"+(review?" ? "+review+" need review":"")+(failed?" ? "+failed+" failed; see per-file results":"");$("queue-progress").max=state.queue.length||1;$("queue-progress").value=done;$("queue-details").open=state.uploading;controls();}
async function uploadFiles(files) {
  if(busy()||!state.user)return;if(files.length>20){notice("Choose up to 20 PDF files per batch.","error");return;}if(!files.length)return;
  const epoch=state.epoch;state.uploading=true;state.cancelQueue=false;state.queue=Array.from(files,file=>({file,status:"pending",label:"Pending"}));renderQueue();
  for(const entry of state.queue){
    if(epoch!==state.epoch)return;
    if(state.cancelQueue){entry.status="cancelled";entry.label="Cancelled";renderQueue();continue;}
    if(!/\.pdf$/i.test(entry.file.name)){entry.status="error";entry.label="PDF files only";renderQueue();continue;}
    entry.status="uploading";entry.label="Uploading…";renderQueue();let uploaded;
    try {const data=new FormData();data.append("file",entry.file);uploaded=await api(patientPath("/documents"),{method:"POST",body:data});if(epoch!==state.epoch)return;state.documents.unshift(uploaded);renderLibrary();entry.status="extracting";entry.label="Extracting…";renderQueue();const extracted=await api(patientPath("/documents/"+encodeURIComponent(uploaded.id)+"/extract"),{method:"POST"});if(epoch!==state.epoch)return;const review=(extracted.warnings||[]).length||!(extracted.pages||[]).some(page=>page.text?.trim());entry.status=review?"review":"success";entry.label=review?"Extracted · review needed":"Extracted";if(state.selected?.id===uploaded.id)await openDocument(uploaded.id);}
    catch(error){if(epoch!==state.epoch)return;entry.status=uploaded?"extraction-error":"error";entry.label=(uploaded?"Uploaded · extraction failed. Select to retry. ":"Upload failed. ")+errorText(error);}
    renderQueue();
  }
  if(epoch!==state.epoch)return;state.uploading=false;renderQueue();await refreshWorkspace();
}
async function extractSelected(){if(busy()||!state.selected)return;const id=state.selected.id,epoch=state.epoch,selection=state.selection;state.extracting=id;controls();$("extraction-status").textContent="Extracting this PDF…";try{const data=await api(patientPath("/documents/"+encodeURIComponent(id)+"/extract"),{method:"POST"});if(epoch!==state.epoch)return;if(selection===state.selection){state.extraction=data;renderExtraction();}await refreshWorkspace();notice((data.warnings||[]).length?"Extraction complete. Review the source warnings.":"Extraction complete. Mo has updated your prevention insights.");}catch(error){if(epoch===state.epoch){notice(errorText(error)+" The original is preserved; use Extract PDF to retry.","error");if(selection===state.selection)renderExtraction();}}finally{if(epoch===state.epoch){state.extracting=null;controls();}}}
async function exportSelected(){if(busy()||!state.selected)return;const doc=state.selected,epoch=state.epoch;try{const blob=await api(patientPath("/documents/"+encodeURIComponent(doc.id)+"/artifact"),{blob:true});if(epoch!==state.epoch)return;const url=URL.createObjectURL(blob),anchor=node("a");anchor.href=url;anchor.download=doc.filename.replace(/\.pdf$/i,"").replace(/[^a-zA-Z0-9_.-]/g,"_")+".json";document.body.append(anchor);anchor.click();anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(error){if(epoch===state.epoch)notice(error.status===404?"A full JSON artifact is not available. Re-extract this PDF, then export again.":errorText(error),"error");}}
function confirmAction(kind) {
  if(busy())return;
  const selected=state.selected;
  if(kind==="delete"&&!selected)return;
  if(kind==="deleteall"&&!state.documents.length)return;
  const copy={
    reset:{title:"Clear extracted data?",description:"Remove all extracted text, observations, full JSON artifacts, matching results and saved prevention answers from your account.",detail:"Your uploaded PDFs remain available for re-extraction. Previously exported files are unaffected.",action:"Clear extracted data"},
    delete:{title:"Delete this document?",description:"Remove this original PDF and its extracted information from your account.",detail:selected?.filename,action:"Delete document"},
    deleteall:{title:"Delete all documents?",description:"Permanently delete every original PDF, all extracted information, matching results and saved prevention answers from your account.",detail:state.documents.length+" documents will be deleted. Your account and saved personal details remain. This cannot be undone; previously exported files are unaffected.",action:"Delete all documents"}
  }[kind];
  state.dialog={kind,id:selected?.id,epoch:state.epoch,opener:document.activeElement};
  $("confirm-title").textContent=copy.title;$("confirm-description").textContent=copy.description;$("confirm-detail").textContent=copy.detail;
  $("confirm-error").hidden=true;$("confirm-action").textContent=copy.action;$("confirm-dialog").showModal();$("cancel-confirm").focus();
}
function closeDialog(){const opener=state.dialog?.opener;$("confirm-dialog").close();state.dialog=null;opener?.focus();}
async function executeConfirmation() {
  const action=state.dialog;if(!action||busy())return;
  state.mutation=true;controls();$("confirm-action").disabled=true;$("cancel-confirm").disabled=true;$("confirm-error").hidden=true;
  try {
    const path=action.kind==="reset"?"/extractions":action.kind==="deleteall"?"/documents":"/documents/"+encodeURIComponent(action.id);
    await api(patientPath(path),{method:"DELETE"});
    if(action.epoch!==state.epoch)return;
    state.refresh++;state.selection++;state.extraction=null;state.dashboard=null;
    if(action.kind!=="deleteall")state.dirty=false;
    state.profile=null;$("profile-suggestions").replaceChildren();$("profile-warnings").replaceChildren();
    if(action.kind==="deleteall") {
      state.documents=[];state.queue=[];renderQueue();renderLibrary();$("document-search").value="";
      $("extraction-content").replaceChildren();$("document-title").textContent="";$("document-meta").textContent="";
      $("download-pdf").removeAttribute("href");$("open-pdf").removeAttribute("href");
    }
    renderDashboard();
    if(action.kind==="deleteall"||(action.kind==="delete"&&state.selected?.id===action.id)) {
      state.selected=null;$("pdf-viewer").src="about:blank";$("viewer-content").hidden=true;$("viewer-empty").hidden=false;
    } else if(state.selected)renderExtraction();
    closeDialog();await refreshWorkspace();
    notice(action.kind==="deleteall"?"All documents and their extracted information have been deleted. Your account and personal details are kept.":action.kind==="reset"?"Extracted data and saved prevention answers cleared. Your original PDFs are still available.":"Document deleted.");
  } catch(error) {
    if(action.epoch===state.epoch){$("confirm-error").textContent=errorText(error)+" Please retry.";$("confirm-error").hidden=false;}
  } finally {
    if(action.epoch===state.epoch){state.mutation=false;$("confirm-action").disabled=false;$("cancel-confirm").disabled=false;controls();}
  }
}

document.querySelectorAll("[data-auth-mode]").forEach(item=>item.addEventListener("click",()=>setAuthMode(item.dataset.authMode)));
document.querySelectorAll("[data-tab]").forEach(item=>item.addEventListener("click",()=>switchTab(item.dataset.tab)));
document.querySelectorAll('[role="tablist"]').forEach(list=>list.addEventListener("keydown",event=>{const tabs=Array.from(list.querySelectorAll('[role="tab"]'));const index=tabs.indexOf(document.activeElement);if(index<0||!["ArrowRight","ArrowLeft","Home","End"].includes(event.key))return;event.preventDefault();const next=event.key==="Home"?0:event.key==="End"?tabs.length-1:(index+(event.key==="ArrowRight"?1:-1)+tabs.length)%tabs.length;tabs[next].click();tabs[next].focus();}));
$("auth-form").addEventListener("submit",async event=>{event.preventDefault();state.epoch++;for(const controller of state.controllers)controller.abort();const epoch=state.epoch;const payload={username:$("auth-username").value.trim(),password:$("auth-password").value};if(state.authMode==="signup"){payload.name=$("signup-name").value.trim();payload.role=$("signup-role").value;}$("auth-submit").disabled=true;$("auth-error").hidden=true;try{const session=await api("/auth/"+state.authMode,{method:"POST",body:JSON.stringify(payload)});if(epoch===state.epoch)await activate(session);}catch(error){if(epoch===state.epoch){$("auth-error").textContent=errorText(error);$("auth-error").hidden=false;}}finally{$("auth-submit").disabled=false;}});
$("logout-button").addEventListener("click",async()=>{const epoch=state.epoch;$("logout-button").disabled=true;try{await api("/auth/logout",{method:"POST"});if(epoch===state.epoch)clearSession();}catch(error){if(epoch===state.epoch){if(error.status===401)clearSession();else notice(errorText(error)+" Sign out again to retry.","error");}}finally{$("logout-button").disabled=false;}});
$("refresh-button").addEventListener("click",refreshWorkspace);$("dismiss-notice").addEventListener("click",()=>notice(""));$("document-search").addEventListener("input",renderLibrary);
$("dashboard-upload").addEventListener("click",()=>{switchTab("documents");$("drop-zone").focus();});
$("file-input").addEventListener("change",event=>{uploadFiles(Array.from(event.target.files));event.target.value="";});
$("drop-zone").addEventListener("keydown",event=>{if(["Enter"," "].includes(event.key)){event.preventDefault();if(!busy())$("file-input").click();}});
$("drop-zone").addEventListener("dragover",event=>{event.preventDefault();if(!busy())$("drop-zone").classList.add("dragging");});$("drop-zone").addEventListener("dragleave",()=>$("drop-zone").classList.remove("dragging"));$("drop-zone").addEventListener("drop",event=>{event.preventDefault();$("drop-zone").classList.remove("dragging");uploadFiles(Array.from(event.dataTransfer.files));});
$("cancel-queue").addEventListener("click",()=>{state.cancelQueue=true;controls();});$("extract-button").addEventListener("click",extractSelected);$("export-button").addEventListener("click",exportSelected);
$("profile-form").addEventListener("submit",saveProfile);for(const field of fields)$("profile-"+field).addEventListener("input",profileChanged);
$("delete-button").addEventListener("click",()=>confirmAction("delete"));$("reset-button").addEventListener("click",()=>confirmAction("reset"));$("cancel-confirm").addEventListener("click",closeDialog);$("confirm-action").addEventListener("click",executeConfirmation);$("confirm-dialog").addEventListener("cancel",event=>{event.preventDefault();if(!state.mutation)closeDialog();});
$("delete-all-button").addEventListener("click",()=>confirmAction("deleteall"));$("profile-delete-all-button").addEventListener("click",()=>confirmAction("deleteall"));
$("care-team-doctor").addEventListener("change",()=>{state.careDirty=$("care-team-doctor").value!==(state.careDoctor?.id||"");renderCareTeam();});
$("care-team-form").addEventListener("submit",saveCareTeam);
$("doctor-refresh").addEventListener("click",refreshDoctorInbox);$("doctor-filter").addEventListener("change",renderDoctorReviews);$("doctor-close-evidence").addEventListener("click",closeDoctorEvidence);
setInterval(pollReviews,30000);document.addEventListener("visibilitychange",()=>{if(document.visibilityState==="visible")pollReviews();});
const initialEpoch=state.epoch;
api("/auth/session").then(session=>{if(initialEpoch===state.epoch)return activate(session);}).catch(error=>{if(initialEpoch===state.epoch&&error.status!==401){$("auth-error").textContent=errorText(error)+" Sign in to retry.";$("auth-error").hidden=false;}});
