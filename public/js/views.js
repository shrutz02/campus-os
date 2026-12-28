// Campus OS — View renderers for all 9 navigation sections, Auth & Onboarding

import { ICONS, addDaysISO, esc, fmtDateShort, fmtMinutes, renderMarkdownLight, todayISO } from "./api.js";
import { gpaTrendChart, progressRing, weeklyBarChart } from "./charts.js";

const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

import { findMatchingPack } from "./localStore.js";

export function renderAuthView(stateOrMode = "login") {
  const state = typeof stateOrMode === "object" ? stateOrMode : { setupDraft: {}, curriculumPacks: [], branches: [] };
  const draft = state.setupDraft || {
    full_name: "",
    college_name: "K J Somaiya School of Engineering",
    branch_code: "IT",
    branch: "Information Technology",
    year: 1,
    semester: 2,
  };
  const packs = state.curriculumPacks || [];
  const branches = state.branches || [
    { code: "IT", label: "Information Technology (IT)" },
    { code: "COMP", label: "Computer Engineering (COMP)" },
    { code: "EXTC", label: "Electronics & Telecom (EXTC)" },
    { code: "MECH", label: "Mechanical Engineering (MECH)" },
    { code: "AI-DS", label: "AI & Data Science (AI-DS)" },
    { code: "OTHER", label: "Other Branch" },
  ];
  const matched = findMatchingPack(draft, packs);
  const yearLabels = { 1: "FY (Year 1)", 2: "SY (Year 2)", 3: "TY (Year 3)", 4: "LY (Year 4)" };

  return `
    <div class="auth-shell">
      <div class="auth-hero">
        <div class="auth-hero-brand">
          <div class="brand-mark"><img src="/icon.svg" alt="Campus OS" /></div>
          <span>Campus OS</span>
        </div>
        <div>
          <h1>Pick your branch &amp; sem.<br/>Your syllabus, ready.<br/>Plan every single day.</h1>
          <p>No sign-up, no email, no password. Everything saves right on your phone or browser and works offline as an app.</p>
          <div class="auth-points">
            <div class="auth-point">${ICONS.subjects} <span>Semester-wise syllabus packs load instantly for your branch — more branches added over time.</span></div>
            <div class="auth-point">${ICONS.attendance} <span>Day-by-day Smart Skip Advisor powered by your live attendance &amp; weekly timetable.</span></div>
            <div class="auth-point">${ICONS.planner} <span>Adaptive study planner, KJSCE 10-point SGPA/CGPA tracker &amp; grounded study assistant.</span></div>
          </div>
        </div>
        <div class="auth-hero-foot">100% private — stored locally on this device. Export a backup anytime in Settings to move between phone and laptop.</div>
      </div>
      <div class="auth-panel" style="position:relative;">
        <div style="position:absolute;top:18px;right:20px;">
          <div class="theme-switch">
            <button type="button" class="${(document.documentElement.getAttribute("data-theme") || "light") === "light" ? "active" : ""}" data-action="set-theme" data-theme="light">${ICONS.sun} Light</button>
            <button type="button" class="${document.documentElement.getAttribute("data-theme") === "dark" ? "active" : ""}" data-action="set-theme" data-theme="dark">${ICONS.moon} Dark</button>
          </div>
        </div>
        <div class="auth-card">
          <h2>Start your workspace</h2>
          <p class="muted">No email or login needed — saved right on this device.</p>
          <form id="setup-form" class="stack mt-2">
            <div class="field">
              <label for="setup-name">Your Name <span class="form-hint">(optional)</span></label>
              <input id="setup-name" name="full_name" class="input" placeholder="e.g. Aarav" value="${esc(draft.full_name || "")}" />
            </div>
            <div class="field">
              <label for="setup-college">College</label>
              <input id="setup-college" name="college_name" class="input" value="${esc(draft.college_name || "K J Somaiya School of Engineering")}" />
            </div>
            <div class="field">
              <label for="setup-branch">Branch</label>
              <select id="setup-branch" name="branch_code" class="select" data-setup="branch_code">
                ${branches.map((b) => `<option value="${esc(b.code)}" ${draft.branch_code === b.code ? "selected" : ""}>${esc(b.label)}</option>`).join("")}
              </select>
            </div>
            <div class="form-grid">
              <div class="field">
                <label for="setup-year">Year</label>
                <select id="setup-year" name="year" class="select" data-setup="year">
                  ${[1, 2, 3, 4].map((y) => `<option value="${y}" ${Number(draft.year || 1) === y ? "selected" : ""}>${yearLabels[y]}</option>`).join("")}
                </select>
              </div>
              <div class="field">
                <label for="setup-sem">Semester</label>
                <select id="setup-sem" name="semester" class="select" data-setup="semester">
                  ${[1, 2, 3, 4, 5, 6, 7, 8].map((s) => `<option value="${s}" ${Number(draft.semester || 2) === s ? "selected" : ""}>Semester ${s}</option>`).join("")}
                </select>
              </div>
            </div>
            ${matched
              ? `<div class="alert alert-success" style="font-size:12.5px;"><div><strong>✓ Syllabus ready!</strong><br/>${esc(matched.label)} — <strong>${matched.subject_count} subjects · ${matched.module_count} modules · ${matched.topic_count} topics</strong> (${matched.credits} credits) will load automatically.</div></div>`
              : `<div class="alert alert-info" style="font-size:12.5px;"><div>No preset added for this branch &amp; semester yet. You can still start now and add subjects manually (or switch anytime in Settings).</div></div>`}
            <button type="submit" id="setup-submit-btn" class="btn btn-primary" style="width:100%;padding:11px;margin-top:4px;">
              Open My Planner →
            </button>
            ${packs.length ? `<div class="form-hint" style="text-align:center;">Available packs right now: ${packs.map((p) => `<strong>${esc(p.branch_code)} Sem ${p.semester}</strong>`).join(" · ")}</div>` : ""}
          </form>
        </div>
      </div>
    </div>
  `;
}

export function renderOnboardingView(state) {
  const step = state.onboardStep || 1;
  const draft = state.onboardDraft || {};
  const presets = state.gradingPresets || {};
  const presetKey = draft.grading_preset || "kjsce_10";
  const maxPts = (presets[presetKey] && presets[presetKey].max_points) || (state.profile?.grading_scale?.max_points) || 10.0;
  const subjectsDraft = draft.initial_subjects || [];

  let bodyHtml = "";
  if (step === 1) {
    bodyHtml = `
      <h2 style="font-size:21px;letter-spacing:-0.02em;">Set up your academic profile</h2>
      <p class="form-hint mt-1 mb-3">Optional details can be skipped now and completed anytime in Settings.</p>
      <div class="alert alert-info mb-3" style="font-size:12.5px;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
        <div><strong>K J Somaiya · FY IT · Sem 2?</strong> All 7 subjects, 37 modules &amp; 109 verified topics load automatically!</div>
        <button type="button" class="btn btn-sm btn-primary" data-action="fill-kjsse-fy-it-sem2">Use FY IT Sem 2 Preset</button>
      </div>
      <div class="form-grid">
        <div class="field" style="grid-column:1/-1;">
          <label>University / College Name</label>
          <input class="input" data-ob="college_name" value="${esc(draft.college_name || "")}" placeholder="e.g. State University / Institute of Technology" />
        </div>
        <div class="field">
          <label>Degree</label>
          <input class="input" data-ob="degree" value="${esc(draft.degree || "B.Tech / B.E.")}" placeholder="B.S. / B.Tech / M.S." />
        </div>
        <div class="field">
          <label>Branch / Major</label>
          <input class="input" data-ob="branch" value="${esc(draft.branch || "")}" placeholder="e.g. Computer Engineering" />
        </div>
        <div class="field">
          <label>Current Year</label>
          <input class="input" type="number" min="1" max="6" data-ob="year" value="${esc(draft.year || 1)}" />
        </div>
        <div class="field">
          <label>Current Semester</label>
          <input class="input" type="number" min="1" max="12" data-ob="semester" value="${esc(draft.semester || 1)}" />
        </div>
      </div>
    `;
  } else if (step === 2) {
    bodyHtml = `
      <h2 style="font-size:21px;letter-spacing:-0.02em;">Academic targets & study capacity</h2>
      <p class="form-hint mt-1 mb-3">Campus OS uses these rules to pace your daily plan realistically. Targets guide planning and never guarantee specific grades.</p>
      <div class="form-grid">
        <div class="field" style="grid-column:1/-1;">
          <label>University Grading System (editable later in Settings)</label>
          <select class="select" data-ob="grading_preset">
            <option value="kjsce_10" ${presetKey === "kjsce_10" ? "selected" : ""}>KJSCE 10-Point Grading System (AP/AA=10, AB=9 … FF=0)</option>
            <option value="cbcs_10" ${presetKey === "cbcs_10" ? "selected" : ""}>10-Point Engineering CBCS (O=10 … F=0)</option>
            <option value="us_4_0" ${presetKey === "us_4_0" ? "selected" : ""}>US 4.0 GPA Scale (A=4.0 … F=0.0)</option>
          </select>
        </div>
        <div class="field">
          <label>Target SGPA (max ${maxPts})</label>
          <input class="input" type="number" step="0.05" min="0" max="${maxPts}" data-ob="target_sgpa" value="${esc(draft.target_sgpa ?? (maxPts === 10 ? 9.5 : 3.8))}" />
        </div>
        <div class="field">
          <label>Previous Semester SGPA (optional)</label>
          <input class="input" type="number" step="0.05" min="0" max="${maxPts}" data-ob="previous_sgpa" value="${esc(draft.previous_sgpa ?? "")}" placeholder="Leave blank if first semester" />
        </div>
        <div class="field">
          <label>Weekday Self-Study Hours / Day</label>
          <input class="input" type="number" step="0.5" min="0.5" max="12" data-ob="daily_study_hours" value="${esc(draft.daily_study_hours ?? 3.5)}" />
        </div>
        <div class="field">
          <label>Weekend Self-Study Hours / Day</label>
          <input class="input" type="number" step="0.5" min="0.5" max="14" data-ob="weekend_study_hours" value="${esc(draft.weekend_study_hours ?? 5.0)}" />
        </div>
        <div class="field" style="grid-column:1/-1;">
          <label>Preferred Study Timing</label>
          <select class="select" data-ob="preferred_timing">
            <option value="morning" ${draft.preferred_timing === "morning" ? "selected" : ""}>Early Morning (06:00+)</option>
            <option value="afternoon" ${draft.preferred_timing === "afternoon" ? "selected" : ""}>Afternoon (14:00+)</option>
            <option value="evening" ${(draft.preferred_timing || "evening") === "evening" ? "selected" : ""}>Evening (18:00+)</option>
            <option value="night" ${draft.preferred_timing === "night" ? "selected" : ""}>Night (20:30+)</option>
          </select>
        </div>
      </div>
    `;
  } else {
    bodyHtml = `
      <h2 style="font-size:21px;letter-spacing:-0.02em;">Add your subjects & upcoming exams</h2>
      <p class="form-hint mt-1 mb-3">Optional — K J Somaiya FY IT Sem 2 students get all 7 syllabus subjects and 37 modules automatically when finishing onboarding.</p>
      <div class="form-grid mb-2" style="grid-template-columns:1.4fr 0.7fr 0.9fr auto;align-items:end;">
        <div class="field"><label>Subject Name</label><input id="ob-sub-name" class="input" placeholder="e.g. Engineering Mathematics" /></div>
        <div class="field"><label>Credits</label><input id="ob-sub-credits" type="number" step="0.5" min="0.5" value="3" class="input" /></div>
        <div class="field"><label>Exam Date</label><input id="ob-sub-exam" type="date" class="input" /></div>
        <button type="button" class="btn btn-primary" data-action="ob-add-subject">${ICONS.plus} Add</button>
      </div>
      <div class="stack-sm mt-2">
        ${subjectsDraft.length ? subjectsDraft.map((s, idx) => `
          <div class="row-between" style="padding:9px 12px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--bg-subtle);">
            <div><strong>${esc(s.name)}</strong> <span class="badge">${esc(s.credits)} cr</span> ${s.exam_date ? `<span class="badge badge-info">Exam ${esc(s.exam_date)}</span>` : ""}</div>
            <button type="button" class="btn btn-ghost btn-sm" data-action="ob-rm-subject" data-idx="${idx}">${ICONS.trash}</button>
          </div>
        `).join("") : `<div class="empty-state" style="padding:18px;">No subjects added yet — click Add above or skip straight to the Dashboard.</div>`}
      </div>
    `;
  }

  return `
    <div class="onboard-shell">
      <div class="onboard-card">
        <div class="onboard-steps">
          <div class="onboard-dot ${step >= 1 ? "active" : ""}"></div>
          <div class="onboard-dot ${step >= 2 ? "active" : ""}"></div>
          <div class="onboard-dot ${step >= 3 ? "active" : ""}"></div>
        </div>
        <div class="onboard-body">${bodyHtml}</div>
        <div class="onboard-foot">
          <div>
            ${step > 1 ? `<button type="button" class="btn" data-action="ob-prev">Back</button>` : `<button type="button" class="btn btn-ghost" data-action="ob-skip">Skip for now</button>`}
          </div>
          <div class="row">
            ${step < 3
              ? `<button type="button" class="btn btn-primary" data-action="ob-next">Next Step</button>`
              : `<button type="button" class="btn btn-primary" data-action="ob-finish">Finish & Open Dashboard</button>`}
          </div>
        </div>
      </div>
    </div>
  `;
}

