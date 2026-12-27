// Campus OS — Main SPA controller, state store, modals & event wiring

import { ICONS, addDaysISO, api, esc, todayISO, toast } from "./api.js";
import {
  renderAnalyticsView,
  renderAssignmentsView,
  renderAttendanceView,
  renderAuthView,
  renderCalendarView,
  renderDashboard,
  renderExamsView,
  renderMentorView,
  renderOnboardingView,
  renderPlannerView,
  renderSettingsView,
  renderSubjectsView,
} from "./views.js";

const NAV_ITEMS = [
  { id: "dashboard", label: "Dashboard", icon: "dashboard" },
  { id: "subjects", label: "My Subjects", icon: "subjects" },
  { id: "planner", label: "Study Planner", icon: "planner" },
  { id: "attendance", label: "Attendance", icon: "attendance" },
  { id: "assignments", label: "Assignments", icon: "assignments" },
  { id: "exams", label: "Examinations", icon: "exams" },
  { id: "calendar", label: "Calendar", icon: "calendar" },
  { id: "analytics", label: "Analytics", icon: "analytics" },
  { id: "mentor", label: "AI Study Assistant", icon: "mentor" },
  { id: "settings", label: "Settings", icon: "settings" },
];

const state = {
  authChecked: false,
  user: null,
  profile: null,
  aiStatus: null,
  gradingPresets: {},
  theme: localStorage.getItem("campus_os_theme") || "light",
  authMode: "login",
  authNotice: null,
  view: "dashboard",
  sidebarOpen: false,
  onboardStep: 1,
  onboardDraft: { initial_subjects: [] },
  subjects: [],
  activeSubjectDetail: null,
  sessions: [],
  missedCount: 0,
  assignments: [],
  assignmentFilter: "all",
  exams: [],
  analytics: null,
  resultsData: null,
  mentorMessages: [],
  calendarMonth: todayISO().slice(0, 7),
  calendarData: null,
  notifications: [],
  unreadNotifs: 0,
  lastPlanBanner: null,
  uploadDraft: null,
  attendance: null,
  simSubjectId: "",
  simAttend: 0,
  simMiss: 0,
};

function applyTheme(theme) {
  state.theme = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", state.theme);
  localStorage.setItem("campus_os_theme", state.theme);
}

