"""Intelligent, adaptive daily study planner engine for Campus OS.

Key guarantees:
- Allocates study time proportionally using exam urgency, subject difficulty,
  credits, confidence level, PYQ weightage, revision flags, and assignment deadlines.
- Respects prerequisite ordering within each subject.
- Respects weekly college timetable and daily self-study hour caps (never impossible).
- Smart rescheduling redistributes missed work across multiple remaining days
  instead of blindly pushing everything to tomorrow.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from db import new_id, utc_now_iso

PRIORITY_WEIGHTS = {"high": 1.6, "medium": 1.15, "low": 0.85}
TIMING_WINDOWS = {
    "morning": (6, 0),
    "afternoon": (14, 0),
    "evening": (18, 0),
    "night": (20, 30),
}
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _parse_hhmm(val: str | None) -> int | None:
    if not val or ":" not in val:
        return None
    try:
        h, m = val.strip().split(":", 1)
        return int(h) * 60 + int(m)
    except Exception:
        return None


def _fmt_hhmm(total_min: int) -> str:
    total_min = max(0, min(23 * 60 + 55, total_min))
    return f"{total_min // 60:02d}:{total_min % 60:02d}"


def _daily_capacity_minutes(profile: dict[str, Any], d: date) -> int:
    is_weekend = d.weekday() >= 5
    raw_hours = float(profile.get("weekend_study_hours") if is_weekend else profile.get("daily_study_hours") or 3.0)
    base_min = max(30, min(600, int(round(raw_hours * 60))))
    # Account for heavy college timetable days lightly if classes consume >6h
    tt = profile.get("weekly_timetable") or {}
    day_classes = tt.get(DAY_NAMES[d.weekday()]) or []
    class_min = 0
    for cls in day_classes:
        s = _parse_hhmm(cls.get("start"))
        e = _parse_hhmm(cls.get("end"))
        if s is not None and e is not None and e > s:
            class_min += e - s
    if class_min > 360:
        # Gently trim unrealistic overload on 6+ hour lecture days while keeping at least 60 min
        base_min = max(60, base_min - min(60, (class_min - 360) // 2))
    return base_min


def _pick_start_times(profile: dict[str, Any], d: date, durations: list[int]) -> list[str]:
    """Assign suggested start times avoiding college timetable overlaps."""
    pref = str(profile.get("preferred_timing") or "evening").lower()
    base_h, base_m = TIMING_WINDOWS.get(pref, (18, 0))
    cursor = base_h * 60 + base_m

    tt = profile.get("weekly_timetable") or {}
    blocked: list[tuple[int, int]] = []
    for cls in tt.get(DAY_NAMES[d.weekday()]) or []:
        s = _parse_hhmm(cls.get("start"))
        e = _parse_hhmm(cls.get("end"))
        if s is not None and e is not None and e > s:
            blocked.append((s, e))
    blocked.sort()

    def advance_if_blocked(start: int, dur: int) -> int:
        end = start + dur
        for bs, be in blocked:
            if not (end <= bs or start >= be):
                start = be + 10
                end = start + dur
        return start

    out: list[str] = []
    for dur in durations:
        cursor = advance_if_blocked(cursor, dur)
        if cursor + dur > 23 * 60 + 30:
            # Try morning fallback slot if evening ran out
            alt = advance_if_blocked(7 * 60, dur)
            cursor = alt if alt + dur <= 22 * 60 else max(6 * 60, 23 * 60 - dur)
        out.append(_fmt_hhmm(cursor))
        cursor += dur + 10  # 10 min active break
    return out


def _nearest_exam_days(subject_id: str | None, exams: list[dict[str, Any]], ref: date) -> tuple[int | None, str | None]:
    relevant = [
        e for e in exams
        if e.get("exam_date") and e["exam_date"] >= ref.isoformat()
        and (subject_id is None or e.get("subject_id") == subject_id)
    ]
    if not relevant:
        return None, None
    relevant.sort(key=lambda e: e["exam_date"])
    d = date.fromisoformat(relevant[0]["exam_date"])
    return (d - ref).days, relevant[0].get("exam_type")


def _build_objectives(topic: dict[str, Any], task_type: str, subj_name: str) -> tuple[str, str, str]:
    title = topic["title"]
    subs = topic.get("subtopics") or []
    sub_text = ", ".join(subs[:3]) if subs else title
    ttype = topic.get("topic_type", "concept")

    if task_type == "revision":
        obj = f"Active recall of {title} ({subj_name}) focusing on: {sub_text}."
        prac = f"Close your notes and write down the key points/formulas for '{title}', then verify gaps."
        rev = "Flag topic as Confident only if you can explain it cleanly without peeking."
    elif task_type == "mock":
        obj = f"Timed exam-style practice on {title} ({subj_name}) using PYQ patterns."
        prac = f"Solve 2–3 exam-weight questions covering '{title}' under timed conditions and check marking steps."
        rev = "Record mistakes in topic notes for final-week rapid revision."
    elif ttype == "derivation":
        obj = f"Understand assumptions and derive {title} cleanly ({sub_text})."
        prac = f"Re-derive '{title}' once from memory and solve 1 application problem."
        rev = "Create a 3-line summary sheet of boundary conditions and final formula."
    elif ttype == "numerical":
        obj = f"Master problem-solving steps for {title} ({sub_text})."
        prac = f"Solve 3 progressive numericals on '{title}' (easy, medium, exam-level)."
        rev = "Double-check units, sign conventions, and common calculation traps."
    elif ttype == "programming":
        obj = f"Implement and trace {title} ({sub_text})."
        prac = f"Code '{title}' from scratch without copying, test edge cases, and note time complexity."
        rev = "Summarize syntax pitfalls and core logic flow."
    elif ttype == "practical":
        obj = f"Review lab workflow, observations, and viva concepts for {title}."
        prac = f"Sketch setup/diagram for '{title}' and answer 3 likely viva questions."
        rev = "Verify record/journal completeness and key readings."
    else:
        obj = f"Build conceptual clarity on {title} ({sub_text})."
        prac = f"Answer 3 short-answer questions on '{title}' and note one engineering example."
        rev = "Write a 5-bullet recall card at the end of the session."
    return obj, prac, rev


def _topological_sort_topics(topics: list[dict[str, Any]], mod_order: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Order topics inside a subject honoring module_number, unit number (1.1, 1.2...), order_index, and prerequisites."""
    import re
    by_id = {t["id"]: t for t in topics}
    visited: set[str] = set()
    ordered: list[dict[str, Any]] = []
    m_map = mod_order or {}

    def topic_sort_key(x: dict[str, Any]) -> tuple[int, int, int, str]:
        mod_rank = m_map.get(x.get("module_id") or "", 999)
        m = re.match(r"^(\d+)\.(\d+)", str(x.get("title") or "").strip())
        if m:
            return (int(m.group(1)), int(m.group(2)), int(x.get("order_index") or 0), str(x.get("title") or ""))
        is_sl = 1 if str(x.get("title") or "").strip().startswith("#") else 0
        return (mod_rank, 99 + is_sl, int(x.get("order_index") or 0), str(x.get("title") or ""))

    def visit(t: dict[str, Any], stack: set[str]) -> None:
        tid = t["id"]
        if tid in visited or tid in stack:
            return
        stack.add(tid)
        pid = t.get("prerequisite_topic_id")
        if pid and pid in by_id:
            visit(by_id[pid], stack)
        stack.remove(tid)
        visited.add(tid)
        ordered.append(t)

    for t in sorted(topics, key=topic_sort_key):
        visit(t, set())
    return ordered


