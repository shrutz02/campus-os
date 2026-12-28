// Campus OS — Local-First Device Storage Engine (Zero Email / Zero Login)
// Stores all student data strictly in this device's localStorage.
// Branch + Semester syllabus packs load from /data/curriculum/index.json.

const STORE_KEY = "campus_os_device_v1";
const EPS = 1e-9;
const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const SUBJECT_COLORS = ["#0891b2", "#7c3aed", "#059669", "#d97706", "#e11d48", "#2563eb", "#ca8a04", "#0d9488"];

export const DEFAULT_TIMETABLE = {
  Monday: [], Tuesday: [], Wednesday: [], Thursday: [], Friday: [], Saturday: [], Sunday: [],
};

export const GRADING_PRESETS = {
  kjsce_10: {
    id: "kjsce_10",
    name: "KJSCE 10-Point Grading System",
    max_points: 10.0,
    default_target_sgpa: 9.5,
    formula: "weighted_average",
    grades: [
      { grade: "AP", points: 10.0, min_percent: 95, max_percent: 100, label: "Outstanding" },
      { grade: "AA", points: 10.0, min_percent: 85, max_percent: 94.99, label: "Excellent" },
      { grade: "AB", points: 9.0, min_percent: 75, max_percent: 84.99, label: "Very Good" },
      { grade: "BB", points: 8.0, min_percent: 70, max_percent: 74.99, label: "Good" },
      { grade: "BC", points: 7.0, min_percent: 60, max_percent: 69.99, label: "Above Average" },
      { grade: "CC", points: 6.0, min_percent: 50, max_percent: 59.99, label: "Average" },
      { grade: "CD", points: 5.0, min_percent: 45, max_percent: 49.99, label: "Below Average" },
      { grade: "DD", points: 4.0, min_percent: 40, max_percent: 44.99, label: "Pass" },
      { grade: "FF", points: 0.0, min_percent: 0, max_percent: 39.99, label: "Fail" },
      { grade: "XX", points: null, min_percent: null, max_percent: null, label: "Absent", exclude_from_gpa: true },
    ],
  },
  cbcs_10: {
    id: "cbcs_10",
    name: "10-Point Engineering CBCS",
    max_points: 10.0,
    default_target_sgpa: 9.5,
    formula: "weighted_average",
    grades: [
      { grade: "O", points: 10.0, min_percent: 90, max_percent: 100 },
      { grade: "A+", points: 9.0, min_percent: 80, max_percent: 89.99 },
      { grade: "A", points: 8.0, min_percent: 70, max_percent: 79.99 },
      { grade: "B+", points: 7.0, min_percent: 60, max_percent: 69.99 },
      { grade: "B", points: 6.0, min_percent: 50, max_percent: 59.99 },
      { grade: "C", points: 5.0, min_percent: 45, max_percent: 49.99 },
      { grade: "P", points: 4.0, min_percent: 40, max_percent: 44.99 },
      { grade: "F", points: 0.0, min_percent: 0, max_percent: 39.99 },
    ],
  },
  us_4_0: {
    id: "us_4_0",
    name: "US 4.0 GPA Scale",
    max_points: 4.0,
    default_target_sgpa: 3.8,
    formula: "weighted_average",
    grades: [
      { grade: "A", points: 4.0, min_percent: 93, max_percent: 100 },
      { grade: "A-", points: 3.7, min_percent: 90, max_percent: 92.99 },
      { grade: "B+", points: 3.3, min_percent: 87, max_percent: 89.99 },
      { grade: "B", points: 3.0, min_percent: 83, max_percent: 86.99 },
      { grade: "B-", points: 2.7, min_percent: 80, max_percent: 82.99 },
      { grade: "C+", points: 2.3, min_percent: 77, max_percent: 79.99 },
      { grade: "C", points: 2.0, min_percent: 73, max_percent: 76.99 },
      { grade: "D", points: 1.0, min_percent: 60, max_percent: 72.99 },
      { grade: "F", points: 0.0, min_percent: 0, max_percent: 59.99 },
    ],
  },
};

const BRANCH_OPTIONS = [
  { code: "IT", label: "Information Technology (IT)" },
  { code: "COMP", label: "Computer Engineering (COMP)" },
  { code: "EXTC", label: "Electronics & Telecom (EXTC)" },
  { code: "MECH", label: "Mechanical Engineering (MECH)" },
  { code: "AI-DS", label: "AI & Data Science (AI-DS)" },
  { code: "OTHER", label: "Other Branch" },
];

let _registryCache = null;
let _packCache = {};

function nowIso() {
  return new Date().toISOString();
}

function todayStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function addDays(baseIso, delta) {
  const [y, m, d] = baseIso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  dt.setDate(dt.getDate() + delta);
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
}

function daysBetween(aIso, bIso) {
  const [ay, am, ad] = aIso.split("-").map(Number);
  const [by, bm, bd] = bIso.split("-").map(Number);
  const a = new Date(ay, am - 1, ad);
  const b = new Date(by, bm - 1, bd);
  return Math.round((b - a) / 86400000);
}

function uid(prefix) {
  const rand = (typeof crypto !== "undefined" && crypto.randomUUID)
    ? crypto.randomUUID().replace(/-/g, "").slice(0, 16)
    : Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
  return `${prefix}_${rand}`;
}

function emptyDb() {
  return {
    version: 3,
    setup_completed: false,
    profile: {
      full_name: "",
      college_name: "K J Somaiya School of Engineering",
      degree: "B.Tech / B.E.",
      branch: "Information Technology",
      branch_code: "IT",
      year: 1,
      semester: 2,
      target_sgpa: 9.5,
      target_cgpa: 9.0,
      previous_sgpa: null,
      previous_cgpa: null,
      daily_study_hours: 3.5,
      weekend_study_hours: 5.0,
      preferred_timing: "evening",
      weekly_timetable: JSON.parse(JSON.stringify(DEFAULT_TIMETABLE)),
      grading_scale: JSON.parse(JSON.stringify(GRADING_PRESETS.kjsce_10)),
      reminders_enabled: true,
      reminder_lead_hours: 24,
      theme: localStorage.getItem("campus_os_theme") || "light",
      onboarding_completed: false,
      min_attendance_pct: 75.0,
      preferred_attendance_pct: 80.0,
      attendance_rounding: "exact",
      updated_at: nowIso(),
    },
    subjects: [],
    modules: [],
    topics: [],
    assignments: [],
    exams: [],
    study_sessions: [],
    semester_results: [],
    mentor_messages: [],
    notifications: [],
    attendance_baselines: [],
    attendance_records: [],
  };
}

function loadDb() {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) return emptyDb();
    const parsed = JSON.parse(raw);
    const base = emptyDb();
    return {
      ...base,
      ...parsed,
      profile: { ...base.profile, ...(parsed.profile || {}) },
    };
  } catch {
    return emptyDb();
  }
}

function saveDb(db) {
  db.profile.updated_at = nowIso();
  localStorage.setItem(STORE_KEY, JSON.stringify(db));
}

export async function getCurriculumRegistry() {
  if (_registryCache) return _registryCache;
  try {
    const res = await fetch("/data/curriculum/index.json");
    if (!res.ok) throw new Error("registry missing");
    const data = await res.json();
    _registryCache = { packs: data.packs || [], branches: BRANCH_OPTIONS };
  } catch {
    _registryCache = { packs: [], branches: BRANCH_OPTIONS };
  }
  return _registryCache;
}

function normalizeBranchCode(val) {
  const s = String(val || "").trim().toLowerCase();
  if (/^(it|i\.t\.?)$|\binformation\s+tech|\binfo\s*tech/.test(s)) return "IT";
  if (/^(comp|cs|cse|co)$|\bcomputer/.test(s)) return "COMP";
  if (/^(extc|ece|entc)$|\belectronics/.test(s)) return "EXTC";
  if (/^(mech|me)$|\bmechanical/.test(s)) return "MECH";
  if (/^(ai-?ds|aids|ds)$|\bdata\s+science|\bartificial/.test(s)) return "AI-DS";
  return s ? s.toUpperCase() : "";
}

export function findMatchingPack(profile, packs) {
  if (!profile || !Array.isArray(packs)) return null;
  const college = String(profile.college_name || "").toLowerCase();
  const isSomaiya = /\b(somaiya|kjsse|kjsce|kjsit|svu)\b/.test(college) || !college.trim();
  const bCode = normalizeBranchCode(profile.branch_code || profile.branch);
  const year = Number(profile.year || 0);
  const sem = Number(profile.semester || 0);
  return packs.find((p) => {
    const pCollegeOk = !p.college || (isSomaiya && /somaiya|kjsse|kjsce|svu/i.test(p.college)) || college.includes(String(p.college).toLowerCase());
    return pCollegeOk && normalizeBranchCode(p.branch_code || p.branch) === bCode && Number(p.year) === year && Number(p.semester) === sem;
  }) || null;
}