async function boot() {
  applyTheme(state.theme);
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  try {
    // Handle Supabase email confirmation / password recovery redirects in URL hash or query
    const hashParams = new URLSearchParams((window.location.hash || "").replace(/^#/, ""));
    const queryParams = new URLSearchParams(window.location.search || "");
    const hashError = hashParams.get("error_description") || queryParams.get("error_description");
    const hashAccess = hashParams.get("access_token");
    const hashRefresh = hashParams.get("refresh_token");
    const hashType = hashParams.get("type");
    if (hashError) {
      state.authNotice = { kind: "error", title: "Email link error", message: hashError };
      history.replaceState(null, "", window.location.pathname);
    } else if (hashAccess) {
      try {
        const sres = await api("/api/auth/session-from-hash", {
          method: "POST",
          body: { access_token: hashAccess, refresh_token: hashRefresh || "" },
        });
        state.user = sres.user;
        state.profile = sres.profile;
        state.aiStatus = sres.ai || state.aiStatus;
        history.replaceState(null, "", window.location.pathname);
        if (hashType === "recovery") {
          setTimeout(() => {
            showModal({
              title: "Set New Password",
              body: `
                <form id="modal-new-pw-form" class="stack">
                  <div class="field"><label>New Password (at least 6 characters)</label><input class="input" type="password" name="password" minlength="6" required autocomplete="new-password" /></div>
                  <div class="modal-foot" style="margin:0 -20px -18px;"><button type="submit" class="btn btn-primary">Update Password</button></div>
                </form>
              `,
            });
          }, 150);
        } else {
          toast("Email confirmed — welcome to Campus OS!", "success");
        }
      } catch (err) {
        state.authNotice = { kind: "error", title: "Verification link failed", message: err.message, code: err.code };
        history.replaceState(null, "", window.location.pathname);
      }
    }

    const cfg = await api("/api/config/status");
    state.aiStatus = cfg.ai;
    state.gradingPresets = cfg.grading_presets || {};
    const me = await api("/api/auth/me");
    if (me.authenticated && me.user) {
      state.user = me.user;
      state.profile = me.profile;
      state.aiStatus = me.ai || state.aiStatus;
      if (me.profile?.theme) applyTheme(me.profile.theme);
      state.onboardDraft = {
        college_name: me.profile?.college_name || "",
        degree: me.profile?.degree || "B.Tech / B.E.",
        branch: me.profile?.branch || "",
        year: me.profile?.year || 1,
        semester: me.profile?.semester || 1,
        grading_preset: me.profile?.grading_scale?.id || "kjsce_10",
        target_sgpa: me.profile?.target_sgpa,
        previous_sgpa: me.profile?.previous_sgpa ?? "",
        daily_study_hours: me.profile?.daily_study_hours ?? 3.5,
        weekend_study_hours: me.profile?.weekend_study_hours ?? 5.0,
        preferred_timing: me.profile?.preferred_timing || "evening",
        initial_subjects: [],
      };
      await loadAllCoreData();
    }
  } catch (err) {
    console.error("Boot error:", err);
  }
  state.authChecked = true;
  render();
}

async function loadAllCoreData() {
  const start = todayISO();
  const end = addDaysISO(start, 29);
  const [subRes, planRes, asgRes, exmRes, anaRes, resData, msgRes, notifRes, attRes] = await Promise.all([
    api("/api/subjects"),
    api(`/api/study-plan?start=${start}&end=${end}`),
    api("/api/assignments"),
    api("/api/exams"),
    api("/api/analytics"),
    api("/api/results"),
    api("/api/mentor/messages"),
    api("/api/notifications"),
    api("/api/attendance"),
  ]);
  state.subjects = subRes.subjects || [];
  state.sessions = planRes.sessions || [];
  state.missedCount = planRes.missed_count || 0;
  state.assignments = asgRes.assignments || [];
  state.exams = exmRes.exams || [];
  state.analytics = anaRes;
  state.resultsData = resData;
  state.mentorMessages = msgRes.messages || [];
  if (msgRes.ai) state.aiStatus = msgRes.ai;
  state.notifications = notifRes.notifications || [];
  state.unreadNotifs = notifRes.unread_count || 0;
  state.attendance = attRes;

  if (state.activeSubjectDetail?.subject?.id) {
    try {
      state.activeSubjectDetail = await api(`/api/subjects/${state.activeSubjectDetail.subject.id}`);
    } catch {
      state.activeSubjectDetail = null;
    }
  }
  await loadCalendarData();
}

async function loadCalendarData() {
  const [y, m] = (state.calendarMonth || todayISO().slice(0, 7)).split("-").map(Number);
  const start = new Date(y, m - 1, -6).toISOString().slice(0, 10);
  const end = new Date(y, m, 14).toISOString().slice(0, 10);
  try {
    state.calendarData = await api(`/api/calendar?start=${start}&end=${end}`);
  } catch {
    state.calendarData = { sessions: [], assignments: [], exams: [] };
  }
}

function render() {
  const root = document.getElementById("app");
  if (!state.user) {
    root.innerHTML = renderAuthView(state.authMode, state.authNotice);
    return;
  }
  if (!state.profile?.onboarding_completed) {
    root.innerHTML = renderOnboardingView(state);
    return;
  }

  const activeNav = NAV_ITEMS.find((n) => n.id === state.view) || NAV_ITEMS[0];
  let viewHtml = "";
  switch (state.view) {
    case "dashboard": viewHtml = renderDashboard(state); break;
    case "subjects": viewHtml = renderSubjectsView(state); break;
    case "planner": viewHtml = renderPlannerView(state); break;
    case "attendance": viewHtml = renderAttendanceView(state); break;
    case "assignments": viewHtml = renderAssignmentsView(state); break;
    case "exams": viewHtml = renderExamsView(state); break;
    case "calendar": viewHtml = renderCalendarView(state); break;
    case "analytics": viewHtml = renderAnalyticsView(state); break;
    case "mentor": viewHtml = renderMentorView(state); break;
    case "settings": viewHtml = renderSettingsView(state); break;
    default: viewHtml = renderDashboard(state);
  }

  const initials = (state.user.name || "S").split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  root.innerHTML = `
    <div class="app-shell">
      <div class="sidebar-backdrop ${state.sidebarOpen ? "open" : ""}" data-action="close-sidebar"></div>
      <aside class="sidebar ${state.sidebarOpen ? "open" : ""}">
        <div class="sidebar-brand">
          <div class="brand-mark"><img src="/icon.svg" alt="Campus OS" /></div>
          <div><span class="brand-text">Campus OS</span><small>${esc(state.profile?.branch || state.profile?.degree || "Engineering Planner")}</small></div>
        </div>
        <nav class="nav-list">
          ${NAV_ITEMS.map((n) => {
            let badge = "";
            if (n.id === "planner" && state.missedCount > 0) badge = `<span class="nav-badge">${state.missedCount}</span>`;
            if (n.id === "assignments") {
              const ov = state.assignments.filter((a) => a.status !== "completed" && a.due_date < todayISO()).length;
              if (ov > 0) badge = `<span class="nav-badge">${ov}</span>`;
            }
            return `<button type="button" class="nav-item ${state.view === n.id ? "active" : ""}" data-nav="${n.id}">${ICONS[n.icon]} <span>${n.label}</span>${badge}</button>`;
          }).join("")}
        </nav>
        <div class="sidebar-footer">
          <div class="theme-switch" role="group" aria-label="Color theme">
            <button type="button" class="${state.theme === "light" ? "active" : ""}" data-action="set-theme" data-theme="light">${ICONS.sun} Light</button>
            <button type="button" class="${state.theme === "dark" ? "active" : ""}" data-action="set-theme" data-theme="dark">${ICONS.moon} Dark</button>
          </div>
          <div class="user-chip">
            <div class="avatar">${esc(initials)}</div>
            <div class="user-chip-info">
              <div class="user-chip-name">${esc(state.user.name)}</div>
              <div class="user-chip-sub">${esc(state.user.email)}</div>
            </div>
          </div>
        </div>
      </aside>
      <div class="main-area">
        <header class="topbar">
          <div class="topbar-left">
            <button type="button" class="btn btn-icon btn-ghost menu-btn" data-action="toggle-sidebar" aria-label="Menu">${ICONS.menu}</button>
            <div class="topbar-title">${esc(activeNav.label)}</div>
          </div>
          <div class="topbar-actions">
            <button type="button" class="btn btn-sm" data-action="open-upload">${ICONS.upload}<span class="hide-sm"> Upload</span></button>
            <button type="button" class="btn btn-icon btn-ghost" data-action="toggle-theme" title="Toggle theme">${state.theme === "dark" ? ICONS.sun : ICONS.moon}</button>
            <button type="button" class="btn btn-icon btn-ghost" data-action="open-notifications" title="Notifications">
              ${ICONS.bell}
              ${state.unreadNotifs > 0 ? `<span class="dot-badge">${state.unreadNotifs > 9 ? "9+" : state.unreadNotifs}</span>` : ""}
            </button>
          </div>
        </header>
        <main class="content">${viewHtml}</main>
      </div>
      <nav class="bottom-nav">
        ${["dashboard", "subjects", "planner", "assignments", "mentor"].map((id) => {
          const n = NAV_ITEMS.find((x) => x.id === id);
          return `<button type="button" class="bottom-nav-btn ${state.view === id ? "active" : ""}" data-nav="${id}">${ICONS[n.icon]}<span>${id === "mentor" ? "Mentor" : id === "subjects" ? "Subjects" : id === "assignments" ? "Tasks" : n.label.split(" ")[0]}</span></button>`;
        }).join("")}
      </nav>
    </div>
  `;

  if (state.view === "mentor") {
    const box = document.getElementById("chat-messages");
    if (box) box.scrollTop = box.scrollHeight;
  }
}

/* ---------- Modal Helpers ---------- */
function closeModal() {
  document.getElementById("modal-root").innerHTML = "";
}

function showModal({ title, body, footer = "", large = false }) {
  document.getElementById("modal-root").innerHTML = `
    <div class="modal-backdrop" data-modal-backdrop="1">
      <div class="modal ${large ? "lg" : ""}" role="dialog" aria-modal="true">
        <div class="modal-head">
          <h3>${esc(title)}</h3>
          <button type="button" class="btn btn-icon btn-ghost" data-action="close-modal">${ICONS.close}</button>
        </div>
        <div class="modal-body">${body}</div>
        ${footer ? `<div class="modal-foot">${footer}</div>` : ""}
      </div>
    </div>
  `;
}

function openAddSubjectModal() {
  showModal({
    title: "Add Subject",
    body: `
      <form id="modal-subject-form" class="stack">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1;"><label>Subject Name *</label><input class="input" name="name" required placeholder="e.g. Data Structures & Algorithms" /></div>
          <div class="field"><label>Course Code</label><input class="input" name="code" placeholder="e.g. CS201" /></div>
          <div class="field"><label>Credits</label><input class="input" name="credits" type="number" step="0.5" min="0.5" value="3" /></div>
          <div class="field"><label>Difficulty (1–5)</label><select class="select" name="difficulty"><option value="1">1 — Easy</option><option value="2">2 — Moderate</option><option value="3" selected>3 — Standard</option><option value="4">4 — Challenging</option><option value="5">5 — Very Hard</option></select></div>
          <div class="field"><label>Target Grade</label><input class="input" name="target_grade" placeholder="e.g. A / O" /></div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Create Subject</button></div>
      </form>
    `,
  });
}

function openUploadModal(preselectedSubjectId = "") {
  const subjOpts = state.subjects.map((s) => `<option value="${esc(s.id)}" ${s.id === preselectedSubjectId ? "selected" : ""}>${esc(s.name)}</option>`).join("");
  const ai = state.aiStatus || {};
  showModal({
    title: "Upload Academic Material",
    large: true,
    body: `
      <form id="modal-upload-form" class="stack">
        <div class="alert ${ai.configured ? "alert-success" : "alert-info"}" style="font-size:12px;">
          <div>
            ${ai.configured
              ? `<strong>AI Vision Parser Active (${esc(ai.label)})</strong> — syllabus photos, scanned PDFs, and tables are parsed accurately with exact Hrs/CO and unit structure.`
              : `<strong>Offline Table Parser Active</strong> — works great on text PDFs/DOCX/PPTX. For <strong>photos/screenshots or scanned PDFs</strong> with exact table reading, add a free <code>GEMINI_API_KEY</code> in Vercel Environment Variables.`}
          </div>
        </div>
        <div class="form-grid">
          <div class="field">
            <label>Link to Subject</label>
            <select class="select" name="subject_id" id="upload-subject-id">
              <option value="">— Select subject (or choose after extraction) —</option>
              ${subjOpts}
            </select>
          </div>
          <div class="field">
            <label>Document Type</label>
            <select class="select" name="doc_type">
              <option value="syllabus">Subject Syllabus</option>
              <option value="notes">Lecture Notes</option>
              <option value="pyq">Previous Year Question Paper (PYQ)</option>
              <option value="important_questions">Important Questions</option>
              <option value="ppt">PPT / Lecture Slides</option>
              <option value="academic_calendar">Academic Calendar</option>
              <option value="exam_timetable">Exam Timetable</option>
            </select>
          </div>
        </div>
        <label class="dropzone" for="upload-file-input">
          <div style="margin-bottom:6px;">${ICONS.upload}</div>
          <strong>Click to select PDF, PPTX, DOCX, TXT, MD, or Image</strong>
          <div class="form-hint mt-1" id="upload-file-label">Max 4 MB on cloud deployment (25 MB local) · Scanned/unreadable pages are always flagged, never silently skipped.</div>
          <input id="upload-file-input" name="file" type="file" accept=".pdf,.pptx,.docx,.txt,.md,.csv,.png,.jpg,.jpeg,.webp" hidden required />
        </label>
        <div class="modal-foot" style="margin:0 -20px -18px;">
          <button type="button" class="btn" data-action="close-modal">Cancel</button>
          <button type="submit" class="btn btn-primary" id="upload-submit-btn">Upload & Analyze</button>
        </div>
      </form>
    `,
  });
}

function openVerifySyllabusModal(doc) {
  const det = doc.detected_subject || {};
  const defaultChoice = doc.subject_id || (det.name ? "__new__" : (state.subjects[0]?.id || "__new__"));
  state.uploadDraft = {
    doc_id: doc.id,
    subject_id: defaultChoice,
    new_subject_name: det.name || "",
    new_subject_code: det.code || "",
    new_subject_credits: 3,
    modules: JSON.parse(JSON.stringify(doc.extracted_modules || [])),
    warnings: doc.warnings || [],
    filename: doc.filename,
    method: doc.extraction_method,
    status: doc.extraction_status,
    page_count: doc.page_count,
    pyq_hits: doc.pyq_hits || [],
  };
  renderVerifyModal();
}

function renderVerifyModal() {
  const d = state.uploadDraft;
  if (!d) return;
  const isNew = d.subject_id === "__new__" || !state.subjects.length;
  const subjOpts = state.subjects.map((s) => `<option value="${esc(s.id)}" ${s.id === d.subject_id ? "selected" : ""}>${esc(s.name)}</option>`).join("");
  showModal({
    title: `Verify Extracted Syllabus — ${d.filename}`,
    large: true,
    body: `
      <div class="row-wrap">
        <span class="badge badge-accent">Status: ${esc(d.status)}</span>
        <span class="badge">${d.page_count} page(s)</span>
        <span class="badge">Parser: ${esc(d.method)}</span>
      </div>
      ${d.warnings.map((w) => `<div class="alert alert-warning">⚠ ${esc(w)}</div>`).join("")}
      ${d.pyq_hits?.length ? `<div class="alert alert-success">✓ Matched <strong>${d.pyq_hits.length}</strong> existing syllabus topic(s) with PYQ evidence and boosted their weightage score.</div>` : ""}
      <div class="field">
        <label>Save extracted syllabus under Subject:</label>
        <select class="select" id="verify-subject-id">
          <option value="__new__" ${isNew ? "selected" : ""}>✨ Auto-Create New Subject${d.new_subject_name ? `: ${esc(d.new_subject_name)}` : ""}</option>
          ${subjOpts}
        </select>
      </div>
      ${isNew ? `
        <div class="form-grid" style="padding:12px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg-subtle);">
          <div class="field"><label>New Subject Name *</label><input id="verify-new-sub-name" class="input" value="${esc(d.new_subject_name || "")}" placeholder="e.g. Engineering Mathematics" /></div>
          <div class="form-grid" style="gap:8px;">
            <div class="field"><label>Course Code</label><input id="verify-new-sub-code" class="input" value="${esc(d.new_subject_code || "")}" placeholder="MA201" /></div>
            <div class="field"><label>Credits</label><input id="verify-new-sub-credits" type="number" step="0.5" min="0.5" class="input" value="${esc(d.new_subject_credits || 3)}" /></div>
          </div>
        </div>
      ` : ""}
      <div class="stack-sm">
        ${d.modules.length ? d.modules.map((mod, mi) => `
          <div class="module-box">
            <div class="module-head">
              <div class="row" style="flex:1;">
                <span class="badge">M${esc(mod.module_number || mi + 1)}</span>
                <input class="input" style="padding:4px 8px;" value="${esc(mod.title)}" data-verify-mod="${mi}" />
              </div>
              <button type="button" class="btn btn-sm btn-ghost" data-action="verify-rm-mod" data-mi="${mi}">${ICONS.trash}</button>
            </div>
            ${(mod.topics || []).map((t, ti) => `
              <div class="topic-row" style="gap:8px;padding:8px 12px;">
                <input class="input" style="flex:1;min-width:180px;padding:5px 8px;" value="${esc(t.title)}" data-verify-topic="${mi}:${ti}" />
                <select class="select" style="width:125px;padding:5px 6px;font-size:12px;" data-verify-type="${mi}:${ti}">
                  ${["concept", "derivation", "numerical", "programming", "practical"].map((tp) => `<option value="${tp}" ${t.topic_type === tp ? "selected" : ""}>${tp}</option>`).join("")}
                </select>
                <input class="input" type="number" min="15" max="240" style="width:68px;padding:5px 6px;font-size:12px;" value="${esc(t.estimated_minutes || 45)}" data-verify-min="${mi}:${ti}" />
                <button type="button" class="btn btn-sm btn-ghost" data-action="verify-rm-topic" data-mi="${mi}" data-ti="${ti}">×</button>
              </div>
            `).join("")}
            <div style="padding:6px 12px;border-top:1px solid var(--border);">
              <button type="button" class="btn btn-sm btn-ghost" data-action="verify-add-topic" data-mi="${mi}">${ICONS.plus} Add topic</button>
            </div>
          </div>
        `).join("") : `<div class="alert alert-info">No modules were automatically parsed from this file. You can add a module manually below before saving, or keep the file attached as notes/reference for the AI Mentor.</div>`}
      </div>
      <div class="row-between">
        <button type="button" class="btn btn-sm" data-action="verify-add-mod">${ICONS.plus} Add Module</button>
        <div class="row">
          <button type="button" class="btn" data-action="close-modal">Keep File Only</button>
          <button type="button" class="btn btn-primary" data-action="verify-commit" ${!d.modules.length ? "disabled" : ""}>Confirm & Save${isNew ? " (Creates Subject)" : " to Syllabus"}</button>
        </div>
      </div>
    `,
  });
}

function openAddAssignmentModal() {
  const subjOpts = state.subjects.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("");
  showModal({
    title: "Add Assignment / Submission",
    body: `
      <form id="modal-assignment-form" class="stack">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1;"><label>Title *</label><input class="input" name="title" required placeholder="e.g. Lab Journal #4 — Linked Lists" /></div>
          <div class="field"><label>Subject</label><select class="select" name="subject_id"><option value="">General</option>${subjOpts}</select></div>
          <div class="field"><label>Type</label><select class="select" name="assignment_type">
            <option value="homework">Homework</option><option value="lab">Practical Submission</option>
            <option value="journal">Lab Journal</option><option value="project">Project Deadline</option>
            <option value="viva">Viva Preparation</option><option value="presentation">Presentation</option>
            <option value="group">Group Assignment</option>
          </select></div>
          <div class="field"><label>Deadline *</label><input class="input" type="date" name="due_date" required value="${addDaysISO(todayISO(), 3)}" /></div>
          <div class="field"><label>Est. Minutes</label><input class="input" type="number" name="estimated_minutes" min="15" value="90" /></div>
          <div class="field"><label>Priority</label><select class="select" name="priority"><option value="high">High</option><option value="medium" selected>Medium</option><option value="low">Low</option></select></div>
          <div class="field" style="grid-column:1/-1;"><label>Description</label><textarea class="textarea" name="description" placeholder="Requirements, submission link, rubric notes…"></textarea></div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Save Assignment</button></div>
      </form>
    `,
  });
}

function openAddExamModal() {
  const subjOpts = state.subjects.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("");
  showModal({
    title: "Add Examination",
    body: `
      <form id="modal-exam-form" class="stack">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1;"><label>Exam Title *</label><input class="input" name="title" required placeholder="e.g. Engineering Mathematics Mid-Sem" /></div>
          <div class="field"><label>Subject</label><select class="select" name="subject_id"><option value="">General</option>${subjOpts}</select></div>
          <div class="field"><label>Exam Type</label><select class="select" name="exam_type">
            <option value="internal">Internal Assessment</option><option value="midsem">Mid-Semester Exam</option>
            <option value="endsem" selected>End-Semester Exam</option><option value="practical">Practical Exam</option>
            <option value="viva">Viva Voce</option><option value="submission">Submission</option>
          </select></div>
          <div class="field"><label>Date *</label><input class="input" type="date" name="exam_date" required value="${addDaysISO(todayISO(), 21)}" /></div>
          <div class="field"><label>Start Time</label><input class="input" type="time" name="start_time" /></div>
          <div class="field"><label>Weightage % (optional)</label><input class="input" type="number" min="0" max="100" step="1" name="weightage_percent" /></div>
          <div class="field"><label>Weightage Source</label><select class="select" name="weightage_source"><option value="official">Official</option><option value="pyq">PYQ Evidence</option><option value="estimated">Estimated</option></select></div>
          <div class="field" style="grid-column:1/-1;"><label>Syllabus Scope</label><input class="input" name="syllabus_scope" placeholder="e.g. Modules 1–3" /></div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Save Exam</button></div>
      </form>
    `,
  });
}

function openAddResultModal() {
  const grades = state.profile?.grading_scale?.grades || [];
  showModal({
    title: "Add Semester Grade Result",
    body: `
      <form id="modal-result-form" class="stack">
        <div class="form-grid">
          <div class="field"><label>Term Label</label><input class="input" name="term_label" value="Semester ${esc(state.profile?.semester || 1)}" required /></div>
          <div class="field"><label>Semester #</label><input class="input" type="number" min="1" max="12" name="semester_number" value="${esc(state.profile?.semester || 1)}" required /></div>
          <div class="field" style="grid-column:1/-1;"><label>Subject Name *</label><input class="input" name="subject_name" required placeholder="e.g. Engineering Mathematics" /></div>
          <div class="field"><label>Credits *</label><input class="input" type="number" step="0.5" min="0.5" name="credits" value="4" required /></div>
          <div class="field"><label>% Marks (optional, auto-maps grade)</label><input class="input" type="number" step="0.01" min="0" max="100" name="marks_percent" id="res-marks-pct" placeholder="e.g. 88" /></div>
          <div class="field" style="grid-column:1/-1;"><label>Grade *</label>
            <select class="select" name="grade" id="res-grade-select">
              ${grades.map((g) => {
                const rangeTxt = g.min_percent != null ? ` (${g.min_percent}–${g.max_percent ?? 100}%)` : "";
                const ptsTxt = g.exclude_from_gpa ? "excluded until re-exam" : `${g.points} pts`;
                return `<option value="${esc(g.grade)}">${esc(g.label || g.grade)} — ${esc(ptsTxt)}${rangeTxt}</option>`;
              }).join("")}
            </select>
          </div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Add Grade</button></div>
      </form>
    `,
  });
}

function openNotificationsModal() {
  showModal({
    title: "Notifications & Reminders",
    body: state.notifications.length
      ? `<div class="stack-sm">${state.notifications.map((n) => `
          <div class="alert ${n.kind === "warning" ? "alert-danger" : n.kind === "exam" ? "alert-warning" : "alert-info"}" style="${n.is_read ? "opacity:0.68;" : ""}">
            <div style="flex:1;"><strong>${esc(n.title)}</strong><div class="form-hint" style="color:var(--text-secondary);">${esc(n.message)}</div></div>
            ${n.target_view ? `<button class="btn btn-sm" data-nav="${esc(n.target_view)}" data-close-modal="1">Open</button>` : ""}
          </div>
        `).join("")}</div>`
      : `<div class="empty-state"><h3>You're all caught up</h3><p>No pending deadline, exam, or schedule alerts.</p></div>`,
    footer: `<button type="button" class="btn btn-sm" data-action="mark-all-read">Mark all read</button><button type="button" class="btn btn-primary btn-sm" data-action="close-modal">Done</button>`,
  });
}

function openAddSessionModal() {
  const subjOpts = state.subjects.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("");
  showModal({
    title: "Add Manual Study Session",
    body: `
      <form id="modal-session-form" class="stack">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1;"><label>Topic / Task *</label><input class="input" name="title" required placeholder="e.g. Laplace Transforms practice" /></div>
          <div class="field"><label>Subject</label><select class="select" name="subject_id"><option value="">General</option>${subjOpts}</select></div>
          <div class="field"><label>Type</label><select class="select" name="task_type"><option value="learn">Learn</option><option value="practice">Practice</option><option value="revision">Revision</option><option value="mock">Mock / PYQ</option></select></div>
          <div class="field"><label>Date</label><input class="input" type="date" name="plan_date" value="${todayISO()}" /></div>
          <div class="field"><label>Start Time</label><input class="input" type="time" name="start_time" value="18:00" /></div>
          <div class="field"><label>Duration (min)</label><input class="input" type="number" min="15" max="240" name="duration_minutes" value="45" /></div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Add Session</button></div>
      </form>
    `,
  });
}

function openAddClassModal() {
  showModal({
    title: "Add College Timetable Slot",
    body: `
      <form id="modal-class-form" class="stack">
        <div class="form-grid">
          <div class="field"><label>Day</label><select class="select" name="day">${["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((d) => `<option>${d}</option>`).join("")}</select></div>
          <div class="field"><label>Subject / Lab *</label><input class="input" name="subject" required placeholder="e.g. Physics Lecture" /></div>
          <div class="field"><label>Start Time</label><input class="input" type="time" name="start" value="09:00" required /></div>
          <div class="field"><label>End Time</label><input class="input" type="time" name="end" value="10:00" required /></div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Add Slot</button></div>
      </form>
    `,
  });
}

function openAddModuleModal(subjectId) {
  showModal({
    title: "Add Syllabus Module",
    body: `
      <form id="modal-module-form" class="stack" data-subject-id="${esc(subjectId)}">
        <div class="field"><label>Module Title *</label><input class="input" name="title" required placeholder="e.g. Matrices & Eigenvalues" /></div>
        <div class="field"><label>Module Number</label><input class="input" type="number" name="module_number" min="1" value="${(state.activeSubjectDetail?.modules?.length || 0) + 1}" /></div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Add Module</button></div>
      </form>
    `,
  });
}

function openAddTopicModal(moduleId) {
  showModal({
    title: "Add Syllabus Topic",
    body: `
      <form id="modal-topic-form" class="stack" data-module-id="${esc(moduleId)}">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1;"><label>Topic Title *</label><input class="input" name="title" required placeholder="e.g. Cayley-Hamilton Theorem" /></div>
          <div class="field" style="grid-column:1/-1;"><label>Subtopics (comma-separated)</label><input class="input" name="subtopics" placeholder="e.g. characteristic equation, matrix inverse" /></div>
          <div class="field"><label>Type</label><select class="select" name="topic_type"><option value="concept">Concept</option><option value="derivation">Derivation</option><option value="numerical">Numerical</option><option value="programming">Programming</option><option value="practical">Practical / Lab</option></select></div>
          <div class="field"><label>Estimated Minutes</label><input class="input" type="number" name="estimated_minutes" min="15" max="240" value="45" /></div>
          <div class="field"><label>Difficulty (1–5)</label><input class="input" type="number" name="difficulty" min="1" max="5" value="3" /></div>
          <div class="field"><label>Evidence Source</label><select class="select" name="weightage_source"><option value="official">Official Syllabus</option><option value="pyq">PYQ Evidence</option><option value="estimated">Estimated</option></select></div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Add Topic</button></div>
      </form>
    `,
  });
}

function openAttendanceBaselineModal(preSubId = "") {
  const subs = state.attendance?.subjects || [];
  const chosen = subs.find((x) => x.subject_id === preSubId) || subs[0];
  showModal({
    title: "Edit Attendance Counts / Baseline",
    body: `
      <form id="modal-att-baseline-form" class="stack">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1;"><label>Subject</label>
            <select class="select" name="subject_id" required>
              ${(state.subjects || []).map((s) => `<option value="${esc(s.id)}" ${s.id === (chosen?.subject_id || preSubId) ? "selected" : ""}>${esc(s.name)}</option>`).join("")}
            </select>
          </div>
          <div class="field"><label>Component</label>
            <select class="select" name="session_type">
              <option value="all">Combined / Overall</option>
              <option value="lecture">Lecture</option>
              <option value="tutorial">Tutorial</option>
              <option value="practical">Practical / Lab</option>
            </select>
          </div>
          <div class="field"><label>Remaining Classes in Sem</label><input class="input" type="number" min="0" name="remaining_classes" value="${esc(chosen?.remaining_classes ?? "")}" placeholder="Optional" /></div>
          <div class="field"><label>Attended So Far (offset)</label><input class="input" type="number" min="0" name="attended_offset" value="${esc(chosen?.baseline_attended ?? 0)}" /></div>
          <div class="field"><label>Conducted So Far (offset)</label><input class="input" type="number" min="0" name="conducted_offset" value="${esc(chosen?.baseline_conducted ?? 0)}" /></div>
          <div class="field"><label>Min % Override (optional)</label><input class="input" type="number" step="0.5" min="1" max="100" name="min_pct_override" placeholder="Default ${esc(state.attendance?.settings?.min_attendance_pct ?? 75)}%" /></div>
          <div class="field"><label>Preferred % Override (optional)</label><input class="input" type="number" step="0.5" min="1" max="100" name="pref_pct_override" placeholder="Default ${esc(state.attendance?.settings?.preferred_attendance_pct ?? 80)}%" /></div>
        </div>
        <div class="form-hint">Offsets combine automatically with individual Present/Absent logs below (Cancelled classes are never counted).</div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Save Baseline</button></div>
      </form>
    `,
  });
}

function openAttendanceLogModal() {
  showModal({
    title: "Mark Attendance Record",
    body: `
      <form id="modal-att-log-form" class="stack">
        <div class="form-grid">
          <div class="field" style="grid-column:1/-1;"><label>Subject *</label>
            <select class="select" name="subject_id" required>
              ${(state.subjects || []).map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("")}
            </select>
          </div>
          <div class="field"><label>Date</label><input class="input" type="date" name="session_date" value="${todayISO()}" required /></div>
          <div class="field"><label>Component</label><select class="select" name="session_type"><option value="lecture">Lecture</option><option value="tutorial">Tutorial</option><option value="practical">Practical / Lab</option></select></div>
          <div class="field"><label>Status</label><select class="select" name="status"><option value="present">Present</option><option value="absent">Absent</option><option value="cancelled">Cancelled / Holiday (excluded)</option></select></div>
          <div class="field"><label>Start Time (optional)</label><input class="input" type="time" name="start_time" /></div>
          <div class="field" style="grid-column:1/-1;"><label>Notes</label><input class="input" name="notes" placeholder="e.g. Guest lecture / Holiday / Lab demo" /></div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Save Record</button></div>
      </form>
    `,
  });
}

function openAttendanceSettingsModal() {
  const s = state.attendance?.settings || {};
  showModal({
    title: "Attendance Threshold & Rounding Rules",
    body: `
      <form id="modal-att-settings-form" class="stack">
        <div class="form-grid">
          <div class="field"><label>Minimum Required Attendance (%)</label><input class="input" type="number" step="0.5" min="1" max="100" name="min_attendance_pct" value="${esc(s.min_attendance_pct ?? 75)}" required /></div>
          <div class="field"><label>Preferred Target Attendance (%)</label><input class="input" type="number" step="0.5" min="1" max="100" name="preferred_attendance_pct" value="${esc(s.preferred_attendance_pct ?? 80)}" required /></div>
          <div class="field" style="grid-column:1/-1;"><label>Rounding Rule</label>
            <select class="select" name="attendance_rounding">
              <option value="exact" ${s.attendance_rounding === "exact" ? "selected" : ""}>Exact (2 decimals — strictest, no false round-up)</option>
              <option value="floor_int" ${s.attendance_rounding === "floor_int" ? "selected" : ""}>Floor whole % (conservative)</option>
              <option value="nearest_int" ${s.attendance_rounding === "nearest_int" ? "selected" : ""}>Nearest whole %</option>
            </select>
          </div>
        </div>
        <div class="modal-foot" style="margin:0 -20px -18px;"><button type="button" class="btn" data-action="close-modal">Cancel</button><button type="submit" class="btn btn-primary">Save Rules</button></div>
      </form>
    `,
  });
}

/* ---------- Event Delegation ---------- */
document.addEventListener("click", async (e) => {
  const target = e.target.closest("[data-nav],[data-auth-mode],[data-action],[data-open-subject],[data-assignment-filter],[data-mentor-prompt],[data-modal-backdrop]");
  if (!target) return;

  if (target.dataset.modalBackdrop && e.target === target) { closeModal(); return; }

  if (target.dataset.authMode) {
    state.authMode = target.dataset.authMode;
    state.authNotice = null;
    render();
    return;
  }

  if (target.dataset.nav) {
    if (target.dataset.closeModal) closeModal();
    state.view = target.dataset.nav;
    state.sidebarOpen = false;
    if (state.view === "subjects") state.activeSubjectDetail = null;
    if (state.view === "calendar") await loadCalendarData();
    render();
    return;
  }

  if (target.dataset.openSubject) {
    const sid = target.dataset.openSubject;
    try {
      state.activeSubjectDetail = await api(`/api/subjects/${sid}`);
      state.view = "subjects";
      render();
    } catch (err) { toast(err.message, "error"); }
    return;
  }

  if (target.dataset.assignmentFilter) {
    state.assignmentFilter = target.dataset.assignmentFilter;
    render();
    return;
  }

  if (target.dataset.mentorPrompt) {
    await sendMentorQuestion(target.dataset.mentorPrompt);
    return;
  }

  const action = target.dataset.action;
  if (!action) return;

  try {
    if (action === "close-modal") { closeModal(); return; }
    if (action === "toggle-pw") {
      const inp = document.getElementById("auth-password");
      if (inp) {
        inp.type = inp.type === "password" ? "text" : "password";
        target.textContent = inp.type === "password" ? "Show" : "Hide";
      }
      return;
    }
    if (action === "resend-confirmation") {
      const email = target.dataset.email || (document.getElementById("auth-email")?.value || "").trim();
      if (!email) { toast("Enter your email first.", "error"); return; }
      target.disabled = true;
      const res = await api("/api/auth/resend", { method: "POST", body: { email } });
      state.authNotice = { kind: "success", title: "Confirmation email sent", message: res.message, email };
      render();
      return;
    }
    if (action === "toggle-sidebar") { state.sidebarOpen = !state.sidebarOpen; render(); return; }
    if (action === "close-sidebar") { state.sidebarOpen = false; render(); return; }
    if (action === "dismiss-banner") { state.lastPlanBanner = null; render(); return; }
    if (action === "toggle-theme" || action === "set-theme") {
      const next = action === "set-theme" ? target.dataset.theme : (state.theme === "dark" ? "light" : "dark");
      applyTheme(next);
      if (state.user) api("/api/profile", { method: "PUT", body: { theme: next } }).catch(() => {});
      render();
      return;
    }
    if (action === "logout") {
      await api("/api/auth/logout", { method: "POST" });
      state.user = null; state.profile = null; state.activeSubjectDetail = null;
      render();
      return;
    }

    // Onboarding
    if (action === "ob-next") { state.onboardStep = Math.min(3, state.onboardStep + 1); render(); return; }
    if (action === "ob-prev") { state.onboardStep = Math.max(1, state.onboardStep - 1); render(); return; }
    if (action === "ob-skip" || action === "ob-finish") {
      const payload = action === "ob-skip" ? {} : state.onboardDraft;
      const res = await api("/api/onboarding/complete", { method: "POST", body: payload });
      state.profile = res.profile;
      await loadAllCoreData();
      state.view = "dashboard";
      toast("Workspace ready! Upload a syllabus to generate your daily plan.", "success");
      render();
      return;
    }
    if (action === "ob-add-subject") {
      const name = document.getElementById("ob-sub-name").value.trim();
      if (!name) return;
      const credits = Number(document.getElementById("ob-sub-credits").value || 3);
      const exam_date = document.getElementById("ob-sub-exam").value || "";
      state.onboardDraft.initial_subjects.push({ name, credits, exam_date });
      render();
      return;
    }
    if (action === "ob-rm-subject") {
      state.onboardDraft.initial_subjects.splice(Number(target.dataset.idx), 1);
      render();
      return;
    }

    // Modals
    if (action === "open-add-subject") { openAddSubjectModal(); return; }
    if (action === "open-upload") { openUploadModal(target.dataset.subjectId || ""); return; }
    if (action === "open-add-assignment") { openAddAssignmentModal(); return; }
    if (action === "open-add-exam") { openAddExamModal(); return; }
    if (action === "open-add-result") { openAddResultModal(); return; }
    if (action === "open-add-session") { openAddSessionModal(); return; }
    if (action === "open-add-class") { openAddClassModal(); return; }
    if (action === "open-add-module") { openAddModuleModal(target.dataset.subjectId); return; }
    if (action === "open-add-topic") { openAddTopicModal(target.dataset.moduleId); return; }
    if (action === "open-att-baseline") { openAttendanceBaselineModal(target.dataset.subjectId || ""); return; }
    if (action === "open-att-log") { openAttendanceLogModal(); return; }
    if (action === "open-att-settings") { openAttendanceSettingsModal(); return; }
    if (action === "sim-preset") {
      state.simAttend = Number(target.dataset.attend || 0);
      state.simMiss = Number(target.dataset.miss || 0);
      render(); return;
    }
    if (action === "quick-att") {
      await api("/api/attendance/records", {
        method: "POST",
        body: {
          subject_id: target.dataset.subjectId,
          session_date: todayISO(),
          start_time: target.dataset.start || "",
          session_type: "lecture",
          status: target.dataset.status,
        },
      });
      await loadAllCoreData(); render();
      toast(`Marked ${target.dataset.status}!`, "success");
      return;
    }
    if (action === "delete-att-rec") {
      await api(`/api/attendance/records/${target.dataset.id}`, { method: "DELETE" });
      await loadAllCoreData(); render(); toast("Attendance record removed."); return;
    }
    if (action === "open-notifications") { openNotificationsModal(); return; }
    if (action === "close-subject") { state.activeSubjectDetail = null; render(); return; }

    // Syllabus Verification Modal mutations
    if (action === "verify-rm-mod") { state.uploadDraft.modules.splice(Number(target.dataset.mi), 1); renderVerifyModal(); return; }
    if (action === "verify-add-mod") {
      state.uploadDraft.modules.push({ module_number: state.uploadDraft.modules.length + 1, title: `Module ${state.uploadDraft.modules.length + 1}`, topics: [{ title: "New topic", topic_type: "concept", estimated_minutes: 45, subtopics: [] }] });
      renderVerifyModal(); return;
    }
    if (action === "verify-add-topic") {
      state.uploadDraft.modules[Number(target.dataset.mi)].topics.push({ title: "New topic", topic_type: "concept", estimated_minutes: 45, subtopics: [] });
      renderVerifyModal(); return;
    }
    if (action === "verify-rm-topic") {
      state.uploadDraft.modules[Number(target.dataset.mi)].topics.splice(Number(target.dataset.ti), 1);
      renderVerifyModal(); return;
    }
    if (action === "verify-commit") {
      const sid = document.getElementById("verify-subject-id").value;
      const body = { subject_id: sid, modules: state.uploadDraft.modules };
      if (sid === "__new__") {
        const newName = (document.getElementById("verify-new-sub-name")?.value || "").trim();
        if (!newName) { toast("Please enter a name for the new subject.", "error"); return; }
        body.new_subject_name = newName;
        body.new_subject_code = (document.getElementById("verify-new-sub-code")?.value || "").trim();
        body.new_subject_credits = Number(document.getElementById("verify-new-sub-credits")?.value || 3);
      }
      const res = await api(`/api/documents/${state.uploadDraft.doc_id}/apply-syllabus`, {
        method: "POST",
        body,
      });
      const finalSid = res.subject_id || sid;
      closeModal();
      state.uploadDraft = null;
      await loadAllCoreData();
      state.activeSubjectDetail = await api(`/api/subjects/${finalSid}`);
      state.view = "subjects";
      toast(`${res.created_subject ? `Created "${res.created_subject.name}" + ` : "Saved "}${res.modules_created} module(s) & ${res.topics_created} topic(s)!`, "success");
      render();
      return;
    }

    // CRUD Actions
    if (action === "delete-subject") {
      if (!confirm("Delete this subject and all its modules/topics?")) return;
      await api(`/api/subjects/${target.dataset.id}`, { method: "DELETE" });
      state.activeSubjectDetail = null;
      await loadAllCoreData(); render(); toast("Subject deleted."); return;
    }
    if (action === "delete-module") {
      await api(`/api/modules/${target.dataset.id}`, { method: "DELETE" });
      await loadAllCoreData(); render(); toast("Module deleted."); return;
    }
    if (action === "delete-topic") {
      await api(`/api/topics/${target.dataset.id}`, { method: "DELETE" });
      await loadAllCoreData(); render(); return;
    }
    if (action === "delete-doc") {
      await api(`/api/documents/${target.dataset.id}`, { method: "DELETE" });
      await loadAllCoreData(); render(); toast("Document removed."); return;
    }
    if (action === "topic-conf") {
      await api(`/api/topics/${target.dataset.id}`, { method: "PUT", body: { confidence: Number(target.dataset.val) } });
      await loadAllCoreData(); render(); return;
    }
    if (action === "toggle-session") {
      await api(`/api/study-sessions/${target.dataset.id}`, { method: "PUT", body: { status: target.dataset.next } });
      await loadAllCoreData(); render();
      if (target.dataset.next === "completed") toast("Session completed — syllabus progress updated!", "success");
      return;
    }
    if (action === "mark-session-missed") {
      await api(`/api/study-sessions/${target.dataset.id}`, { method: "PUT", body: { status: "missed" } });
      await loadAllCoreData(); render();
      toast("Marked missed. Click Adaptive Reschedule to redistribute safely.");
      return;
    }
    if (action === "generate-plan") {
      const sel = document.getElementById("plan-days-select");
      const days = sel ? Number(sel.value) : 14;
      const res = await api("/api/study-plan/generate", { method: "POST", body: { days } });
      state.lastPlanBanner = {
        title: `Generated ${res.created_count} study sessions (${res.phase})`,
        detail: `Window: ${res.start_date} to ${res.end_date}`,
        warnings: res.warnings || [],
      };
      await loadAllCoreData();
      state.view = "planner";
      toast(`Created ${res.created_count} weighted sessions.`, "success");
      render();
      return;
    }
    if (action === "reschedule-missed") {
      const res = await api("/api/study-plan/reschedule", { method: "POST", body: { horizon_days: 14 } });
      state.lastPlanBanner = {
        title: res.message,
        detail: Object.entries(res.distribution || {}).map(([d, c]) => `${d}: +${c}`).join(" · ") || "No changes needed",
        warnings: res.warnings || [],
      };
      await loadAllCoreData();
      state.view = "planner";
      toast(res.message, res.moved_count ? "success" : "info");
      render();
      return;
    }
    if (action === "toggle-assignment") {
      await api(`/api/assignments/${target.dataset.id}`, { method: "PUT", body: { status: target.dataset.next } });
      await loadAllCoreData(); render(); return;
    }
    if (action === "delete-assignment") {
      await api(`/api/assignments/${target.dataset.id}`, { method: "DELETE" });
      await loadAllCoreData(); render(); return;
    }
    if (action === "delete-exam") {
      await api(`/api/exams/${target.dataset.id}`, { method: "DELETE" });
      await loadAllCoreData(); render(); return;
    }
    if (action === "delete-result") {
      await api(`/api/results/${target.dataset.id}`, { method: "DELETE" });
      await loadAllCoreData(); render(); return;
    }
    if (action === "mark-all-read") {
      await api("/api/notifications/mark-read", { method: "POST", body: {} });
      await loadAllCoreData(); closeModal(); render(); return;
    }
    if (action === "clear-mentor") {
      await api("/api/mentor/messages", { method: "DELETE" });
      state.mentorMessages = []; render(); return;
    }
    if (action === "cal-prev" || action === "cal-next" || action === "cal-today") {
      if (action === "cal-today") state.calendarMonth = todayISO().slice(0, 7);
      else {
        const [y, m] = state.calendarMonth.split("-").map(Number);
        const dt = new Date(y, m - 1 + (action === "cal-next" ? 1 : -1), 1);
        state.calendarMonth = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}`;
      }
      await loadCalendarData(); render(); return;
    }
    if (action === "apply-preset") {
      const res = await api("/api/profile", { method: "PUT", body: { grading_preset: target.dataset.preset } });
      state.profile = res.profile;
      await loadAllCoreData(); render();
      toast(`Switched to ${state.profile.grading_scale.name}.`, "success");
      return;
    }
    if (action === "save-grading-scale") {
      const raw = document.getElementById("grading-json-input").value;
      const maxPts = Number(document.getElementById("grading-max-input").value || 4.0);
      const grades = JSON.parse(raw);
      const custom = { id: "custom", name: "Custom University Scale", max_points: maxPts, formula: "weighted_average", grades };
      const res = await api("/api/profile", { method: "PUT", body: { grading_scale: custom } });
      state.profile = res.profile;
      await loadAllCoreData(); render();
      toast("Saved custom grading scale.", "success");
      return;
    }
    if (action === "rm-class") {
      const tt = { ...(state.profile.weekly_timetable || {}) };
      const day = target.dataset.day;
      tt[day] = (tt[day] || []).filter((_, i) => i !== Number(target.dataset.idx));
      const res = await api("/api/profile", { method: "PUT", body: { weekly_timetable: tt } });
      state.profile = res.profile; render(); return;
    }
  } catch (err) {
    toast(err.message || "Something went wrong", "error");
  }
});

document.addEventListener("change", async (e) => {
  const t = e.target;
  if (t.id === "sim-subject-select") { state.simSubjectId = t.value; render(); return; }
  if (t.id === "verify-subject-id" && state.uploadDraft) { state.uploadDraft.subject_id = t.value; renderVerifyModal(); return; }
  if (t.dataset.ob) {
    state.onboardDraft[t.dataset.ob] = t.value;
    if (t.dataset.ob === "grading_preset") {
      const preset = state.gradingPresets[t.value];
      if (preset) state.onboardDraft.target_sgpa = preset.default_target_sgpa;
      render();
    }
    return;
  }
  if (t.id === "upload-file-input" && t.files?.[0]) {
    const lbl = document.getElementById("upload-file-label");
    if (lbl) lbl.textContent = `Selected: ${t.files[0].name} (${Math.round(t.files[0].size / 1024)} KB)`;
    return;
  }
  if (t.id === "import-backup-input" && t.files?.[0]) {
    try {
      const txt = await t.files[0].text();
      const parsed = JSON.parse(txt);
      const res = await api("/api/import/backup.json", { method: "POST", body: parsed });
      await loadAllCoreData(); render();
      toast(`Imported ${res.subjects} subject(s), ${res.topics} topic(s).`, "success");
    } catch (err) { toast(`Import failed: ${err.message}`, "error"); }
    return;
  }
  if (t.dataset.action === "topic-status") {
    try {
      await api(`/api/topics/${t.dataset.id}`, { method: "PUT", body: { status: t.value } });
      await loadAllCoreData(); render();
    } catch (err) { toast(err.message, "error"); }
    return;
  }
  if (t.dataset.verifyMod != null && state.uploadDraft) {
    state.uploadDraft.modules[Number(t.dataset.verifyMod)].title = t.value;
  }
  if (t.dataset.verifyTopic && state.uploadDraft) {
    const [mi, ti] = t.dataset.verifyTopic.split(":").map(Number);
    state.uploadDraft.modules[mi].topics[ti].title = t.value;
  }
  if (t.dataset.verifyType && state.uploadDraft) {
    const [mi, ti] = t.dataset.verifyType.split(":").map(Number);
    state.uploadDraft.modules[mi].topics[ti].topic_type = t.value;
  }
  if (t.dataset.verifyMin && state.uploadDraft) {
    const [mi, ti] = t.dataset.verifyMin.split(":").map(Number);
    state.uploadDraft.modules[mi].topics[ti].estimated_minutes = Number(t.value || 45);
  }
});

document.addEventListener("input", (e) => {
  const t = e.target;
  if (t.id === "sim-attend-input" || t.id === "sim-miss-input") {
    const id = t.id;
    const pos = t.selectionStart;
    if (id === "sim-attend-input") state.simAttend = Number(t.value || 0);
    else state.simMiss = Number(t.value || 0);
    render();
    const nextEl = document.getElementById(id);
    if (nextEl) { nextEl.focus(); try { nextEl.setSelectionRange(pos, pos); } catch {} }
    return;
  }
  if (t.id === "verify-new-sub-name" && state.uploadDraft) state.uploadDraft.new_subject_name = t.value;
  if (t.id === "verify-new-sub-code" && state.uploadDraft) state.uploadDraft.new_subject_code = t.value;
  if (t.id === "verify-new-sub-credits" && state.uploadDraft) state.uploadDraft.new_subject_credits = Number(t.value || 3);
  if (t.dataset.ob) state.onboardDraft[t.dataset.ob] = t.value;
  if (t.id === "res-marks-pct" && t.value !== "") {
    const pct = Number(t.value);
    const grades = (state.profile?.grading_scale?.grades || []).filter((g) => g.min_percent != null).sort((a, b) => b.min_percent - a.min_percent);
    const matched = grades.find((g) => pct >= g.min_percent && pct <= (g.max_percent ?? 100) + 0.009);
    const sel = document.getElementById("res-grade-select");
    if (matched && sel) sel.value = matched.grade;
  }
  if (t.dataset.verifyMod != null && state.uploadDraft) state.uploadDraft.modules[Number(t.dataset.verifyMod)].title = t.value;
  if (t.dataset.verifyTopic && state.uploadDraft) {
    const [mi, ti] = t.dataset.verifyTopic.split(":").map(Number);
    state.uploadDraft.modules[mi].topics[ti].title = t.value;
  }
});

document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (!(form instanceof HTMLFormElement)) return;
  e.preventDefault();
  const fd = new FormData(form);
  const obj = Object.fromEntries(fd.entries());

  try {
    if (form.id === "auth-form") {
      const mode = form.dataset.mode;
      const submitBtn = document.getElementById("auth-submit-btn");
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = mode === "register" ? "Creating account…" : mode === "reset" ? "Sending reset link…" : "Signing in…";
      }
      try {
        if (mode === "reset") {
          const res = await api("/api/auth/reset-password", { method: "POST", body: { email: obj.email } });
          state.authNotice = { kind: "success", title: "Reset link sent", message: res.message, email: obj.email };
          state.authMode = "login";
          render();
          return;
        }
        const endpoint = mode === "register" ? "/api/auth/register" : "/api/auth/login";
        const res = await api(endpoint, { method: "POST", body: obj });
        if (res.email_confirmation_required) {
          state.authNotice = {
            kind: "success",
            title: "Confirm your email to continue",
            message: res.message || "Check your email inbox (and Spam/Junk) to confirm your account, then sign in.",
            email: obj.email,
            showResend: true,
          };
          state.authMode = "login";
          render();
          return;
        }
        state.authNotice = null;
        state.user = res.user;
        state.profile = res.profile;
        state.aiStatus = res.ai || state.aiStatus;
        state.onboardStep = 1;
        state.onboardDraft = {
          college_name: "", degree: "B.Tech / B.E.", branch: "", year: 1, semester: 1,
          grading_preset: res.profile?.grading_scale?.id || "kjsce_10",
          target_sgpa: res.profile?.target_sgpa,
          daily_study_hours: 3.5, weekend_study_hours: 5.0, preferred_timing: "evening",
          initial_subjects: [],
        };
        await loadAllCoreData();
        toast(mode === "register" ? "Account created!" : "Signed in!", "success");
        render();
      } catch (authErr) {
        const msg = authErr.message || "Authentication failed.";
        const low = msg.toLowerCase();
        const isUnconfirmed = low.includes("not confirmed");
        state.authNotice = {
          kind: "error",
          title: mode === "register" ? "Sign-up failed" : mode === "reset" ? "Password reset failed" : "Sign-in failed",
          message: isUnconfirmed
            ? `${msg} Click below to resend the verification email (also check your Spam/Junk folder).`
            : msg,
          code: authErr.code || (authErr.status ? `HTTP ${authErr.status}` : null),
          email: obj.email || "",
          showResend: isUnconfirmed,
        };
        render();
      }
      return;
    }

    if (form.id === "modal-new-pw-form") {
      const res = await api("/api/auth/update-password", { method: "POST", body: obj });
      closeModal(); toast(res.message || "Password updated!", "success"); return;
    }

    if (form.id === "modal-subject-form") {
      await api("/api/subjects", { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render();
      toast("Subject added!", "success"); return;
    }

    if (form.id === "modal-upload-form") {
      const btn = document.getElementById("upload-submit-btn");
      if (btn) { btn.disabled = true; btn.textContent = "Analyzing document…"; }
      const res = await api("/api/documents/upload", { method: "POST", body: fd });
      await loadAllCoreData();
      openVerifySyllabusModal(res.document);
      return;
    }

    if (form.id === "modal-assignment-form") {
      await api("/api/assignments", { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render();
      toast("Assignment saved.", "success"); return;
    }

    if (form.id === "modal-exam-form") {
      await api("/api/exams", { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render();
      toast("Exam saved.", "success"); return;
    }

    if (form.id === "modal-result-form") {
      await api("/api/results", { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render();
      toast("Grade added & SGPA updated!", "success"); return;
    }

    if (form.id === "modal-session-form") {
      await api("/api/study-sessions", { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render();
      toast("Study session added.", "success"); return;
    }

    if (form.id === "modal-class-form") {
      const tt = { ...(state.profile.weekly_timetable || {}) };
      const day = obj.day;
      tt[day] = [...(tt[day] || []), { subject: obj.subject, start: obj.start, end: obj.end }].sort((a, b) => a.start.localeCompare(b.start));
      const res = await api("/api/profile", { method: "PUT", body: { weekly_timetable: tt } });
      state.profile = res.profile;
      closeModal(); render(); toast("Class slot added.", "success"); return;
    }

    if (form.id === "modal-module-form") {
      await api(`/api/subjects/${form.dataset.subjectId}/modules`, { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render(); toast("Module added.", "success"); return;
    }

    if (form.id === "modal-topic-form") {
      await api(`/api/modules/${form.dataset.moduleId}/topics`, { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render(); toast("Topic added.", "success"); return;
    }

    if (form.id === "modal-att-baseline-form") {
      await api("/api/attendance/baseline", { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render(); toast("Attendance counts updated!", "success"); return;
    }

    if (form.id === "modal-att-log-form") {
      await api("/api/attendance/records", { method: "POST", body: obj });
      closeModal(); await loadAllCoreData(); render(); toast("Attendance recorded!", "success"); return;
    }

    if (form.id === "modal-att-settings-form") {
      const res = await api("/api/profile", { method: "PUT", body: obj });
      state.profile = res.profile;
      closeModal(); await loadAllCoreData(); render(); toast("Attendance thresholds updated!", "success"); return;
    }

    if (form.id === "settings-profile-form") {
      const res = await api("/api/profile", { method: "PUT", body: obj });
      state.profile = res.profile;
      await loadAllCoreData(); render(); toast("Profile saved.", "success"); return;
    }

    if (form.id === "mentor-form") {
      const q = (document.getElementById("mentor-input")?.value || "").trim();
      if (!q) return;
      document.getElementById("mentor-input").value = "";
      await sendMentorQuestion(q);
      return;
    }
  } catch (err) {
    toast(err.message || "Action failed", "error");
    const btn = document.getElementById("upload-submit-btn");
    if (btn) { btn.disabled = false; btn.textContent = "Upload & Analyze"; }
  }
});

async function sendMentorQuestion(question) {
  state.mentorMessages.push({ role: "user", content: question, citations: [] });
  render();
  try {
    const res = await api("/api/mentor/ask", { method: "POST", body: { question } });
    state.mentorMessages.push({ role: "assistant", content: res.answer, citations: res.citations || [], mode: res.mode });
    render();
  } catch (err) {
    toast(err.message, "error");
  }
}

boot();