export function renderDashboard(state) {
  const a = state.analytics || {};
  const verdict = a.verdict || { status: "getting_started", label: "Getting Started", message: "Set your profile to K J Somaiya · FY IT · Sem 2 to auto-load all 7 syllabus subjects, or add subjects manually." };
  const todayPlan = (state.sessions || []).filter((s) => s.plan_date === todayISO());
  const todayMin = todayPlan.reduce((sum, s) => sum + Number(s.duration_minutes || 0), 0);
  const doneMin = todayPlan.filter((s) => s.status === "completed").reduce((sum, s) => sum + Number(s.duration_minutes || 0), 0);
  const scaleMax = a.gpa?.max_points || state.profile?.grading_scale?.max_points || 4.0;
  const upcomingExams = a.upcoming_exams || [];
  const upcomingAssignments = (state.assignments || []).filter((x) => x.status !== "completed").slice(0, 5);
  const missedCount = a.missed_sessions || 0;

  return `
    <div class="stack">
      <div class="hero-banner ${esc(verdict.status)}">
        <div>
          <span class="badge ${verdict.status === "on_track" ? "badge-success" : verdict.status === "at_risk" ? "badge-danger" : verdict.status === "needs_focus" ? "badge-warning" : "badge-accent"}">
            Am I academically on track? · ${esc(verdict.label)}
          </span>
          <h2>${verdict.score != null ? `Readiness Score: ${verdict.score}/100` : `Welcome, ${esc((state.user?.name || "Student").split(" ")[0])}`}</h2>
          <p>${esc(verdict.message)}</p>
        </div>
        <div class="row-wrap">
          ${missedCount > 0 ? `<button class="btn btn-danger" data-action="reschedule-missed">${ICONS.refresh} Reschedule ${missedCount} Missed</button>` : ""}
          <button class="btn btn-primary" data-action="generate-plan">${ICONS.spark} Generate Daily Plan</button>
        </div>
      </div>

      <div class="grid-4">
        <div class="stat-card">
          <div class="stat-label">Today's Study Target</div>
          <div class="stat-value">${fmtMinutes(doneMin)} <span style="font-size:14px;font-weight:500;color:var(--text-muted);">/ ${fmtMinutes(todayMin)}</span></div>
          <div class="stat-foot">${todayPlan.filter((s) => s.status === "completed").length} of ${todayPlan.length} sessions completed</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Syllabus Completion</div>
          <div class="stat-value">${a.syllabus?.percent ?? 0}%</div>
          <div class="stat-foot">${a.syllabus?.completed_topics ?? 0}/${a.syllabus?.total_topics ?? 0} topics · ${a.syllabus?.needs_revision ?? 0} need revision</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Weekly Consistency</div>
          <div class="stat-value">${a.weekly?.completion_rate ?? 0}%</div>
          <div class="stat-foot">${fmtMinutes(a.weekly?.completed_minutes ?? 0)} done · ${a.weekly?.streak_days ?? 0}-day streak</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Target SGPA (${scaleMax} scale)</div>
          <div class="stat-value">${a.gpa?.current_sgpa != null ? Number(a.gpa.current_sgpa).toFixed(2) : "—"}</div>
          <div class="stat-foot">Target: ${Number(state.profile?.target_sgpa ?? scaleMax).toFixed(2)} · CGPA: ${a.gpa?.cgpa != null ? Number(a.gpa.cgpa).toFixed(2) : "—"}</div>
        </div>
      </div>

      <div class="grid-main-side">
        <div class="card">
          <div class="card-header">
            <div>
              <div class="card-title">Today's Study Plan · ${esc(fmtDateShort(todayISO()))}</div>
              <div class="card-sub">Generated from your actual syllabus, deadlines & confidence ratings</div>
            </div>
            <button class="btn btn-sm" data-nav="planner">Open Planner</button>
          </div>
          ${todayPlan.length ? `
            <div class="stack-sm">
              ${todayPlan.map((s) => renderSessionRow(s)).join("")}
            </div>
          ` : `
            <div class="empty-state">
              <h3>No sessions scheduled for today</h3>
              <p>Open My Subjects to check your syllabus or click Generate Daily Plan to turn your topics and deadlines into a balanced schedule.</p>
              <div class="row-wrap" style="justify-content:center;">
                <button class="btn" data-nav="subjects">Go to My Subjects</button>
                <button class="btn btn-primary" data-action="generate-plan">${ICONS.spark} Generate Plan</button>
              </div>
            </div>
          `}
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-header">
              <div class="card-title">Upcoming Examinations</div>
              <button class="btn btn-sm btn-ghost" data-nav="exams">Manage</button>
            </div>
            ${upcomingExams.length ? `
              <div class="stack-sm">
                ${upcomingExams.slice(0, 4).map((e) => `
                  <div class="row-between" style="padding:8px 10px;border:1px solid var(--border);border-radius:var(--radius-sm);">
                    <div style="min-width:0;">
                      <div style="font-weight:600;font-size:13px;">${esc(e.title)}</div>
                      <div class="form-hint">${esc(e.exam_date)} · ${esc(e.exam_type)}</div>
                    </div>
                    <span class="badge ${e.days_remaining <= 7 ? "badge-danger" : e.days_remaining <= 21 ? "badge-warning" : "badge-info"}">
                      ${e.days_remaining === 0 ? "Today" : `${e.days_remaining}d left`}
                    </span>
                  </div>
                `).join("")}
              </div>
            ` : `<div class="form-hint">No exams scheduled yet. Add exam dates to shift your planner into revision & PYQ mode automatically.</div>`}
          </div>

          <div class="card">
            <div class="card-header">
              <div class="card-title">Upcoming Assignments</div>
              <button class="btn btn-sm btn-ghost" data-nav="assignments">View All</button>
            </div>
            ${upcomingAssignments.length ? `
              <div class="stack-sm">
                ${upcomingAssignments.map((asg) => {
                  const isOver = asg.due_date < todayISO();
                  return `
                    <div class="row-between" style="padding:8px 10px;border:1px solid var(--border);border-radius:var(--radius-sm);">
                      <div style="min-width:0;">
                        <div style="font-weight:600;font-size:13px;">${esc(asg.title)}</div>
                        <div class="form-hint">${esc(asg.subject_name || "General")} · ${esc(asg.assignment_type)} · ${fmtMinutes(asg.estimated_minutes)}</div>
                      </div>
                      <span class="badge ${isOver ? "badge-danger" : asg.priority === "high" ? "badge-warning" : ""}">${isOver ? "Overdue" : esc(asg.due_date)}</span>
                    </div>
                  `;
                }).join("")}
              </div>
            ` : `<div class="form-hint">No pending assignments right now.</div>`}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">Subject-wise Progress</div>
            <div class="card-sub">Click any subject to inspect modules, topics &amp; confidence levels</div>
          </div>
          <button class="btn btn-sm" data-action="open-add-subject">${ICONS.plus} Add Subject</button>
        </div>
        ${(state.subjects || []).length ? `
          <div class="grid-3">
            ${state.subjects.map((s) => `
              <div class="subject-card" data-open-subject="${esc(s.id)}">
                <div class="subject-stripe" style="background:${esc(s.color || "#4f46e5")};"></div>
                <div class="row-between">
                  <div>
                    <div style="font-weight:700;font-size:14px;">${esc(s.name)}</div>
                    <div class="form-hint">${esc(s.code || `${s.credits} credits`)} · Diff ${s.difficulty}/5</div>
                  </div>
                  ${progressRing(s.progress_percent, 46, 5, s.color || "var(--accent)")}
                </div>
                <div class="row-wrap mt-2">
                  <span class="badge">${s.completed_topics}/${s.topic_count} topics</span>
                  ${s.revision_topics > 0 ? `<span class="badge badge-warning">${s.revision_topics} revise</span>` : ""}
                  ${s.days_to_exam != null ? `<span class="badge ${s.days_to_exam <= 10 ? "badge-danger" : "badge-info"}">${s.days_to_exam}d exam</span>` : ""}
                </div>
              </div>
            `).join("")}
          </div>
        ` : `<div class="empty-state"><h3>Add your first subject</h3><p>Set your profile to K J Somaiya · FY IT · Sem 2 to auto-load your full syllabus, or add subjects manually.</p><button class="btn btn-primary" data-action="open-add-subject">${ICONS.plus} Add Subject</button></div>`}
      </div>
    </div>
  `;
}