async function fetchPack(pack) {
  if (_packCache[pack.id]) return _packCache[pack.id];
  const res = await fetch(pack.file);
  if (!res.ok) throw new Error(`Could not load syllabus pack ${pack.label}`);
  const data = await res.json();
  _packCache[pack.id] = data;
  return data;
}

function seedPackIntoDb(db, tpl, onlyIfEmpty = false) {
  if (onlyIfEmpty && db.subjects.length > 0) {
    return { seeded: false, subjects: 0, modules: 0, topics: 0 };
  }
  const existingNames = new Set(db.subjects.map((s) => String(s.name || "").trim().toLowerCase()));
  const existingCodes = new Set(db.subjects.map((s) => String(s.code || "").trim().toLowerCase()).filter(Boolean));
  const now = nowIso();
  const topicIdMap = {};
  let sCount = 0, mCount = 0, tCount = 0;

  for (const s of tpl.subjects || []) {
    const name = String(s.name || "").trim();
    const code = String(s.code || "").trim();
    if (existingNames.has(name.toLowerCase()) || (code && existingCodes.has(code.toLowerCase()))) continue;
    const sid = uid("sub");
    db.subjects.push({
      id: sid,
      name,
      code,
      credits: Number(s.credits || 3),
      difficulty: Math.max(1, Math.min(5, Number(s.difficulty || 3))),
      color: s.color || SUBJECT_COLORS[db.subjects.length % SUBJECT_COLORS.length],
      instructor: s.instructor || "",
      target_grade: s.target_grade || "",
      notes: s.notes || "",
      created_at: now,
      updated_at: now,
    });
    existingNames.add(name.toLowerCase());
    if (code) existingCodes.add(code.toLowerCase());
    sCount++;

    for (const m of s.modules || []) {
      const mid = uid("mod");
      db.modules.push({
        id: mid,
        subject_id: sid,
        title: String(m.title || "Module"),
        module_number: Number(m.module_number || 1),
        description: String(m.description || ""),
        order_index: Number(m.order_index || 0),
        created_at: now,
      });
      mCount++;

      for (const t of m.topics || []) {
        const tid = uid("top");
        topicIdMap[t.key] = tid;
        db.topics.push({
          id: tid,
          subject_id: sid,
          module_id: mid,
          title: String(t.title || "Topic"),
          subtopics: Array.isArray(t.subtopics) ? t.subtopics : [],
          topic_type: t.topic_type || "concept",
          status: "not_started",
          confidence: 2,
          difficulty: Math.max(1, Math.min(5, Number(t.difficulty || 3))),
          estimated_minutes: Math.max(15, Math.min(240, Number(t.estimated_minutes || 45))),
          weightage_source: t.weightage_source || "official",
          weightage_score: Number(t.weightage_score || 1.0),
          prerequisite_topic_id: t.prerequisite_key ? (topicIdMap[t.prerequisite_key] || null) : null,
          practice_total: Math.max(1, Number(t.practice_total || 5)),
          practice_done: 0,
          notes: String(t.notes || ""),
          last_studied_at: null,
          verified: t.verified !== false,
          order_index: Number(t.order_index || 0),
          created_at: now,
          updated_at: now,
        });
        tCount++;
      }
    }
  }
  return { seeded: sCount > 0, template_id: tpl.id, subjects: sCount, modules: mCount, topics: tCount };
}

/* ---------- GPA Calculator ---------- */
function computeGpa(results, scale) {
  const grades = scale?.grades || [];
  const gradeMap = {};
  for (const g of grades) gradeMap[String(g.grade).toUpperCase()] = g;
  const maxPoints = Number(scale?.max_points || 10);

  const bySem = {};
  let totalCredAll = 0;
  let totalPtsAll = 0;
  for (const r of results || []) {
    const key = r.semester_number || 1;
    const gEntry = gradeMap[String(r.grade || "").toUpperCase()];
    const excluded = gEntry?.exclude_from_gpa === true || String(r.grade || "").toUpperCase() === "XX";
    const pts = r.grade_points != null ? Number(r.grade_points) : (gEntry?.points != null ? Number(gEntry.points) : null);
    const cred = Number(r.credits || 0);
    if (!bySem[key]) bySem[key] = { semester_number: key, term_label: r.term_label || `Semester ${key}`, credits: 0, points: 0, excluded: 0, subjects: 0 };
    bySem[key].subjects++;
    if (excluded || pts == null || cred <= 0) {
      bySem[key].excluded++;
      continue;
    }
    bySem[key].credits += cred;
    bySem[key].points += cred * pts;
    totalCredAll += cred;
    totalPtsAll += cred * pts;
  }
  const semesters = Object.values(bySem)
    .sort((a, b) => a.semester_number - b.semester_number)
    .map((s) => ({
      ...s,
      sgpa: s.credits > 0 ? Number((s.points / s.credits).toFixed(2)) : null,
    }));
  const latest = semesters.filter((s) => s.sgpa != null).slice(-1)[0];
  return {
    max_points: maxPoints,
    scale_name: scale?.name || "KJSCE 10-Point Grading System",
    current_sgpa: latest ? latest.sgpa : null,
    cgpa: totalCredAll > 0 ? Number((totalPtsAll / totalCredAll).toFixed(2)) : null,
    total_credits: totalCredAll,
    semesters,
  };
}

/* ---------- Attendance Intelligence ---------- */
function applyRounding(pct, mode = "exact") {
  if (pct == null) return null;
  if (mode === "floor_int") return Math.floor(pct + EPS);
  if (mode === "nearest_int") return Math.round(pct);
  return Number(pct.toFixed(2));
}

function maxSkippable(attended, conducted, targetPct) {
  const t = Math.max(0.01, Math.min(1.0, Number(targetPct) / 100));
  if (conducted <= 0) return { count: 0, formula: `No classes conducted yet (C = 0).` };
  if (attended / conducted + EPS < t) return { count: 0, formula: `${attended}/${conducted} is already below ${targetPct}% → 0 safe skips.` };
  if (t >= 1) return { count: 0, formula: `Target is 100% — 0 absences allowed.` };
  const raw = attended / t - conducted;
  const x = Math.max(0, Math.floor(raw + EPS));
  const proj = (attended / (conducted + x)) * 100;
  return { count: x, projected_pct: Number(proj.toFixed(2)), formula: `floor(${attended} / ${t.toFixed(2)} − ${conducted}) = ${x} → ${attended}/${conducted + x} = ${proj.toFixed(2)}%` };
}

function minRequiredToReach(attended, conducted, targetPct) {
  const t = Math.max(0.01, Math.min(1.0, Number(targetPct) / 100));
  if (conducted <= 0) return { count: 0, impossible: false, formula: `No classes conducted yet.` };
  if (attended / conducted + EPS >= t) return { count: 0, impossible: false, formula: `Already meets ≥ ${targetPct}%.` };
  if (t >= 1) return { count: null, impossible: true, formula: `Mathematically impossible to reach 100% after missing classes.` };
  const raw = (t * conducted - attended) / (1 - t);
  const y = max0Ceil(raw - EPS);
  const proj = ((attended + y) / (conducted + y)) * 100;
  return { count: y, impossible: false, projected_pct: Number(proj.toFixed(2)), formula: `ceil((${t.toFixed(2)} × ${conducted} − ${attended}) / (1 − ${t.toFixed(2)})) = ${y} → ${attended + y}/${conducted + y} = ${proj.toFixed(2)}%` };
}

function max0Ceil(v) {
  return Math.max(0, Math.ceil(v));
}