def _score_topic(
    topic: dict[str, Any],
    subject: dict[str, Any],
    exams: list[dict[str, Any]],
    ref: date,
    target_ratio: float,
) -> float:
    """Compute urgency/importance score for weighted scheduling."""
    subj_diff = float(subject.get("difficulty") or 3)
    topic_diff = float(topic.get("difficulty") or subj_diff)
    credits = float(subject.get("credits") or 3.0)
    confidence = float(topic.get("confidence") or 2)
    weight = float(topic.get("weightage_score") or 1.0)
    if topic.get("weightage_source") == "pyq":
        weight = max(weight, 1.35)

    days_left, exam_type = _nearest_exam_days(subject["id"], exams, ref)
    if days_left is not None:
        if days_left <= 3:
            exam_mult = 2.6
        elif days_left <= 7:
            exam_mult = 2.1
        elif days_left <= 14:
            exam_mult = 1.65
        elif days_left <= 30:
            exam_mult = 1.3
        else:
            exam_mult = 1.05
        if exam_type in ("endsem", "midsem"):
            exam_mult *= 1.1
    else:
        exam_mult = 1.0

    status_mult = {
        "needs_revision": 1.35,
        "learning": 1.25,
        "not_started": 1.15,
        "completed": 0.45,
        "confident": 0.2,
    }.get(topic.get("status", "not_started"), 1.0)

    weak_bonus = 1.0 + max(0.0, (3.5 - confidence) * 0.22)
    ambition_mult = 1.0 + max(0.0, (target_ratio - 0.8) * 0.6)

    score = (
        (0.55 * topic_diff + 0.45 * subj_diff)
        * (0.75 + 0.12 * credits)
        * weight
        * exam_mult
        * status_mult
        * weak_bonus
        * ambition_mult
    )
    return round(score, 3)


