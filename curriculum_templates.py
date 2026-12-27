"""Built-in university syllabus presets for automatic onboarding seeding.

Currently ships:
- K J Somaiya (SVU-KJSSE R-2025_3.0) · FY IT · Semester 2
  (7 subjects · 20 credits · 37 modules · 109 verified topics · 48 prerequisite links)
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
KJSSE_FY_IT_SEM2_FILE = TEMPLATES_DIR / "kjsse_fy_it_sem2.json"

_SOMAIYA_RE = re.compile(r"\b(somaiya|kjsse|kjsce|kjsit|svu)\b", re.IGNORECASE)
_IT_BRANCH_RE = re.compile(r"\b(it|i\.t\.?|information\s+tech(?:nology)?|info\s*tech)\b", re.IGNORECASE)

_TEMPLATE_CACHE: dict[str, dict[str, Any]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _det_id(prefix: str, uid: str, key: str) -> str:
    digest = hashlib.sha256(f"{uid}:{key}".encode("utf-8")).hexdigest()[:20]
    return f"{prefix}_{digest}"


def load_template(template_id: str = "kjsse_fy_it_sem2") -> dict[str, Any]:
    if template_id in _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE[template_id]
    path = KJSSE_FY_IT_SEM2_FILE if template_id == "kjsse_fy_it_sem2" else TEMPLATES_DIR / f"{template_id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    _TEMPLATE_CACHE[template_id] = data
    return data


def _parse_year(val: Any) -> int | None:
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ("1", "fy", "f.y.", "f.y", "first", "first year", "fe", "f.e.", "f.e"):
        return 1
    try:
        return int(float(s))
    except Exception:
        return None


def _parse_sem(val: Any) -> int | None:
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ("2", "ii", "sem 2", "sem2", "semester 2", "second", "even"):
        return 2
    try:
        return int(float(s))
    except Exception:
        return None


def matches_kjsse_fy_it_sem2(profile: dict[str, Any] | None) -> bool:
    """Return True when profile indicates K J Somaiya · FY (Year 1) · IT · Sem 2."""
    if not profile:
        return False
    college = str(profile.get("college_name") or "").strip()
    branch = str(profile.get("branch") or "").strip()
    year = _parse_year(profile.get("year"))
    semester = _parse_sem(profile.get("semester"))
    if year != 1 or semester != 2:
        return False
    return bool(_SOMAIYA_RE.search(college) and _IT_BRANCH_RE.search(branch))


def get_matching_preset_meta(profile: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return lightweight preset summary if profile matches a built-in syllabus."""
    if not matches_kjsse_fy_it_sem2(profile):
        return None
    tpl = load_template("kjsse_fy_it_sem2")
    subs = tpl.get("subjects") or []
    return {
        "id": tpl["id"],
        "name": tpl["name"],
        "subject_count": len(subs),
        "credits": sum(float(s.get("credits") or 0) for s in subs),
        "module_count": sum(len(s.get("modules") or []) for s in subs),
        "topic_count": sum(len(m.get("topics") or []) for s in subs for m in (s.get("modules") or [])),
    }


def _build_seed_rows(uid: str, existing_subjects: list[dict[str, Any]], template_id: str = "kjsse_fy_it_sem2") -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    tpl = load_template(template_id)
    existing_names = {str(s.get("name") or "").strip().lower() for s in existing_subjects}
    existing_codes = {str(s.get("code") or "").strip().lower() for s in existing_subjects if str(s.get("code") or "").strip()}
    now = _now_iso()

    sub_rows: list[dict[str, Any]] = []
    mod_rows: list[dict[str, Any]] = []
    top_rows: list[dict[str, Any]] = []
    topic_id_map: dict[str, str] = {}

    for s in tpl.get("subjects") or []:
        s_name = str(s.get("name") or "").strip()
        s_code = str(s.get("code") or "").strip()
        if s_name.lower() in existing_names or (s_code and s_code.lower() in existing_codes):
            continue
        new_sid = _det_id("sub", uid, s["key"])
        sub_rows.append(
            {
                "id": new_sid,
                "user_id": uid,
                "name": s_name,
                "code": s_code,
                "credits": float(s.get("credits") or 3.0),
                "difficulty": max(1, min(5, int(s.get("difficulty") or 3))),
                "color": str(s.get("color") or "#4f46e5"),
                "instructor": str(s.get("instructor") or ""),
                "target_grade": str(s.get("target_grade") or ""),
                "notes": str(s.get("notes") or ""),
                "created_at": now,
                "updated_at": now,
            }
        )
        for m in s.get("modules") or []:
            new_mid = _det_id("mod", uid, m["key"])
            mod_rows.append(
                {
                    "id": new_mid,
                    "user_id": uid,
                    "subject_id": new_sid,
                    "title": str(m.get("title") or "Module"),
                    "module_number": int(m.get("module_number") or 1),
                    "description": str(m.get("description") or ""),
                    "source_document_id": None,
                    "order_index": int(m.get("order_index") or 0),
                    "created_at": now,
                }
            )
            for t in m.get("topics") or []:
                new_tid = _det_id("top", uid, t["key"])
                topic_id_map[t["key"]] = new_tid
                prereq_key = t.get("prerequisite_key")
                top_rows.append(
                    {
                        "id": new_tid,
                        "user_id": uid,
                        "subject_id": new_sid,
                        "module_id": new_mid,
                        "title": str(t.get("title") or "Topic"),
                        "subtopics": t.get("subtopics") if isinstance(t.get("subtopics"), list) else [],
                        "topic_type": t.get("topic_type") or "concept",
                        "status": "not_started",
                        "confidence": 2,
                        "difficulty": max(1, min(5, int(t.get("difficulty") or 3))),
                        "estimated_minutes": max(15, min(240, int(t.get("estimated_minutes") or 45))),
                        "weightage_source": t.get("weightage_source") or "official",
                        "weightage_score": float(t.get("weightage_score") or 1.0),
                        "prerequisite_topic_id": topic_id_map.get(prereq_key) if prereq_key else None,
                        "practice_total": max(1, int(t.get("practice_total") or 5)),
                        "practice_done": 0,
                        "notes": str(t.get("notes") or ""),
                        "last_studied_at": None,
                        "verified": bool(t.get("verified", True)),
                        "source_document_id": None,
                        "order_index": int(t.get("order_index") or 0),
                        "created_at": now,
                        "updated_at": now,
                    }
                )

    return sub_rows, mod_rows, top_rows