function analyzeBucket(attended, conducted, minPct, prefPct, remainingClasses, roundingMode) {
  let a = Math.max(0, Number(attended || 0));
  const c = Math.max(0, Number(conducted || 0));
  if (a > c) a = c;
  const rawPct = c > 0 ? (a / c) * 100 : null;
  const skipMin = maxSkippable(a, c, minPct);
  const skipPref = maxSkippable(a, c, prefPct);
  const recMin = minRequiredToReach(a, c, minPct);
  const recPref = minRequiredToReach(a, c, prefPct);
  let band = "no_classes", bufferPct = null, warning = null;
  if (rawPct != null) {
    bufferPct = Number((rawPct - minPct).toFixed(2));
    if (rawPct + EPS < minPct) {
      band = "below_min";
      warning = recMin.impossible ? "Target 100% is impossible after missed classes." : `Below ${minPct}% minimum by ${Math.abs(bufferPct)}%. Attend ${recMin.count} consecutive class(es) to recover.`;
    } else if (rawPct + EPS < prefPct) {
      band = "buffer_zone";
      warning = `Above ${minPct}% minimum, but only +${bufferPct}% buffer — below your ${prefPct}% preferred goal.`;
    } else {
      band = "above_pref";
      if (bufferPct <= 3) warning = "Low safety buffer near threshold.";
    }
  }
  let feasibility = null;
  if (remainingClasses != null && remainingClasses >= 0) {
    const best = c + remainingClasses > 0 ? ((a + remainingClasses) / (c + remainingClasses)) * 100 : null;
    const canRec = recMin.count == null ? false : recMin.count <= remainingClasses;
    feasibility = {
      achievable_min: best != null ? best + EPS >= minPct && canRec : true,
      best_possible_pct: best != null ? Number(best.toFixed(2)) : null,
      message: best != null && best + EPS < minPct
        ? `Even attending all ${remainingClasses} remaining class(es) reaches only ${best.toFixed(2)}% (< ${minPct}%).`
        : best != null ? `Best possible end-of-semester attendance: ${best.toFixed(2)}%.` : "Set conducted classes to evaluate projection.",
    };
  }
  return {
    attended: a, conducted: c, missed: c - a,
    current_pct: applyRounding(rawPct, roundingMode),
    raw_pct: rawPct != null ? Number(rawPct.toFixed(2)) : null,
    min_pct: minPct, pref_pct: prefPct, rounding_mode: roundingMode,
    remaining_classes: remainingClasses,
    band, safety_buffer_pct: bufferPct, warning,
    can_miss_min: skipMin.count, can_miss_min_info: skipMin,
    can_miss_pref: skipPref.count, can_miss_pref_info: skipPref,
    must_attend_min: recMin.count, must_attend_min_info: recMin,
    must_attend_pref: recPref.count, must_attend_pref_info: recPref,
    feasibility,
  };
}

function buildAttendance(db) {
  const p = db.profile;
  const defMin = Number(p.min_attendance_pct || 75);
  const defPref = Number(p.preferred_attendance_pct || 80);
  const rounding = p.attendance_rounding || "exact";
  const baseMap = {};
  for (const b of db.attendance_baselines || []) baseMap[`${b.subject_id}:${b.session_type || "all"}`] = b;

  let totA = 0, totC = 0, totCanc = 0;
  const out = [];
  const counts = { below_min: 0, buffer_zone: 0, above_pref: 0, no_classes: 0, total_subjects: db.subjects.length };

  for (const s of db.subjects) {
    const sRecs = (db.attendance_records || []).filter((r) => r.subject_id === s.id);
    const canc = sRecs.filter((r) => r.status === "cancelled").length;
    totCanc += canc;
    const allB = baseMap[`${s.id}:all`] || {};
    const minP = Number(allB.min_pct_override || defMin);
    const prefP = Number(allB.pref_pct_override || defPref);
    const components = {};
    let compA = 0, compC = 0;
    for (const st of ["lecture", "tutorial", "practical"]) {
      const b = baseMap[`${s.id}:${st}`] || {};
      const rList = sRecs.filter((r) => (r.session_type || "lecture") === st && r.status !== "cancelled");
      const a = Number(b.attended_offset || 0) + rList.filter((r) => r.status === "present").length;
      const c = Number(b.conducted_offset || 0) + rList.length;
      if (c > 0) components[st] = analyzeBucket(a, c, Number(b.min_pct_override || minP), Number(b.pref_pct_override || prefP), b.remaining_classes ?? null, rounding);
      compA += a;
      compC += c;
    }
    const totalA = Number(allB.attended_offset || 0) + compA;
    const totalC = Number(allB.conducted_offset || 0) + compC;
    const stats = analyzeBucket(totalA, totalC, minP, prefP, allB.remaining_classes ?? null, rounding);
    counts[stats.band] = (counts[stats.band] || 0) + 1;
    totA += totalA;
    totC += totalC;
    out.push({
      subject_id: s.id, subject_name: s.name, subject_code: s.code || "", color: s.color || "#4f46e5",
      cancelled: canc, baseline_attended: Number(allB.attended_offset || 0), baseline_conducted: Number(allB.conducted_offset || 0),
      components, ...stats,
    });
  }
  const overall = analyzeBucket(totA, totC, defMin, defPref, null, rounding);
  overall.cancelled = totCanc;
  return {
    settings: { min_attendance_pct: defMin, preferred_attendance_pct: defPref, attendance_rounding: rounding },
    overall, counts, subjects: out,
    records: [...(db.attendance_records || [])].sort((a, b) => (b.session_date + b.created_at).localeCompare(a.session_date + a.created_at)).slice(0, 300),
    weekly_timetable: p.weekly_timetable || DEFAULT_TIMETABLE,
  };
}

/* ---------- Enriched Subjects & Analytics ---------- */
function enrichSubjects(db) {
  const today = todayStr();
  const futureExams = [...db.exams].filter((e) => (e.exam_date || "") >= today).sort((a, b) => a.exam_date.localeCompare(b.exam_date));
  return db.subjects.map((s) => {
    const sm = db.modules.filter((m) => m.subject_id === s.id);
    const st = db.topics.filter((t) => t.subject_id === s.id);
    const done = st.filter((t) => t.status === "completed" || t.status === "confident").length;
    const learning = st.filter((t) => t.status === "learning").length;
    const rev = st.filter((t) => t.status === "needs_revision").length;
    const confident = st.filter((t) => t.status === "confident").length;
    const unverified = st.filter((t) => !t.verified).length;
    const pracTotal = st.reduce((a, t) => a + Number(t.practice_total || 0), 0);
    const pracDone = st.reduce((a, t) => a + Number(t.practice_done || 0), 0);
    const avgConf = st.length ? Number((st.reduce((a, t) => a + Number(t.confidence || 0), 0) / st.length).toFixed(1)) : 0;
    const completedMods = sm.filter((m) => {
      const mt = st.filter((t) => t.module_id === m.id);
      return mt.length > 0 && mt.every((t) => t.status === "completed" || t.status === "confident");
    }).length;
    const nextEx = futureExams.find((e) => e.subject_id === s.id);
    return {
      ...s,
      module_count: sm.length, completed_modules: completedMods,
      topic_count: st.length, completed_topics: done, learning_topics: learning,
      revision_topics: rev, confident_topics: confident, remaining_topics: Math.max(0, st.length - done),
      unverified_topics: unverified, practice_total: pracTotal, practice_done: pracDone,
      avg_confidence: avgConf, progress_percent: st.length ? Math.round((done / st.length) * 100) : 0,
      days_to_exam: nextEx ? daysBetween(today, nextEx.exam_date) : null,
      next_exam: nextEx || null,
    };
  });
}

function joinRefs(rows, db) {
  const sMap = Object.fromEntries(db.subjects.map((s) => [s.id, s]));
  const mMap = Object.fromEntries(db.modules.map((m) => [m.id, m]));
  return rows.map((r) => ({
    ...r,
    subject_name: sMap[r.subject_id]?.name || null,
    subject_color: sMap[r.subject_id]?.color || "#6366f1",
    module_title: mMap[r.module_id]?.title || null,
  }));
}