def generate_study_plan(
    conn: Any,
    user_id: str,
    profile: dict[str, Any],
    subjects: list[dict[str, Any]],
    modules: list[dict[str, Any]],
    topics: list[dict[str, Any]],
    assignments: list[dict[str, Any]],
    exams: list[dict[str, Any]],
    start_date_str: str | None = None,
    days: int = 14,
    replace_future: bool = True,
) -> dict[str, Any]:
    """Generate a realistic, non-equal, weighted daily study plan across `days`."""
    days = max(1, min(60, int(days)))
    start_d = date.fromisoformat(start_date_str) if start_date_str else date.today()
    end_d = start_d + timedelta(days=days - 1)
    now_iso = utc_now_iso()

    if replace_future:
        conn.execute(
            """
            DELETE FROM study_sessions
            WHERE user_id = ? AND status = 'planned' AND plan_date >= ? AND plan_date <= ?
            """,
            (user_id, start_d.isoformat(), end_d.isoformat()),
        )

    # Respect already completed or in-progress sessions on those days
    existing_rows = conn.execute(
        """
        SELECT plan_date, COALESCE(SUM(duration_minutes), 0) AS used_min
        FROM study_sessions
        WHERE user_id = ? AND plan_date >= ? AND plan_date <= ? AND status != 'missed'
        GROUP BY plan_date
        """,
        (user_id, start_d.isoformat(), end_d.isoformat()),
    ).fetchall()
    used_by_date: dict[str, int] = {r["plan_date"]: int(r["used_min"]) for r in existing_rows}

    subj_map = {s["id"]: s for s in subjects}
    mod_map = {m["id"]: m for m in modules}
    scale_max = float((profile.get("grading_scale") or {}).get("max_points", 4.0))
    target_sgpa = float(profile.get("target_sgpa") or scale_max * 0.9)
    target_ratio = min(1.0, max(0.5, target_sgpa / max(scale_max, 0.1)))

    # Order topics per subject preserving prerequisites, then build work queues
    topics_by_subj: dict[str, list[dict[str, Any]]] = {}
    for t in topics:
        topics_by_subj.setdefault(t["subject_id"], []).append(t)

    learn_queue: list[dict[str, Any]] = []
    revision_queue: list[dict[str, Any]] = []

    mod_order = {m["id"]: int(m.get("module_number") or m.get("order_index") or 999) for m in modules}
    for sid, tlist in topics_by_subj.items():
        subj = subj_map.get(sid)
        if not subj:
            continue
        ordered = _topological_sort_topics(tlist, mod_order)
        for pos, t in enumerate(ordered):
            sc = _score_topic(t, subj, exams, start_d, target_ratio)
            item = {
                "topic": t,
                "subject": subj,
                "score": sc,
                "order_pos": pos,
                "remaining_min": int(t.get("estimated_minutes") or 45),
            }
            if t["status"] in ("not_started", "learning"):
                learn_queue.append(item)
            elif t["status"] == "needs_revision":
                item["remaining_min"] = max(25, min(50, int(item["remaining_min"] * 0.65)))
                revision_queue.append(item)
            else:
                item["remaining_min"] = 30
                revision_queue.append(item)

    # Sort learning queue: high subject urgency first while keeping prerequisite order inside each subject
    learn_queue.sort(key=lambda x: (-x["score"], x["order_pos"]))
    revision_queue.sort(key=lambda x: (-x["score"], x["topic"].get("confidence", 3)))

    # Build assignment prep blocks (split into manageable chunks ahead of due date)
    open_assignments = [
        a for a in assignments
        if a.get("status") != "completed" and a.get("due_date") and a["due_date"] >= start_d.isoformat()
    ]
    open_assignments.sort(key=lambda a: (a["due_date"], -PRIORITY_WEIGHTS.get(a.get("priority", "medium"), 1.0)))

    assignment_blocks: list[dict[str, Any]] = []
    for a in open_assignments:
        est = max(25, int(a.get("estimated_minutes") or 60))
        due = date.fromisoformat(a["due_date"])
        # Split long assignments into 45–60 min chunks
        while est > 0:
            chunk = min(60, est) if est > 75 else est
            assignment_blocks.append(
                {
                    "assignment": a,
                    "due_date": due,
                    "duration": chunk,
                    "score": PRIORITY_WEIGHTS.get(a.get("priority", "medium"), 1.1) * 10.0,
                }
            )
            est -= chunk

    # Calculate nearest global exam countdown to pick learning/revision phase mix
    nearest_global_days, _ = _nearest_exam_days(None, exams, start_d)
    if nearest_global_days is not None and nearest_global_days <= 7:
        phase_label = "Final Exam Sprint (PYQs, Active Recall & Revision)"
        rev_share = 0.50
    elif nearest_global_days is not None and nearest_global_days <= 21:
        phase_label = "Exam Prep Shift (Balanced Completion & PYQ Practice)"
        rev_share = 0.35
    else:
        phase_label = "Concept Building & Spaced Revision"
        rev_share = 0.22

    created_sessions: list[dict[str, Any]] = []
    subject_minutes_total: dict[str, int] = {}
    warnings: list[str] = []

    learn_ptr = 0
    rev_ptr = 0

    for offset in range(days):
        cur_date = start_d + timedelta(days=offset)
        cur_iso = cur_date.isoformat()
        cap = _daily_capacity_minutes(profile, cur_date)
        available = max(0, cap - used_by_date.get(cur_iso, 0))
        if available < 25:
            continue

        day_sessions: list[dict[str, Any]] = []
        used_today = 0
        subjects_used_today: dict[str, int] = {}

        # 1) Prioritize assignment blocks due within 5 days (or whose ideal spread lands today)
        remaining_ab: list[dict[str, Any]] = []
        for ab in assignment_blocks:
            days_until_due = (ab["due_date"] - cur_date).days
            if days_until_due >= 0 and days_until_due <= 5 and used_today + ab["duration"] <= available:
                # Try not to put more than 2 blocks of the same assignment on a single day
                same_a = sum(1 for s in day_sessions if s.get("assignment_id") == ab["assignment"]["id"])
                if same_a < 2 and (days_until_due <= 2 or used_today < int(available * 0.5)):
                    a = ab["assignment"]
                    s_name = subj_map.get(a.get("subject_id"), {}).get("name", "General")
                    day_sessions.append(
                        {
                            "subject_id": a.get("subject_id"),
                            "module_id": None,
                            "topic_id": None,
                            "assignment_id": a["id"],
                            "title": f"{a['title']} ({a.get('assignment_type', 'assignment')})",
                            "task_type": "assignment",
                            "duration_minutes": ab["duration"],
                            "learning_objectives": f"Progress on '{a['title']}' ({s_name}) due {a['due_date']}.",
                            "practice_prompt": a.get("description") or "Complete deliverables and verify submission requirements.",
                            "revision_prompt": "Check rubric, formatting, and backup before submission.",
                            "rationale": f"Scheduled ahead of deadline ({days_until_due} day(s) left, {a.get('priority', 'medium')} priority).",
                            "priority_score": ab["score"],
                        }
                    )
                    used_today += ab["duration"]
                    if a.get("subject_id"):
                        subjects_used_today[a["subject_id"]] = subjects_used_today.get(a["subject_id"], 0) + 1
                    continue
            remaining_ab.append(ab)
        assignment_blocks = remaining_ab

        # 2) Compute remaining revision budget for today
        rev_budget = int((available - used_today) * rev_share)
        rev_used = 0

        # Pick each subject's EARLIEST unscheduled prerequisite-ready topic, encouraging diversity!
        def pick_next_learn(max_dur: int) -> dict[str, Any] | None:
            nonlocal learn_ptr
            earliest_by_subj: dict[str, dict[str, Any]] = {}
            for it in learn_queue:
                if it["remaining_min"] < 25:
                    continue
                sid = it["subject"]["id"]
                if sid not in earliest_by_subj or it["order_pos"] < earliest_by_subj[sid]["order_pos"]:
                    earliest_by_subj[sid] = it
            candidates = list(earliest_by_subj.values())
            if not candidates:
                return None
            # Avoid repeating the exact same topic twice on the same day when alternatives exist
            used_topic_ids = {s.get("topic_id") for s in day_sessions if s.get("topic_id")}
            fresh = [c for c in candidates if c["topic"]["id"] not in used_topic_ids]
            pool = fresh or candidates
            # Weight by subject urgency & penalize subjects already heavily scheduled today
            best = max(
                pool,
                key=lambda it: it["score"] / (1.0 + 0.85 * subjects_used_today.get(it["subject"]["id"], 0)),
            )
            return best

        # Fill new learning blocks
        while available - used_today >= 25:
            remaining_slot = available - used_today
            # Leave room for revision block when appropriate
            if revision_queue and rev_used < rev_budget and remaining_slot <= max(40, rev_budget - rev_used + 15):
                break
            item = pick_next_learn(remaining_slot)
            if not item:
                break
            dur = min(item["remaining_min"], 60 if remaining_slot >= 60 else remaining_slot)
            if 0 < item["remaining_min"] - dur < 25:
                if remaining_slot >= item["remaining_min"] and item["remaining_min"] <= 90:
                    dur = item["remaining_min"]
                elif dur >= 45:
                    dur = item["remaining_min"] - 25
            if dur < 25:
                break
            t = item["topic"]
            s = item["subject"]
            s_days, _ = _nearest_exam_days(s["id"], exams, cur_date)
            task_type = "mock" if (s_days is not None and s_days <= 5 and t.get("weightage_source") == "pyq") else ("practice" if t.get("topic_type") in ("numerical", "programming") and t["status"] == "learning" else "learn")
            obj, prac, rev = _build_objectives(t, task_type, s["name"])
            exam_reason = f"exam in {s_days}d" if s_days is not None else "balanced progression"
            ev_reason = "PYQ-evidenced weightage" if t.get("weightage_source") == "pyq" else f"difficulty {t.get('difficulty', 3)}/5, conf {t.get('confidence', 2)}/5"
            day_sessions.append(
                {
                    "subject_id": s["id"],
                    "module_id": t.get("module_id"),
                    "topic_id": t["id"],
                    "assignment_id": None,
                    "title": f"{t['title']}",
                    "task_type": task_type,
                    "duration_minutes": dur,
                    "learning_objectives": obj,
                    "practice_prompt": prac,
                    "revision_prompt": rev,
                    "rationale": f"Weighted priority {item['score']} ({exam_reason}; {ev_reason}).",
                    "priority_score": item["score"],
                }
            )
            item["remaining_min"] -= dur
            used_today += dur
            subjects_used_today[s["id"]] = subjects_used_today.get(s["id"], 0) + 1
            subject_minutes_total[s["name"]] = subject_minutes_total.get(s["name"], 0) + dur
            learn_ptr += 1

        # 3) Fill revision / active recall blocks
        tried_rev = 0
        while revision_queue and available - used_today >= 25 and tried_rev < len(revision_queue):
            item = revision_queue[rev_ptr % len(revision_queue)]
            rev_ptr += 1
            tried_rev += 1
            rem = available - used_today
            dur = min(35 if item["topic"]["status"] == "needs_revision" else 30, rem)
            if dur < 20:
                break
            t = item["topic"]
            s = item["subject"]
            s_days, _ = _nearest_exam_days(s["id"], exams, cur_date)
            task_type = "mock" if (s_days is not None and s_days <= 4) else "revision"
            obj, prac, rev = _build_objectives(t, task_type, s["name"])
            day_sessions.append(
                {
                    "subject_id": s["id"],
                    "module_id": t.get("module_id"),
                    "topic_id": t["id"],
                    "assignment_id": None,
                    "title": f"{t['title']} ({'Mock/PYQ' if task_type == 'mock' else 'Revision'})",
                    "task_type": task_type,
                    "duration_minutes": dur,
                    "learning_objectives": obj,
                    "practice_prompt": prac,
                    "revision_prompt": rev,
                    "rationale": f"Spaced active recall ({'marked Needs Revision' if t['status'] == 'needs_revision' else 'retention reinforcement'}).",
                    "priority_score": item["score"],
                }
            )
            used_today += dur
            rev_used += dur
            subject_minutes_total[s["name"]] = subject_minutes_total.get(s["name"], 0) + dur
            # Don't repeat the same revision item on the same day unless very short pool
            if rev_used >= rev_budget and len(day_sessions) >= 2:
                break

        # Assign start times respecting college timetable
        times = _pick_start_times(profile, cur_date, [s["duration_minutes"] for s in day_sessions])
        for s_data, st in zip(day_sessions, times):
            sid = new_id("plan")
            conn.execute(
                """
                INSERT INTO study_sessions (
                    id, user_id, subject_id, module_id, topic_id, assignment_id,
                    plan_date, start_time, title, task_type, duration_minutes,
                    learning_objectives, practice_prompt, revision_prompt, rationale,
                    priority_score, status, rescheduled_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', 0, ?, ?)
                """,
                (
                    sid,
                    user_id,
                    s_data["subject_id"],
                    s_data["module_id"],
                    s_data["topic_id"],
                    s_data["assignment_id"],
                    cur_iso,
                    st,
                    s_data["title"],
                    s_data["task_type"],
                    s_data["duration_minutes"],
                    s_data["learning_objectives"],
                    s_data["practice_prompt"],
                    s_data["revision_prompt"],
                    s_data["rationale"],
                    s_data["priority_score"],
                    now_iso,
                    now_iso,
                ),
            )
            created_sessions.append({**s_data, "id": sid, "plan_date": cur_iso, "start_time": st, "status": "planned"})

    unscheduled_learn = [it for it in learn_queue if it["remaining_min"] > 0]
    if unscheduled_learn:
        un_min = sum(it["remaining_min"] for it in unscheduled_learn)
        warnings.append(
            f"{len(unscheduled_learn)} topic(s) ({round(un_min/60, 1)}h) remain beyond this {days}-day window. "
            "Increase daily study hours or generate a longer plan window to cover them."
        )
    if assignment_blocks:
        warnings.append(
            f"{len(assignment_blocks)} assignment prep block(s) could not fit inside the next 5-day buffer due to daily capacity limits."
        )
    if not subjects:
        warnings.append("No subjects added yet. Add subjects and upload a syllabus first.")
    elif not topics and not open_assignments:
        warnings.append("No syllabus topics or open assignments found. Upload or add topics to generate a study plan.")

    return {
        "created_count": len(created_sessions),
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "phase": phase_label,
        "subject_minutes": subject_minutes_total,
        "warnings": warnings,
        "sessions": created_sessions,
    }