function renderSessionRow(s) {
  const isDone = s.status === "completed";
  const isMissed = s.status === "missed" || (s.status === "planned" && s.plan_date < todayISO());
  const taskColors = { learn: "badge-accent", practice: "badge-info", revision: "badge-warning", mock: "badge-danger", assignment: "badge-success" };
  return `
    <div class="session-item ${isDone ? "completed" : ""} ${isMissed && !isDone ? "missed" : ""}">
      <button type="button" class="check-btn ${isDone ? "checked" : ""}" data-action="toggle-session" data-id="${esc(s.id)}" data-next="${isDone ? "planned" : "completed"}" title="Mark complete">
        ${isDone ? ICONS.check : ""}
      </button>
      <div class="session-body">
        <div class="row-between" style="align-items:flex-start;gap:8px;">
          <div class="session-title">${esc(s.title)}</div>
          <div class="row-wrap" style="gap:5px;">
            <span class="badge ${taskColors[s.task_type] || ""}">${esc(s.task_type)}</span>
            <span class="badge">${fmtMinutes(s.duration_minutes)}</span>
            ${!isDone ? `<button type="button" class="btn btn-ghost btn-sm" style="padding:2px 6px;" data-action="mark-session-missed" data-id="${esc(s.id)}" title="Mark missed for adaptive reschedule">Skip</button>` : ""}
          </div>
        </div>
        <div class="session-meta">
          ${s.subject_name ? `<span><span class="color-dot" style="background:${esc(s.subject_color || "#4f46e5")};"></span> ${esc(s.subject_name)}</span>` : ""}
          ${s.start_time ? `<span>${esc(s.start_time)}</span>` : ""}
          ${s.rescheduled_count > 0 ? `<span class="badge badge-warning">Rescheduled ×${s.rescheduled_count}</span>` : ""}
          ${isMissed && !isDone ? `<span class="badge badge-danger">Needs Reschedule</span>` : ""}
        </div>
        ${s.learning_objectives ? `<div class="session-detail"><strong>Goal:</strong> ${esc(s.learning_objectives)}</div>` : ""}
        ${s.practice_prompt ? `<div class="session-detail"><strong>Practice:</strong> ${esc(s.practice_prompt)}</div>` : ""}
        ${s.rationale ? `<div class="form-hint mt-1">${esc(s.rationale)}</div>` : ""}
      </div>
    </div>
  `;
}

export function renderSubjectsView(state) {
  if (state.activeSubjectDetail) {
    return renderSubjectDetail(state.activeSubjectDetail, state);
  }
  const subjects = state.subjects || [];
  return `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2 style="font-size:20px;letter-spacing:-0.02em;">My Subjects & Syllabus Tracker</h2>
          <p class="form-hint">K J Somaiya · FY IT · Sem 2 subjects &amp; modules auto-load from your profile — track module mastery and confidence here.</p>
        </div>
        <div class="row-wrap">
          <button class="btn" data-action="load-kjsse-preset">${ICONS.subjects} Load FY IT Sem 2 Syllabus</button>
          <button class="btn btn-primary" data-action="open-add-subject">${ICONS.plus} Add Subject</button>
        </div>
      </div>

      ${subjects.length ? `
        <div class="grid-3">
          ${subjects.map((s) => `
            <div class="subject-card" data-open-subject="${esc(s.id)}">
              <div class="subject-stripe" style="background:${esc(s.color || "#4f46e5")};"></div>
              <div class="row-between">
                <div>
                  <div style="font-weight:700;font-size:15.5px;">${esc(s.name)}</div>
                  <div class="form-hint">${esc(s.code || "No code")} · ${esc(s.credits)} credits · Diff ${s.difficulty}/5</div>
                </div>
                ${progressRing(s.progress_percent, 56, 6, s.color || "var(--accent)")}
              </div>
              <div class="progress-track mt-2">
                <div class="progress-fill" style="width:${s.progress_percent}%;background:${esc(s.color || "var(--accent)")};"></div>
              </div>
              <div class="row-wrap mt-2">
                <span class="badge">${s.completed_modules}/${s.module_count} modules</span>
                <span class="badge">${s.completed_topics}/${s.topic_count} topics</span>
                <span class="badge badge-accent">Conf ${s.avg_confidence || 0}/5</span>
                ${s.revision_topics > 0 ? `<span class="badge badge-warning">${s.revision_topics} revise</span>` : ""}
                ${s.unverified_topics > 0 ? `<span class="badge badge-danger">${s.unverified_topics} unverified</span>` : ""}
              </div>
              <div class="row-between mt-2" style="font-size:12px;color:var(--text-muted);">
                <span>Practice: ${s.practice_done}/${s.practice_total}</span>
                <span>${s.days_to_exam != null ? `Exam in ${s.days_to_exam}d` : "No exam date"}</span>
              </div>
            </div>
          `).join("")}
        </div>
      ` : `
        <div class="empty-state">
          <h3>No subjects added yet</h3>
          <p>Load the official K J Somaiya FY IT Sem 2 syllabus (7 subjects · 37 modules · 109 topics) in one click, or add subjects manually.</p>
          <div class="row-wrap" style="justify-content:center;">
            <button class="btn btn-primary" data-action="load-kjsse-preset">${ICONS.subjects} Load FY IT Sem 2 Syllabus</button>
            <button class="btn" data-action="open-add-subject">${ICONS.plus} Add First Subject</button>
          </div>
        </div>
      `}
    </div>
  `;
}

function renderSubjectDetail(detail, state) {
  const { subject, modules = [] } = detail;
  const statusOptions = [
    ["not_started", "Not started"],
    ["learning", "Learning"],
    ["completed", "Completed"],
    ["needs_revision", "Needs revision"],
    ["confident", "Confident"],
  ];
  return `
    <div class="stack">
      <div class="row-between">
        <div class="row">
          <button class="btn btn-sm" data-action="close-subject">← All Subjects</button>
          <div>
            <h2 style="font-size:20px;letter-spacing:-0.02em;display:flex;align-items:center;gap:8px;">
              <span class="color-dot" style="width:12px;height:12px;background:${esc(subject.color || "#4f46e5")};"></span>
              ${esc(subject.name)}
            </h2>
            <div class="form-hint">${esc(subject.code || "")} · ${esc(subject.credits)} credits · Difficulty ${subject.difficulty}/5</div>
          </div>
        </div>
        <div class="row-wrap">
          <button class="btn btn-sm btn-primary" data-action="open-add-module" data-subject-id="${esc(subject.id)}">${ICONS.plus} Add Module</button>
          <button class="btn btn-sm btn-danger" data-action="delete-subject" data-id="${esc(subject.id)}">${ICONS.trash}</button>
        </div>
      </div>

      <div class="stack">
        ${modules.length ? modules.map((mod) => {
          const mTopics = mod.topics || [];
          const doneCnt = mTopics.filter((t) => t.status === "completed" || t.status === "confident").length;
          return `
            <div class="module-box">
              <div class="module-head">
                <div>
                  <strong>Module ${esc(mod.module_number)}: ${esc(mod.title)}</strong>
                  ${mod.description ? `<span class="badge badge-info ml-1">${esc(mod.description)}</span>` : ""}
                  <span class="badge ml-1">${doneCnt}/${mTopics.length} done</span>
                </div>
                <div class="row">
                  <button class="btn btn-sm" data-action="open-add-topic" data-module-id="${esc(mod.id)}">${ICONS.plus} Add Topic</button>
                  <button class="btn btn-sm btn-ghost" data-action="delete-module" data-id="${esc(mod.id)}">${ICONS.trash}</button>
                </div>
              </div>
              ${mTopics.length ? mTopics.map((t) => `
                <div class="topic-row">
                  <div style="min-width:220px;flex:1;">
                    <div class="row-wrap" style="gap:6px;">
                      <strong style="font-size:13.5px;">${esc(t.title)}</strong>
                      <span class="badge">${esc(t.topic_type)}</span>
                      <span class="badge ${t.weightage_source === "pyq" ? "badge-danger" : t.weightage_source === "official" ? "badge-info" : ""}" title="Evidence source">${esc(t.weightage_source)}</span>
                      <span class="badge">${esc(t.estimated_minutes)}m</span>
                      ${!t.verified ? `<span class="badge badge-warning">unverified</span>` : ""}
                    </div>
                    ${t.subtopics?.length ? `<div class="form-hint mt-1">Subtopics: ${esc(t.subtopics.join(", "))}</div>` : ""}
                  </div>
                  <div class="row-wrap" style="gap:10px;">
                    <select class="select" style="width:auto;padding:5px 8px;font-size:12px;" data-action="topic-status" data-id="${esc(t.id)}">
                      ${statusOptions.map(([v, lbl]) => `<option value="${v}" ${t.status === v ? "selected" : ""}>${lbl}</option>`).join("")}
                    </select>
                    <div class="row" style="gap:4px;" title="Confidence (1-5)">
                      <span class="form-hint">Conf</span>
                      <div class="confidence-dots">
                        ${[1, 2, 3, 4, 5].map((n) => `<button type="button" class="conf-dot ${t.confidence >= n ? "filled" : ""}" data-action="topic-conf" data-id="${esc(t.id)}" data-val="${n}" aria-label="Confidence ${n}"></button>`).join("")}
                      </div>
                    </div>
                    <button type="button" class="btn btn-sm btn-ghost" data-action="delete-topic" data-id="${esc(t.id)}">${ICONS.trash}</button>
                  </div>
                </div>
              `).join("") : `<div style="padding:14px 16px;" class="form-hint">No topics in this module yet. Click "+ Add Topic".</div>`}
            </div>
          `;
        }).join("") : `
          <div class="empty-state">
            <h3>No syllabus modules yet for ${esc(subject.name)}</h3>
            <p>Add modules and topics manually below to start tracking mastery and generating study sessions.</p>
            <div class="row-wrap" style="justify-content:center;">
              <button class="btn btn-primary" data-action="open-add-module" data-subject-id="${esc(subject.id)}">${ICONS.plus} Add Module</button>
            </div>
          </div>
        `}
      </div>
    </div>
  `;
}

export function renderPlannerView(state) {
  const sessions = state.sessions || [];
  const missedCount = state.missedCount || 0;
  const byDate = {};
  for (const s of sessions) {
    (byDate[s.plan_date] ||= []).push(s);
  }
  const dates = Object.keys(byDate).sort();
  return `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2 style="font-size:20px;letter-spacing:-0.02em;">Intelligent Daily Study Planner</h2>
          <p class="form-hint">Weighted by exam proximity, difficulty, credits, confidence, PYQ evidence & assignment deadlines.</p>
        </div>
        <div class="row-wrap">
          <button class="btn" data-action="open-add-session">${ICONS.plus} Add Session</button>
          <button class="btn ${missedCount > 0 ? "btn-danger" : ""}" data-action="reschedule-missed">${ICONS.refresh} Adaptive Reschedule${missedCount ? ` (${missedCount})` : ""}</button>
          <select id="plan-days-select" class="select" style="width:auto;padding:7px 10px;">
            <option value="7">7 days</option>
            <option value="14" selected>14 days</option>
            <option value="30">30 days</option>
          </select>
          <button class="btn btn-primary" data-action="generate-plan">${ICONS.spark} Generate Plan</button>
        </div>
      </div>

      ${state.lastPlanBanner ? `
        <div class="alert alert-info">
          <div style="flex:1;">
            <strong>${esc(state.lastPlanBanner.title)}</strong>
            <div class="form-hint" style="color:var(--text-secondary);margin-top:3px;">${esc(state.lastPlanBanner.detail)}</div>
            ${(state.lastPlanBanner.warnings || []).map((w) => `<div style="margin-top:4px;color:var(--warning);font-weight:600;">⚠ ${esc(w)}</div>`).join("")}
          </div>
          <button class="btn btn-ghost btn-sm" data-action="dismiss-banner">${ICONS.close}</button>
        </div>
      ` : ""}

      ${dates.length ? dates.map((iso) => {
        const list = byDate[iso];
        const total = list.reduce((a, x) => a + Number(x.duration_minutes || 0), 0);
        const done = list.filter((x) => x.status === "completed").reduce((a, x) => a + Number(x.duration_minutes || 0), 0);
        const isToday = iso === todayISO();
        return `
          <div class="card">
            <div class="card-header">
              <div class="row">
                <div class="card-title">${isToday ? "TODAY · " : ""}${esc(fmtDateShort(iso))}</div>
                ${isToday ? `<span class="badge badge-accent">Focus</span>` : ""}
              </div>
              <span class="badge">${fmtMinutes(done)} / ${fmtMinutes(total)} planned</span>
            </div>
            <div class="stack-sm">
              ${list.map((s) => renderSessionRow(s)).join("")}
            </div>
          </div>
        `;
      }).join("") : `
        <div class="empty-state">
          <h3>Your study plan is empty</h3>
          <p>Add subjects and modules under My Subjects, then click <strong>Generate Plan</strong> to build a realistic daily schedule tailored to your hours and exams.</p>
          <button class="btn btn-primary" data-action="generate-plan">${ICONS.spark} Generate 14-Day Plan</button>
        </div>
      `}
    </div>
  `;
}

export function renderAssignmentsView(state) {
  const filter = state.assignmentFilter || "all";
  const all = state.assignments || [];
  const today = todayISO();
  const filtered = all.filter((a) => {
    if (filter === "open") return a.status !== "completed";
    if (filter === "overdue") return a.status !== "completed" && a.due_date < today;
    if (filter === "completed") return a.status === "completed";
    return true;
  });
  return `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2 style="font-size:20px;letter-spacing:-0.02em;">Assignments & Deadlines</h2>
          <p class="form-hint">Deadlines automatically reserve prep blocks inside your Study Planner.</p>
        </div>
        <button class="btn btn-primary" data-action="open-add-assignment">${ICONS.plus} Add Assignment</button>
      </div>
      <div class="tabs">
        ${[["all", `All (${all.length})`], ["open", "Upcoming"], ["overdue", "Overdue"], ["completed", "Completed"]].map(([k, lbl]) => `
          <button class="tab-btn ${filter === k ? "active" : ""}" data-assignment-filter="${k}">${lbl}</button>
        `).join("")}
      </div>
      <div class="card">
        ${filtered.length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Done</th><th>Assignment</th><th>Subject</th><th>Type</th><th>Deadline</th><th>Est.</th><th>Priority</th><th></th></tr></thead>
              <tbody>
                ${filtered.map((a) => {
                  const done = a.status === "completed";
                  const over = !done && a.due_date < today;
                  return `
                    <tr style="${done ? "opacity:0.65;" : ""}">
                      <td><button class="check-btn ${done ? "checked" : ""}" data-action="toggle-assignment" data-id="${esc(a.id)}" data-next="${done ? "todo" : "completed"}">${done ? ICONS.check : ""}</button></td>
                      <td>
                        <div style="font-weight:600;${done ? "text-decoration:line-through;" : ""}">${esc(a.title)}</div>
                        ${a.description ? `<div class="form-hint">${esc(a.description)}</div>` : ""}
                      </td>
                      <td>${esc(a.subject_name || "General")}</td>
                      <td><span class="badge">${esc(a.assignment_type)}</span></td>
                      <td><span class="badge ${over ? "badge-danger" : ""}">${esc(a.due_date)}${over ? " · Overdue" : ""}</span></td>
                      <td>${fmtMinutes(a.estimated_minutes)}</td>
                      <td><span class="badge ${a.priority === "high" ? "badge-danger" : a.priority === "medium" ? "badge-warning" : ""}">${esc(a.priority)}</span></td>
                      <td><button class="btn btn-sm btn-ghost" data-action="delete-assignment" data-id="${esc(a.id)}">${ICONS.trash}</button></td>
                    </tr>
                  `;
                }).join("")}
              </tbody>
            </table>
          </div>
        ` : `<div class="empty-state"><h3>No matching assignments</h3><p>Track lab journals, practicals, viva prep, presentations, projects & homework here.</p></div>`}
      </div>
    </div>
  `;
}

export function renderExamsView(state) {
  const exams = state.exams || [];
  return `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2 style="font-size:20px;letter-spacing:-0.02em;">Examination Manager</h2>
          <p class="form-hint">Countdowns automatically shift your Study Planner toward active recall, PYQs, and revision as exam dates approach.</p>
        </div>
        <button class="btn btn-primary" data-action="open-add-exam">${ICONS.plus} Add Exam</button>
      </div>
      ${exams.length ? `
        <div class="grid-3">
          ${exams.map((e) => {
            const d = e.days_remaining;
            const badgeCls = d < 0 ? "" : d <= 7 ? "badge-danger" : d <= 21 ? "badge-warning" : "badge-info";
            return `
              <div class="card">
                <div class="row-between">
                  <span class="badge badge-accent">${esc(e.exam_type)}</span>
                  <span class="badge ${badgeCls}">${d < 0 ? "Past" : d === 0 ? "Today!" : `${d} days left`}</span>
                </div>
                <h3 style="margin-top:10px;font-size:15.5px;">${esc(e.title)}</h3>
                <div class="form-hint mt-1">${esc(e.subject_name || "General")} · ${esc(e.exam_date)}${e.start_time ? ` at ${esc(e.start_time)}` : ""}</div>
                ${e.syllabus_scope ? `<p style="font-size:12.5px;color:var(--text-secondary);margin-top:8px;">Scope: ${esc(e.syllabus_scope)}</p>` : ""}
                <div class="row-between mt-3">
                  <span class="badge" title="Weightage evidence source">${e.weightage_percent != null ? `${e.weightage_percent}% · ` : ""}${esc(e.weightage_source)}</span>
                  <button class="btn btn-sm btn-ghost" data-action="delete-exam" data-id="${esc(e.id)}">${ICONS.trash}</button>
                </div>
              </div>
            `;
          }).join("")}
        </div>
      ` : `<div class="empty-state"><h3>No exams added yet</h3><p>Add internal tests, mid-sems, end-sems, practicals, and vivas to unlock intelligent countdown scheduling.</p><button class="btn btn-primary" data-action="open-add-exam">${ICONS.plus} Add Exam</button></div>`}
    </div>
  `;
}

export function renderCalendarView(state) {
  const cursor = state.calendarMonth || todayISO().slice(0, 7);
  const [y, m] = cursor.split("-").map(Number);
  const firstDay = new Date(y, m - 1, 1);
  const monthLabel = firstDay.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  const startDow = firstDay.getDay();
  const gridStart = new Date(y, m - 1, 1 - startDow);
  const today = todayISO();

  const cal = state.calendarData || { sessions: [], assignments: [], exams: [] };
  const eventsByDate = {};
  for (const s of cal.sessions || []) {
    (eventsByDate[s.plan_date] ||= []).push({ type: s.status === "completed" ? "done" : "session", text: `${s.start_time ? s.start_time + " " : ""}${s.title}` });
  }
  for (const a of cal.assignments || []) {
    (eventsByDate[a.due_date] ||= []).push({ type: "assignment", text: `DUE: ${a.title}` });
  }
  for (const e of cal.exams || []) {
    (eventsByDate[e.exam_date] ||= []).push({ type: "exam", text: `EXAM: ${e.title}` });
  }

  const cells = [];
  for (let i = 0; i < 42; i++) {
    const dt = new Date(gridStart);
    dt.setDate(gridStart.getDate() + i);
    const iso = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
    const other = dt.getMonth() !== m - 1;
    const evs = eventsByDate[iso] || [];
    cells.push(`
      <div class="cal-cell ${other ? "other-month" : ""} ${iso === today ? "today" : ""}">
        <div class="cal-day-num">${dt.getDate()}</div>
        ${evs.slice(0, 3).map((ev) => `<div class="cal-pill ${ev.type}" title="${esc(ev.text)}">${esc(ev.text)}</div>`).join("")}
        ${evs.length > 3 ? `<div class="form-hint" style="font-size:10px;">+${evs.length - 3} more</div>` : ""}
      </div>
    `);
  }

  return `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2 style="font-size:20px;letter-spacing:-0.02em;">Academic Calendar · ${esc(monthLabel)}</h2>
          <p class="form-hint">Unified view of study sessions, assignment deadlines, and examinations.</p>
        </div>
        <div class="row-wrap">
          <button class="btn btn-sm" data-action="cal-prev">← Prev</button>
          <button class="btn btn-sm" data-action="cal-today">Today</button>
          <button class="btn btn-sm" data-action="cal-next">Next →</button>
          <button type="button" class="btn btn-primary btn-sm" data-action="export-ics">${ICONS.download} Export .ics</button>
        </div>
      </div>
      <div class="card">
        <div class="cal-grid mb-1">
          ${["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((d) => `<div class="cal-head">${d}</div>`).join("")}
        </div>
        <div class="cal-grid">${cells.join("")}</div>
        <div class="row-wrap mt-2" style="font-size:12px;">
          <span class="cal-pill session">Study Session</span>
          <span class="cal-pill done">Completed</span>
          <span class="cal-pill assignment">Assignment Due</span>
          <span class="cal-pill exam">Examination</span>
        </div>
      </div>
    </div>
  `;
}

export function renderAnalyticsView(state) {
  const a = state.analytics || {};
  const gpaData = state.resultsData || { results: [], summary: a.gpa || { max_points: 4.0, semesters: [] } };
  const sum = gpaData.summary || { max_points: 4.0, semesters: [] };
  const scale = state.profile?.grading_scale || { grades: [], max_points: 4.0, name: "US 4.0 GPA Scale" };

  return `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2 style="font-size:20px;letter-spacing:-0.02em;">Analytics & SGPA / CGPA Tracker</h2>
          <p class="form-hint">Using configured scale: <strong>${esc(sum.scale_name || scale.name)}</strong> (max ${sum.max_points}). Targets support planning and are not grade guarantees.</p>
        </div>
        <button class="btn btn-primary" data-action="open-add-result">${ICONS.plus} Add Subject Grade</button>
      </div>

      <div class="grid-4">
        <div class="stat-card">
          <div class="stat-label">Current SGPA</div>
          <div class="stat-value">${sum.current_sgpa != null ? Number(sum.current_sgpa).toFixed(2) : "—"}</div>
          <div class="stat-foot">Target: ${Number(state.profile?.target_sgpa ?? sum.max_points).toFixed(2)} / ${sum.max_points}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Cumulative CGPA</div>
          <div class="stat-value">${sum.cgpa != null ? Number(sum.cgpa).toFixed(2) : "—"}</div>
          <div class="stat-foot">${sum.total_credits || 0} total credits counted</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Revision Coverage</div>
          <div class="stat-value">${a.syllabus?.revision_coverage ?? 0}%</div>
          <div class="stat-foot">${a.syllabus?.confident_topics ?? 0} confident · ${a.syllabus?.needs_revision ?? 0} flagged</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Assignments Done</div>
          <div class="stat-value">${a.assignments?.completed ?? 0}/${a.assignments?.total ?? 0}</div>
          <div class="stat-foot">${a.assignments?.overdue ?? 0} overdue</div>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div class="card-title">Weekly Study Consistency (Last 7 Days)</div>
            <span class="badge badge-accent">${a.weekly?.streak_days ?? 0}-day streak</span>
          </div>
          ${weeklyBarChart(a.weekly?.daily || [])}
        </div>
        <div class="card">
          <div class="card-header">
            <div class="card-title">SGPA Trend Across Semesters</div>
            <button class="btn btn-sm btn-ghost" data-nav="settings">Edit Grading Scale</button>
          </div>
          ${gpaTrendChart(sum.semesters || [], sum.max_points || 4.0, state.profile?.target_sgpa)}
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-title mb-2">Subjects Needing Most Attention</div>
          ${(a.weak_subjects || []).length ? `
            <div class="stack-sm">
              ${a.weak_subjects.map((s) => `
                <div class="row-between" style="padding:10px;border:1px solid var(--border);border-radius:var(--radius-sm);">
                  <div>
                    <strong>${esc(s.name)}</strong>
                    <div class="form-hint">${s.progress_percent}% complete · avg confidence ${s.avg_confidence}/5</div>
                  </div>
                  <button class="btn btn-sm" data-open-subject="${esc(s.id)}">Review</button>
                </div>
              `).join("")}
            </div>
          ` : `<div class="form-hint">Add syllabus topics and confidence ratings to surface weak subjects.</div>`}
        </div>
        <div class="card">
          <div class="card-title mb-2">Overall Syllabus Readiness</div>
          <div class="row" style="gap:18px;">
            ${progressRing(a.syllabus?.percent ?? 0, 92, 9, "var(--accent)")}
            <div class="stack-sm" style="flex:1;">
              <div><strong>${a.syllabus?.completed_topics ?? 0}</strong> of ${a.syllabus?.total_topics ?? 0} topics completed</div>
              <div class="form-hint">Confident: ${a.syllabus?.confident_topics ?? 0} · Needs revision: ${a.syllabus?.needs_revision ?? 0}</div>
              <div class="form-hint">Active missed sessions: ${a.missed_sessions ?? 0}</div>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">Semester Results Ledger</div>
            <div class="card-sub">Calculates SGPA & CGPA using your university's configured grading points</div>
          </div>
          <button class="btn btn-sm btn-primary" data-action="open-add-result">${ICONS.plus} Add Result</button>
        </div>
        ${(sum.excluded_results || []).length ? `<div class="alert alert-info mb-2"><strong>${sum.excluded_results.length}</strong> course(s) marked Absent (<code>XX</code>) are excluded from the SGPA/CGPA denominator until cleared in a re-exam: ${esc(sum.excluded_results.map((x) => x.subject_name).join(", "))}.</div>` : ""}
        ${(sum.unresolved_grades || []).length ? `<div class="alert alert-warning mb-2">Unrecognized grade(s) skipped in GPA math: <strong>${esc(sum.unresolved_grades.join(", "))}</strong>. Add them to your grading scale in Settings.</div>` : ""}
        ${(gpaData.results || []).length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Term</th><th>Subject</th><th>Credits</th><th>Grade</th><th>Points</th><th></th></tr></thead>
              <tbody>
                ${gpaData.results.map((r) => {
                  const found = (scale.grades || []).find((g) => g.grade.toUpperCase() === String(r.grade).toUpperCase());
                  const excluded = found && found.exclude_from_gpa && r.grade_points == null;
                  const pts = excluded ? "Excluded" : (r.grade_points != null ? r.grade_points : (found && found.points != null ? found.points : "—"));
                  return `
                    <tr>
                      <td>${esc(r.term_label)}</td>
                      <td><strong>${esc(r.subject_name)}</strong> ${r.subject_code ? `<span class="form-hint">(${esc(r.subject_code)})</span>` : ""}</td>
                      <td>${esc(r.credits)}</td>
                      <td><span class="badge ${excluded ? "badge-warning" : "badge-accent"}">${esc(r.grade)}</span></td>
                      <td>${esc(pts)}</td>
                      <td><button class="btn btn-sm btn-ghost" data-action="delete-result" data-id="${esc(r.id)}">${ICONS.trash}</button></td>
                    </tr>
                  `;
                }).join("")}
              </tbody>
            </table>
          </div>
        ` : `<div class="empty-state"><h3>No semester grades logged yet</h3><p>Add your subject-wise grades and credits to compute SGPA and CGPA automatically under your configured grading scale.</p></div>`}
      </div>
    </div>
  `;
}

export function renderMentorView(state) {
  const messages = state.mentorMessages || [];
  const ai = state.aiStatus || {};
  const quickPrompts = [
    "What should I study today?",
    "Which topics are still remaining?",
    "Am I on track for my examinations?",
    "Which subject needs more attention?",
    "Make a revision plan for the next 7 days",
    "Quiz me on my weak topics",
    "Analyse my previous year question papers",
  ];
  return `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2 style="font-size:20px;letter-spacing:-0.02em;">AI Study Assistant</h2>
          <p class="form-hint">Engine: <strong>${esc(ai.label || "Built-in Offline Grounded Engine")}</strong> · Answers strictly from your syllabus, topics, exams &amp; assignments.</p>
        </div>
        <button class="btn btn-sm" data-action="clear-mentor">${ICONS.trash} Clear Chat</button>
      </div>
      <div class="chat-shell">
        <div id="chat-messages" class="chat-messages">
          ${messages.length ? messages.map((m) => `
            <div class="chat-bubble ${m.role === "user" ? "user" : "assistant"}">
              <div>${m.role === "user" ? esc(m.content) : renderMarkdownLight(m.content)}</div>
              ${m.citations?.length ? `<div class="chat-citations">${m.citations.map((c) => `<span class="badge">${esc(c.label)}</span>`).join("")}</div>` : ""}
            </div>
          `).join("") : `
            <div class="empty-state" style="margin:auto;">
              <h3>Ask your grounded academic mentor</h3>
              <p>I only cite topics, notes, PYQs, exams, and assignments actually stored in your Campus OS workspace — never invented syllabus items.</p>
            </div>
          `}
        </div>
        <div class="chat-prompts">
          ${quickPrompts.map((p) => `<button type="button" class="btn btn-sm" data-mentor-prompt="${esc(p)}">${esc(p)}</button>`).join("")}
        </div>
        <form id="mentor-form" class="chat-composer">
          <input id="mentor-input" class="input" placeholder="Ask about your syllabus, revision plan, PYQs, or quiz…" autocomplete="off" />
          <button type="submit" class="btn btn-primary">${ICONS.spark} Ask</button>
        </form>
      </div>
    </div>
  `;
}

function matchAttSubject(slotName, attSubjects) {
  const low = String(slotName || "").trim().toLowerCase();
  if (!low) return null;
  return (attSubjects || []).find((x) => (x.subject_name || "").trim().toLowerCase() === low)
    || (attSubjects || []).find((x) => low.includes((x.subject_name || "").trim().toLowerCase()) || (x.subject_name || "").trim().toLowerCase().includes(low))
    || null;
}

function getUpcomingSlotsForSubject(subjectName, timetable, maxCount = 3, startDate = new Date(), includeStart = true) {
  const low = String(subjectName || "").trim().toLowerCase();
  if (!low || !timetable) return [];
  const results = [];
  const dayFull = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  const dayShort = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const startOffset = includeStart ? 0 : 1;
  for (let d = startOffset; d < 45 && results.length < maxCount; d++) {
    const dt = new Date(startDate.getFullYear(), startDate.getMonth(), startDate.getDate() + d);
    const slots = timetable[dayFull[dt.getDay()]] || [];
    for (const sl of slots) {
      const sLow = String(sl.subject || "").trim().toLowerCase();
      if (sLow === low) {
        const lbl = d === 0 ? `Today (${sl.start})` : d === 1 ? `Tomorrow (${sl.start})` : `${dayShort[dt.getDay()]} ${dt.getDate()} (${sl.start})`;
        results.push({ label: lbl, day: dayShort[dt.getDay()], dateNum: dt.getDate(), start: sl.start, end: sl.end });
        if (results.length >= maxCount) break;
      }
    }
  }
  return results;
}

function evalDaySlots(dayDate, timetable, attSubjects, offsetFromToday = 0) {
  const dayFull = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  const dayName = dayFull[dayDate.getDay()];
  const rawSlots = (timetable && timetable[dayName]) || [];
  const seenCount = {};
  const totalOnDay = {};
  for (const sl of rawSlots) {
    const matched = matchAttSubject(sl.subject, attSubjects);
    const key = matched ? matched.subject_id : `raw:${sl.subject}`;
    totalOnDay[key] = (totalOnDay[key] || 0) + 1;
  }

  let mustCount = 0;
  let warnCount = 0;
  let safeCount = 0;
  let unknownCount = 0;

  const items = rawSlots.map((sl) => {
    const matched = matchAttSubject(sl.subject, attSubjects);
    if (!matched) {
      unknownCount++;
      return { slot: sl, subject: null, status: "unmatched", badge: "Not tracked", badgeCls: "", detail: "Add this subject to track attendance.", curPct: null, skipPct: null, nextDates: [] };
    }
    const key = matched.subject_id;
    seenCount[key] = (seenCount[key] || 0) + 1;
    const seqNum = seenCount[key];
    const dayTotal = totalOnDay[key];
    const A = matched.attended;
    const C = matched.conducted;
    const minP = matched.min_pct;
    const prefP = matched.pref_pct;

    if (C === 0) {
      unknownCount++;
      return {
        slot: sl, subject: matched, status: "no_data", badge: "Log counts first", badgeCls: "",
        detail: `No classes logged yet (0/0). Attend or tap Edit to add past counts.`,
        curPct: null, skipPct: null, nextDates: [],
      };
    }

    const curPct = (A / C) * 100;
    const skipPct = (A / (C + seqNum)) * 100;
    const attendPct = ((A + seqNum) / (C + seqNum)) * 100;
    const nextDates = getUpcomingSlotsForSubject(matched.subject_name, timetable, 3, dayDate, false);
    const seqNote = dayTotal > 1 ? ` (skipping ${seqNum} of ${dayTotal} today)` : "";

    let status, badge, badgeCls, detail;
    if (skipPct + 1e-9 < minP) {
      mustCount++;
      status = "must";
      badge = "Must attend";
      badgeCls = "badge-danger";
      const t = minP / 100;
      const needNow = minP >= 100 ? null : Math.max(1, Math.ceil((t * C - A) / (1 - t) - 1e-9));
      const recDates = needNow ? getUpcomingSlotsForSubject(matched.subject_name, timetable, Math.min(3, needNow), dayDate, true) : [];
      detail = curPct + 1e-9 < minP
        ? `Currently <strong>${curPct.toFixed(1)}%</strong> (${A}/${C}). Skipping drops you to <strong>${skipPct.toFixed(1)}%</strong>. ${needNow ? `Attend <strong>${needNow}</strong> straight${recDates.length ? `: ${recDates.map((x) => x.label).join(", ")}` : ""}.` : ""}`
        : `Skipping${seqNote} drops you to <strong>${skipPct.toFixed(1)}%</strong> — below ${minP}%. Attending moves you to <strong>${attendPct.toFixed(1)}%</strong>.`;
    } else if (skipPct + 1e-9 < prefP) {
      warnCount++;
      status = "warn";
      badge = "Better attend";
      badgeCls = "badge-warning";
      detail = `Skipping${seqNote} drops you to <strong>${skipPct.toFixed(1)}%</strong> (above ${minP}% min, below ${prefP}% goal).`;
    } else {
      safeCount++;
      status = "safe";
      badge = "Safe to skip";
      badgeCls = "badge-success";
      const skipsLeft = Math.max(0, Math.floor((A / (prefP / 100)) - C + 1e-9));
      detail = `Even if you skip${seqNote}, you stay at <strong>${skipPct.toFixed(1)}%</strong> (≥${prefP}% goal · ${skipsLeft} safe skip${skipsLeft === 1 ? "" : "s"} left).`;
    }
    return { slot: sl, subject: matched, status, badge, badgeCls, detail, curPct, skipPct, attendPct, nextDates, dayTotal, seqNum };
  });

  // Whole-day skip impact summary (unique subjects affected)
  const uniqueImpact = [];
  const seenImpact = new Set();
  for (const it of items) {
    if (!it.subject || it.subject.conducted === 0 || seenImpact.has(it.subject.subject_id)) continue;
    seenImpact.add(it.subject.subject_id);
    const id = it.subject.subject_id;
    const cnt = totalOnDay[id];
    const afterPct = (it.subject.attended / (it.subject.conducted + cnt)) * 100;
    const cls = afterPct + 1e-9 < it.subject.min_pct ? "must" : afterPct + 1e-9 < it.subject.pref_pct ? "warn" : "safe";
    uniqueImpact.push({ name: it.subject.subject_name, cnt, afterPct, cls, minP: it.subject.min_pct, prefP: it.subject.pref_pct });
  }

  let dayStatus = "empty";
  let verdict = `No classes scheduled on ${dayName} — free day!`;
  if (rawSlots.length > 0) {
    if (mustCount > 0) {
      dayStatus = "must";
      verdict = `Don't skip ${offsetFromToday === 0 ? "today" : dayName} — <strong>${mustCount}</strong> class${mustCount === 1 ? "" : "es"} must attend${safeCount ? `, ${safeCount} safe to skip` : ""}.`;
    } else if (warnCount > 0) {
      dayStatus = "warn";
      verdict = `Better to attend ${offsetFromToday === 0 ? "today" : dayName} — <strong>${warnCount}</strong> class${warnCount === 1 ? "" : "es"} would dip below your preferred goal.`;
    } else if (safeCount > 0 && unknownCount === 0) {
      dayStatus = "safe";
      verdict = `Yes! All <strong>${safeCount}</strong> class${safeCount === 1 ? "" : "es"} on ${offsetFromToday === 0 ? "today" : dayName} are safe to skip.`;
    } else if (safeCount > 0) {
      dayStatus = "safe";
      verdict = `<strong>${safeCount}</strong> safe to skip, <strong>${unknownCount}</strong> need attendance counts first.`;
    } else {
      dayStatus = "unknown";
      verdict = `Enter your current attended/total counts (tap <strong>Edit Counts</strong> above) so I can tell you what's safe to skip.`;
    }
  }

  return { dayName, rawSlots, items, mustCount, warnCount, safeCount, unknownCount, dayStatus, verdict, uniqueImpact };
}