function buildAnalytics(db) {
  const today = todayStr();
  const subjects = enrichSubjects(db);
  const gpa = computeGpa(db.semester_results, db.profile.grading_scale);
  const weekStart = addDays(today, -6);
  const daily = [];
  let totPW = 0, totDW = 0;
  for (let i = 6; i >= 0; i--) {
    const iso = addDays(today, -i);
    const [y, m, d] = iso.split("-").map(Number);
    const lbl = new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: "short" });
    const rows = db.study_sessions.filter((s) => s.plan_date === iso);
    const pm = rows.reduce((a, r) => a + Number(r.duration_minutes || 0), 0);
    const dm = rows.filter((r) => r.status === "completed").reduce((a, r) => a + Number(r.duration_minutes || 0), 0);
    totPW += pm; totDW += dm;
    daily.push({ date: iso, label: lbl, planned_minutes: pm, completed_minutes: dm, completion_rate: pm > 0 ? Math.round((dm / pm) * 100) : 0 });
  }
  let streak = 0;
  for (let i = daily.length - 1; i >= 0; i--) {
    if (daily[i].completed_minutes > 0) streak++;
    else break;
  }
  const todayRows = db.study_sessions.filter((s) => s.plan_date === today);
  const totalTopics = db.topics.length;
  const completedTopics = db.topics.filter((t) => t.status === "completed" || t.status === "confident").length;
  const confidentTopics = db.topics.filter((t) => t.status === "confident").length;
  const needsRev = db.topics.filter((t) => t.status === "needs_revision").length;
  const sylPct = totalTopics ? Math.round((completedTopics / totalTopics) * 100) : 0;
  const revCov = completedTopics ? Math.round((confidentTopics / completedTopics) * 100) : 0;
  const openA = db.assignments.filter((a) => a.status !== "completed");
  const doneA = db.assignments.filter((a) => a.status === "completed");
  const overdueA = openA.filter((a) => (a.due_date || "") < today);
  const missed = db.study_sessions.filter((s) => s.status === "missed" || (s.status === "planned" && s.plan_date < today)).length;
  const weak = [...subjects].filter((s) => s.topic_count > 0).sort((a, b) => a.avg_confidence - b.avg_confidence || a.progress_percent - b.progress_percent).slice(0, 3);
  const upExams = db.exams.filter((e) => e.exam_date >= today).sort((a, b) => a.exam_date.localeCompare(b.exam_date)).map((e) => ({ ...e, days_remaining: daysBetween(today, e.exam_date) })).slice(0, 6);
  const weeklyRate = totPW > 0 ? Math.round((totDW / totPW) * 100) : 0;

  let verdict;
  if (!subjects.length) {
    verdict = { status: "getting_started", label: "Getting Started", message: "Pick your branch & semester or add subjects to start tracking your study plan." };
  } else {
    const score = Math.round(Math.min(100, Math.max(0, 40 * (sylPct / 100) + 30 * (totPW > 0 ? weeklyRate / 100 : 0.5) + 20 * (1 - Math.min(1, overdueA.length * 0.35)) + 10 * (1 - Math.min(1, missed * 0.15)))));
    if (score >= 75 && overdueA.length === 0) verdict = { status: "on_track", label: "On Track", score, message: "Consistent progress across syllabus, study sessions, and deadlines." };
    else if (score >= 50) verdict = { status: "needs_focus", label: "Needs Focus", score, message: "You are progressing, but watch missed sessions or low-confidence topics before exams." };
    else verdict = { status: "at_risk", label: "Behind Schedule", score, message: "Rebalance your schedule today — prioritize urgent deadlines and weak topics." };
  }
  return {
    verdict,
    today: {
      planned_minutes: todayRows.reduce((a, r) => a + Number(r.duration_minutes || 0), 0),
      completed_minutes: todayRows.filter((r) => r.status === "completed").reduce((a, r) => a + Number(r.duration_minutes || 0), 0),
      session_count: todayRows.length,
    },
    weekly: { daily, planned_minutes: totPW, completed_minutes: totDW, completion_rate: weeklyRate, streak_days: streak },
    syllabus: { total_topics: totalTopics, completed_topics: completedTopics, confident_topics: confidentTopics, needs_revision: needsRev, percent: sylPct, revision_coverage: revCov },
    assignments: { total: db.assignments.length, completed: doneA.length, open: openA.length, overdue: overdueA.length },
    missed_sessions: missed, subjects, weak_subjects: weak, upcoming_exams: upExams,
    gpa, target_sgpa: db.profile.target_sgpa, target_cgpa: db.profile.target_cgpa,
  };
}

/* ---------- Study Planner & Adaptive Reschedule ---------- */
function unitSortKey(title) {
  const m = String(title || "").match(/^(\d+(?:\.\d+)?)/);
  if (!m) return [999, 999];
  const parts = m[1].split(".").map(Number);
  return [parts[0] || 0, parts[1] || 0];
}