def reschedule_missed(
    conn: Any,
    user_id: str,
    profile: dict[str, Any],
    exams: list[dict[str, Any]],
    horizon_days: int = 14,
) -> dict[str, Any]:
    """Smart adaptive redistribution of missed/overdue planned sessions.

    Never dumps everything onto tomorrow: distributes tasks across future days
    with available capacity sorted by urgency, priority, and exam proximity.
    """
    today = date.today()
    today_iso = today.isoformat()
    now_iso = utc_now_iso()

    # Collect sessions explicitly marked 'missed' or overdue 'planned' sessions before today
    rows = conn.execute(
        """
        SELECT * FROM study_sessions
        WHERE user_id = ?
          AND (status = 'missed' OR (status = 'planned' AND plan_date < ?))
        ORDER BY priority_score DESC, plan_date ASC
        """,
        (user_id, today_iso),
    ).fetchall()

    if not rows:
        return {
            "moved_count": 0,
            "overflow_count": 0,
            "distribution": {},
            "warnings": [],
            "message": "No missed or overdue study sessions to reschedule.",
        }

    # Build day capacity map starting tomorrow (or today if capacity remains)
    day_used: dict[str, int] = {}
    day_cap: dict[str, int] = {}
    day_list: list[date] = [today + timedelta(days=i) for i in range(0, max(7, min(45, horizon_days)))]
    for d in day_list:
        iso = d.isoformat()
        day_cap[iso] = _daily_capacity_minutes(profile, d)
        used = conn.execute(
            """
            SELECT COALESCE(SUM(duration_minutes), 0) AS m
            FROM study_sessions
            WHERE user_id = ? AND plan_date = ? AND status IN ('planned', 'completed')
            """,
            (user_id, iso),
        ).fetchone()["m"]
        day_used[iso] = int(used or 0)

    # Sort missed sessions by urgency: exam proximity + priority_score + assignment flag
    def urgency_key(r: Any) -> float:
        d_left, _ = _nearest_exam_days(r["subject_id"], exams, today)
        exam_boost = 3.0 if (d_left is not None and d_left <= 7) else (1.8 if d_left is not None and d_left <= 14 else 1.0)
        assign_boost = 2.0 if r["assignment_id"] else 1.0
        return -((float(r["priority_score"] or 1.0)) * exam_boost * assign_boost)

    sorted_rows = sorted(rows, key=urgency_key)
    moved_count = 0
    overflow_count = 0
    distribution: dict[str, int] = {}
    warnings: list[str] = []

    # Soft per-day limit for rescheduled catch-up so tomorrow isn't overloaded
    for r in sorted_rows:
        dur = int(r["duration_minutes"] or 45)
        placed_iso: str | None = None

        # First pass: strictly respect daily capacity and cap catch-up to at most 2 moved sessions per day
        for d in day_list:
            iso = d.isoformat()
            already_moved_here = distribution.get(iso, 0)
            if already_moved_here >= 2:
                continue
            if day_used[iso] + dur <= day_cap[iso]:
                placed_iso = iso
                break

        # Second pass: still strictly respect daily capacity, allow spreading more evenly
        if placed_iso is None:
            candidates = [
                (day_cap[d.isoformat()] - day_used[d.isoformat()], d.isoformat())
                for d in day_list
                if day_used[d.isoformat()] + dur <= day_cap[d.isoformat()]
            ]
            if candidates:
                candidates.sort(reverse=True)
                placed_iso = candidates[0][1]

        if placed_iso is None:
            overflow_count += 1
            continue

        # Update start time & rationale cleanly
        d_obj = date.fromisoformat(placed_iso)
        start_time = _pick_start_times(profile, d_obj, [dur])[0]
        new_count = int(r["rescheduled_count"] or 0) + 1
        old_rationale = (r["rationale"] or "").split(" [Adaptive")[0].strip()
        new_rationale = f"{old_rationale} [Adaptive reschedule #{new_count}: redistributed from {r['plan_date']} without overloading tomorrow]".strip()

        conn.execute(
            """
            UPDATE study_sessions
            SET plan_date = ?, start_time = ?, status = 'planned',
                rescheduled_count = ?, rationale = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (placed_iso, start_time, new_count, new_rationale, now_iso, r["id"], user_id),
        )
        day_used[placed_iso] += dur
        distribution[placed_iso] = distribution.get(placed_iso, 0) + 1
        moved_count += 1

    if overflow_count > 0:
        warnings.append(
            f"{overflow_count} session(s) could not fit within your daily capacity cap over the next {len(day_list)} days. "
            "Rather than creating an impossible schedule, they stayed marked as missed — increase daily hours or trim low-priority tasks."
        )

    return {
        "moved_count": moved_count,
        "overflow_count": overflow_count,
        "distribution": distribution,
        "warnings": warnings,
        "message": (
            f"Redistributed {moved_count} missed session(s) across {len(distribution)} day(s) respecting your daily study limit."
            if moved_count
            else "Could not fit missed sessions into available capacity."
        ),
    }
