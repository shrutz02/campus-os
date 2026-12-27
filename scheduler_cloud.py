"""Cloud adaptive study planner engine backed by Supabase PostgREST."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from db import new_id, utc_now_iso
from scheduler import (
    PRIORITY_WEIGHTS,
    _build_objectives,
    _daily_capacity_minutes,
    _nearest_exam_days,
    _pick_start_times,
    _score_topic,
    _topological_sort_topics,
)
from supabase_client import SupabaseClient


def generate_study_plan_cloud(
    sb: SupabaseClient,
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
    days = max(1, min(60, int(days)))
    start_d = date.fromisoformat(start_date_str) if start_date_str else date.today()
    end_d = start_d + timedelta(days=days - 1)
    now_iso = utc_now_iso()

    if replace_future:
        sb.delete(
            "study_sessions",
            {
                "status": "eq.planned",
                "plan_date": f"gte.{start_d.isoformat()}",
                "and": f"(plan_date.lte.{end_d.isoformat()})",
            },
        )

    existing = sb.select(
        "study_sessions",
        columns="plan_date,duration_minutes,status",
        filters={
            "plan_date": f"gte.{start_d.isoformat()}",
            "and": f"(plan_date.lte.{end_d.isoformat()},status.neq.missed)",
        },
    )
    used_by_date: dict[str, int] = {}
    for r in existing:
        pd = r.get("plan_date") or ""
        used_by_date[pd] = used_by_date.get(pd, 0) + int(r.get("duration_minutes") or 0)

    subj_map = {s["id"]: s for s in subjects}
    scale_max = float((profile.get("grading_scale") or {}).get("max_points", 10.0))
    target_sgpa = float(profile.get("target_sgpa") or scale_max * 0.9)
    target_ratio = min(1.0, max(0.5, target_sgpa / max(scale_max, 0.1)))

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

    learn_queue.sort(key=lambda x: (-x["score"], x["order_pos"]))
    revision_queue.sort(key=lambda x: (-x["score"], x["topic"].get("confidence", 3)))

    open_assignments = [
        a for a in assignments
        if a.get("status") != "completed" and a.get("due_date") and a["due_date"] >= start_d.isoformat()
    ]
    open_assignments.sort(key=lambda a: (a["due_date"], -PRIORITY_WEIGHTS.get(a.get("priority", "medium"), 1.0)))

    assignment_blocks: list[dict[str, Any]] = []
    for a in open_assignments:
        est = max(25, int(a.get("estimated_minutes") or 60))
        due = date.fromisoformat(a["due_date"])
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

    rows_to_insert: list[dict[str, Any]] = []
    subject_minutes_total: dict[str, int] = {}
    warnings: list[str] = []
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

        remaining_ab: list[dict[str, Any]] = []
        for ab in assignment_blocks:
            days_until_due = (ab["due_date"] - cur_date).days
            if 0 <= days_until_due <= 5 and used_today + ab["duration"] <= available:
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

        rev_budget = int((available - used_today) * rev_share)
        rev_used = 0

        while available - used_today >= 25:
            remaining_slot = available - used_today
            if revision_queue and rev_used < rev_budget and remaining_slot <= max(40, rev_budget - rev_used + 15):
                break
            earliest_by_subj: dict[str, dict[str, Any]] = {}
            for it in learn_queue:
                if it["remaining_min"] < 25:
                    continue
                sid = it["subject"]["id"]
                if sid not in earliest_by_subj or it["order_pos"] < earliest_by_subj[sid]["order_pos"]:
                    earliest_by_subj[sid] = it
            candidates = list(earliest_by_subj.values())
            if not candidates:
                break
            used_topic_ids = {s.get("topic_id") for s in day_sessions if s.get("topic_id")}
            pool = [c for c in candidates if c["topic"]["id"] not in used_topic_ids] or candidates
            item = max(
                pool,
                key=lambda it: it["score"] / (1.0 + 0.85 * subjects_used_today.get(it["subject"]["id"], 0)),
            )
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
            task_type = (
                "mock" if (s_days is not None and s_days <= 5 and t.get("weightage_source") == "pyq")
                else ("practice" if t.get("topic_type") in ("numerical", "programming") and t["status"] == "learning" else "learn")
            )
            obj, prac, rev = _build_objectives(t, task_type, s["name"])
            exam_reason = f"exam in {s_days}d" if s_days is not None else "balanced progression"
            ev_reason = "PYQ-evidenced weightage" if t.get("weightage_source") == "pyq" else f"difficulty {t.get('difficulty', 3)}/5, conf {t.get('confidence', 2)}/5"
            day_sessions.append(
                {
                    "subject_id": s["id"],
                    "module_id": t.get("module_id"),
                    "topic_id": t["id"],
                    "assignment_id": None,
                    "title": t["title"],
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
            if rev_used >= rev_budget and len(day_sessions) >= 2:
                break

        times = _pick_start_times(profile, cur_date, [s["duration_minutes"] for s in day_sessions])
        for s_data, st in zip(day_sessions, times):
            rows_to_insert.append(
                {
                    "id": new_id("plan"),
                    "user_id": user_id,
                    "subject_id": s_data["subject_id"],
                    "module_id": s_data["module_id"],
                    "topic_id": s_data["topic_id"],
                    "assignment_id": s_data["assignment_id"],
                    "plan_date": cur_iso,
                    "start_time": st,
                    "title": s_data["title"],
                    "task_type": s_data["task_type"],
                    "duration_minutes": s_data["duration_minutes"],
                    "learning_objectives": s_data["learning_objectives"],
                    "practice_prompt": s_data["practice_prompt"],
                    "revision_prompt": s_data["revision_prompt"],
                    "rationale": s_data["rationale"],
                    "priority_score": s_data["priority_score"],
                    "status": "planned",
                    "rescheduled_count": 0,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )

    if rows_to_insert:
        sb.insert("study_sessions", rows_to_insert)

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
        "created_count": len(rows_to_insert),
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "phase": phase_label,
        "subject_minutes": subject_minutes_total,
        "warnings": warnings,
        "sessions": rows_to_insert,
    }


def reschedule_missed_cloud(
    sb: SupabaseClient,
    user_id: str,
    profile: dict[str, Any],
    exams: list[dict[str, Any]],
    horizon_days: int = 14,
) -> dict[str, Any]:
    today = date.today()
    today_iso = today.isoformat()
    now_iso = utc_now_iso()

    rows = sb.select(
        "study_sessions",
        filters={"or": f"(status.eq.missed,and(status.eq.planned,plan_date.lt.{today_iso}))"},
        order="priority_score.desc,plan_date.asc",
    )
    if not rows:
        return {
            "moved_count": 0,
            "overflow_count": 0,
            "distribution": {},
            "warnings": [],
            "message": "No missed or overdue study sessions to reschedule.",
        }

    day_list = [today + timedelta(days=i) for i in range(0, max(7, min(45, horizon_days)))]
    end_iso = day_list[-1].isoformat()
    future_rows = sb.select(
        "study_sessions",
        columns="plan_date,duration_minutes,status",
        filters={
            "plan_date": f"gte.{today_iso}",
            "and": f"(plan_date.lte.{end_iso},status.in.(planned,completed))",
        },
    )
    day_cap = {d.isoformat(): _daily_capacity_minutes(profile, d) for d in day_list}
    day_used = {d.isoformat(): 0 for d in day_list}
    for r in future_rows:
        iso = r.get("plan_date") or ""
        if iso in day_used:
            day_used[iso] += int(r.get("duration_minutes") or 0)

    def urgency_key(r: dict[str, Any]) -> float:
        d_left, _ = _nearest_exam_days(r.get("subject_id"), exams, today)
        exam_boost = 3.0 if (d_left is not None and d_left <= 7) else (1.8 if d_left is not None and d_left <= 14 else 1.0)
        assign_boost = 2.0 if r.get("assignment_id") else 1.0
        return -((float(r.get("priority_score") or 1.0)) * exam_boost * assign_boost)

    moved_count = 0
    overflow_count = 0
    distribution: dict[str, int] = {}
    warnings: list[str] = []

    for r in sorted(rows, key=urgency_key):
        dur = int(r.get("duration_minutes") or 45)
        placed_iso: str | None = None
        for d in day_list:
            iso = d.isoformat()
            if distribution.get(iso, 0) >= 2:
                continue
            if day_used[iso] + dur <= day_cap[iso]:
                placed_iso = iso
                break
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

        start_time = _pick_start_times(profile, date.fromisoformat(placed_iso), [dur])[0]
        new_count = int(r.get("rescheduled_count") or 0) + 1
        old_rationale = (r.get("rationale") or "").split(" [Adaptive")[0].strip()
        new_rationale = f"{old_rationale} [Adaptive reschedule #{new_count}: redistributed from {r['plan_date']} without overloading tomorrow]".strip()
        sb.update(
            "study_sessions",
            {
                "plan_date": placed_iso,
                "start_time": start_time,
                "status": "planned",
                "rescheduled_count": new_count,
                "rationale": new_rationale,
                "updated_at": now_iso,
            },
            {"id": f"eq.{r['id']}"},
        )
        day_used[placed_iso] += dur
        distribution[placed_iso] = distribution.get(placed_iso, 0) + 1
        moved_count += 1

    if overflow_count > 0:
        warnings.append(
            f"{overflow_count} session(s) could not fit within your daily capacity cap over the next {len(day_list)} days."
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