function generatePlan(db, { start_date, days = 14, replace_future = true } = {}) {
  const start = start_date || todayStr();
  const horizon = Math.max(1, Math.min(60, Number(days || 14)));
  const end = addDays(start, horizon - 1);
  if (replace_future) {
    db.study_sessions = db.study_sessions.filter((s) => !(s.plan_date >= start && s.plan_date <= end && s.status === "planned"));
  }
  const modMap = Object.fromEntries(db.modules.map((m) => [m.id, m]));
  const subMap = Object.fromEntries(db.subjects.map((s) => [s.id, s]));
  const enriched = enrichSubjects(db);
  const daysToNearestExam = enriched.map((s) => s.days_to_exam).filter((d) => d != null && d >= 0).sort((a, b) => a - b)[0];
  const phase = daysToNearestExam != null && daysToNearestExam <= 10 ? "Exam Sprint (Revision + PYQs)"
    : daysToNearestExam != null && daysToNearestExam <= 21 ? "Consolidation (Finish + Recall)"
      : "Steady Learning + Revision";

  const remainingTopics = db.topics
    .filter((t) => t.status !== "completed" && t.status !== "confident")
    .sort((a, b) => {
      const ma = Number(modMap[a.module_id]?.module_number || 99);
      const mb = Number(modMap[b.module_id]?.module_number || 99);
      if (ma !== mb) return ma - mb;
      const [ua1, ua2] = unitSortKey(a.title);
      const [ub1, ub2] = unitSortKey(b.title);
      if (ua1 !== ub1) return ua1 - ub1;
      if (ua2 !== ub2) return ua2 - ub2;
      return Number(a.order_index || 0) - Number(b.order_index || 0);
    });

  const remMinutes = Object.fromEntries(remainingTopics.map((t) => [t.id, Math.max(25, Number(t.estimated_minutes || 45))]));
  const openAsg = db.assignments.filter((a) => a.status !== "completed" && (a.due_date || "") >= start).sort((a, b) => a.due_date.localeCompare(b.due_date));
  const asgRem = Object.fromEntries(openAsg.map((a) => [a.id, Math.max(30, Math.min(240, Number(a.estimated_minutes || 60)))]));
  const revPool = db.topics.filter((t) => t.status === "needs_revision" || t.status === "completed");

  const startClock = { morning: "06:30", afternoon: "14:30", evening: "18:30", night: "20:30" }[db.profile.preferred_timing || "evening"] || "18:30";
  const created = [];
  const warnings = [];
  const subjectLoad = {};
  if (!remainingTopics.length && !openAsg.length) {
    warnings.push("No pending topics or assignments found. Add subjects/modules or mark topics not started first.");
  }

  for (let i = 0; i < horizon; i++) {
    const iso = addDays(start, i);
    const [y, m, d] = iso.split("-").map(Number);
    const dow = new Date(y, m - 1, d).getDay();
    const isWeekend = dow === 0 || dow === 6;
    let budget = Math.round(Number(isWeekend ? db.profile.weekend_study_hours : db.profile.daily_study_hours || 3.5) * 60);
    const existingMin = db.study_sessions.filter((s) => s.plan_date === iso).reduce((a, r) => a + Number(r.duration_minutes || 0), 0);
    budget = Math.max(0, budget - existingMin);
    if (budget < 30) continue;

    const usedTopicsToday = new Set();
    const usedSubjectsToday = new Set();
    let [hh, mm] = startClock.split(":").map(Number);
    const bumpTime = (dur) => {
      const st = `${String(hh % 24).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
      mm += dur; hh += Math.floor(mm / 60); mm %= 60;
      return st;
    };

    // 1. Urgent assignments due within 3 days
    for (const a of openAsg) {
      if (asgRem[a.id] <= 0 || budget < 30) continue;
      if (daysBetween(iso, a.due_date) <= 3 && daysBetween(iso, a.due_date) >= 0) {
        const dur = Math.min(60, asgRem[a.id], budget);
        if (dur >= 25) {
          db.study_sessions.push({
            id: uid("ses"), subject_id: a.subject_id, module_id: null, topic_id: null, assignment_id: a.id,
            plan_date: iso, start_time: bumpTime(dur), duration_minutes: dur, actual_minutes: null,
            task_type: "assignment", title: `Assignment: ${a.title}`,
            learning_objectives: `Progress on ${a.assignment_type} due ${a.due_date}.`,
            practice_prompt: a.description || "Complete and review submission checklist.",
            status: "planned", created_at: nowIso(), updated_at: nowIso(),
          });
          asgRem[a.id] -= dur; budget -= dur; created.push(1);
        }
      }
    }

    // 2. Balance across distinct subjects first (earliest remaining topic per subject)
    while (budget >= 30) {
      const nextPerSub = {};
      for (const t of remainingTopics) {
        if (remMinutes[t.id] >= 25 && !usedTopicsToday.has(t.id) && !nextPerSub[t.subject_id]) {
          nextPerSub[t.subject_id] = t;
        }
      }
      let candidates = Object.values(nextPerSub);
      if (!candidates.length) break;
      const freshSubj = candidates.filter((c) => !usedSubjectsToday.has(c.subject_id));
      if (freshSubj.length) candidates = freshSubj;
      candidates.sort((a, b) => {
        const sa = enriched.find((x) => x.id === a.subject_id) || {};
        const sb = enriched.find((x) => x.id === b.subject_id) || {};
        const score = (t, s) => (Number(s.difficulty || 3) * 1.3) + (Number(s.credits || 3) * 0.6) + (6 - Number(t.confidence || 2)) + (s.days_to_exam != null && s.days_to_exam <= 21 ? 5 : 0) - ((subjectLoad[s.id] || 0) * 1.1);
        return score(b, sb) - score(a, sa);
      });
      const pick = candidates[0];
      const dur = Math.min(remMinutes[pick.id], budget, 60);
      if (dur < 25) break;
      const mod = modMap[pick.module_id];
      db.study_sessions.push({
        id: uid("ses"), subject_id: pick.subject_id, module_id: pick.module_id, topic_id: pick.id, assignment_id: null,
        plan_date: iso, start_time: bumpTime(dur), duration_minutes: dur, actual_minutes: null,
        task_type: pick.status === "needs_revision" ? "revision" : "learn",
        title: `${subMap[pick.subject_id]?.name || "Study"} — ${pick.title}`,
        learning_objectives: mod ? `Module ${mod.module_number}: ${mod.title}` : "Core concept mastery",
        practice_prompt: pick.topic_type === "numerical" ? "Solve 3–5 practice problems." : pick.topic_type === "programming" ? "Write and trace working code." : "Write active-recall notes after studying.",
        status: "planned", created_at: nowIso(), updated_at: nowIso(),
      });
      usedTopicsToday.add(pick.id);
      usedSubjectsToday.add(pick.subject_id);
      subjectLoad[pick.subject_id] = (subjectLoad[pick.subject_id] || 0) + 1;
      remMinutes[pick.id] -= dur;
      budget -= dur;
      created.push(1);
    }

    // 3. Revision block if budget remains
    if (budget >= 30 && revPool.length) {
      const rPick = revPool[i % revPool.length];
      if (!usedTopicsToday.has(rPick.id)) {
        const dur = Math.min(35, budget);
        db.study_sessions.push({
          id: uid("ses"), subject_id: rPick.subject_id, module_id: rPick.module_id, topic_id: rPick.id, assignment_id: null,
          plan_date: iso, start_time: bumpTime(dur), duration_minutes: dur, actual_minutes: null,
          task_type: "revision", title: `Quick Revision — ${rPick.title}`,
          learning_objectives: "Spaced repetition & active recall.",
          practice_prompt: "Recall key formulas/definitions without looking at notes.",
          status: "planned", created_at: nowIso(), updated_at: nowIso(),
        });
        created.push(1);
      }
    }
  }
  return { created_count: created.length, start_date: start, end_date: end, phase, warnings };
}

function rescheduleMissed(db, horizonDays = 14) {
  const today = todayStr();
  const missed = db.study_sessions.filter((s) => s.status === "missed" || (s.status === "planned" && s.plan_date < today));
  if (!missed.length) return { moved_count: 0, message: "No missed sessions to reschedule.", distribution: {}, warnings: [] };
  const distribution = {};
  const warnings = [];
  let moved = 0;

  for (const ses of missed) {
    const dur = Number(ses.duration_minutes || 45);
    let placed = false;
    for (let i = 0; i < horizonDays; i++) {
      const iso = addDays(today, i);
      const [y, m, d] = iso.split("-").map(Number);
      const dow = new Date(y, m - 1, d).getDay();
      const cap = Math.round(Number(dow === 0 || dow === 6 ? db.profile.weekend_study_hours : db.profile.daily_study_hours || 3.5) * 60);
      const used = db.study_sessions.filter((s) => s.plan_date === iso && s.status !== "missed").reduce((a, r) => a + Number(r.duration_minutes || 0), 0);
      if (used + dur <= cap) {
        ses.plan_date = iso; ses.status = "planned"; ses.updated_at = nowIso();
        distribution[iso] = (distribution[iso] || 0) + 1;
        moved++; placed = true; break;
      }
    }
    if (!placed) warnings.push(`Could not fit "${ses.title}" without overloading the next ${horizonDays} days.`);
  }
  return { moved_count: moved, message: `Redistributed ${moved} missed session(s) safely across future days.`, distribution, warnings };
}

/* ---------- Offline Grounded AI Study Assistant ---------- */
function answerMentor(db, question) {
  const q = String(question || "").trim().toLowerCase();
  const today = todayStr();
  const ana = buildAnalytics(db);
  const subs = ana.subjects;
  const citations = [];

  if (!subs.length) {
    return { answer: "You don't have any subjects loaded yet. Go to **My Subjects** (or **Settings → Switch Branch/Semester**) to load your syllabus first!", citations: [], mode: "local_grounded" };
  }
  if (/today|what should i study/.test(q)) {
    const todaySes = db.study_sessions.filter((s) => s.plan_date === today && s.status !== "completed");
    if (todaySes.length) {
      citations.push({ label: `Study Plan (${todaySes.length} tasks)` });
      return {
        answer: `**Today's Study Plan (${today}):**\n` + todaySes.map((s) => `- **${s.start_time || "Anytime"}** · ${s.title} (${s.duration_minutes}m)`).join("\n"),
        citations, mode: "local_grounded",
      };
    }
    const nextTopic = db.topics.find((t) => t.status !== "completed" && t.status !== "confident");
    return {
      answer: nextTopic
        ? `No sessions generated for today yet. Start with **${nextTopic.title}** (${nextTopic.estimated_minutes}m), or click **Generate Daily Plan** on your Dashboard.`
        : "You've completed all your topics! Focus on revision or practice papers.",
      citations: nextTopic ? [{ label: nextTopic.title }] : [], mode: "local_grounded",
    };
  }
  if (/on track|exam|readiness/.test(q)) {
    const v = ana.verdict;
    const exLines = ana.upcoming_exams.slice(0, 4).map((e) => `- **${e.title}** — in ${e.days_remaining}d (${e.exam_date})`).join("\n");
    return {
      answer: `**Status: ${v.label}**${v.score != null ? ` (${v.score}/100)` : ""}\n${v.message}\n\n- Syllabus completed: **${ana.syllabus.percent}%** (${ana.syllabus.completed_topics}/${ana.syllabus.total_topics} topics)\n- Weekly consistency: **${ana.weekly.completion_rate}%**\n- Overdue assignments: **${ana.assignments.overdue}**${exLines ? `\n\n**Upcoming Exams:**\n${exLines}` : ""}`,
      citations: [{ label: "Live Analytics" }], mode: "local_grounded",
    };
  }
  if (/weak|attention|focus/.test(q)) {
    const weak = ana.weak_subjects;
    return {
      answer: `**Subjects needing the most attention:**\n` + weak.map((s) => `- **${s.name}** — ${s.progress_percent}% done · avg confidence ${s.avg_confidence}/5 · ${s.remaining_topics} topic(s) left`).join("\n"),
      citations: weak.map((s) => ({ label: s.name })), mode: "local_grounded",
    };
  }
  if (/remaining|left|pending/.test(q)) {
    const lines = subs.map((s) => `- **${s.name}**: ${s.remaining_topics} of ${s.topic_count} topics remaining`).join("\n");
    return { answer: `**Remaining syllabus across your ${subs.length} subjects:**\n${lines}`, citations: [{ label: "Syllabus Tracker" }], mode: "local_grounded" };
  }
  if (/7 day|seven day|revision plan/.test(q)) {
    const picks = db.topics.filter((t) => t.status !== "confident").slice(0, 7);
    return {
      answer: `**7-Day Focus Plan:**\n` + picks.map((t, idx) => `- **Day ${idx + 1}** (${addDays(today, idx)}): ${t.title} (${t.estimated_minutes}m)`).join("\n"),
      citations: [{ label: "Generated from Syllabus" }], mode: "local_grounded",
    };
  }
  if (/quiz/.test(q)) {
    const picks = db.topics.filter((t) => t.status !== "confident").slice(0, 3);
    return {
      answer: `**Quick Active-Recall Quiz (from your syllabus):**\n` + picks.map((t, i) => `${i + 1}. Explain **${t.title}** in your own words${t.subtopics?.length ? ` (cover: ${t.subtopics.slice(0, 3).join(", ")})` : ""}.`).join("\n"),
      citations: picks.map((t) => ({ label: t.title })), mode: "local_grounded",
    };
  }
  if (/pyq|previous year/.test(q)) {
    const pyq = db.topics.filter((t) => t.weightage_source === "pyq");
    return {
      answer: pyq.length
        ? `**Topics marked with PYQ weightage:**\n` + pyq.slice(0, 8).map((t) => `- ${t.title}`).join("\n")
        : "No PYQ weightage tags added yet. You can tag any topic's weightage in **My Subjects** — I won't guess PYQ frequency without evidence.",
      citations: [{ label: "Evidence Check" }], mode: "local_grounded",
    };
  }
  // Search syllabus topics by keyword
  const words = q.split(/\W+/).filter((w) => w.length >= 3 && !["what", "how", "why", "the", "and", "for", "from", "with", "tell", "about", "explain", "start", "should"].includes(w));
  if (words.length) {
    const matches = db.topics.filter((t) => {
      const hay = `${t.title} ${(t.subtopics || []).join(" ")}`.toLowerCase();
      return words.some((w) => hay.includes(w));
    }).slice(0, 5);
    if (matches.length) {
      const sMap = Object.fromEntries(subs.map((s) => [s.id, s.name]));
      return {
        answer: `**Matching topics in your syllabus:**\n` + matches.map((t) => `- **${sMap[t.subject_id] || "Subject"}** → ${t.title} (${t.estimated_minutes}m · ${t.status})${t.subtopics?.length ? `\n  *Covers: ${t.subtopics.slice(0, 4).join(", ")}*` : ""}`).join("\n"),
        citations: matches.map((t) => ({ label: t.title })), mode: "local_grounded",
      };
    }
  }
  return {
    answer: `You have **${subs.length} subjects** and **${ana.syllabus.remaining_topics ?? (ana.syllabus.total_topics - ana.syllabus.completed_topics)} topics remaining**. Try asking:\n- *What should I study today?*\n- *Which subject needs more attention?*\n- *Am I on track for my exams?*\n- *Quiz me on my weak topics*`,
    citations: [], mode: "local_grounded",
  };
}

