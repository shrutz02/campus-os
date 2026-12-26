"""SQLite database layer for Campus OS.

All student-owned tables carry a user_id foreign key and server routes scope
every read/write to the authenticated user_id for strict tenant isolation.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("CAMPUS_OS_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "campus_os.db"
UPLOADS_DIR = DATA_DIR / "uploads"

_INIT_LOCK = threading.Lock()
_INITIALIZED_PATH: str | None = None

GRADING_PRESETS: dict[str, dict[str, Any]] = {
    "kjsce_10": {
        "id": "kjsce_10",
        "name": "KJSCE 10-Point Grading System",
        "max_points": 10.0,
        "formula": "weighted_average",
        "default_target_sgpa": 9.5,
        "default_target_cgpa": 9.0,
        "grades": [
            {"grade": "AP", "label": "AP (Outstanding)", "points": 10.0, "min_percent": 95, "max_percent": 100},
            {"grade": "AA", "label": "AA", "points": 10.0, "min_percent": 85, "max_percent": 94.99},
            {"grade": "AB", "label": "AB", "points": 9.0, "min_percent": 75, "max_percent": 84.99},
            {"grade": "BB", "label": "BB", "points": 8.0, "min_percent": 70, "max_percent": 74.99},
            {"grade": "BC", "label": "BC", "points": 7.0, "min_percent": 60, "max_percent": 69.99},
            {"grade": "CC", "label": "CC", "points": 6.0, "min_percent": 50, "max_percent": 59.99},
            {"grade": "CD", "label": "CD", "points": 5.0, "min_percent": 45, "max_percent": 49.99},
            {"grade": "DD", "label": "DD", "points": 4.0, "min_percent": 40, "max_percent": 44.99},
            {"grade": "FF", "label": "FF (Fail)", "points": 0.0, "min_percent": 0, "max_percent": 39.99},
            {"grade": "XX", "label": "XX (Absent)", "points": None, "exclude_from_gpa": True, "min_percent": None, "max_percent": None},
        ],
    },
    "cbcs_10": {
        "id": "cbcs_10",
        "name": "10-Point Engineering CBCS",
        "max_points": 10.0,
        "formula": "weighted_average",
        "default_target_sgpa": 9.5,
        "default_target_cgpa": 9.0,
        "grades": [
            {"grade": "O", "points": 10.0, "min_percent": 90},
            {"grade": "A+", "points": 9.0, "min_percent": 80},
            {"grade": "A", "points": 8.0, "min_percent": 70},
            {"grade": "B+", "points": 7.0, "min_percent": 60},
            {"grade": "B", "points": 6.0, "min_percent": 55},
            {"grade": "C", "points": 5.0, "min_percent": 50},
            {"grade": "P", "points": 4.0, "min_percent": 40},
            {"grade": "F", "points": 0.0, "min_percent": 0},
        ],
    },
    "us_4_0": {
        "id": "us_4_0",
        "name": "US 4.0 GPA Scale",
        "max_points": 4.0,
        "formula": "weighted_average",
        "default_target_sgpa": 3.8,
        "default_target_cgpa": 3.7,
        "grades": [
            {"grade": "A", "points": 4.0, "min_percent": 93},
            {"grade": "A-", "points": 3.7, "min_percent": 90},
            {"grade": "B+", "points": 3.3, "min_percent": 87},
            {"grade": "B", "points": 3.0, "min_percent": 83},
            {"grade": "B-", "points": 2.7, "min_percent": 80},
            {"grade": "C+", "points": 2.3, "min_percent": 77},
            {"grade": "C", "points": 2.0, "min_percent": 73},
            {"grade": "C-", "points": 1.7, "min_percent": 70},
            {"grade": "D+", "points": 1.3, "min_percent": 67},
            {"grade": "D", "points": 1.0, "min_percent": 60},
            {"grade": "F", "points": 0.0, "min_percent": 0},
        ],
    },
}

DEFAULT_GRADING_PRESET = "kjsce_10"

DEFAULT_TIMETABLE: dict[str, list[dict[str, str]]] = {
    "Monday": [],
    "Tuesday": [],
    "Wednesday": [],
    "Thursday": [],
    "Friday": [],
    "Saturday": [],
    "Sunday": [],
}

SUBJECT_COLORS = [
    "#4f46e5",  # indigo
    "#0891b2",  # cyan
    "#059669",  # emerald
    "#d97706",  # amber
    "#e11d48",  # rose
    "#7c3aed",  # violet
    "#2563eb",  # blue
    "#0d9488",  # teal
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex
    return f"{prefix}_{raw}" if prefix else raw


def configure_paths(data_dir: str | Path) -> None:
    """Override storage paths (used by tests)."""
    global DATA_DIR, DB_PATH, UPLOADS_DIR, _INITIALIZED_PATH
    DATA_DIR = Path(data_dir)
    DB_PATH = DATA_DIR / "campus_os.db"
    UPLOADS_DIR = DATA_DIR / "uploads"
    _INITIALIZED_PATH = None


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


def get_connection() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 10000;")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    init_db()
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _schema_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        password_salt TEXT NOT NULL,
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash TEXT UNIQUE NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS profiles (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        college_name TEXT DEFAULT '',
        degree TEXT DEFAULT 'B.Tech / B.E.',
        branch TEXT DEFAULT '',
        year INTEGER DEFAULT 1,
        semester INTEGER DEFAULT 1,
        target_sgpa REAL DEFAULT 9.5,
        target_cgpa REAL DEFAULT 9.0,
        previous_sgpa REAL,
        previous_cgpa REAL,
        daily_study_hours REAL DEFAULT 3.5,
        weekend_study_hours REAL DEFAULT 5.0,
        preferred_timing TEXT DEFAULT 'evening',
        weekly_timetable_json TEXT NOT NULL,
        grading_scale_json TEXT NOT NULL,
        reminders_enabled INTEGER DEFAULT 1,
        reminder_lead_hours INTEGER DEFAULT 24,
        theme TEXT DEFAULT 'light',
        onboarding_completed INTEGER DEFAULT 0,
        min_attendance_pct REAL DEFAULT 75.0,
        preferred_attendance_pct REAL DEFAULT 80.0,
        attendance_rounding TEXT DEFAULT 'exact',
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS attendance_baselines (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
        session_type TEXT DEFAULT 'all',
        attended_offset INTEGER DEFAULT 0,
        conducted_offset INTEGER DEFAULT 0,
        remaining_classes INTEGER,
        min_pct_override REAL,
        pref_pct_override REAL,
        updated_at TEXT NOT NULL,
        UNIQUE(user_id, subject_id, session_type)
    );

    CREATE TABLE IF NOT EXISTS attendance_records (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
        session_date TEXT NOT NULL,
        start_time TEXT DEFAULT '',
        session_type TEXT DEFAULT 'lecture',
        status TEXT DEFAULT 'present',
        notes TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS subjects (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        code TEXT DEFAULT '',
        credits REAL DEFAULT 3.0,
        difficulty INTEGER DEFAULT 3,
        color TEXT DEFAULT '#4f46e5',
        instructor TEXT DEFAULT '',
        target_grade TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS documents (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject_id TEXT REFERENCES subjects(id) ON DELETE SET NULL,
        filename TEXT NOT NULL,
        stored_name TEXT NOT NULL,
        mime_type TEXT DEFAULT 'application/octet-stream',
        doc_type TEXT DEFAULT 'syllabus',
        file_size INTEGER DEFAULT 0,
        extraction_status TEXT DEFAULT 'pending',
        extraction_method TEXT DEFAULT 'heuristic',
        page_count INTEGER DEFAULT 0,
        extracted_text TEXT DEFAULT '',
        warnings_json TEXT DEFAULT '[]',
        metadata_json TEXT DEFAULT '{}',
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS document_chunks (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        subject_id TEXT REFERENCES subjects(id) ON DELETE SET NULL,
        chunk_index INTEGER NOT NULL,
        page_label TEXT DEFAULT '',
        content TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS modules (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        module_number INTEGER DEFAULT 1,
        description TEXT DEFAULT '',
        source_document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        order_index INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS topics (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
        module_id TEXT NOT NULL REFERENCES modules(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        subtopics_json TEXT DEFAULT '[]',
        topic_type TEXT DEFAULT 'concept',
        status TEXT DEFAULT 'not_started',
        confidence INTEGER DEFAULT 2,
        difficulty INTEGER DEFAULT 3,
        estimated_minutes INTEGER DEFAULT 45,
        weightage_source TEXT DEFAULT 'estimated',
        weightage_score REAL DEFAULT 1.0,
        prerequisite_topic_id TEXT REFERENCES topics(id) ON DELETE SET NULL,
        practice_total INTEGER DEFAULT 5,
        practice_done INTEGER DEFAULT 0,
        notes TEXT DEFAULT '',
        last_studied_at TEXT,
        verified INTEGER DEFAULT 0,
        source_document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        order_index INTEGER DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS study_sessions (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject_id TEXT REFERENCES subjects(id) ON DELETE SET NULL,
        module_id TEXT REFERENCES modules(id) ON DELETE SET NULL,
        topic_id TEXT REFERENCES topics(id) ON DELETE SET NULL,
        assignment_id TEXT REFERENCES assignments(id) ON DELETE SET NULL,
        plan_date TEXT NOT NULL,
        start_time TEXT DEFAULT '',
        title TEXT NOT NULL,
        task_type TEXT DEFAULT 'learn',
        duration_minutes INTEGER DEFAULT 45,
        actual_minutes INTEGER,
        learning_objectives TEXT DEFAULT '',
        practice_prompt TEXT DEFAULT '',
        revision_prompt TEXT DEFAULT '',
        rationale TEXT DEFAULT '',
        priority_score REAL DEFAULT 1.0,
        status TEXT DEFAULT 'planned',
        rescheduled_count INTEGER DEFAULT 0,
        completed_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS assignments (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject_id TEXT REFERENCES subjects(id) ON DELETE SET NULL,
        title TEXT NOT NULL,
        assignment_type TEXT DEFAULT 'homework',
        description TEXT DEFAULT '',
        due_date TEXT NOT NULL,
        estimated_minutes INTEGER DEFAULT 90,
        priority TEXT DEFAULT 'medium',
        status TEXT DEFAULT 'todo',
        completed_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS exams (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject_id TEXT REFERENCES subjects(id) ON DELETE SET NULL,
        title TEXT NOT NULL,
        exam_type TEXT DEFAULT 'endsem',
        exam_date TEXT NOT NULL,
        start_time TEXT DEFAULT '',
        syllabus_scope TEXT DEFAULT '',
        weightage_percent REAL,
        weightage_source TEXT DEFAULT 'estimated',
        notes TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS semester_results (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        term_label TEXT NOT NULL,
        semester_number INTEGER DEFAULT 1,
        subject_name TEXT NOT NULL,
        subject_code TEXT DEFAULT '',
        credits REAL NOT NULL,
        grade TEXT NOT NULL,
        grade_points REAL,
        marks_percent REAL,
        is_current INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS mentor_messages (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        citations_json TEXT DEFAULT '[]',
        mode TEXT DEFAULT 'offline_grounded',
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS notifications (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT DEFAULT 'info',
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        target_view TEXT DEFAULT 'dashboard',
        dedupe_key TEXT,
        is_read INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_subjects_user ON subjects(user_id);
    CREATE INDEX IF NOT EXISTS idx_documents_user ON documents(user_id);
    CREATE INDEX IF NOT EXISTS idx_chunks_user_doc ON document_chunks(user_id, document_id);
    CREATE INDEX IF NOT EXISTS idx_modules_subject ON modules(user_id, subject_id);
    CREATE INDEX IF NOT EXISTS idx_topics_subject ON topics(user_id, subject_id);
    CREATE INDEX IF NOT EXISTS idx_sessions_user_date ON study_sessions(user_id, plan_date);
    CREATE INDEX IF NOT EXISTS idx_assignments_user_due ON assignments(user_id, due_date);
    CREATE INDEX IF NOT EXISTS idx_exams_user_date ON exams(user_id, exam_date);
    CREATE INDEX IF NOT EXISTS idx_results_user_sem ON semester_results(user_id, semester_number);
    CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read);
    """