def seed_preset_cloud(
    sb: Any,
    uid: str,
    profile: dict[str, Any] | None = None,
    existing_subjects: list[dict[str, Any]] | None = None,
    only_if_empty: bool = True,
    template_id: str = "kjsse_fy_it_sem2",
) -> dict[str, Any]:
    """Idempotently seed FY IT Sem 2 syllabus into Supabase for a matching user."""
    if profile is not None and not matches_kjsse_fy_it_sem2(profile):
        return {"seeded": False, "subjects": 0, "modules": 0, "topics": 0}

    existing = existing_subjects if existing_subjects is not None else sb.select("subjects", columns="id,name,code")
    if only_if_empty and len(existing) > 0:
        return {"seeded": False, "subjects": 0, "modules": 0, "topics": 0}

    sub_rows, mod_rows, top_rows = _build_seed_rows(uid, existing, template_id=template_id)
    if not sub_rows:
        return {"seeded": False, "subjects": 0, "modules": 0, "topics": 0}

    sb.insert("subjects", sub_rows)
    if mod_rows:
        sb.insert("modules", mod_rows)
    if top_rows:
        sb.insert("topics", top_rows)
    return {
        "seeded": True,
        "template_id": template_id,
        "subjects": len(sub_rows),
        "modules": len(mod_rows),
        "topics": len(top_rows),
    }


def seed_preset_sqlite(
    conn: Any,
    uid: str,
    profile: dict[str, Any] | None = None,
    only_if_empty: bool = True,
    template_id: str = "kjsse_fy_it_sem2",
) -> dict[str, Any]:
    """Idempotently seed FY IT Sem 2 syllabus into local SQLite for a matching user."""
    if profile is not None and not matches_kjsse_fy_it_sem2(profile):
        return {"seeded": False, "subjects": 0, "modules": 0, "topics": 0}

    existing = [
        dict(r)
        for r in conn.execute("SELECT id, name, code FROM subjects WHERE user_id = ?", (uid,)).fetchall()
    ]
    if only_if_empty and len(existing) > 0:
        return {"seeded": False, "subjects": 0, "modules": 0, "topics": 0}

    sub_rows, mod_rows, top_rows = _build_seed_rows(uid, existing, template_id=template_id)
    if not sub_rows:
        return {"seeded": False, "subjects": 0, "modules": 0, "topics": 0}

    for r in sub_rows:
        conn.execute(
            """INSERT OR IGNORE INTO subjects
               (id, user_id, name, code, credits, difficulty, color, instructor, target_grade, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                r["id"], r["user_id"], r["name"], r["code"], r["credits"], r["difficulty"],
                r["color"], r["instructor"], r["target_grade"], r["notes"], r["created_at"], r["updated_at"],
            ),
        )
    for r in mod_rows:
        conn.execute(
            """INSERT OR IGNORE INTO modules
               (id, user_id, subject_id, title, module_number, description, source_document_id, order_index, created_at)
               VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)""",
            (
                r["id"], r["user_id"], r["subject_id"], r["title"], r["module_number"],
                r["description"], r["order_index"], r["created_at"],
            ),
        )
    for r in top_rows:
        conn.execute(
            """INSERT OR IGNORE INTO topics
               (id, user_id, subject_id, module_id, title, subtopics_json, topic_type, status, confidence,
                difficulty, estimated_minutes, weightage_source, weightage_score, prerequisite_topic_id,
                practice_total, practice_done, notes, last_studied_at, verified, source_document_id,
                order_index, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL, ?, ?, ?)""",
            (
                r["id"], r["user_id"], r["subject_id"], r["module_id"], r["title"],
                json.dumps(r["subtopics"], ensure_ascii=False), r["topic_type"], r["status"],
                r["confidence"], r["difficulty"], r["estimated_minutes"], r["weightage_source"],
                r["weightage_score"], r["prerequisite_topic_id"], r["practice_total"],
                r["practice_done"], r["notes"], 1 if r["verified"] else 0, r["order_index"],
                r["created_at"], r["updated_at"],
            ),
        )
    return {
        "seeded": True,
        "template_id": template_id,
        "subjects": len(sub_rows),
        "modules": len(mod_rows),
        "topics": len(top_rows),
    }