/* ---------- ICS & Backup Export Helpers ---------- */
export function buildBackupBlob() {
  const db = loadDb();
  const payload = { exported_at: nowIso(), app: "Campus OS", version: 3, storage: "device_local", ...db };
  return new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" });
}

export function buildIcsBlob() {
  const db = loadDb();
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Campus OS//Local Planner//EN"];
  const fmt = (iso) => String(iso || "").replace(/-/g, "");
  for (const s of db.study_sessions) {
    lines.push("BEGIN:VEVENT", `UID:${s.id}@campus-os`, `DTSTART;VALUE=DATE:${fmt(s.plan_date)}`, `SUMMARY:${s.title}`, "END:VEVENT");
  }
  for (const a of db.assignments) {
    lines.push("BEGIN:VEVENT", `UID:${a.id}@campus-os`, `DTSTART;VALUE=DATE:${fmt(a.due_date)}`, `SUMMARY:Due: ${a.title}`, "END:VEVENT");
  }
  for (const e of db.exams) {
    lines.push("BEGIN:VEVENT", `UID:${e.id}@campus-os`, `DTSTART;VALUE=DATE:${fmt(e.exam_date)}`, `SUMMARY:Exam: ${e.title}`, "END:VEVENT");
  }
  lines.push("END:VCALENDAR");
  return new Blob([lines.join("\r\n")], { type: "text/calendar;charset=utf-8" });
}