def init_db() -> None:
    global _INITIALIZED_PATH
    current = str(DB_PATH)
    if _INITIALIZED_PATH == current and DB_PATH.exists():
        return
    with _INIT_LOCK:
        if _INITIALIZED_PATH == current and DB_PATH.exists():
            return
        ensure_dirs()
        conn = get_connection()
        try:
            conn.executescript(_schema_sql())
            # Safe additive migrations for existing local SQLite databases
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()}
            if "min_attendance_pct" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN min_attendance_pct REAL DEFAULT 75.0")
            if "preferred_attendance_pct" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN preferred_attendance_pct REAL DEFAULT 80.0")
            if "attendance_rounding" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN attendance_rounding TEXT DEFAULT 'exact'")
            conn.commit()
            _INITIALIZED_PATH = current
        finally:
            conn.close()


def create_default_profile(conn: sqlite3.Connection, user_id: str) -> None:
    scale = GRADING_PRESETS[DEFAULT_GRADING_PRESET]
    conn.execute(
        """
        INSERT OR IGNORE INTO profiles (
            user_id, target_sgpa, target_cgpa, weekly_timetable_json,
            grading_scale_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            scale["default_target_sgpa"],
            scale["default_target_cgpa"],
            json.dumps(DEFAULT_TIMETABLE),
            json.dumps(scale),
            utc_now_iso(),
        ),
    )


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def safe_json_loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


def get_profile(conn: sqlite3.Connection, user_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        create_default_profile(conn, user_id)
        row = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
    data = row_to_dict(row) or {}
    data["weekly_timetable"] = safe_json_loads(
        data.pop("weekly_timetable_json", None), DEFAULT_TIMETABLE
    )
    data["grading_scale"] = safe_json_loads(
        data.pop("grading_scale_json", None), GRADING_PRESETS[DEFAULT_GRADING_PRESET]
    )
    data["reminders_enabled"] = bool(data.get("reminders_enabled", 1))
    data["onboarding_completed"] = bool(data.get("onboarding_completed", 0))
    return data


def resolve_grade_from_percent(marks_percent: float, grading_scale: dict[str, Any]) -> tuple[str, float] | None:
    """Map percentage marks to letter grade & grade points using configured scale bands."""
    bands = [
        g for g in grading_scale.get("grades", [])
        if g.get("min_percent") is not None
    ]
    bands.sort(key=lambda g: float(g["min_percent"]), reverse=True)
    for g in bands:
        lo = float(g["min_percent"])
        hi = float(g["max_percent"]) if g.get("max_percent") is not None else 100.0
        if marks_percent >= lo and marks_percent <= hi + 0.009:
            return str(g["grade"]).strip().upper(), float(g["points"])
    return None


def compute_gpa(
    results: list[dict[str, Any]], grading_scale: dict[str, Any]
) -> dict[str, Any]:
    """Calculate semester-wise SGPA and cumulative CGPA using configured grading rules."""
    grade_entries = {
        str(g["grade"]).strip().upper(): g
        for g in grading_scale.get("grades", [])
    }
    grade_map = {
        code: float(g["points"])
        for code, g in grade_entries.items()
        if g.get("points") is not None and not g.get("exclude_from_gpa")
    }
    excluded_codes = {
        code for code, g in grade_entries.items() if g.get("exclude_from_gpa")
    }
    max_points = float(grading_scale.get("max_points", 10.0))

    sem_buckets: dict[str, dict[str, Any]] = {}
    total_weighted = 0.0
    total_credits = 0.0
    unresolved_grades: list[str] = []
    excluded_results: list[dict[str, Any]] = []

    for r in results:
        credits = float(r.get("credits") or 0)
        if credits <= 0:
            continue
        grade = str(r.get("grade") or "").strip().upper()
        pts = r.get("grade_points")
        if grade in excluded_codes and (pts is None or pts == ""):
            excluded_results.append({**r, "resolved_points": None, "excluded_reason": "absent_pending_reexam"})
            continue
        if pts is None or pts == "":
            if grade in grade_map:
                pts = grade_map[grade]
            elif r.get("marks_percent") not in (None, ""):
                mapped = resolve_grade_from_percent(float(r["marks_percent"]), grading_scale)
                if mapped:
                    grade, pts = mapped
                else:
                    unresolved_grades.append(grade or "?")
                    continue
            else:
                unresolved_grades.append(grade or "?")
                continue
        else:
            pts = float(pts)
        pts = max(0.0, min(max_points, pts))

        sem_num = int(r.get("semester_number") or 1)
        term = r.get("term_label") or f"Semester {sem_num}"
        key = f"{sem_num}:{term}"
        if key not in sem_buckets:
            sem_buckets[key] = {
                "semester_number": sem_num,
                "term_label": term,
                "credits": 0.0,
                "weighted_points": 0.0,
                "subjects": [],
            }
        b = sem_buckets[key]
        b["credits"] += credits
        b["weighted_points"] += credits * pts
        b["subjects"].append({**r, "resolved_points": round(pts, 2)})

        total_credits += credits
        total_weighted += credits * pts

    semesters = []
    for _, b in sorted(sem_buckets.items(), key=lambda item: (item[1]["semester_number"], item[0])):
        sgpa = round(b["weighted_points"] / b["credits"], 2) if b["credits"] > 0 else 0.0
        semesters.append(
            {
                "semester_number": b["semester_number"],
                "term_label": b["term_label"],
                "credits": round(b["credits"], 2),
                "sgpa": sgpa,
                "subjects": b["subjects"],
            }
        )

    cgpa = round(total_weighted / total_credits, 2) if total_credits > 0 else None
    current_sgpa = semesters[-1]["sgpa"] if semesters else None

    return {
        "max_points": max_points,
        "scale_name": grading_scale.get("name", "Custom Scale"),
        "cgpa": cgpa,
        "current_sgpa": current_sgpa,
        "total_credits": round(total_credits, 2),
        "semesters": semesters,
        "unresolved_grades": sorted(set(unresolved_grades)),
        "excluded_results": excluded_results,
    }