export function renderAttendanceView(state) {
  const att = state.attendance || { settings: { min_attendance_pct: 75, preferred_attendance_pct: 80, attendance_rounding: "exact" }, overall: { attended: 0, conducted: 0, missed: 0, current_pct: null, cancelled: 0 }, counts: { below_min: 0, buffer_zone: 0, above_pref: 0, no_classes: 0 }, subjects: [], records: [] };
  const s = att.settings || {};
  const ov = att.overall || {};
  const cnt = att.counts || {};
  const subs = att.subjects || [];
  const timetable = state.profile?.weekly_timetable || {};
  const simSubId = state.simSubjectId || (subs[0]?.subject_id || "");
  const simSub = subs.find((x) => x.subject_id === simSubId) || null;
  const simAttend = Number(state.simAttend ?? 0);
  const simMiss = Number(state.simMiss ?? 0);
  const simDayOffset = Math.max(0, Math.min(6, Number(state.simDayOffset ?? 0)));

  const nowDt = new Date();
  const dayShort = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const weekDays = Array.from({ length: 7 }, (_, i) => {
    const dt = new Date(nowDt.getFullYear(), nowDt.getMonth(), nowDt.getDate() + i);
    const ev = evalDaySlots(dt, timetable, subs, i);
    return { offset: i, date: dt, short: i === 0 ? "Today" : dayShort[dt.getDay()], num: dt.getDate(), ...ev };
  });
  const activeDay = weekDays[simDayOffset] || weekDays[0];

  let simHtml = `<div class="form-hint">Pick a subject above to preview how your attendance changes.</div>`;
  if (simSub) {
    const curA = simSub.attended;
    const curC = simSub.conducted;
    const curPct = curC > 0 ? (curA / curC) * 100 : null;
    const newA = curA + simAttend;
    const newC = curC + simAttend + simMiss;
    const pct = newC > 0 ? (newA / newC) * 100 : null;
    const delta = pct != null && curPct != null ? pct - curPct : null;
    const isBelow = pct != null && pct + 1e-9 < simSub.min_pct;
    const isBuffer = pct != null && !isBelow && pct + 1e-9 < simSub.pref_pct;
    const isSafe = pct != null && !isBelow && !isBuffer;
    const alertCls = isBelow ? "alert-danger" : isBuffer ? "alert-warning" : isSafe ? "alert-success" : "alert-info";
    const barColor = isBelow ? "var(--danger)" : isBuffer ? "var(--warning)" : isSafe ? "var(--success)" : "var(--accent)";
    const statusTxt = pct == null ? "No classes yet" : isBelow ? "Below minimum" : isBuffer ? "Close to limit" : "Safe";
    const badgeCls = isBelow ? "badge-danger" : isBuffer ? "badge-warning" : isSafe ? "badge-success" : "";

    let recoveryNeeded = 0;
    if (isBelow && simSub.min_pct < 100) {
      const t = simSub.min_pct / 100;
      recoveryNeeded = Math.max(0, Math.ceil((t * newC - newA) / (1 - t) - 1e-9));
    }

    let verdict = "";
    if (curC === 0 && simAttend === 0 && simMiss === 0) {
      verdict = `No classes logged for this subject yet. Tap <strong>Edit</strong> to enter your current counts, or tap a button above to test a scenario.`;
    } else if (simAttend === 0 && simMiss === 0) {
      verdict = `Currently <strong>${curPct.toFixed(1)}%</strong> (${curA}/${curC}). Use <strong>+</strong> or the quick buttons above to test skipping or attending classes.`;
    } else if (curC === 0 && simAttend === 0 && simMiss > 0) {
      verdict = `You haven't logged past classes yet, so missing ${simMiss} right now starts you at <strong>0%</strong>. Try adding classes you've already attended first.`;
    } else if (isSafe) {
      verdict = `You're good! You stay above your <strong>${simSub.pref_pct}%</strong> target.`;
    } else if (isBuffer) {
      verdict = `Careful — still above the <strong>${simSub.min_pct}%</strong> minimum, but below your <strong>${simSub.pref_pct}%</strong> safety goal.`;
    } else {
      verdict = `This drops you below <strong>${simSub.min_pct}%</strong>. After this, you'd need to attend <strong>${recoveryNeeded}</strong> straight class${recoveryNeeded === 1 ? "" : "es"} to recover.`;
    }

    simHtml = `
      <div class="alert ${alertCls}" style="flex-direction:column;gap:10px;padding:14px;">
        <div class="row-between" style="width:100%;align-items:center;">
          <div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;">
            ${curPct != null ? `<span style="font-size:13px;color:var(--text-muted);text-decoration:${(simAttend || simMiss) ? "line-through" : "none"};">${curPct.toFixed(1)}%</span>` : ""}
            ${curPct != null && (simAttend || simMiss) ? `<span style="color:var(--text-muted);">→</span>` : ""}
            <strong style="font-size:24px;line-height:1;letter-spacing:-0.02em;">${pct != null ? `${pct.toFixed(1)}%` : "—"}</strong>
            ${delta != null && (simAttend || simMiss) ? `<span class="badge ${delta >= 0 ? "badge-success" : "badge-danger"}">${delta >= 0 ? "+" : ""}${delta.toFixed(1)}%</span>` : ""}
          </div>
          <span class="badge ${badgeCls}">${esc(statusTxt)}</span>
        </div>
        ${pct != null ? `
          <div style="position:relative;width:100%;margin-top:2px;">
            <div class="progress-track" style="height:10px;">
              <div class="progress-fill" style="width:${Math.min(100, Math.max(0, pct))}%;background:${barColor};transition:width .2s ease;"></div>
            </div>
            <div title="Minimum ${simSub.min_pct}%" style="position:absolute;top:-3px;bottom:-3px;left:${simSub.min_pct}%;width:2px;background:var(--danger);opacity:0.85;"></div>
            <div title="Safe goal ${simSub.pref_pct}%" style="position:absolute;top:-3px;bottom:-3px;left:${simSub.pref_pct}%;width:2px;background:var(--success);opacity:0.85;"></div>
          </div>
          <div class="row-between form-hint" style="width:100%;font-size:11px;margin-top:-4px;">
            <span>${newA} attended out of ${newC} total</span>
            <span>Red line: ${simSub.min_pct}% · Green: ${simSub.pref_pct}%</span>
          </div>
        ` : ""}
        <div style="font-size:12.5px;line-height:1.45;width:100%;">${verdict}</div>
        <details style="width:100%;font-size:11.5px;color:var(--text-secondary);">
          <summary style="cursor:pointer;user-select:none;">Show the math</summary>
          <div style="margin-top:4px;font-family:var(--mono);">(${curA} + ${simAttend}) ÷ (${curC} + ${simAttend} + ${simMiss}) = ${newA} ÷ ${newC}${pct != null ? ` = ${pct.toFixed(2)}%` : ""}</div>
        </details>
      </div>
    `;
  }

  const subjMap = Object.fromEntries((state.subjects || []).map((x) => [x.id, x]));

  return `
    <div class="stack">
      <div class="row-between">
        <div>
          <h2 style="font-size:20px;letter-spacing:-0.02em;">Smart Attendance Intelligence</h2>
          <p class="form-hint">Min: <strong>${esc(s.min_attendance_pct)}%</strong> · Preferred: <strong>${esc(s.preferred_attendance_pct)}%</strong> · Rounding: <strong>${esc(s.attendance_rounding)}</strong>. Cancelled classes are never counted as absences.</p>
        </div>
        <div class="row-wrap">
          <button class="btn btn-sm" data-action="open-att-settings">Thresholds</button>
          <button class="btn btn-sm" data-action="open-att-log">${ICONS.plus} Mark Class</button>
          <button class="btn btn-sm btn-primary" data-action="open-att-baseline">Edit Counts / Baseline</button>
        </div>
      </div>

      <div class="grid-4">
        <div class="stat-card">
          <div class="stat-label">Overall Attendance</div>
          <div class="stat-value">${ov.current_pct != null ? `${ov.current_pct}%` : "—"}</div>
          <div class="stat-foot">${ov.attended || 0}/${ov.conducted || 0} attended · ${ov.cancelled || 0} cancelled</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Below ${esc(s.min_attendance_pct)}% (Danger)</div>
          <div class="stat-value" style="color:var(--danger);">${cnt.below_min || 0}</div>
          <div class="stat-foot">Needs immediate recovery</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Between ${esc(s.min_attendance_pct)}%–${esc(s.preferred_attendance_pct)}%</div>
          <div class="stat-value" style="color:var(--warning);">${cnt.buffer_zone || 0}</div>
          <div class="stat-foot">Thin safety buffer</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Above ${esc(s.preferred_attendance_pct)}% (Safe)</div>
          <div class="stat-value" style="color:var(--success);">${cnt.above_pref || 0}</div>
          <div class="stat-foot">Healthy attendance margin</div>
        </div>
      </div>

      <div class="grid-main-side">
        <div class="card stack">
          <div class="card-header">
            <div class="card-title">Subject-wise Smart Skip & Recovery Calculator</div>
            <span class="badge">Safety buffer enforced</span>
          </div>
          ${subs.length ? subs.map((x) => {
            const pct = x.current_pct;
            const fillColor = x.band === "below_min" ? "var(--danger)" : x.band === "buffer_zone" ? "var(--warning)" : x.band === "above_pref" ? "var(--success)" : "var(--accent)";
            const badgeCls = x.band === "below_min" ? "badge-danger" : x.band === "buffer_zone" ? "badge-warning" : x.band === "above_pref" ? "badge-success" : "";
            const compKeys = Object.keys(x.components || {});
            return `
              <div style="border:1px solid var(--border);border-radius:var(--radius-md);padding:14px;background:var(--bg-elevated);">
                <div class="row-between">
                  <div>
                    <strong style="font-size:15px;">${esc(x.subject_name)}</strong>
                    <span class="form-hint">${x.subject_code ? ` · ${esc(x.subject_code)}` : ""}</span>
                  </div>
                  <div class="row-wrap">
                    <span class="badge ${badgeCls}" style="font-size:12.5px;padding:3px 10px;">${pct != null ? `${pct}%` : "No classes"}</span>
                    <button class="btn btn-sm btn-ghost" data-action="open-att-baseline" data-subject-id="${esc(x.subject_id)}">Edit</button>
                  </div>
                </div>
                <div style="position:relative;margin-top:8px;">
                  <div class="progress-track" style="height:9px;">
                    <div class="progress-fill" style="width:${Math.min(100, x.raw_pct || 0)}%;background:${fillColor};"></div>
                  </div>
                  <div title="Minimum ${x.min_pct}%" style="position:absolute;top:-2px;bottom:-2px;left:${x.min_pct}%;width:2px;background:var(--danger);opacity:0.75;"></div>
                  <div title="Preferred ${x.pref_pct}%" style="position:absolute;top:-2px;bottom:-2px;left:${x.pref_pct}%;width:2px;background:var(--success);opacity:0.75;"></div>
                </div>
                <div class="row-wrap mt-2" style="font-size:12px;">
                  <span class="badge">Attended: ${x.attended}/${x.conducted}</span>
                  <span class="badge">Missed: ${x.missed}</span>
                  ${x.cancelled ? `<span class="badge">${x.cancelled} cancelled (excluded)</span>` : ""}
                  ${x.remaining_classes != null ? `<span class="badge badge-info">${x.remaining_classes} left in sem</span>` : ""}
                </div>
                <div class="grid-2 mt-2" style="gap:8px;font-size:12.5px;">
                  <div style="padding:8px 10px;border-radius:8px;background:var(--bg-subtle);">
                    <div class="form-hint">Safe to skip (stay ≥${x.min_pct}%)</div>
                    <div style="font-size:16px;font-weight:700;margin-top:2px;">${x.conducted > 0 ? `${x.can_miss_min} class${x.can_miss_min === 1 ? "" : "es"}` : "—"}</div>
                  </div>
                  <div style="padding:8px 10px;border-radius:8px;background:var(--bg-subtle);">
                    <div class="form-hint">Safe to skip (stay ≥${x.pref_pct}%)</div>
                    <div style="font-size:16px;font-weight:700;margin-top:2px;">${x.conducted > 0 ? `${x.can_miss_pref} class${x.can_miss_pref === 1 ? "" : "es"}` : "—"}</div>
                  </div>
                </div>
                ${x.conducted > 0 ? `
                  <details class="mt-2" style="font-size:11.5px;color:var(--text-secondary);">
                    <summary style="cursor:pointer;user-select:none;">How this is calculated</summary>
                    <div class="mt-1" style="font-family:var(--mono);font-size:11px;line-height:1.5;">
                      <div>≥${x.min_pct}%: ${esc(x.can_miss_min_info?.formula || "")}</div>
                      <div>≥${x.pref_pct}%: ${esc(x.can_miss_pref_info?.formula || "")}</div>
                    </div>
                  </details>
                ` : ""}
                ${x.band === "below_min" ? (() => {
                  const recCount = x.must_attend_min_info?.impossible ? 0 : (x.must_attend_min || 0);
                  const nextDates = recCount > 0 ? getUpcomingSlotsForSubject(x.subject_name, timetable, Math.min(4, recCount), nowDt, true) : [];
                  return `
                  <div class="alert alert-danger mt-2" style="padding:8px 10px;">
                    <div>
                      <strong>Recovery (${x.min_pct}%):</strong> ${x.must_attend_min_info?.impossible ? "Mathematically impossible" : `Attend next <strong>${x.must_attend_min}</strong> consecutive class(es)`}.
                      ${nextDates.length ? `<div class="form-hint mt-1" style="color:var(--text-primary);">Go on: <strong>${nextDates.map((d) => esc(d.label)).join(" · ")}</strong></div>` : ""}
                    </div>
                  </div>`;
                })() : x.band === "buffer_zone" ? (() => {
                  const nextDates = x.must_attend_pref > 0 ? getUpcomingSlotsForSubject(x.subject_name, timetable, Math.min(3, x.must_attend_pref), nowDt, true) : [];
                  return `
                  <div class="alert alert-warning mt-2" style="padding:8px 10px;">
                    <div>
                      <strong>To reach ${x.pref_pct}% target:</strong> Attend next <strong>${x.must_attend_pref}</strong> consecutive class(es). Buffer above ${x.min_pct}%: <strong>+${x.safety_buffer_pct}%</strong>.
                      ${nextDates.length ? `<div class="form-hint mt-1" style="color:var(--text-primary);">Go on: <strong>${nextDates.map((d) => esc(d.label)).join(" · ")}</strong></div>` : ""}
                    </div>
                  </div>`;
                })() : x.band === "above_pref" ? (() => {
                  const nextSkip = getUpcomingSlotsForSubject(x.subject_name, timetable, 1, nowDt, true);
                  return nextSkip.length ? `<div class="form-hint mt-2">Next class: <strong>${esc(nextSkip[0].label)}</strong> ${x.can_miss_pref > 0 ? `· <span style="color:var(--success);font-weight:600;">Safe to skip</span>` : `· Attend to stay ≥${x.pref_pct}%`}</div>` : "";
                })() : x.warning ? `<div class="alert alert-warning mt-2" style="padding:8px 10px;">${esc(x.warning)}</div>` : ""}
                ${x.feasibility && !x.feasibility.achievable_min ? `<div class="alert alert-danger mt-2" style="padding:8px 10px;">⚠ ${esc(x.feasibility.message)}</div>` : ""}
                ${compKeys.length ? `
                  <div class="row-wrap mt-2">
                    ${compKeys.map((k) => {
                      const c = x.components[k];
                      return `<span class="badge">${esc(k)}: ${c.current_pct != null ? c.current_pct + "%" : "—"} (${c.attended}/${c.conducted})</span>`;
                    }).join("")}
                  </div>
                ` : ""}
              </div>
            `;
          }).join("") : `<div class="empty-state"><h3>No subjects added yet</h3><p>Add subjects first to track lecture, tutorial & practical attendance.</p></div>`}
        </div>

        <div class="stack">
          <div class="card stack">
            <div class="row-between">
              <div>
                <div class="card-title">Can I Skip? · By Day</div>
                <div class="form-hint">Uses your live attendance &amp; weekly timetable.</div>
              </div>
              <button class="btn btn-sm btn-ghost" data-nav="settings">Edit Timetable</button>
            </div>
            <div style="display:flex;gap:5px;overflow-x:auto;padding-bottom:2px;">
              ${weekDays.map((d) => {
                const dotColor = d.dayStatus === "must" ? "var(--danger)" : d.dayStatus === "warn" ? "var(--warning)" : d.dayStatus === "safe" ? "var(--success)" : "var(--text-muted)";
                const isActive = d.offset === simDayOffset;
                return `
                  <button type="button" class="btn btn-sm ${isActive ? "btn-primary" : ""}" data-action="att-day-select" data-offset="${d.offset}" style="flex:1;min-width:54px;flex-direction:column;gap:2px;padding:6px 4px;line-height:1.15;">
                    <span style="font-size:10.5px;opacity:${isActive ? 1 : 0.78};">${esc(d.short)}</span>
                    <span style="font-size:12.5px;font-weight:700;">${d.num}</span>
                    <span style="width:6px;height:6px;border-radius:50%;background:${isActive ? "#fff" : dotColor};opacity:${d.rawSlots.length ? 1 : 0.3};"></span>
                  </button>
                `;
              }).join("")}
            </div>
            <div class="alert ${activeDay.dayStatus === "must" ? "alert-danger" : activeDay.dayStatus === "warn" ? "alert-warning" : activeDay.dayStatus === "safe" ? "alert-success" : "alert-info"}" style="font-size:12.5px;padding:10px 12px;">
              <div>${activeDay.verdict}</div>
            </div>
            ${activeDay.items.length ? `
              <div class="stack-sm">
                ${activeDay.items.map((it) => {
                  const borderCol = it.status === "must" ? "var(--danger)" : it.status === "warn" ? "var(--warning)" : it.status === "safe" ? "var(--success)" : "var(--border)";
                  return `
                    <div style="border:1px solid var(--border);border-left:3.5px solid ${borderCol};border-radius:var(--radius-sm);padding:10px 11px;background:var(--bg-subtle);">
                      <div class="row-between" style="gap:6px;align-items:flex-start;">
                        <div style="min-width:0;">
                          <div style="font-weight:700;font-size:13px;">${esc(it.slot.subject)}</div>
                          <div class="form-hint">${esc(it.slot.start)}–${esc(it.slot.end)}${it.subject ? ` · Now: ${it.subject.attended}/${it.subject.conducted}${it.curPct != null ? ` (${it.curPct.toFixed(1)}%)` : ""}` : ""}</div>
                        </div>
                        <span class="badge ${it.badgeCls}" style="flex-shrink:0;">${esc(it.badge)}</span>
                      </div>
                      <div class="form-hint mt-1" style="font-size:11.8px;line-height:1.4;color:var(--text-secondary);">${it.detail}</div>
                      ${activeDay.offset === 0 && it.subject ? `
                        <div class="row mt-2" style="gap:5px;justify-content:flex-end;">
                          <span class="form-hint" style="margin-right:auto;font-size:11px;">Mark today:</span>
                          <button class="btn btn-sm" style="color:var(--success);padding:3px 9px;" data-action="quick-att" data-subject-id="${esc(it.subject.subject_id)}" data-start="${esc(it.slot.start)}" data-status="present">Present</button>
                          <button class="btn btn-sm" style="color:var(--danger);padding:3px 9px;" data-action="quick-att" data-subject-id="${esc(it.subject.subject_id)}" data-start="${esc(it.slot.start)}" data-status="absent">Absent</button>
                          <button class="btn btn-sm" style="padding:3px 9px;" data-action="quick-att" data-subject-id="${esc(it.subject.subject_id)}" data-start="${esc(it.slot.start)}" data-status="cancelled">Cancelled</button>
                        </div>
                      ` : ""}
                    </div>
                  `;
                }).join("")}
              </div>
              ${activeDay.uniqueImpact.length > 0 ? `
                <details style="font-size:11.5px;color:var(--text-secondary);">
                  <summary style="cursor:pointer;user-select:none;">If I skip ALL of ${esc(activeDay.dayName)}</summary>
                  <div class="stack-sm mt-1">
                    ${activeDay.uniqueImpact.map((u) => `
                      <div class="row-between" style="font-size:11.5px;padding:4px 8px;border-radius:6px;background:var(--bg-subtle);">
                        <span>${esc(u.name)}${u.cnt > 1 ? ` (${u.cnt} classes)` : ""}</span>
                        <strong style="color:${u.cls === "must" ? "var(--danger)" : u.cls === "warn" ? "var(--warning)" : "var(--success)"};">${u.afterPct.toFixed(1)}%</strong>
                      </div>
                    `).join("")}
                  </div>
                </details>
              ` : ""}
            ` : `<div class="form-hint">No lectures configured for ${esc(activeDay.dayName)}. Add slots under Settings → Weekly College Timetable.</div>`}
            <div class="form-hint" style="font-size:11px;">${activeDay.offset > 0 ? "Preview assumes attendance stays unchanged until this day." : "Pick a future day above to plan ahead."}</div>
          </div>

          <details class="card" style="padding:14px 16px;" ${(simAttend > 0 || simMiss > 0) ? "open" : ""}>
            <summary style="cursor:pointer;font-weight:700;font-size:14px;user-select:none;display:flex;align-items:center;justify-content:space-between;">
              <span>Custom What-If Calculator</span>
              <span class="form-hint" style="font-weight:500;">Tap to test custom numbers</span>
            </summary>
            <div class="stack mt-3">
              <div class="row-between">
                <div class="field" style="flex:1;">
                  <label>Pick a subject</label>
                  <select id="sim-subject-select" class="select">
                    ${subs.map((x) => `<option value="${esc(x.subject_id)}" ${x.subject_id === simSubId ? "selected" : ""}>${esc(x.subject_name)} — ${x.current_pct != null ? `${x.current_pct}% (${x.attended}/${x.conducted})` : "0/0 (New)"}</option>`).join("")}
                  </select>
                </div>
                ${(simAttend > 0 || simMiss > 0) ? `<button type="button" class="btn btn-sm btn-ghost" data-action="sim-reset" style="margin-top:18px;">Reset</button>` : ""}
              </div>
              <div class="row-wrap" style="gap:6px;">
                <button type="button" class="btn btn-sm ${simAttend === 0 && simMiss === 1 ? "btn-primary" : ""}" data-action="sim-preset" data-attend="0" data-miss="1">Skip 1</button>
                <button type="button" class="btn btn-sm ${simAttend === 0 && simMiss === 2 ? "btn-primary" : ""}" data-action="sim-preset" data-attend="0" data-miss="2">Skip 2</button>
                <button type="button" class="btn btn-sm ${simAttend === 0 && simMiss === 3 ? "btn-primary" : ""}" data-action="sim-preset" data-attend="0" data-miss="3">Skip 3</button>
                <button type="button" class="btn btn-sm ${simAttend === 5 && simMiss === 0 ? "btn-primary" : ""}" data-action="sim-preset" data-attend="5" data-miss="0">Attend 5</button>
                ${simSub?.must_attend_pref ? `<button type="button" class="btn btn-sm ${simAttend === simSub.must_attend_pref && simMiss === 0 ? "btn-primary" : ""}" data-action="sim-preset" data-attend="${simSub.must_attend_pref}" data-miss="0">Reach ${simSub.pref_pct}% (+${simSub.must_attend_pref})</button>` : ""}
              </div>
              <div class="grid-2" style="gap:10px;">
                <div style="border:1px solid var(--border);border-radius:var(--radius-sm);padding:10px;background:var(--bg-subtle);text-align:center;">
                  <div style="font-size:11.5px;font-weight:600;color:var(--success);margin-bottom:6px;">Classes I'll attend</div>
                  <div class="row" style="justify-content:center;gap:6px;">
                    <button type="button" class="btn btn-sm" style="min-width:30px;padding:4px 8px;" data-action="sim-step" data-field="attend" data-delta="-1" aria-label="Decrease attend">−</button>
                    <input id="sim-attend-input" type="number" min="0" max="200" class="input" style="width:56px;text-align:center;font-weight:700;padding:4px 6px;" value="${simAttend}" />
                    <button type="button" class="btn btn-sm" style="min-width:30px;padding:4px 8px;" data-action="sim-step" data-field="attend" data-delta="1" aria-label="Increase attend">+</button>
                  </div>
                </div>
                <div style="border:1px solid var(--border);border-radius:var(--radius-sm);padding:10px;background:var(--bg-subtle);text-align:center;">
                  <div style="font-size:11.5px;font-weight:600;color:var(--danger);margin-bottom:6px;">Classes I'll miss</div>
                  <div class="row" style="justify-content:center;gap:6px;">
                    <button type="button" class="btn btn-sm" style="min-width:30px;padding:4px 8px;" data-action="sim-step" data-field="miss" data-delta="-1" aria-label="Decrease miss">−</button>
                    <input id="sim-miss-input" type="number" min="0" max="200" class="input" style="width:56px;text-align:center;font-weight:700;padding:4px 6px;" value="${simMiss}" />
                    <button type="button" class="btn btn-sm" style="min-width:30px;padding:4px 8px;" data-action="sim-step" data-field="miss" data-delta="1" aria-label="Increase miss">+</button>
                  </div>
                </div>
              </div>
              ${simHtml}
            </div>
          </details>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">Recent Attendance Log</div>
          <span class="form-hint">Delete or re-log any record to correct mistakes manually</span>
        </div>
        ${(att.records || []).length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Date</th><th>Subject</th><th>Type</th><th>Status</th><th>Notes</th><th></th></tr></thead>
              <tbody>
                ${att.records.slice(0, 25).map((r) => `
                  <tr>
                    <td>${esc(r.session_date)}${r.start_time ? ` · ${esc(r.start_time)}` : ""}</td>
                    <td><strong>${esc(subjMap[r.subject_id]?.name || "Subject")}</strong></td>
                    <td><span class="badge">${esc(r.session_type)}</span></td>
                    <td><span class="badge ${r.status === "present" ? "badge-success" : r.status === "absent" ? "badge-danger" : ""}">${esc(r.status)}</span></td>
                    <td class="form-hint">${esc(r.notes || "")}</td>
                    <td><button class="btn btn-sm btn-ghost" data-action="delete-att-rec" data-id="${esc(r.id)}">${ICONS.trash}</button></td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        ` : `<div class="form-hint">No individual classes logged yet. Use <strong>Mark Class</strong> or Today's Timetable P/A/C buttons, or enter existing semester counts via <strong>Edit Counts / Baseline</strong>.</div>`}
      </div>
    </div>
  `;
}

export function renderSettingsView(state) {
  const p = state.profile || {};
  const scale = p.grading_scale || { name: "US 4.0 GPA Scale", max_points: 4.0, grades: [] };
  const tt = p.weekly_timetable || {};
  const ai = state.aiStatus || {};

  return `
    <div class="stack">
      <div>
        <h2 style="font-size:20px;letter-spacing:-0.02em;">Settings & Configuration</h2>
        <p class="form-hint">Customize your profile, weekly timetable, grading formula, backups, and theme.</p>
      </div>

      <div class="grid-2">
        <form id="settings-profile-form" class="card stack">
          <div class="card-title">Student Profile & Study Capacity</div>
          <div class="alert alert-info" style="font-size:12px;">
            <div>${state.presetMatch
              ? `<strong>Preset matched:</strong> ${esc(state.presetMatch.name)} (${state.presetMatch.subject_count} subjects · ${state.presetMatch.module_count} modules · ${state.presetMatch.topic_count} topics).`
              : `Setting College to <strong>K J Somaiya</strong>, Branch to <strong>IT</strong>, Year to <strong>1</strong> &amp; Semester to <strong>2</strong> auto-loads all 7 syllabus subjects and 37 modules.`}</div>
          </div>
          <div class="form-grid">
            <div class="field" style="grid-column:1/-1;"><label>College / University</label><input class="input" name="college_name" value="${esc(p.college_name || "")}" /></div>
            <div class="field"><label>Degree</label><input class="input" name="degree" value="${esc(p.degree || "")}" /></div>
            <div class="field"><label>Branch / Major</label><input class="input" name="branch" value="${esc(p.branch || "")}" /></div>
            <div class="field"><label>Year</label><input class="input" type="number" min="1" max="6" name="year" value="${esc(p.year || 1)}" /></div>
            <div class="field"><label>Semester</label><input class="input" type="number" min="1" max="12" name="semester" value="${esc(p.semester || 1)}" /></div>
            <div class="field"><label>Target SGPA (max ${scale.max_points})</label><input class="input" type="number" step="0.05" min="0" max="${scale.max_points}" name="target_sgpa" value="${esc(p.target_sgpa ?? "")}" /></div>
            <div class="field"><label>Target CGPA (max ${scale.max_points})</label><input class="input" type="number" step="0.05" min="0" max="${scale.max_points}" name="target_cgpa" value="${esc(p.target_cgpa ?? "")}" /></div>
            <div class="field"><label>Weekday Study Hours</label><input class="input" type="number" step="0.5" min="0.5" max="12" name="daily_study_hours" value="${esc(p.daily_study_hours ?? 3.5)}" /></div>
            <div class="field"><label>Weekend Study Hours</label><input class="input" type="number" step="0.5" min="0.5" max="14" name="weekend_study_hours" value="${esc(p.weekend_study_hours ?? 5.0)}" /></div>
            <div class="field" style="grid-column:1/-1;">
              <label>Preferred Study Timing</label>
              <select class="select" name="preferred_timing">
                ${["morning", "afternoon", "evening", "night"].map((t) => `<option value="${t}" ${p.preferred_timing === t ? "selected" : ""}>${t[0].toUpperCase() + t.slice(1)}</option>`).join("")}
              </select>
            </div>
          </div>
          <button type="submit" class="btn btn-primary" style="align-self:flex-start;">Save Profile</button>
        </form>

        <div class="stack">
          <div class="card stack">
            <div class="card-title">University Grading Scale Rules</div>
            <div class="row-wrap">
              <button type="button" class="btn btn-sm ${scale.id === "kjsce_10" ? "btn-primary" : ""}" data-action="apply-preset" data-preset="kjsce_10">KJSCE 10-Point</button>
              <button type="button" class="btn btn-sm ${scale.id === "cbcs_10" ? "btn-primary" : ""}" data-action="apply-preset" data-preset="cbcs_10">10-Point CBCS</button>
              <button type="button" class="btn btn-sm ${scale.id === "us_4_0" ? "btn-primary" : ""}" data-action="apply-preset" data-preset="us_4_0">US 4.0 Scale</button>
            </div>
            <div class="form-hint">Current: <strong>${esc(scale.name)}</strong> (max ${esc(scale.max_points)}). Edit grade-to-point JSON below for custom university rules:</div>
            <textarea id="grading-json-input" class="textarea" style="font-family:var(--mono);font-size:11.5px;min-height:130px;">${esc(JSON.stringify(scale.grades || [], null, 2))}</textarea>
            <div class="row">
              <input id="grading-max-input" class="input" type="number" step="0.5" min="1" max="20" style="width:110px;" value="${esc(scale.max_points || 4.0)}" />
              <button type="button" class="btn btn-sm btn-primary" data-action="save-grading-scale">Save Custom Scale</button>
            </div>
          </div>

          <div class="card stack-sm">
            <div class="card-title">Device Storage &amp; Offline Mode</div>
            <div class="alert alert-success">
              <div>
                <strong>100% Private — Stored on This Device</strong>
                <div class="form-hint" style="margin-top:3px;">
                  No email or password needed. Your syllabus, attendance, timetable, grades &amp; study plan save automatically in this browser/phone and work offline.
                </div>
              </div>
            </div>
          </div>

          <div class="card stack-sm">
            <div class="card-title">Backup, Export &amp; Branch Switch</div>
            <div class="row-wrap">
              <button type="button" class="btn btn-sm" data-action="export-backup">${ICONS.download} Export JSON Backup</button>
              <button type="button" class="btn btn-sm" data-action="export-ics">${ICONS.download} Export Calendar (.ics)</button>
              <label class="btn btn-sm" style="cursor:pointer;">${ICONS.upload} Import Backup<input id="import-backup-input" type="file" accept=".json" hidden /></label>
            </div>
            <div class="row-wrap mt-2">
              <button type="button" class="btn btn-sm" data-action="toggle-theme">${state.theme === "dark" ? ICONS.sun + " Light Mode" : ICONS.moon + " Dark Mode"}</button>
              <button type="button" class="btn btn-sm" data-action="switch-branch">Switch Branch / Sem</button>
              <button type="button" class="btn btn-sm btn-danger" data-action="reset-device">Erase Device Data</button>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">Weekly College Timetable</div>
            <div class="card-sub">The Study Planner avoids scheduling self-study blocks during your lecture hours</div>
          </div>
          <button type="button" class="btn btn-sm btn-primary" data-action="open-add-class">${ICONS.plus} Add Class Slot</button>
        </div>
        <div class="grid-3">
          ${DAY_NAMES.map((day) => {
            const slots = tt[day] || [];
            return `
              <div style="border:1px solid var(--border);border-radius:var(--radius-sm);padding:10px;">
                <div style="font-weight:700;font-size:12.5px;margin-bottom:6px;">${day}</div>
                ${slots.length ? slots.map((sl, i) => `
                  <div class="row-between" style="font-size:12px;padding:4px 0;border-top:1px solid var(--border);">
                    <span><strong>${esc(sl.subject)}</strong> · ${esc(sl.start)}–${esc(sl.end)}</span>
                    <button class="btn btn-ghost btn-sm" style="padding:1px 5px;" data-action="rm-class" data-day="${day}" data-idx="${i}">×</button>
                  </div>
                `).join("") : `<div class="form-hint">Free</div>`}
              </div>
            `;
          }).join("")}
        </div>
      </div>
    </div>
  `;
}