/* ---------- Main Local API Dispatcher ---------- */
export async function localApi(fullPath, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  const [path, qsRaw] = fullPath.split("?");
  const qs = new URLSearchParams(qsRaw || "");
  const body = (options.body && typeof options.body === "object") ? options.body : {};
  const db = loadDb();
  const reg = await getCurriculumRegistry();
  const matchedPack = findMatchingPack(db.profile, reg.packs);

  // Config & Setup Status
  if (method === "GET" && path === "/api/config/status") {
    return {
      ai: { configured: false, provider: "offline_grounded", label: "Built-in Device Grounded Engine (100% private & offline)" },
      grading_presets: GRADING_PRESETS,
      curriculum_packs: reg.packs,
      branches: reg.branches,
      local_mode: true,
    };
  }
  if (method === "GET" && path === "/api/auth/me") {
    return {
      authenticated: Boolean(db.setup_completed),
      user: db.setup_completed ? { id: "local_device", name: db.profile.full_name || "Student", email: "Stored on this device" } : null,
      profile: db.profile,
      preset_match: matchedPack,
      curriculum_packs: reg.packs,
      ai: { configured: false, provider: "offline_grounded", label: "Built-in Device Grounded Engine" },
    };
  }
  if (method === "POST" && path === "/api/device/setup") {
    const p = db.profile;
    p.full_name = String(body.full_name || "").trim();
    p.college_name = String(body.college_name || "K J Somaiya School of Engineering").trim();
    p.degree = String(body.degree || "B.Tech / B.E.").trim();
    p.branch = String(body.branch || "Information Technology").trim();
    p.branch_code = normalizeBranchCode(body.branch_code || p.branch) || "IT";
    p.year = Math.max(1, Math.min(6, Number(body.year || 1)));
    p.semester = Math.max(1, Math.min(12, Number(body.semester || 2)));
    if (body.grading_preset && GRADING_PRESETS[body.grading_preset]) {
      p.grading_scale = JSON.parse(JSON.stringify(GRADING_PRESETS[body.grading_preset]));
      p.target_sgpa = p.grading_scale.default_target_sgpa;
    }
    p.onboarding_completed = true;
    db.setup_completed = true;
    let seeded = { seeded: false, subjects: 0, modules: 0, topics: 0 };
    const pack = findMatchingPack(p, reg.packs);
    if (pack && body.load_pack !== false) {
      const tpl = await fetchPack(pack);
      seeded = seedPackIntoDb(db, tpl, false);
    }
    saveDb(db);
    return {
      user: { id: "local_device", name: p.full_name || "Student", email: "Stored on this device" },
      profile: p,
      preset_match: pack,
      seeded_preset: seeded,
    };
  }
  if (method === "POST" && path === "/api/device/reset") {
    localStorage.removeItem(STORE_KEY);
    return { ok: true };
  }
  if (method === "POST" && path === "/api/auth/logout") {
    // Switching branch/sem setup without erasing saved data
    db.setup_completed = false;
    saveDb(db);
    return { ok: true };
  }

  // Profile
  if (method === "GET" && path === "/api/profile") {
    return { profile: db.profile, preset_match: matchedPack, curriculum_packs: reg.packs, grading_presets: GRADING_PRESETS };
  }
  if (method === "PUT" && path === "/api/profile") {
    const prevPack = findMatchingPack(db.profile, reg.packs);
    const p = db.profile;
    for (const k of ["full_name", "college_name", "degree", "branch", "branch_code", "year", "semester", "target_sgpa", "target_cgpa", "previous_sgpa", "previous_cgpa", "daily_study_hours", "weekend_study_hours", "preferred_timing", "reminder_lead_hours", "theme", "min_attendance_pct", "preferred_attendance_pct", "attendance_rounding"]) {
      if (k in body) {
        let v = body[k];
        if (["previous_sgpa", "previous_cgpa"].includes(k) && (v === "" || v == null)) v = null;
        else if (["daily_study_hours", "weekend_study_hours"].includes(k)) v = Math.max(0.5, Math.min(14, Number(v || 3.5)));
        else if (["year", "semester"].includes(k)) v = Math.max(1, Math.min(12, Number(v || 1)));
        p[k] = v;
      }
    }
    if (body.branch && !body.branch_code) p.branch_code = normalizeBranchCode(body.branch);
    if (body.weekly_timetable && typeof body.weekly_timetable === "object") p.weekly_timetable = body.weekly_timetable;
    if (body.grading_scale && typeof body.grading_scale === "object") p.grading_scale = body.grading_scale;
    else if (body.grading_preset && GRADING_PRESETS[body.grading_preset]) {
      p.grading_scale = JSON.parse(JSON.stringify(GRADING_PRESETS[body.grading_preset]));
      p.target_sgpa = p.grading_scale.default_target_sgpa;
    }
    const newPack = findMatchingPack(p, reg.packs);
    let seeded = { seeded: false, subjects: 0, modules: 0, topics: 0 };
    if (newPack && ((!prevPack || prevPack.id !== newPack.id) || db.subjects.length === 0)) {
      const tpl = await fetchPack(newPack);
      seeded = seedPackIntoDb(db, tpl, false);
    }
    saveDb(db);
    return { profile: p, preset_match: newPack, seeded_preset: seeded };
  }

  // Onboarding compat
  if (method === "POST" && path === "/api/onboarding/complete") {
    db.profile.onboarding_completed = true;
    db.setup_completed = true;
    saveDb(db);
    return { profile: db.profile, subjects: enrichSubjects(db), preset_match: matchedPack };
  }

  // Subjects & Curriculum Pack Loading
  if (method === "POST" && path === "/api/subjects/load-preset") {
    const packId = body.pack_id || matchedPack?.id || reg.packs[0]?.id;
    const pack = reg.packs.find((x) => x.id === packId);
    if (!pack) throw new Error("No syllabus pack available for this branch & semester yet.");
    const tpl = await fetchPack(pack);
    const seeded = seedPackIntoDb(db, tpl, false);
    saveDb(db);
    return { ok: true, seeded_preset: seeded, subjects: enrichSubjects(db) };
  }
  if (method === "GET" && path === "/api/subjects") return { subjects: enrichSubjects(db) };
  if (method === "POST" && path === "/api/subjects") {
    const name = String(body.name || "").trim();
    if (!name) throw new Error("Subject name is required.");
    const s = {
      id: uid("sub"), name, code: String(body.code || "").trim(),
      credits: Math.max(0.5, Number(body.credits || 3)),
      difficulty: Math.max(1, Math.min(5, Number(body.difficulty || 3))),
      color: body.color || SUBJECT_COLORS[db.subjects.length % SUBJECT_COLORS.length],
      instructor: String(body.instructor || ""), target_grade: String(body.target_grade || ""), notes: String(body.notes || ""),
      created_at: nowIso(), updated_at: nowIso(),
    };
    db.subjects.push(s); saveDb(db);
    return { subject: s };
  }
  let m;
  if ((m = path.match(/^\/api\/subjects\/([^/]+)$/))) {
    const sid = m[1];
    if (method === "GET") {
      const sub = db.subjects.find((x) => x.id === sid);
      if (!sub) throw new Error("Subject not found.");
      const mods = db.modules.filter((x) => x.subject_id === sid).sort((a, b) => a.order_index - b.order_index || a.module_number - b.module_number).map((mod) => ({
        ...mod,
        topics: db.topics.filter((t) => t.module_id === mod.id).sort((a, b) => a.order_index - b.order_index),
      }));
      return { subject: sub, modules: mods, documents: [] };
    }
    if (method === "DELETE") {
      db.subjects = db.subjects.filter((x) => x.id !== sid);
      db.modules = db.modules.filter((x) => x.subject_id !== sid);
      db.topics = db.topics.filter((x) => x.subject_id !== sid);
      db.attendance_baselines = db.attendance_baselines.filter((x) => x.subject_id !== sid);
      db.attendance_records = db.attendance_records.filter((x) => x.subject_id !== sid);
      saveDb(db); return { ok: true };
    }
  }
  if ((m = path.match(/^\/api\/subjects\/([^/]+)\/modules$/)) && method === "POST") {
    const sid = m[1];
    const cnt = db.modules.filter((x) => x.subject_id === sid).length;
    const mod = { id: uid("mod"), subject_id: sid, title: String(body.title || "Module").trim(), module_number: Number(body.module_number || cnt + 1), description: String(body.description || ""), order_index: cnt, created_at: nowIso() };
    db.modules.push(mod); saveDb(db); return { module: mod };
  }
  if ((m = path.match(/^\/api\/modules\/([^/]+)$/)) && method === "DELETE") {
    db.modules = db.modules.filter((x) => x.id !== m[1]);
    db.topics = db.topics.filter((x) => x.module_id !== m[1]);
    saveDb(db); return { ok: true };
  }
  if ((m = path.match(/^\/api\/modules\/([^/]+)\/topics$/)) && method === "POST") {
    const mod = db.modules.find((x) => x.id === m[1]);
    if (!mod) throw new Error("Module not found.");
    const subs = typeof body.subtopics === "string" ? body.subtopics.split(",").map((s) => s.trim()).filter(Boolean) : (body.subtopics || []);
    const cnt = db.topics.filter((x) => x.module_id === mod.id).length;
    const top = {
      id: uid("top"), subject_id: mod.subject_id, module_id: mod.id,
      title: String(body.title || "Topic").trim(), subtopics: subs,
      topic_type: body.topic_type || "concept", status: body.status || "not_started",
      confidence: Math.max(1, Math.min(5, Number(body.confidence || 2))),
      difficulty: Math.max(1, Math.min(5, Number(body.difficulty || 3))),
      estimated_minutes: Math.max(15, Math.min(240, Number(body.estimated_minutes || 45))),
      weightage_source: body.weightage_source || "official", weightage_score: Number(body.weightage_score || 1),
      prerequisite_topic_id: null, practice_total: Math.max(1, Number(body.practice_total || 5)),
      practice_done: 0, notes: String(body.notes || ""), last_studied_at: null, verified: true,
      order_index: cnt, created_at: nowIso(), updated_at: nowIso(),
    };
    db.topics.push(top); saveDb(db); return { topic: top };
  }
  if ((m = path.match(/^\/api\/topics\/([^/]+)$/))) {
    const tid = m[1];
    if (method === "PUT") {
      const t = db.topics.find((x) => x.id === tid);
      if (!t) throw new Error("Topic not found.");
      for (const k of ["title", "topic_type", "status", "confidence", "difficulty", "estimated_minutes", "weightage_source", "weightage_score", "practice_total", "practice_done", "notes", "verified"]) {
        if (k in body) t[k] = body[k];
      }
      if (["completed", "confident", "learning"].includes(body.status)) t.last_studied_at = nowIso();
      t.updated_at = nowIso(); saveDb(db); return { topic: t };
    }
    if (method === "DELETE") {
      db.topics = db.topics.filter((x) => x.id !== tid); saveDb(db); return { ok: true };
    }
  }

  // Study Plan & Sessions
  if (method === "GET" && path === "/api/study-plan") {
    const start = qs.get("start") || todayStr();
    const end = qs.get("end") || addDays(start, 13);
    const sessions = joinRefs(db.study_sessions.filter((s) => s.plan_date >= start && s.plan_date <= end).sort((a, b) => `${a.plan_date}${a.start_time}`.localeCompare(`${b.plan_date}${b.start_time}`)), db);
    const missed = db.study_sessions.filter((s) => s.status === "missed" || (s.status === "planned" && s.plan_date < todayStr())).length;
    return { sessions, start, end, missed_count: missed };
  }
  if (method === "POST" && path === "/api/study-plan/generate") {
    const res = generatePlan(db, body); saveDb(db); return res;
  }
  if (method === "POST" && path === "/api/study-plan/reschedule") {
    const res = rescheduleMissed(db, Number(body.horizon_days || 14)); saveDb(db); return res;
  }
  if (method === "POST" && path === "/api/study-sessions") {
    const ses = {
      id: uid("ses"), subject_id: body.subject_id || null, module_id: null, topic_id: null, assignment_id: null,
      plan_date: body.plan_date || todayStr(), start_time: body.start_time || "18:00",
      duration_minutes: Math.max(15, Number(body.duration_minutes || 45)), actual_minutes: null,
      task_type: body.task_type || "learn", title: String(body.title || "Study Session").trim(),
      learning_objectives: String(body.learning_objectives || ""), practice_prompt: String(body.practice_prompt || ""),
      status: "planned", created_at: nowIso(), updated_at: nowIso(),
    };
    db.study_sessions.push(ses); saveDb(db); return { session: ses };
  }
  if ((m = path.match(/^\/api\/study-sessions\/([^/]+)$/))) {
    const ses = db.study_sessions.find((x) => x.id === m[1]);
    if (method === "PUT" && ses) {
      for (const k of ["plan_date", "start_time", "title", "duration_minutes", "status"]) if (k in body) ses[k] = body[k];
      if (body.status === "completed" && ses.topic_id) {
        const t = db.topics.find((x) => x.id === ses.topic_id);
        if (t) {
          if (ses.task_type === "learn" && ["not_started", "learning"].includes(t.status)) t.status = "completed";
          else if (ses.task_type === "revision") t.confidence = Math.min(5, Number(t.confidence || 2) + 1);
          t.last_studied_at = nowIso();
        }
      }
      ses.updated_at = nowIso(); saveDb(db); return { session: ses };
    }
    if (method === "DELETE") {
      db.study_sessions = db.study_sessions.filter((x) => x.id !== m[1]); saveDb(db); return { ok: true };
    }
  }

  // Assignments
  if (method === "GET" && path === "/api/assignments") {
    const rows = joinRefs([...db.assignments].sort((a, b) => (a.status === "completed") - (b.status === "completed") || (a.due_date || "").localeCompare(b.due_date || "")), db);
    return { assignments: rows };
  }
  if (method === "POST" && path === "/api/assignments") {
    const a = { id: uid("asg"), subject_id: body.subject_id || null, title: String(body.title || "Assignment").trim(), assignment_type: body.assignment_type || "homework", description: String(body.description || ""), due_date: body.due_date || todayStr(), estimated_minutes: Number(body.estimated_minutes || 90), priority: body.priority || "medium", status: "todo", created_at: nowIso(), updated_at: nowIso() };
    db.assignments.push(a); saveDb(db); return { assignment: a };
  }
  if ((m = path.match(/^\/api\/assignments\/([^/]+)$/))) {
    if (method === "PUT") {
      const a = db.assignments.find((x) => x.id === m[1]);
      if (a) { Object.assign(a, body, { updated_at: nowIso() }); saveDb(db); }
      return { assignment: a };
    }
    if (method === "DELETE") { db.assignments = db.assignments.filter((x) => x.id !== m[1]); saveDb(db); return { ok: true }; }
  }

  // Exams
  if (method === "GET" && path === "/api/exams") {
    const today = todayStr();
    const rows = joinRefs([...db.exams].sort((a, b) => (a.exam_date || "").localeCompare(b.exam_date || "")), db).map((e) => ({ ...e, days_remaining: e.exam_date ? daysBetween(today, e.exam_date) : null }));
    return { exams: rows };
  }
  if (method === "POST" && path === "/api/exams") {
    const e = { id: uid("exm"), subject_id: body.subject_id || null, title: String(body.title || "Exam").trim(), exam_type: body.exam_type || "endsem", exam_date: body.exam_date || todayStr(), start_time: body.start_time || "", syllabus_scope: String(body.syllabus_scope || ""), weightage_source: body.weightage_source || "official", notes: String(body.notes || ""), created_at: nowIso(), updated_at: nowIso() };
    db.exams.push(e); saveDb(db); return { exam: e };
  }
  if ((m = path.match(/^\/api\/exams\/([^/]+)$/)) && method === "DELETE") {
    db.exams = db.exams.filter((x) => x.id !== m[1]); saveDb(db); return { ok: true };
  }

  // Results / GPA
  if (method === "GET" && path === "/api/results") {
    return { results: db.semester_results, summary: computeGpa(db.semester_results, db.profile.grading_scale), target_sgpa: db.profile.target_sgpa, target_cgpa: db.profile.target_cgpa };
  }
  if (method === "POST" && path === "/api/results") {
    const r = {
      id: uid("res"), term_label: String(body.term_label || `Semester ${body.semester_number || 1}`),
      semester_number: Number(body.semester_number || 1), subject_name: String(body.subject_name || "Course").trim(),
      subject_code: String(body.subject_code || ""), credits: Number(body.credits || 3),
      grade: String(body.grade || "AA").toUpperCase(), grade_points: body.grade_points != null && body.grade_points !== "" ? Number(body.grade_points) : null,
      marks_percent: body.marks_percent != null && body.marks_percent !== "" ? Number(body.marks_percent) : null,
      is_current: Boolean(body.is_current), created_at: nowIso(),
    };
    db.semester_results.push(r); saveDb(db); return { result: r };
  }
  if ((m = path.match(/^\/api\/results\/([^/]+)$/)) && method === "DELETE") {
    db.semester_results = db.semester_results.filter((x) => x.id !== m[1]); saveDb(db); return { ok: true };
  }

  // Attendance
  if (method === "GET" && path === "/api/attendance") return buildAttendance(db);
  if (method === "POST" && path === "/api/attendance/baseline") {
    const sid = body.subject_id;
    const stype = body.session_type || "all";
    const attOff = Math.max(0, Number(body.attended_offset || 0));
    const condOff = Math.max(attOff, Number(body.conducted_offset || 0));
    const rem = body.remaining_classes === "" || body.remaining_classes == null ? null : Number(body.remaining_classes);
    const existing = db.attendance_baselines.find((b) => b.subject_id === sid && (b.session_type || "all") === stype);
    if (existing) {
      Object.assign(existing, { attended_offset: attOff, conducted_offset: condOff, remaining_classes: rem, updated_at: nowIso() });
    } else {
      db.attendance_baselines.push({ id: uid("atb"), subject_id: sid, session_type: stype, attended_offset: attOff, conducted_offset: condOff, remaining_classes: rem, updated_at: nowIso() });
    }
    saveDb(db); return { ok: true };
  }
  if (method === "POST" && path === "/api/attendance/records") {
    const rec = { id: uid("atr"), subject_id: body.subject_id, session_date: body.session_date || todayStr(), start_time: body.start_time || "", session_type: body.session_type || "lecture", status: body.status || "present", notes: String(body.notes || ""), created_at: nowIso() };
    db.attendance_records.push(rec); saveDb(db); return { record: rec };
  }
  if ((m = path.match(/^\/api\/attendance\/records\/([^/]+)$/)) && method === "DELETE") {
    db.attendance_records = db.attendance_records.filter((x) => x.id !== m[1]); saveDb(db); return { ok: true };
  }

  // Calendar, Analytics, Mentor, Notifications, Backup
  if (method === "GET" && path === "/api/calendar") {
    const start = qs.get("start") || todayStr();
    const end = qs.get("end") || addDays(start, 35);
    return {
      sessions: joinRefs(db.study_sessions.filter((s) => s.plan_date >= start && s.plan_date <= end), db),
      assignments: joinRefs(db.assignments.filter((a) => a.due_date >= start && a.due_date <= end), db),
      exams: joinRefs(db.exams.filter((e) => e.exam_date >= start && e.exam_date <= end), db),
      start, end,
    };
  }
  if (method === "GET" && path === "/api/analytics") return buildAnalytics(db);
  if (method === "GET" && path === "/api/mentor/messages") return { messages: db.mentor_messages, ai: { configured: false, label: "Built-in Device Grounded Engine" } };
  if (method === "POST" && path === "/api/mentor/ask") {
    const q = String(body.question || "").trim();
    const ans = answerMentor(db, q);
    db.mentor_messages.push({ id: uid("msg"), role: "user", content: q, citations: [], created_at: nowIso() });
    db.mentor_messages.push({ id: uid("msg"), role: "assistant", content: ans.answer, citations: ans.citations, created_at: nowIso() });
    saveDb(db);
    return ans;
  }
  if (method === "DELETE" && path === "/api/mentor/messages") {
    db.mentor_messages = []; saveDb(db); return { ok: true };
  }
  if (method === "GET" && path === "/api/notifications") {
    const today = todayStr();
    const alerts = [];
    for (const a of db.assignments) if (a.status !== "completed" && a.due_date < today) alerts.push({ id: `od_${a.id}`, title: `Overdue: ${a.title}`, message: `Was due ${a.due_date}`, is_read: false, created_at: nowIso() });
    for (const e of db.exams) {
      const dr = daysBetween(today, e.exam_date);
      if (dr >= 0 && dr <= 7) alerts.push({ id: `ex_${e.id}`, title: `Exam in ${dr}d: ${e.title}`, message: e.exam_date, is_read: false, created_at: nowIso() });
    }
    return { notifications: alerts, unread_count: alerts.length };
  }
  if (method === "POST" && path === "/api/notifications/mark-read") return { ok: true };

  if (method === "POST" && path === "/api/import/backup.json") {
    const idMap = {};
    if (body.profile && typeof body.profile === "object") Object.assign(db.profile, body.profile);
    for (const s of body.subjects || []) { const nid = uid("sub"); if (s.id) idMap[s.id] = nid; db.subjects.push({ ...s, id: nid }); }
    for (const mod of body.modules || []) { const sid = idMap[mod.subject_id]; if (!sid) continue; const nid = uid("mod"); if (mod.id) idMap[mod.id] = nid; db.modules.push({ ...mod, id: nid, subject_id: sid }); }
    for (const t of body.topics || []) { const sid = idMap[t.subject_id], mid = idMap[t.module_id]; if (!sid || !mid) continue; const subs = Array.isArray(t.subtopics) ? t.subtopics : []; db.topics.push({ ...t, id: uid("top"), subject_id: sid, module_id: mid, subtopics: subs, prerequisite_topic_id: null }); }
    for (const a of body.assignments || []) db.assignments.push({ ...a, id: uid("asg"), subject_id: idMap[a.subject_id] || null });
    for (const e of body.exams || []) db.exams.push({ ...e, id: uid("exm"), subject_id: idMap[e.subject_id] || null });
    for (const r of body.semester_results || []) db.semester_results.push({ ...r, id: uid("res") });
    for (const ss of body.study_sessions || []) db.study_sessions.push({ ...ss, id: uid("ses"), subject_id: idMap[ss.subject_id] || null });
    db.setup_completed = true;
    saveDb(db);
    return { ok: true, subjects: (body.subjects || []).length, topics: (body.topics || []).length };
  }

  throw new Error(`Unsupported local action: ${method} ${path}`);
}
