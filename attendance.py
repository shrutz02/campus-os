"""Smart Attendance Intelligence engine for Campus OS.

Mathematically exact formulas with epsilon guards for floating-point boundaries:
- Let A = classes attended, C = total conducted (cancelled lectures excluded), T = threshold in (0, 1].
- Max additional misses while maintaining A / (C + x) >= T:
      x_max = max(0, floor(A / T - C + eps))   (0 when C == 0 or A / C < T)
- Min consecutive classes to attend to reach (A + y) / (C + y) >= T:
      y_min = max(0, ceil((T * C - A) / (1 - T) - eps))
      (Handled explicitly for C == 0 and impossible T == 1.0 with A < C.)

Never encourages hovering at the bare minimum: surfaces a safety buffer and
explicit warning when current or projected attendance approaches the threshold.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

EPS = 1e-9
SESSION_TYPES = ("lecture", "tutorial", "practical")
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def apply_rounding(pct: float | None, mode: str = "exact") -> float | None:
    if pct is None:
        return None
    if mode == "floor_int":
        return float(math.floor(pct + EPS))
    if mode == "nearest_int":
        return float(round(pct))
    return round(pct, 2)


def max_skippable(attended: int, conducted: int, target_pct: float) -> dict[str, Any]:
    """Return max whole additional absences x satisfying A / (C + x) >= T."""
    t = max(0.01, min(1.0, float(target_pct) / 100.0))
    if conducted <= 0:
        return {
            "count": 0,
            "formula": f"No classes conducted yet (C = 0). Cannot compute safe skips against {target_pct:g}%.",
        }
    cur = attended / conducted
    if cur + EPS < t:
        return {
            "count": 0,
            "formula": f"{attended}/{conducted} = {cur * 100:.2f}% is already below {target_pct:g}% → 0 additional classes can be missed.",
        }
    if t >= 1.0:
        return {
            "count": 0,
            "formula": f"Target is 100% — 0 absences allowed ({attended}/{conducted}).",
        }
    raw = (attended / t) - conducted
    x = max(0, math.floor(raw + EPS))
    proj = (attended / (conducted + x)) * 100 if (conducted + x) > 0 else 0.0
    return {
        "count": x,
        "projected_pct": round(proj, 2),
        "formula": f"floor({attended} / {t:.2f} − {conducted}) = floor({raw:.2f}) = {x} → {attended}/{conducted + x} = {proj:.2f}%.",
    }


def min_required_to_reach(attended: int, conducted: int, target_pct: float) -> dict[str, Any]:
    """Return min consecutive classes y satisfying (A + y) / (C + y) >= T."""
    t = max(0.01, min(1.0, float(target_pct) / 100.0))
    if conducted <= 0:
        return {
            "count": 0,
            "impossible": False,
            "formula": f"No classes conducted yet — attend your first classes to build above {target_pct:g}%.",
        }
    cur = attended / conducted
    if cur + EPS >= t:
        return {
            "count": 0,
            "impossible": False,
            "formula": f"{attended}/{conducted} = {cur * 100:.2f}% already meets ≥ {target_pct:g}%.",
        }
    if t >= 1.0:
        return {
            "count": None,
            "impossible": True,
            "formula": f"Mathematically impossible to reach 100% after missing {conducted - attended} class(es).",
        }
    raw = (t * conducted - attended) / (1.0 - t)
    y = max(0, math.ceil(raw - EPS))
    proj = ((attended + y) / (conducted + y)) * 100
    return {
        "count": y,
        "impossible": False,
        "projected_pct": round(proj, 2),
        "formula": f"ceil(({t:.2f} × {conducted} − {attended}) / (1 − {t:.2f})) = ceil({raw:.2f}) = {y} → {attended + y}/{conducted + y} = {proj:.2f}%.",
    }


def project_attendance(
    attended: int,
    conducted: int,
    attend_next: int = 0,
    miss_next: int = 0,
    min_pct: float = 75.0,
    pref_pct: float = 80.0,
    rounding_mode: str = "exact",
) -> dict[str, Any]:
    a_add = max(0, int(attend_next))
    m_add = max(0, int(miss_next))
    new_a = attended + a_add
    new_c = conducted + a_add + m_add
    if new_c <= 0:
        return {
            "attended": new_a,
            "conducted": new_c,
            "missed": 0,
            "percent": None,
            "raw_percent": None,
            "status": "no_classes",
            "delta_from_min": None,
            "warning": "No classes conducted yet.",
        }
    raw_pct = (new_a / new_c) * 100.0
    shown_pct = apply_rounding(raw_pct, rounding_mode)
    delta_min = round(raw_pct - min_pct, 2)
    if raw_pct + EPS < min_pct:
        status = "below_min"
        warning = f"Projected {raw_pct:.2f}% falls {abs(delta_min):.2f}% BELOW the {min_pct:g}% minimum threshold."
    elif raw_pct + EPS < pref_pct:
        status = "buffer_zone"
        warning = f"Projected {raw_pct:.2f}% is between {min_pct:g}% and {pref_pct:g}% — thin safety buffer; avoid unnecessary absences."
    else:
        status = "safe"
        warning = f"Projected {raw_pct:.2f}% stays at or above your {pref_pct:g}% preferred target (+{delta_min:.2f}% above minimum)."
    return {
        "attended": new_a,
        "conducted": new_c,
        "missed": new_c - new_a,
        "percent": shown_pct,
        "raw_percent": round(raw_pct, 2),
        "status": status,
        "delta_from_min": delta_min,
        "warning": warning,
    }


def count_scheduled_classes_in_days(
    weekly_timetable: dict[str, list[dict[str, Any]]] | None,
    subject_name: str,
    subject_code: str = "",
    days: int = 10,
    start_date: date | None = None,
) -> int:
    """Count upcoming timetable slots matching a subject over the next N days."""
    if not weekly_timetable:
        return 0
    s_low = (subject_name or "").strip().lower()
    c_low = (subject_code or "").strip().lower()
    ref = start_date or date.today()
    total = 0
    for i in range(max(0, days)):
        day_name = DAY_NAMES[(ref + timedelta(days=i)).weekday()]
        for slot in weekly_timetable.get(day_name) or []:
            slot_subj = str(slot.get("subject") or "").strip().lower()
            if not slot_subj:
                continue
            if (s_low and (s_low in slot_subj or slot_subj in s_low)) or (c_low and c_low in slot_subj):
                total += 1
    return total


def analyze_bucket(
    attended: int,
    conducted: int,
    min_pct: float = 75.0,
    pref_pct: float = 80.0,
    remaining_classes: int | None = None,
    rounding_mode: str = "exact",
    scheduled_next_10_days: int = 0,
) -> dict[str, Any]:
    attended = max(0, int(attended))
    conducted = max(0, int(conducted))
    if attended > conducted:
        attended = conducted
    missed = conducted - attended
    min_pct = max(1.0, min(100.0, float(min_pct)))
    pref_pct = max(min_pct, min(100.0, float(pref_pct)))

    raw_pct = (attended / conducted) * 100.0 if conducted > 0 else None
    shown_pct = apply_rounding(raw_pct, rounding_mode)

    skip_min = max_skippable(attended, conducted, min_pct)
    skip_pref = max_skippable(attended, conducted, pref_pct)
    rec_min = min_required_to_reach(attended, conducted, min_pct)
    rec_pref = min_required_to_reach(attended, conducted, pref_pct)

    # Determine band & safety buffer warning
    if raw_pct is None:
        band = "no_classes"
        buffer_pct = None
        warning = None
    elif raw_pct + EPS < min_pct:
        band = "below_min"
        buffer_pct = round(raw_pct - min_pct, 2)
        warning = (
            f"Below {min_pct:g}% minimum by {abs(buffer_pct):.2f}%. "
            + (
                "Target 100% is impossible after missed classes."
                if rec_min.get("impossible")
                else f"Attend the next {rec_min['count']} consecutive class(es) to recover to {min_pct:g}%."
            )
        )
    elif raw_pct + EPS < pref_pct:
        band = "buffer_zone"
        buffer_pct = round(raw_pct - min_pct, 2)
        warning = f"Above {min_pct:g}% minimum, but only +{buffer_pct:.2f}% buffer — below your {pref_pct:g}% preferred target."
    else:
        band = "above_pref"
        buffer_pct = round(raw_pct - min_pct, 2)
        warning = "Low safety buffer near threshold." if buffer_pct <= 3.0 else None

    # Semester-end feasibility check when remaining_classes is known
    feasibility = None
    if remaining_classes is not None and remaining_classes >= 0:
        best_possible = ((attended + remaining_classes) / (conducted + remaining_classes) * 100.0) if (conducted + remaining_classes) > 0 else None
        can_recover_min = True if rec_min["count"] is None else (False if rec_min.get("impossible") else rec_min["count"] <= remaining_classes)
        if best_possible is not None and best_possible + EPS < min_pct:
            feasibility = {
                "achievable_min": False,
                "best_possible_pct": round(best_possible, 2),
                "message": f"Even attending all {remaining_classes} remaining class(es) reaches only {best_possible:.2f}% (< {min_pct:g}%).",
            }
        else:
            feasibility = {
                "achievable_min": can_recover_min,
                "best_possible_pct": round(best_possible, 2) if best_possible is not None else None,
                "message": (
                    f"Best possible end-of-semester attendance: {best_possible:.2f}%."
                    if best_possible is not None
                    else "Set conducted classes to evaluate semester projection."
                ),
            }

    return {
        "attended": attended,
        "conducted": conducted,
        "missed": missed,
        "current_pct": shown_pct,
        "raw_pct": round(raw_pct, 2) if raw_pct is not None else None,
        "min_pct": min_pct,
        "pref_pct": pref_pct,
        "rounding_mode": rounding_mode,
        "remaining_classes": remaining_classes,
        "band": band,
        "safety_buffer_pct": buffer_pct,
        "warning": warning,
        "can_miss_min": skip_min["count"],
        "can_miss_min_info": skip_min,
        "can_miss_pref": skip_pref["count"],
        "can_miss_pref_info": skip_pref,
        "consecutive_can_miss": skip_min["count"],
        "must_attend_min": rec_min["count"],
        "must_attend_min_info": rec_min,
        "must_attend_pref": rec_pref["count"],
        "must_attend_pref_info": rec_pref,
        "feasibility": feasibility,
        "quick_scenarios": {
            "miss_2": project_attendance(attended, conducted, 0, 2, min_pct, pref_pct, rounding_mode),
            "miss_3": project_attendance(attended, conducted, 0, 3, min_pct, pref_pct, rounding_mode),
            "attend_10_days": project_attendance(
                attended, conducted, scheduled_next_10_days, 0, min_pct, pref_pct, rounding_mode
            )
            if scheduled_next_10_days > 0
            else None,
            "scheduled_next_10_days": scheduled_next_10_days,
        },
        "formula_note": (
            f"Attendance = A / C = {attended} / {conducted}. "
            f"Rounding mode: {rounding_mode}. Cancelled classes and holidays are excluded from C. "
            "Thresholds guide planning and do not guarantee university exam eligibility."
        ),
    }


def build_attendance_summary(
    subjects: list[dict[str, Any]],
    records: list[dict[str, Any]],
    baselines: list[dict[str, Any]],
    profile: dict[str, Any],
) -> dict[str, Any]:
    """Compute overall + subject-wise + per-component (lecture/tutorial/practical) stats."""
    default_min = float(profile.get("min_attendance_pct") or 75.0)
    default_pref = float(profile.get("preferred_attendance_pct") or 80.0)
    rounding = str(profile.get("attendance_rounding") or "exact")
    timetable = profile.get("weekly_timetable") or {}

    base_map: dict[tuple[str, str], dict[str, Any]] = {}
    for b in baselines:
        base_map[(b["subject_id"], b.get("session_type") or "all")] = b

    subject_summaries = []
    tot_a = 0
    tot_c = 0
    tot_cancelled = 0
    below_min = []
    buffer_zone = []
    above_pref = []

    for s in subjects:
        sid = s["id"]
        s_recs = [r for r in records if r.get("subject_id") == sid]
        cancelled_cnt = sum(1 for r in s_recs if r.get("status") == "cancelled")
        tot_cancelled += cancelled_cnt

        all_base = base_map.get((sid, "all"), {})
        min_pct = float(all_base.get("min_pct_override") or default_min)
        pref_pct = float(all_base.get("pref_pct_override") or default_pref)
        rem_cls = all_base.get("remaining_classes")

        # Component breakdown (lecture / tutorial / practical)
        components = {}
        comp_a_sum = 0
        comp_c_sum = 0
        for stype in SESSION_TYPES:
            b = base_map.get((sid, stype), {})
            b_att = int(b.get("attended_offset") or 0)
            b_cond = int(b.get("conducted_offset") or 0)
            r_list = [r for r in s_recs if (r.get("session_type") or "lecture") == stype and r.get("status") != "cancelled"]
            r_att = sum(1 for r in r_list if r.get("status") == "present")
            r_cond = len(r_list)
            c_att = b_att + r_att
            c_cond = b_cond + r_cond
            c_canc = sum(1 for r in s_recs if (r.get("session_type") or "lecture") == stype and r.get("status") == "cancelled")
            if c_cond > 0 or c_canc > 0 or b_att > 0 or b_cond > 0:
                c_min = float(b.get("min_pct_override") or min_pct)
                c_pref = float(b.get("pref_pct_override") or pref_pct)
                stats = analyze_bucket(c_att, c_cond, c_min, c_pref, b.get("remaining_classes"), rounding, 0)
                stats["cancelled"] = c_canc
                components[stype] = stats
            comp_a_sum += c_att
            comp_c_sum += c_cond

        # Also add overall baseline offset if user entered combined totals
        total_att = int(all_base.get("attended_offset") or 0) + comp_a_sum
        total_cond = int(all_base.get("conducted_offset") or 0) + comp_c_sum

        next_10 = count_scheduled_classes_in_days(timetable, s.get("name", ""), s.get("code", ""), days=10)
        stats = analyze_bucket(total_att, total_cond, min_pct, pref_pct, rem_cls, rounding, next_10)
        item = {
            "subject_id": sid,
            "subject_name": s.get("name", ""),
            "subject_code": s.get("code", ""),
            "color": s.get("color", "#4f46e5"),
            "cancelled": cancelled_cnt,
            "baseline_attended": int(all_base.get("attended_offset") or 0),
            "baseline_conducted": int(all_base.get("conducted_offset") or 0),
            "components": components,
            **stats,
        }
        subject_summaries.append(item)
        tot_a += total_att
        tot_c += total_cond
        if stats["band"] == "below_min":
            below_min.append(item)
        elif stats["band"] == "buffer_zone":
            buffer_zone.append(item)
        elif stats["band"] == "above_pref":
            above_pref.append(item)

    overall = analyze_bucket(tot_a, tot_c, default_min, default_pref, None, rounding, 0)
    overall["cancelled"] = tot_cancelled

    return {
        "settings": {
            "min_attendance_pct": default_min,
            "preferred_attendance_pct": default_pref,
            "attendance_rounding": rounding,
        },
        "overall": overall,
        "counts": {
            "below_min": len(below_min),
            "buffer_zone": len(buffer_zone),
            "above_pref": len(above_pref),
            "no_classes": len(subject_summaries) - len(below_min) - len(buffer_zone) - len(above_pref),
            "total_subjects": len(subject_summaries),
        },
        "subjects": subject_summaries,
        "below_min_subjects": below_min,
        "buffer_zone_subjects": buffer_zone,
        "above_pref_subjects": above_pref,
    }
