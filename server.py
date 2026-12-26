"""Campus OS — HTTP/REST API Server & Static PWA Host.

Run: python server.py
Serves both /api/* endpoints and the responsive PWA frontend from ./static/.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import sys
from datetime import date, datetime, timedelta, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

# Ensure local modules resolve cleanly regardless of cwd
APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from ai_provider import (
    analyze_pyq_against_topics,
    ask_mentor,
    extract_syllabus_with_ai,
    get_ai_status,
    load_dotenv,
    ocr_file_with_gemini,
)
from attendance import build_attendance_summary, project_attendance
from auth import (
    SESSION_COOKIE_NAME,
    clear_session_cookie,
    delete_session,
    get_user_by_token,
    login_user,
    make_session_cookie,
    register_user,
)
import db
from db import (
    GRADING_PRESETS,
    SUBJECT_COLORS,
    compute_gpa,
    db_session,
    ensure_dirs,
    get_profile,
    init_db,
    new_id,
    resolve_grade_from_percent,
    row_to_dict,
    safe_json_loads,
    utc_now_iso,
)
from extractor import chunk_text, detect_subject_meta, extract_document, parse_syllabus_heuristic
from scheduler import generate_study_plan, reschedule_missed

load_dotenv()

STATIC_DIR = APP_DIR / "static"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_filename(name: str) -> str:
    base = Path(name or "upload").name
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned[:100] if cleaned else "document.bin"


def _parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Minimal, reliable RFC 7578 multipart/form-data parser (Python 3.15 safe)."""
    m = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', content_type or "")
    if not m:
        raise ValueError("Missing multipart boundary header.")
    boundary = (m.group(1) or m.group(2)).encode("latin-1")
    delim = b"--" + boundary
    parts = body.split(delim)

    fields: dict[str, str] = {}
    files: list[dict[str, Any]] = []

    for part in parts[1:]:
        if part.startswith(b"--"):
            break
        if part.startswith(b"\r\n"):
            part = part[2:]
        elif part.startswith(b"\n"):
            part = part[1:]
        if b"\r\n\r\n" in part:
            header_raw, content = part.split(b"\r\n\r\n", 1)
            if content.endswith(b"\r\n"):
                content = content[:-2]
        elif b"\n\n" in part:
            header_raw, content = part.split(b"\n\n", 1)
            if content.endswith(b"\n"):
                content = content[:-1]
        else:
            continue

        header_text = header_raw.decode("utf-8", errors="replace")
        cd_match = re.search(r'Content-Disposition:[^\r\n]*', header_text, re.I)
        if not cd_match:
            continue
        cd = cd_match.group(0)
        name_m = re.search(r'name="([^"]+)"', cd)
        if not name_m:
            continue
        field_name = name_m.group(1)
        fn_m = re.search(r'filename="([^"]*)"', cd)
        if fn_m is not None:
            ct_m = re.search(r'Content-Type:\s*([^\r\n]+)', header_text, re.I)
            files.append(
                {
                    "field": field_name,
                    "filename": fn_m.group(1),
                    "content_type": ct_m.group(1).strip() if ct_m else "application/octet-stream",
                    "data": content,
                }
            )
        else:
            fields[field_name] = content.decode("utf-8", errors="replace")

    return fields, files


def _load_topics(conn: Any, user_id: str, subject_id: str | None = None) -> list[dict[str, Any]]:
    if subject_id:
        rows = conn.execute(
            "SELECT * FROM topics WHERE user_id = ? AND subject_id = ? ORDER BY order_index ASC, created_at ASC",
            (user_id, subject_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM topics WHERE user_id = ? ORDER BY subject_id, order_index ASC, created_at ASC",
            (user_id,),
        ).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r) or {}
        d["subtopics"] = safe_json_loads(d.pop("subtopics_json", "[]"), [])
        d["verified"] = bool(d.get("verified", 0))
        out.append(d)
    return out


def _load_modules(conn: Any, user_id: str, subject_id: str | None = None) -> list[dict[str, Any]]:
    if subject_id:
        rows = conn.execute(
            "SELECT * FROM modules WHERE user_id = ? AND subject_id = ? ORDER BY order_index ASC, module_number ASC",
            (user_id, subject_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM modules WHERE user_id = ? ORDER BY subject_id, order_index ASC, module_number ASC",
            (user_id,),
        ).fetchall()
    return [row_to_dict(r) for r in rows]


def _load_subjects_enriched(conn: Any, user_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM subjects WHERE user_id = ? ORDER BY created_at ASC",
        (user_id,),
    ).fetchall()
    modules = _load_modules(conn, user_id)
    topics = _load_topics(conn, user_id)
    exams = [
        row_to_dict(r)
        for r in conn.execute(
            "SELECT * FROM exams WHERE user_id = ? AND exam_date >= ? ORDER BY exam_date ASC",
            (user_id, date.today().isoformat()),
        ).fetchall()
    ]
    today = date.today()
    out = []
    for r in rows:
        s = row_to_dict(r) or {}
        sid = s["id"]
        sm = [m for m in modules if m["subject_id"] == sid]
        st = [t for t in topics if t["subject_id"] == sid]
        done = sum(1 for t in st if t["status"] in ("completed", "confident"))
        learning = sum(1 for t in st if t["status"] == "learning")
        rev = sum(1 for t in st if t["status"] == "needs_revision")
        confident = sum(1 for t in st if t["status"] == "confident")
        unverified = sum(1 for t in st if not t["verified"])
        prac_total = sum(int(t.get("practice_total") or 0) for t in st)
        prac_done = sum(int(t.get("practice_done") or 0) for t in st)
        avg_conf = round(sum(float(t.get("confidence") or 0) for t in st) / len(st), 1) if st else 0.0
        completed_modules = sum(
            1
            for m in sm
            if (mt := [t for t in st if t["module_id"] == m["id"]])
            and all(t["status"] in ("completed", "confident") for t in mt)
        )
        next_ex = next((e for e in exams if e["subject_id"] == sid), None)
        days_to_exam = (date.fromisoformat(next_ex["exam_date"]) - today).days if next_ex else None
        s.update(
            {
                "module_count": len(sm),
                "completed_modules": completed_modules,
                "topic_count": len(st),
                "completed_topics": done,
                "learning_topics": learning,
                "revision_topics": rev,
                "confident_topics": confident,
                "remaining_topics": max(0, len(st) - done),
                "unverified_topics": unverified,
                "practice_total": prac_total,
                "practice_done": prac_done,
                "progress_percent": round((done / len(st)) * 100) if st else 0,
                "avg_confidence": avg_conf,
                "next_exam": next_ex,
                "days_to_exam": days_to_exam,
            }
        )
        out.append(s)
    return out


def _apply_extracted_modules(
    conn: Any,
    user_id: str,
    subject_id: str,
    doc_id: str | None,
    modules_payload: list[dict[str, Any]],
    mark_verified: bool = True,
    replace_existing: bool = False,
) -> dict[str, int]:
    """Persist structured modules and topics (with prerequisite links) for a subject."""
    if replace_existing:
        conn.execute("DELETE FROM modules WHERE user_id = ? AND subject_id = ?", (user_id, subject_id))

    existing_count = conn.execute(
        "SELECT COUNT(*) AS c FROM modules WHERE user_id = ? AND subject_id = ?",
        (user_id, subject_id),
    ).fetchone()["c"]
    now = utc_now_iso()
    created_mods = 0
    created_topics = 0
    title_to_topic_id: dict[str, str] = {}
    pending_prereqs: list[tuple[str, str]] = []

    for m_idx, mod in enumerate(modules_payload):
        m_title = str(mod.get("title") or f"Module {m_idx + 1}").strip()
        if not m_title:
            continue
        m_id = new_id("mod")
        m_num = int(mod.get("module_number") or (existing_count + m_idx + 1))
        conn.execute(
            """
            INSERT INTO modules (id, user_id, subject_id, title, module_number, description, source_document_id, order_index, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (m_id, user_id, subject_id, m_title, m_num, str(mod.get("description") or ""), doc_id, existing_count + m_idx, now),
        )
        created_mods += 1
        for t_idx, t in enumerate(mod.get("topics") or []):
            t_title = str(t.get("title") or "").strip()
            if not t_title:
                continue
            t_id = new_id("top")
            subs = t.get("subtopics") or []
            if isinstance(subs, str):
                subs = [x.strip() for x in subs.split(",") if x.strip()]
            t_type = t.get("topic_type") if t.get("topic_type") in ("concept", "derivation", "numerical", "programming", "practical") else "concept"
            ev = t.get("weightage_source") if t.get("weightage_source") in ("official", "pyq", "estimated") else "estimated"
            status = t.get("status") if t.get("status") in ("not_started", "learning", "completed", "needs_revision", "confident") else "not_started"
            conn.execute(
                """
                INSERT INTO topics (
                    id, user_id, subject_id, module_id, title, subtopics_json, topic_type,
                    status, confidence, difficulty, estimated_minutes, weightage_source,
                    weightage_score, practice_total, practice_done, notes, verified,
                    source_document_id, order_index, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    t_id,
                    user_id,
                    subject_id,
                    m_id,
                    t_title,
                    json.dumps(subs),
                    t_type,
                    status,
                    max(1, min(5, int(t.get("confidence") or 2))),
                    max(1, min(5, int(t.get("difficulty") or 3))),
                    max(15, min(240, int(t.get("estimated_minutes") or 45))),
                    ev,
                    float(t.get("weightage_score") or (1.25 if ev == "pyq" else 1.0)),
                    max(1, int(t.get("practice_total") or 5)),
                    max(0, int(t.get("practice_done") or 0)),
                    str(t.get("notes") or ""),
                    1 if mark_verified else 0,
                    doc_id,
                    t_idx,
                    now,
                    now,
                ),
            )
            title_to_topic_id[t_title.lower()] = t_id
            if t.get("prerequisite_title"):
                pending_prereqs.append((t_id, str(t["prerequisite_title"]).lower()))
            created_topics += 1

    for tid, p_title in pending_prereqs:
        pid = title_to_topic_id.get(p_title)
        if pid and pid != tid:
            conn.execute(
                "UPDATE topics SET prerequisite_topic_id = ? WHERE id = ? AND user_id = ?",
                (pid, tid, user_id),
            )

    return {"modules_created": created_mods, "topics_created": created_topics}


def _sync_notifications(conn: Any, user_id: str) -> None:
    """Create smart in-app reminders for approaching deadlines, exams, and missed sessions."""
    today = date.today()
    soon_iso = (today + timedelta(days=3)).isoformat()
    exam_soon_iso = (today + timedelta(days=7)).isoformat()
    now = utc_now_iso()

    def ensure_notif(dedupe: str, kind: str, title: str, message: str, target: str) -> None:
        exists = conn.execute(
            "SELECT id FROM notifications WHERE user_id = ? AND dedupe_key = ?",
            (user_id, dedupe),
        ).fetchone()
        if not exists:
            conn.execute(
                """
                INSERT INTO notifications (id, user_id, kind, title, message, target_view, dedupe_key, is_read, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (new_id("ntf"), user_id, kind, title, message, target, dedupe, now),
            )

    # Overdue assignments
    overdue_a = conn.execute(
        "SELECT id, title, due_date FROM assignments WHERE user_id = ? AND status != 'completed' AND due_date < ?",
        (user_id, today.isoformat()),
    ).fetchall()
    for a in overdue_a:
        ensure_notif(
            f"overdue_a:{a['id']}:{today.isoformat()}",
            "warning",
            f"Overdue: {a['title']}",
            f"Due {a['due_date']}. Update status or reschedule time to finish it.",
            "assignments",
        )

    # Upcoming assignments (next 3 days)
    soon_a = conn.execute(
        "SELECT id, title, due_date FROM assignments WHERE user_id = ? AND status != 'completed' AND due_date >= ? AND due_date <= ?",
        (user_id, today.isoformat(), soon_iso),
    ).fetchall()
    for a in soon_a:
        days_left = (date.fromisoformat(a["due_date"]) - today).days
        ensure_notif(
            f"soon_a:{a['id']}:{a['due_date']}",
            "deadline",
            f"Deadline in {days_left}d: {a['title']}",
            f"Due on {a['due_date']}. Check Study Planner for reserved prep time.",
            "assignments",
        )

    # Upcoming exams (next 7 days)
    soon_e = conn.execute(
        "SELECT id, title, exam_date FROM exams WHERE user_id = ? AND exam_date >= ? AND exam_date <= ?",
        (user_id, today.isoformat(), exam_soon_iso),
    ).fetchall()
    for e in soon_e:
        days_left = (date.fromisoformat(e["exam_date"]) - today).days
        ensure_notif(
            f"soon_e:{e['id']}:{e['exam_date']}",
            "exam",
            f"Exam in {days_left}d: {e['title']}",
            f"Scheduled for {e['exam_date']}. Focus on active recall, PYQs, and weak topics.",
            "exams",
        )

    # Missed study sessions needing adaptive reschedule
    missed_cnt = conn.execute(
        "SELECT COUNT(*) AS c FROM study_sessions WHERE user_id = ? AND (status = 'missed' OR (status = 'planned' AND plan_date < ?))",
        (user_id, today.isoformat()),
    ).fetchone()["c"]
    if missed_cnt > 0:
        ensure_notif(
            f"missed:{today.isoformat()}:{missed_cnt}",
            "schedule",
            f"{missed_cnt} missed study session(s)",
            "Use Adaptive Reschedule in Study Planner to redistribute them safely across coming days.",
            "planner",
        )


def _ics_escape(val: str) -> str:
    return (val or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _build_ics(conn: Any, user_id: str) -> str:
    """Export study sessions, assignments, and exams as standard RFC 5545 .ics calendar."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Campus OS//Academic Planner//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Campus OS Study Plan",
    ]
    subj_rows = conn.execute("SELECT id, name FROM subjects WHERE user_id = ?", (user_id,)).fetchall()
    subj_map = {r["id"]: r["name"] for r in subj_rows}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    # Study sessions
    sessions = conn.execute(
        "SELECT * FROM study_sessions WHERE user_id = ? ORDER BY plan_date ASC",
        (user_id,),
    ).fetchall()
    for s in sessions:
        d_clean = (s["plan_date"] or "").replace("-", "")
        st = (s["start_time"] or "18:00").replace(":", "")
        if len(d_clean) != 8 or len(st) != 4:
            continue
        start_dt = datetime.strptime(f"{d_clean}{st}", "%Y%m%d%H%M")
        end_dt = start_dt + timedelta(minutes=int(s["duration_minutes"] or 45))
        sn = subj_map.get(s["subject_id"], "General")
        summary_txt = f"[{sn}] {s['title']}"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{s['id']}@campus-os.local",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%S')}",
                f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%S')}",
                f"SUMMARY:{_ics_escape(summary_txt)}",
                f"DESCRIPTION:{_ics_escape(s['learning_objectives'] or '')}",
                "END:VEVENT",
            ]
        )

    # Assignments
    assignments = conn.execute("SELECT * FROM assignments WHERE user_id = ?", (user_id,)).fetchall()
    for a in assignments:
        d_clean = (a["due_date"] or "").replace("-", "")
        if len(d_clean) != 8:
            continue
        due_txt = f"DUE: {a['title']}"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{a['id']}@campus-os.local",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{d_clean}",
                f"SUMMARY:{_ics_escape(due_txt)}",
                f"DESCRIPTION:{_ics_escape(a['description'] or '')}",
                "END:VEVENT",
            ]
        )

    # Exams
    exams = conn.execute("SELECT * FROM exams WHERE user_id = ?", (user_id,)).fetchall()
    for e in exams:
        d_clean = (e["exam_date"] or "").replace("-", "")
        if len(d_clean) != 8:
            continue
        exam_txt = f"EXAM: {e['title']}"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{e['id']}@campus-os.local",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{d_clean}",
                f"SUMMARY:{_ics_escape(exam_txt)}",
                f"DESCRIPTION:{_ics_escape(e['syllabus_scope'] or '')}",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


class CampusHandler(BaseHTTPRequestHandler):
    server_version = "CampusOS/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if os.environ.get("CAMPUS_OS_QUIET") == "1":
            return
        super().log_message(format, *args)

    def _add_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")

    def _send_json(self, payload: Any, status: int = 200, extra_headers: list[tuple[str, str]] | None = None) -> None:
        if getattr(self, "_defer_response", False):
            self._deferred_response = ("json", payload, status, extra_headers)
            return
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self._add_security_headers()
        for k, v in extra_headers or []:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _begin_deferred(self) -> None:
        self._defer_response = True
        self._deferred_response = None

    def _flush_deferred(self) -> None:
        self._defer_response = False
        pending = getattr(self, "_deferred_response", None)
        self._deferred_response = None
        if pending and pending[0] == "json":
            _, payload, status, extra_headers = pending
            self._send_json(payload, status=status, extra_headers=extra_headers)

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        status: int = 200,
        filename: str | None = None,
        cache_control: str = "no-store",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self._add_security_headers()
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{_safe_filename(filename)}"')
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self, limit: int = MAX_UPLOAD_BYTES) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise ValueError(f"Payload too large (max {limit // (1024*1024)} MB).")
        return self.rfile.read(length) if length > 0 else b""

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body(5 * 1024 * 1024)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("Invalid JSON request body.")
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object.")
        return data

    def _get_session_token(self) -> str | None:
        cookie_header = self.headers.get("Cookie")
        if not cookie_header:
            return None
        jar = cookies.SimpleCookie()
        try:
            jar.load(cookie_header)
        except Exception:
            return None
        morsel = jar.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _require_user(self, conn: Any) -> dict[str, Any] | None:
        user = get_user_by_token(conn, self._get_session_token())
        if not user:
            self._send_json({"error": "Authentication required."}, status=401)
            return None
        return user

    def _serve_static(self, req_path: str) -> None:
        clean = unquote(req_path.lstrip("/")) or "index.html"
        if clean.startswith("api/"):
            self._send_json({"error": "Endpoint not found."}, status=404)
            return
        target = (STATIC_DIR / clean).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self._send_json({"error": "Forbidden"}, status=403)
            return
        if not target.exists() or target.is_dir():
            target = STATIC_DIR / "index.html"
        if not target.exists():
            self._send_json({"error": "Frontend assets missing."}, status=404)
            return
        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".svg":
            ctype = "image/svg+xml"
        elif target.suffix == ".json":
            ctype = "application/manifest+json; charset=utf-8"
        elif not ctype:
            ctype = "application/octet-stream"
        cache = "no-cache" if target.name in ("index.html", "sw.js") else "public, max-age=300"
        self._send_bytes(target.read_bytes(), ctype, status=200, cache_control=cache)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        if not path.startswith("/api/"):
            self._serve_static(path)
            return
        try:
            self._route_get(path, qs)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        self._begin_deferred()
        try:
            self._route_post(parsed.path)
            self._flush_deferred()
        except ValueError as exc:
            self._defer_response = False
            self._deferred_response = None
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._defer_response = False
            self._deferred_response = None
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        self._begin_deferred()
        try:
            self._route_put(parsed.path)
            self._flush_deferred()
        except ValueError as exc:
            self._defer_response = False
            self._deferred_response = None
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._defer_response = False
            self._deferred_response = None
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        self._begin_deferred()
        try:
            self._route_delete(parsed.path)
            self._flush_deferred()
        except ValueError as exc:
            self._defer_response = False
            self._deferred_response = None
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._defer_response = False
            self._deferred_response = None
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    # ---------- GET ROUTES ----------
    def _route_get(self, path: str, qs: dict[str, list[str]]) -> None:
        if path == "/api/health":
            self._send_json({"ok": True, "ai": get_ai_status()})
            return
        if path == "/api/config/status":
            self._send_json({"ai": get_ai_status(), "grading_presets": GRADING_PRESETS})
            return

        with db_session() as conn:
            if path == "/api/auth/me":
                user = get_user_by_token(conn, self._get_session_token())
                if not user:
                    self._send_json({"authenticated": False, "user": None}, status=200)
                    return
                profile = get_profile(conn, user["id"])
                self._send_json({"authenticated": True, "user": user, "profile": profile, "ai": get_ai_status()})
                return

            user = self._require_user(conn)
            if not user:
                return
            uid = user["id"]

            if path == "/api/profile":
                self._send_json({"profile": get_profile(conn, uid), "ai": get_ai_status(), "grading_presets": GRADING_PRESETS})
                return

            if path == "/api/subjects":
                self._send_json({"subjects": _load_subjects_enriched(conn, uid)})
                return

            m = re.match(r"^/api/subjects/([^/]+)$", path)
            if m:
                sid = m.group(1)
                s_row = conn.execute("SELECT * FROM subjects WHERE id = ? AND user_id = ?", (sid, uid)).fetchone()
                if not s_row:
                    self._send_json({"error": "Subject not found."}, status=404)
                    return
                modules = _load_modules(conn, uid, sid)
                topics = _load_topics(conn, uid, sid)
                docs = [
                    {**(row_to_dict(d) or {}), "warnings": safe_json_loads(d["warnings_json"], []), "metadata": safe_json_loads(d["metadata_json"], {})}
                    for d in conn.execute("SELECT id, subject_id, filename, mime_type, doc_type, file_size, extraction_status, extraction_method, page_count, warnings_json, metadata_json, created_at FROM documents WHERE user_id = ? AND subject_id = ? ORDER BY created_at DESC", (uid, sid)).fetchall()
                ]
                for mod in modules:
                    mod["topics"] = [t for t in topics if t["module_id"] == mod["id"]]
                self._send_json({"subject": row_to_dict(s_row), "modules": modules, "documents": docs})
                return

            if path == "/api/documents":
                rows = conn.execute(
                    "SELECT id, subject_id, filename, mime_type, doc_type, file_size, extraction_status, extraction_method, page_count, warnings_json, metadata_json, created_at FROM documents WHERE user_id = ? ORDER BY created_at DESC",
                    (uid,),
                ).fetchall()
                docs = []
                for d in rows:
                    obj = row_to_dict(d) or {}
                    obj["warnings"] = safe_json_loads(obj.pop("warnings_json", "[]"), [])
                    obj["metadata"] = safe_json_loads(obj.pop("metadata_json", "{}"), {})
                    docs.append(obj)
                self._send_json({"documents": docs})
                return

            m = re.match(r"^/api/documents/([^/]+)/download$", path)
            if m:
                doc = conn.execute("SELECT * FROM documents WHERE id = ? AND user_id = ?", (m.group(1), uid)).fetchone()
                if not doc:
                    self._send_json({"error": "Document not found."}, status=404)
                    return
                fpath = (db.UPLOADS_DIR / uid / doc["stored_name"]).resolve()
                try:
                    fpath.relative_to((db.UPLOADS_DIR / uid).resolve())
                except ValueError:
                    self._send_json({"error": "Forbidden"}, status=403)
                    return
                if not fpath.exists():
                    self._send_json({"error": "Stored file missing."}, status=404)
                    return
                self._send_bytes(fpath.read_bytes(), doc["mime_type"] or "application/octet-stream", filename=doc["filename"])
                return

            m = re.match(r"^/api/documents/([^/]+)$", path)
            if m:
                doc = conn.execute("SELECT * FROM documents WHERE id = ? AND user_id = ?", (m.group(1), uid)).fetchone()
                if not doc:
                    self._send_json({"error": "Document not found."}, status=404)
                    return
                obj = row_to_dict(doc) or {}
                obj["warnings"] = safe_json_loads(obj.pop("warnings_json", "[]"), [])
                obj["metadata"] = safe_json_loads(obj.pop("metadata_json", "{}"), {})
                self._send_json({"document": obj})
                return

            if path == "/api/study-plan":
                start = (qs.get("start") or [date.today().isoformat()])[0]
                end = (qs.get("end") or [(date.today() + timedelta(days=13)).isoformat()])[0]
                rows = conn.execute(
                    """
                    SELECT ss.*, s.name AS subject_name, s.color AS subject_color, m.title AS module_title
                    FROM study_sessions ss
                    LEFT JOIN subjects s ON s.id = ss.subject_id
                    LEFT JOIN modules m ON m.id = ss.module_id
                    WHERE ss.user_id = ? AND ss.plan_date >= ? AND ss.plan_date <= ?
                    ORDER BY ss.plan_date ASC, ss.start_time ASC, ss.created_at ASC
                    """,
                    (uid, start, end),
                ).fetchall()
                missed_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM study_sessions WHERE user_id = ? AND (status = 'missed' OR (status = 'planned' AND plan_date < ?))",
                    (uid, date.today().isoformat()),
                ).fetchone()["c"]
                self._send_json({"sessions": [row_to_dict(r) for r in rows], "start": start, "end": end, "missed_count": missed_count})
                return

            if path == "/api/assignments":
                rows = conn.execute(
                    """
                    SELECT a.*, s.name AS subject_name, s.color AS subject_color
                    FROM assignments a
                    LEFT JOIN subjects s ON s.id = a.subject_id
                    WHERE a.user_id = ?
                    ORDER BY CASE WHEN a.status='completed' THEN 1 ELSE 0 END, a.due_date ASC
                    """,
                    (uid,),
                ).fetchall()
                self._send_json({"assignments": [row_to_dict(r) for r in rows]})
                return

            if path == "/api/exams":
                rows = conn.execute(
                    """
                    SELECT e.*, s.name AS subject_name, s.color AS subject_color
                    FROM exams e
                    LEFT JOIN subjects s ON s.id = e.subject_id
                    WHERE e.user_id = ?
                    ORDER BY e.exam_date ASC
                    """,
                    (uid,),
                ).fetchall()
                today = date.today()
                items = []
                for r in rows:
                    d = row_to_dict(r) or {}
                    try:
                        d["days_remaining"] = (date.fromisoformat(d["exam_date"]) - today).days
                    except Exception:
                        d["days_remaining"] = None
                    items.append(d)
                self._send_json({"exams": items})
                return

            if path == "/api/results":
                rows = conn.execute(
                    "SELECT * FROM semester_results WHERE user_id = ? ORDER BY semester_number ASC, created_at ASC",
                    (uid,),
                ).fetchall()
                results = [row_to_dict(r) for r in rows]
                profile = get_profile(conn, uid)
                summary = compute_gpa(results, profile["grading_scale"])
                self._send_json({"results": results, "summary": summary, "target_sgpa": profile["target_sgpa"], "target_cgpa": profile["target_cgpa"]})
                return

            if path == "/api/attendance":
                profile = get_profile(conn, uid)
                subjects = _load_subjects_enriched(conn, uid)
                records = [
                    row_to_dict(r)
                    for r in conn.execute(
                        "SELECT * FROM attendance_records WHERE user_id = ? ORDER BY session_date DESC, created_at DESC LIMIT 300",
                        (uid,),
                    ).fetchall()
                ]
                baselines = [
                    row_to_dict(r)
                    for r in conn.execute("SELECT * FROM attendance_baselines WHERE user_id = ?", (uid,)).fetchall()
                ]
                summary = build_attendance_summary(subjects, records, baselines, profile)
                self._send_json({**summary, "records": records, "weekly_timetable": profile.get("weekly_timetable") or {}})
                return

            if path == "/api/mentor/messages":
                rows = conn.execute(
                    "SELECT * FROM mentor_messages WHERE user_id = ? ORDER BY created_at ASC LIMIT 100",
                    (uid,),
                ).fetchall()
                msgs = []
                for r in rows:
                    d = row_to_dict(r) or {}
                    d["citations"] = safe_json_loads(d.pop("citations_json", "[]"), [])
                    msgs.append(d)
                self._send_json({"messages": msgs, "ai": get_ai_status()})
                return

            if path == "/api/calendar":
                start = (qs.get("start") or [(date.today().replace(day=1)).isoformat()])[0]
                end = (qs.get("end") or [(date.today() + timedelta(days=35)).isoformat()])[0]
                sessions = [
                    row_to_dict(r)
                    for r in conn.execute(
                        "SELECT ss.*, s.name AS subject_name, s.color AS subject_color FROM study_sessions ss LEFT JOIN subjects s ON s.id = ss.subject_id WHERE ss.user_id = ? AND ss.plan_date >= ? AND ss.plan_date <= ?",
                        (uid, start, end),
                    ).fetchall()
                ]
                assignments = [
                    row_to_dict(r)
                    for r in conn.execute(
                        "SELECT a.*, s.name AS subject_name, s.color AS subject_color FROM assignments a LEFT JOIN subjects s ON s.id = a.subject_id WHERE a.user_id = ? AND a.due_date >= ? AND a.due_date <= ?",
                        (uid, start, end),
                    ).fetchall()
                ]
                exams = [
                    row_to_dict(r)
                    for r in conn.execute(
                        "SELECT e.*, s.name AS subject_name, s.color AS subject_color FROM exams e LEFT JOIN subjects s ON s.id = e.subject_id WHERE e.user_id = ? AND e.exam_date >= ? AND e.exam_date <= ?",
                        (uid, start, end),
                    ).fetchall()
                ]
                self._send_json({"sessions": sessions, "assignments": assignments, "exams": exams, "start": start, "end": end})
                return

            if path == "/api/calendar/export.ics":
                ics_text = _build_ics(conn, uid)
                self._send_bytes(ics_text.encode("utf-8"), "text/calendar; charset=utf-8", filename="campus-os-calendar.ics")
                return

            if path == "/api/analytics":
                self._send_json(self._build_analytics(conn, uid))
                return

            if path == "/api/notifications":
                _sync_notifications(conn, uid)
                rows = conn.execute(
                    "SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 40",
                    (uid,),
                ).fetchall()
                notifs = [row_to_dict(r) for r in rows]
                unread = sum(1 for n in notifs if not n["is_read"])
                self._send_json({"notifications": notifs, "unread_count": unread})
                return

            if path == "/api/export/backup.json":
                backup = self._export_backup(conn, uid)
                self._send_bytes(
                    json.dumps(backup, indent=2, ensure_ascii=False).encode("utf-8"),
                    "application/json; charset=utf-8",
                    filename=f"campus-os-backup-{date.today().isoformat()}.json",
                )
                return

        self._send_json({"error": "Endpoint not found."}, status=404)

    # ---------- POST ROUTES ----------
    def _route_post(self, path: str) -> None:
        if path == "/api/auth/register":
            data = self._read_json()
            with db_session() as conn:
                user, token = register_user(conn, data.get("name", ""), data.get("email", ""), data.get("password", ""))
                profile = get_profile(conn, user["id"])
            self._send_json(
                {"user": user, "profile": profile, "ai": get_ai_status()},
                status=201,
                extra_headers=[("Set-Cookie", make_session_cookie(token))],
            )
            return

        if path == "/api/auth/login":
            data = self._read_json()
            with db_session() as conn:
                user, token = login_user(conn, data.get("email", ""), data.get("password", ""))
                profile = get_profile(conn, user["id"])
            self._send_json(
                {"user": user, "profile": profile, "ai": get_ai_status()},
                status=200,
                extra_headers=[("Set-Cookie", make_session_cookie(token))],
            )
            return

        if path == "/api/auth/logout":
            with db_session() as conn:
                delete_session(conn, self._get_session_token())
            self._send_json({"ok": True}, extra_headers=[("Set-Cookie", clear_session_cookie())])
            return

        with db_session() as conn:
            user = self._require_user(conn)
            if not user:
                return
            uid = user["id"]

            if path == "/api/onboarding/complete":
                data = self._read_json()
                self._update_profile(conn, uid, {**data, "onboarding_completed": True})
                # Optionally add initial subjects & exams passed from onboarding wizard
                for idx, s in enumerate(data.get("initial_subjects") or []):
                    sname = str(s.get("name") or "").strip()
                    if not sname:
                        continue
                    exists = conn.execute(
                        "SELECT id FROM subjects WHERE user_id = ? AND LOWER(name) = LOWER(?)",
                        (uid, sname),
                    ).fetchone()
                    if not exists:
                        sid = new_id("sub")
                        now = utc_now_iso()
                        conn.execute(
                            """
                            INSERT INTO subjects (id, user_id, name, code, credits, difficulty, color, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                sid,
                                uid,
                                sname,
                                str(s.get("code") or ""),
                                float(s.get("credits") or 3.0),
                                max(1, min(5, int(s.get("difficulty") or 3))),
                                SUBJECT_COLORS[idx % len(SUBJECT_COLORS)],
                                now,
                                now,
                            ),
                        )
                        if s.get("exam_date"):
                            conn.execute(
                                """
                                INSERT INTO exams (id, user_id, subject_id, title, exam_type, exam_date, weightage_source, created_at, updated_at)
                                VALUES (?, ?, ?, ?, 'endsem', ?, 'official', ?, ?)
                                """,
                                (new_id("exm"), uid, sid, f"{sname} End-Sem Exam", s["exam_date"], now, now),
                            )
                self._send_json({"profile": get_profile(conn, uid), "subjects": _load_subjects_enriched(conn, uid)})
                return

            if path == "/api/subjects":
                data = self._read_json()
                name = str(data.get("name") or "").strip()
                if not name:
                    raise ValueError("Subject name is required.")
                count = conn.execute("SELECT COUNT(*) AS c FROM subjects WHERE user_id = ?", (uid,)).fetchone()["c"]
                sid = new_id("sub")
                now = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO subjects (id, user_id, name, code, credits, difficulty, color, instructor, target_grade, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        uid,
                        name,
                        str(data.get("code") or "").strip(),
                        max(0.5, float(data.get("credits") or 3.0)),
                        max(1, min(5, int(data.get("difficulty") or 3))),
                        str(data.get("color") or SUBJECT_COLORS[count % len(SUBJECT_COLORS)]),
                        str(data.get("instructor") or "").strip(),
                        str(data.get("target_grade") or "").strip(),
                        str(data.get("notes") or "").strip(),
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM subjects WHERE id = ? AND user_id = ?", (sid, uid)).fetchone()
                self._send_json({"subject": row_to_dict(row)}, status=201)
                return

            m = re.match(r"^/api/subjects/([^/]+)/modules$", path)
            if m:
                sid = m.group(1)
                if not conn.execute("SELECT id FROM subjects WHERE id = ? AND user_id = ?", (sid, uid)).fetchone():
                    self._send_json({"error": "Subject not found."}, status=404)
                    return
                data = self._read_json()
                title = str(data.get("title") or "").strip()
                if not title:
                    raise ValueError("Module title is required.")
                cnt = conn.execute("SELECT COUNT(*) AS c FROM modules WHERE user_id = ? AND subject_id = ?", (uid, sid)).fetchone()["c"]
                mid = new_id("mod")
                conn.execute(
                    "INSERT INTO modules (id, user_id, subject_id, title, module_number, description, order_index, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (mid, uid, sid, title, int(data.get("module_number") or cnt + 1), str(data.get("description") or ""), cnt, utc_now_iso()),
                )
                self._send_json({"module": row_to_dict(conn.execute("SELECT * FROM modules WHERE id = ?", (mid,)).fetchone())}, status=201)
                return

            m = re.match(r"^/api/modules/([^/]+)/topics$", path)
            if m:
                mid = m.group(1)
                mod = conn.execute("SELECT * FROM modules WHERE id = ? AND user_id = ?", (mid, uid)).fetchone()
                if not mod:
                    self._send_json({"error": "Module not found."}, status=404)
                    return
                data = self._read_json()
                title = str(data.get("title") or "").strip()
                if not title:
                    raise ValueError("Topic title is required.")
                subs = data.get("subtopics") or []
                if isinstance(subs, str):
                    subs = [s.strip() for s in subs.split(",") if s.strip()]
                cnt = conn.execute("SELECT COUNT(*) AS c FROM topics WHERE user_id = ? AND module_id = ?", (uid, mid)).fetchone()["c"]
                tid = new_id("top")
                now = utc_now_iso()
                t_type = data.get("topic_type") if data.get("topic_type") in ("concept", "derivation", "numerical", "programming", "practical") else "concept"
                status = data.get("status") if data.get("status") in ("not_started", "learning", "completed", "needs_revision", "confident") else "not_started"
                ev = data.get("weightage_source") if data.get("weightage_source") in ("official", "pyq", "estimated") else "official"
                conn.execute(
                    """
                    INSERT INTO topics (
                        id, user_id, subject_id, module_id, title, subtopics_json, topic_type,
                        status, confidence, difficulty, estimated_minutes, weightage_source,
                        weightage_score, practice_total, practice_done, notes, verified,
                        order_index, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (
                        tid,
                        uid,
                        mod["subject_id"],
                        mid,
                        title,
                        json.dumps(subs),
                        t_type,
                        status,
                        max(1, min(5, int(data.get("confidence") or 2))),
                        max(1, min(5, int(data.get("difficulty") or 3))),
                        max(15, min(240, int(data.get("estimated_minutes") or 45))),
                        ev,
                        float(data.get("weightage_score") or 1.0),
                        max(1, int(data.get("practice_total") or 5)),
                        max(0, int(data.get("practice_done") or 0)),
                        str(data.get("notes") or ""),
                        cnt,
                        now,
                        now,
                    ),
                )
                row = _load_topics(conn, uid, mod["subject_id"])
                created = next((t for t in row if t["id"] == tid), None)
                self._send_json({"topic": created}, status=201)
                return

            m = re.match(r"^/api/subjects/([^/]+)/verify-syllabus$", path)
            if m:
                sid = m.group(1)
                if not conn.execute("SELECT id FROM subjects WHERE id = ? AND user_id = ?", (sid, uid)).fetchone():
                    self._send_json({"error": "Subject not found."}, status=404)
                    return
                conn.execute("UPDATE topics SET verified = 1, updated_at = ? WHERE user_id = ? AND subject_id = ?", (utc_now_iso(), uid, sid))
                self._send_json({"ok": True})
                return

            if path == "/api/documents/upload":
                self._handle_upload(conn, uid)
                return

            m = re.match(r"^/api/documents/([^/]+)/apply-syllabus$", path)
            if m:
                doc_id = m.group(1)
                doc = conn.execute("SELECT * FROM documents WHERE id = ? AND user_id = ?", (doc_id, uid)).fetchone()
                if not doc:
                    self._send_json({"error": "Document not found."}, status=404)
                    return
                data = self._read_json()
                subject_id = data.get("subject_id") or doc["subject_id"]
                new_subj_name = str(data.get("new_subject_name") or "").strip()
                created_subject = None
                if (not subject_id or subject_id == "__new__") and new_subj_name:
                    # Auto-create the subject right from the uploaded syllabus!
                    existing_sub = conn.execute(
                        "SELECT * FROM subjects WHERE user_id = ? AND LOWER(name) = LOWER(?)",
                        (uid, new_subj_name),
                    ).fetchone()
                    if existing_sub:
                        subject_id = existing_sub["id"]
                        created_subject = row_to_dict(existing_sub)
                    else:
                        count = conn.execute("SELECT COUNT(*) AS c FROM subjects WHERE user_id = ?", (uid,)).fetchone()["c"]
                        subject_id = new_id("sub")
                        now = utc_now_iso()
                        conn.execute(
                            "INSERT INTO subjects (id, user_id, name, code, credits, difficulty, color, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                subject_id,
                                uid,
                                new_subj_name,
                                str(data.get("new_subject_code") or "").strip().upper(),
                                max(0.5, float(data.get("new_subject_credits") or 3.0)),
                                max(1, min(5, int(data.get("new_subject_difficulty") or 3))),
                                SUBJECT_COLORS[count % len(SUBJECT_COLORS)],
                                now,
                                now,
                            ),
                        )
                        created_subject = row_to_dict(conn.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone())
                if not subject_id or not conn.execute("SELECT id FROM subjects WHERE id = ? AND user_id = ?", (subject_id, uid)).fetchone():
                    raise ValueError("Please select an existing subject or enter a new subject name to create.")
                modules_payload = data.get("modules")
                if not isinstance(modules_payload, list):
                    raise ValueError("Expected 'modules' array.")
                summary = _apply_extracted_modules(
                    conn,
                    uid,
                    subject_id,
                    doc_id,
                    modules_payload,
                    mark_verified=True,
                    replace_existing=bool(data.get("replace_existing", False)),
                )
                conn.execute(
                    "UPDATE documents SET subject_id = ?, extraction_status = 'verified' WHERE id = ? AND user_id = ?",
                    (subject_id, doc_id, uid),
                )
                conn.execute(
                    "UPDATE document_chunks SET subject_id = ? WHERE document_id = ? AND user_id = ?",
                    (subject_id, doc_id, uid),
                )
                self._send_json({"ok": True, "subject_id": subject_id, "created_subject": created_subject, **summary})
                return

            if path == "/api/study-plan/generate":
                data = self._read_json()
                profile = get_profile(conn, uid)
                subjects = _load_subjects_enriched(conn, uid)
                modules = _load_modules(conn, uid)
                topics = _load_topics(conn, uid)
                assignments = [row_to_dict(r) for r in conn.execute("SELECT * FROM assignments WHERE user_id = ?", (uid,)).fetchall()]
                exams = [row_to_dict(r) for r in conn.execute("SELECT * FROM exams WHERE user_id = ?", (uid,)).fetchall()]
                res = generate_study_plan(
                    conn,
                    uid,
                    profile,
                    subjects,
                    modules,
                    topics,
                    assignments,
                    exams,
                    start_date_str=data.get("start_date"),
                    days=int(data.get("days") or 14),
                    replace_future=bool(data.get("replace_future", True)),
                )
                self._send_json(res)
                return

            if path == "/api/study-plan/reschedule":
                data = self._read_json()
                profile = get_profile(conn, uid)
                exams = [row_to_dict(r) for r in conn.execute("SELECT * FROM exams WHERE user_id = ?", (uid,)).fetchall()]
                res = reschedule_missed(conn, uid, profile, exams, horizon_days=int(data.get("horizon_days") or 14))
                self._send_json(res)
                return

            if path == "/api/study-sessions":
                data = self._read_json()
                title = str(data.get("title") or "").strip()
                if not title:
                    raise ValueError("Session title is required.")
                sid = new_id("plan")
                now = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO study_sessions (
                        id, user_id, subject_id, topic_id, plan_date, start_time, title, task_type,
                        duration_minutes, learning_objectives, practice_prompt, rationale, status,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
                    """,
                    (
                        sid,
                        uid,
                        data.get("subject_id") or None,
                        data.get("topic_id") or None,
                        data.get("plan_date") or date.today().isoformat(),
                        data.get("start_time") or "18:00",
                        title,
                        data.get("task_type") or "learn",
                        max(10, min(300, int(data.get("duration_minutes") or 45))),
                        str(data.get("learning_objectives") or ""),
                        str(data.get("practice_prompt") or ""),
                        "Manually added by student.",
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM study_sessions WHERE id = ?", (sid,)).fetchone()
                self._send_json({"session": row_to_dict(row)}, status=201)
                return

            if path == "/api/assignments":
                data = self._read_json()
                title = str(data.get("title") or "").strip()
                due = str(data.get("due_date") or "").strip()
                if not title or not due:
                    raise ValueError("Assignment title and deadline are required.")
                aid = new_id("asg")
                now = utc_now_iso()
                status = data.get("status") if data.get("status") in ("todo", "in_progress", "completed") else "todo"
                conn.execute(
                    """
                    INSERT INTO assignments (
                        id, user_id, subject_id, title, assignment_type, description,
                        due_date, estimated_minutes, priority, status, completed_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        aid,
                        uid,
                        data.get("subject_id") or None,
                        title,
                        data.get("assignment_type") or "homework",
                        str(data.get("description") or "").strip(),
                        due,
                        max(15, min(2400, int(data.get("estimated_minutes") or 90))),
                        data.get("priority") if data.get("priority") in ("low", "medium", "high") else "medium",
                        status,
                        now if status == "completed" else None,
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM assignments WHERE id = ?", (aid,)).fetchone()
                self._send_json({"assignment": row_to_dict(row)}, status=201)
                return

            if path == "/api/exams":
                data = self._read_json()
                title = str(data.get("title") or "").strip()
                exam_date = str(data.get("exam_date") or "").strip()
                if not title or not exam_date:
                    raise ValueError("Exam title and date are required.")
                eid = new_id("exm")
                now = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO exams (
                        id, user_id, subject_id, title, exam_type, exam_date, start_time,
                        syllabus_scope, weightage_percent, weightage_source, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        eid,
                        uid,
                        data.get("subject_id") or None,
                        title,
                        data.get("exam_type") or "endsem",
                        exam_date,
                        str(data.get("start_time") or "").strip(),
                        str(data.get("syllabus_scope") or "").strip(),
                        float(data["weightage_percent"]) if data.get("weightage_percent") not in (None, "") else None,
                        data.get("weightage_source") if data.get("weightage_source") in ("official", "pyq", "estimated") else "estimated",
                        str(data.get("notes") or "").strip(),
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM exams WHERE id = ?", (eid,)).fetchone()
                self._send_json({"exam": row_to_dict(row)}, status=201)
                return

            if path == "/api/results":
                data = self._read_json()
                subj_name = str(data.get("subject_name") or "").strip()
                grade = str(data.get("grade") or "").strip().upper()
                mp = float(data["marks_percent"]) if data.get("marks_percent") not in (None, "") else None
                gp = float(data["grade_points"]) if data.get("grade_points") not in (None, "") else None
                if not subj_name:
                    raise ValueError("Subject name is required.")
                if not grade and mp is not None:
                    profile = get_profile(conn, uid)
                    mapped = resolve_grade_from_percent(mp, profile["grading_scale"])
                    if mapped:
                        grade, gp = mapped
                if not grade:
                    raise ValueError("Grade (or percentage marks) is required.")
                rid = new_id("res")
                sem_num = max(1, int(data.get("semester_number") or 1))
                term = str(data.get("term_label") or f"Semester {sem_num}").strip()
                conn.execute(
                    """
                    INSERT INTO semester_results (
                        id, user_id, term_label, semester_number, subject_name, subject_code,
                        credits, grade, grade_points, marks_percent, is_current, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        uid,
                        term,
                        sem_num,
                        subj_name,
                        str(data.get("subject_code") or "").strip(),
                        max(0.5, float(data.get("credits") or 3.0)),
                        grade,
                        gp,
                        mp,
                        1 if data.get("is_current") else 0,
                        utc_now_iso(),
                    ),
                )
                row = conn.execute("SELECT * FROM semester_results WHERE id = ?", (rid,)).fetchone()
                self._send_json({"result": row_to_dict(row)}, status=201)
                return

            if path == "/api/mentor/ask":
                data = self._read_json()
                question = str(data.get("question") or "").strip()
                if not question:
                    raise ValueError("Please enter a question.")
                profile = get_profile(conn, uid)
                subjects = _load_subjects_enriched(conn, uid)
                topics = _load_topics(conn, uid)
                assignments = [row_to_dict(r) for r in conn.execute("SELECT * FROM assignments WHERE user_id = ?", (uid,)).fetchall()]
                exams = [row_to_dict(r) for r in conn.execute("SELECT * FROM exams WHERE user_id = ? ORDER BY exam_date ASC", (uid,)).fetchall()]
                today_sessions = [
                    row_to_dict(r)
                    for r in conn.execute(
                        "SELECT * FROM study_sessions WHERE user_id = ? AND plan_date = ? ORDER BY start_time ASC",
                        (uid, date.today().isoformat()),
                    ).fetchall()
                ]
                chunks = [
                    row_to_dict(r)
                    for r in conn.execute(
                        """
                        SELECT c.content, c.page_label, c.subject_id, d.filename, d.doc_type
                        FROM document_chunks c
                        JOIN documents d ON d.id = c.document_id
                        WHERE c.user_id = ?
                        LIMIT 250
                        """,
                        (uid,),
                    ).fetchall()
                ]
                results = [row_to_dict(r) for r in conn.execute("SELECT * FROM semester_results WHERE user_id = ?", (uid,)).fetchall()]
                gpa_summary = compute_gpa(results, profile["grading_scale"])

                now = utc_now_iso()
                conn.execute(
                    "INSERT INTO mentor_messages (id, user_id, role, content, citations_json, mode, created_at) VALUES (?, ?, 'user', ?, '[]', 'user', ?)",
                    (new_id("msg"), uid, question, now),
                )
                reply = ask_mentor(question, profile, subjects, topics, assignments, exams, today_sessions, chunks, gpa_summary)
                aid = new_id("msg")
                conn.execute(
                    "INSERT INTO mentor_messages (id, user_id, role, content, citations_json, mode, created_at) VALUES (?, ?, 'assistant', ?, ?, ?, ?)",
                    (aid, uid, reply["answer"], json.dumps(reply["citations"]), reply["mode"], utc_now_iso()),
                )
                self._send_json({"id": aid, "answer": reply["answer"], "citations": reply["citations"], "mode": reply["mode"]})
                return

            if path == "/api/notifications/mark-read":
                data = self._read_json()
                nid = data.get("id")
                if nid:
                    conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?", (nid, uid))
                else:
                    conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (uid,))
                self._send_json({"ok": True})
                return

            if path == "/api/import/backup.json":
                data = self._read_json()
                summary = self._import_backup(conn, uid, data)
                self._send_json({"ok": True, **summary})
                return

            if path == "/api/attendance/baseline":
                data = self._read_json()
                sid = str(data.get("subject_id") or "").strip()
                if not sid or not conn.execute("SELECT id FROM subjects WHERE id = ? AND user_id = ?", (sid, uid)).fetchone():
                    raise ValueError("Valid subject is required.")
                stype = str(data.get("session_type") or "all").strip().lower()
                if stype not in ("all", "lecture", "tutorial", "practical"):
                    stype = "all"
                att_off = max(0, int(data.get("attended_offset") or 0))
                cond_off = max(att_off, int(data.get("conducted_offset") or 0))
                rem = int(data["remaining_classes"]) if data.get("remaining_classes") not in (None, "") else None
                min_o = float(data["min_pct_override"]) if data.get("min_pct_override") not in (None, "") else None
                pref_o = float(data["pref_pct_override"]) if data.get("pref_pct_override") not in (None, "") else None
                now = utc_now_iso()
                existing = conn.execute(
                    "SELECT id FROM attendance_baselines WHERE user_id = ? AND subject_id = ? AND session_type = ?",
                    (uid, sid, stype),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE attendance_baselines
                        SET attended_offset = ?, conducted_offset = ?, remaining_classes = ?,
                            min_pct_override = ?, pref_pct_override = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (att_off, cond_off, rem, min_o, pref_o, now, existing["id"], uid),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO attendance_baselines (
                            id, user_id, subject_id, session_type, attended_offset, conducted_offset,
                            remaining_classes, min_pct_override, pref_pct_override, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (new_id("atb"), uid, sid, stype, att_off, cond_off, rem, min_o, pref_o, now),
                    )
                self._send_json({"ok": True})
                return

            if path == "/api/attendance/records":
                data = self._read_json()
                sid = str(data.get("subject_id") or "").strip()
                if not sid or not conn.execute("SELECT id FROM subjects WHERE id = ? AND user_id = ?", (sid, uid)).fetchone():
                    raise ValueError("Valid subject is required.")
                status = str(data.get("status") or "present").strip().lower()
                if status not in ("present", "absent", "cancelled"):
                    raise ValueError("Status must be present, absent, or cancelled.")
                stype = str(data.get("session_type") or "lecture").strip().lower()
                if stype not in ("lecture", "tutorial", "practical"):
                    stype = "lecture"
                rid = new_id("atr")
                sdate = str(data.get("session_date") or date.today().isoformat()).strip()
                stime = str(data.get("start_time") or "").strip()
                conn.execute(
                    """
                    INSERT INTO attendance_records (id, user_id, subject_id, session_date, start_time, session_type, status, notes, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (rid, uid, sid, sdate, stime, stype, status, str(data.get("notes") or "").strip(), utc_now_iso()),
                )
                row = conn.execute("SELECT * FROM attendance_records WHERE id = ?", (rid,)).fetchone()
                self._send_json({"record": row_to_dict(row)}, status=201)
                return

            if path == "/api/attendance/simulate":
                data = self._read_json()
                profile = get_profile(conn, uid)
                sid = str(data.get("subject_id") or "").strip()
                attend_next = int(data.get("attend_next") or 0)
                miss_next = int(data.get("miss_next") or 0)
                min_pct = float(data.get("min_pct") or profile.get("min_attendance_pct") or 75.0)
                pref_pct = float(data.get("pref_pct") or profile.get("preferred_attendance_pct") or 80.0)
                rounding = str(profile.get("attendance_rounding") or "exact")
                if sid:
                    subjects = _load_subjects_enriched(conn, uid)
                    records = [row_to_dict(r) for r in conn.execute("SELECT * FROM attendance_records WHERE user_id = ? AND subject_id = ?", (uid, sid)).fetchall()]
                    baselines = [row_to_dict(r) for r in conn.execute("SELECT * FROM attendance_baselines WHERE user_id = ? AND subject_id = ?", (uid, sid)).fetchall()]
                    sub = next((s for s in subjects if s["id"] == sid), None)
                    if not sub:
                        raise ValueError("Subject not found.")
                    summary = build_attendance_summary([sub], records, baselines, profile)
                    s_stat = summary["subjects"][0]
                    att, cond = s_stat["attended"], s_stat["conducted"]
                    min_pct, pref_pct = s_stat["min_pct"], s_stat["pref_pct"]
                else:
                    att = max(0, int(data.get("attended") or 0))
                    cond = max(att, int(data.get("conducted") or 0))
                proj = project_attendance(att, cond, attend_next, miss_next, min_pct, pref_pct, rounding)
                self._send_json({"projection": proj, "base": {"attended": att, "conducted": cond, "min_pct": min_pct, "pref_pct": pref_pct}})
                return

        self._send_json({"error": "Endpoint not found."}, status=404)

    # ---------- PUT ROUTES ----------
    def _route_put(self, path: str) -> None:
        with db_session() as conn:
            user = self._require_user(conn)
            if not user:
                return
            uid = user["id"]
            data = self._read_json()

            if path == "/api/profile":
                self._update_profile(conn, uid, data)
                self._send_json({"profile": get_profile(conn, uid)})
                return

            m = re.match(r"^/api/subjects/([^/]+)$", path)
            if m:
                sid = m.group(1)
                if not conn.execute("SELECT id FROM subjects WHERE id = ? AND user_id = ?", (sid, uid)).fetchone():
                    self._send_json({"error": "Subject not found."}, status=404)
                    return
                fields = []
                vals: list[Any] = []
                for key in ("name", "code", "credits", "difficulty", "color", "instructor", "target_grade", "notes"):
                    if key in data:
                        val = data[key]
                        if key == "difficulty":
                            val = max(1, min(5, int(val)))
                        elif key == "credits":
                            val = max(0.5, float(val))
                        fields.append(f"{key} = ?")
                        vals.append(val)
                if fields:
                    fields.append("updated_at = ?")
                    vals.extend([utc_now_iso(), sid, uid])
                    conn.execute(f"UPDATE subjects SET {', '.join(fields)} WHERE id = ? AND user_id = ?", tuple(vals))
                self._send_json({"subject": row_to_dict(conn.execute("SELECT * FROM subjects WHERE id = ?", (sid,)).fetchone())})
                return

            m = re.match(r"^/api/modules/([^/]+)$", path)
            if m:
                mid = m.group(1)
                if not conn.execute("SELECT id FROM modules WHERE id = ? AND user_id = ?", (mid, uid)).fetchone():
                    self._send_json({"error": "Module not found."}, status=404)
                    return
                fields, vals = [], []
                for key in ("title", "description", "module_number", "order_index"):
                    if key in data:
                        fields.append(f"{key} = ?")
                        vals.append(data[key])
                if fields:
                    vals.extend([mid, uid])
                    conn.execute(f"UPDATE modules SET {', '.join(fields)} WHERE id = ? AND user_id = ?", tuple(vals))
                self._send_json({"module": row_to_dict(conn.execute("SELECT * FROM modules WHERE id = ?", (mid,)).fetchone())})
                return

            m = re.match(r"^/api/topics/([^/]+)$", path)
            if m:
                tid = m.group(1)
                existing = conn.execute("SELECT * FROM topics WHERE id = ? AND user_id = ?", (tid, uid)).fetchone()
                if not existing:
                    self._send_json({"error": "Topic not found."}, status=404)
                    return
                fields, vals = [], []
                allowed = ("title", "topic_type", "status", "confidence", "difficulty", "estimated_minutes", "weightage_source", "weightage_score", "prerequisite_topic_id", "practice_total", "practice_done", "notes", "verified")
                for key in allowed:
                    if key in data:
                        val = data[key]
                        if key in ("confidence", "difficulty"):
                            val = max(1, min(5, int(val)))
                        elif key == "estimated_minutes":
                            val = max(15, min(240, int(val)))
                        elif key == "verified":
                            val = 1 if val else 0
                        elif key == "status" and val not in ("not_started", "learning", "completed", "needs_revision", "confident"):
                            raise ValueError("Invalid topic status.")
                        elif key == "prerequisite_topic_id" and (not val or val == tid):
                            val = None
                        fields.append(f"{key} = ?")
                        vals.append(val)
                if "subtopics" in data:
                    subs = data["subtopics"]
                    if isinstance(subs, str):
                        subs = [s.strip() for s in subs.split(",") if s.strip()]
                    fields.append("subtopics_json = ?")
                    vals.append(json.dumps(subs))
                if data.get("status") in ("completed", "confident", "learning"):
                    fields.append("last_studied_at = ?")
                    vals.append(utc_now_iso())
                if fields:
                    fields.append("updated_at = ?")
                    vals.extend([utc_now_iso(), tid, uid])
                    conn.execute(f"UPDATE topics SET {', '.join(fields)} WHERE id = ? AND user_id = ?", tuple(vals))
                updated = next((t for t in _load_topics(conn, uid, existing["subject_id"]) if t["id"] == tid), None)
                self._send_json({"topic": updated})
                return

            m = re.match(r"^/api/study-sessions/([^/]+)$", path)
            if m:
                ssid = m.group(1)
                existing = conn.execute("SELECT * FROM study_sessions WHERE id = ? AND user_id = ?", (ssid, uid)).fetchone()
                if not existing:
                    self._send_json({"error": "Study session not found."}, status=404)
                    return
                fields, vals = [], []
                for key in ("plan_date", "start_time", "title", "duration_minutes", "actual_minutes", "status", "learning_objectives", "practice_prompt"):
                    if key in data:
                        val = data[key]
                        if key == "status" and val not in ("planned", "completed", "missed"):
                            raise ValueError("Invalid session status.")
                        fields.append(f"{key} = ?")
                        vals.append(val)
                now = utc_now_iso()
                if data.get("status") == "completed":
                    fields.append("completed_at = ?")
                    vals.append(now)
                    # Reflect completion on linked syllabus topic
                    if existing["topic_id"] and existing["task_type"] == "learn":
                        conn.execute(
                            "UPDATE topics SET status = CASE WHEN status IN ('not_started','learning') THEN 'completed' ELSE status END, last_studied_at = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                            (now, now, existing["topic_id"], uid),
                        )
                    elif existing["topic_id"] and existing["task_type"] in ("revision", "mock"):
                        conn.execute(
                            "UPDATE topics SET confidence = MIN(5, confidence + 1), status = CASE WHEN status = 'needs_revision' THEN 'completed' ELSE status END, last_studied_at = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                            (now, now, existing["topic_id"], uid),
                        )
                elif data.get("status") == "planned":
                    fields.append("completed_at = NULL")
                if fields:
                    fields.append("updated_at = ?")
                    vals.extend([now, ssid, uid])
                    conn.execute(f"UPDATE study_sessions SET {', '.join(fields)} WHERE id = ? AND user_id = ?", tuple(vals))
                row = conn.execute("SELECT * FROM study_sessions WHERE id = ?", (ssid,)).fetchone()
                self._send_json({"session": row_to_dict(row)})
                return

            m = re.match(r"^/api/assignments/([^/]+)$", path)
            if m:
                aid = m.group(1)
                if not conn.execute("SELECT id FROM assignments WHERE id = ? AND user_id = ?", (aid, uid)).fetchone():
                    self._send_json({"error": "Assignment not found."}, status=404)
                    return
                fields, vals = [], []
                for key in ("subject_id", "title", "assignment_type", "description", "due_date", "estimated_minutes", "priority", "status"):
                    if key in data:
                        val = data[key]
                        if key == "subject_id" and not val:
                            val = None
                        fields.append(f"{key} = ?")
                        vals.append(val)
                now = utc_now_iso()
                if data.get("status") == "completed":
                    fields.append("completed_at = ?")
                    vals.append(now)
                elif "status" in data:
                    fields.append("completed_at = NULL")
                if fields:
                    fields.append("updated_at = ?")
                    vals.extend([now, aid, uid])
                    conn.execute(f"UPDATE assignments SET {', '.join(fields)} WHERE id = ? AND user_id = ?", tuple(vals))
                self._send_json({"assignment": row_to_dict(conn.execute("SELECT * FROM assignments WHERE id = ?", (aid,)).fetchone())})
                return

            m = re.match(r"^/api/exams/([^/]+)$", path)
            if m:
                eid = m.group(1)
                if not conn.execute("SELECT id FROM exams WHERE id = ? AND user_id = ?", (eid, uid)).fetchone():
                    self._send_json({"error": "Exam not found."}, status=404)
                    return
                fields, vals = [], []
                for key in ("subject_id", "title", "exam_type", "exam_date", "start_time", "syllabus_scope", "weightage_percent", "weightage_source", "notes"):
                    if key in data:
                        val = data[key]
                        if key == "subject_id" and not val:
                            val = None
                        elif key == "weightage_percent" and val == "":
                            val = None
                        fields.append(f"{key} = ?")
                        vals.append(val)
                if fields:
                    fields.append("updated_at = ?")
                    vals.extend([utc_now_iso(), eid, uid])
                    conn.execute(f"UPDATE exams SET {', '.join(fields)} WHERE id = ? AND user_id = ?", tuple(vals))
                self._send_json({"exam": row_to_dict(conn.execute("SELECT * FROM exams WHERE id = ?", (eid,)).fetchone())})
                return

            m = re.match(r"^/api/results/([^/]+)$", path)
            if m:
                rid = m.group(1)
                if not conn.execute("SELECT id FROM semester_results WHERE id = ? AND user_id = ?", (rid, uid)).fetchone():
                    self._send_json({"error": "Result not found."}, status=404)
                    return
                fields, vals = [], []
                for key in ("term_label", "semester_number", "subject_name", "subject_code", "credits", "grade", "grade_points", "marks_percent", "is_current"):
                    if key in data:
                        val = data[key]
                        if key == "grade":
                            val = str(val).strip().upper()
                        elif key == "is_current":
                            val = 1 if val else 0
                        fields.append(f"{key} = ?")
                        vals.append(val)
                if fields:
                    vals.extend([rid, uid])
                    conn.execute(f"UPDATE semester_results SET {', '.join(fields)} WHERE id = ? AND user_id = ?", tuple(vals))
                self._send_json({"result": row_to_dict(conn.execute("SELECT * FROM semester_results WHERE id = ?", (rid,)).fetchone())})
                return

        self._send_json({"error": "Endpoint not found."}, status=404)

    # ---------- DELETE ROUTES ----------
    def _route_delete(self, path: str) -> None:
        with db_session() as conn:
            user = self._require_user(conn)
            if not user:
                return
            uid = user["id"]

            if path == "/api/mentor/messages":
                conn.execute("DELETE FROM mentor_messages WHERE user_id = ?", (uid,))
                self._send_json({"ok": True})
                return

            table_map = [
                (r"^/api/subjects/([^/]+)$", "subjects"),
                (r"^/api/modules/([^/]+)$", "modules"),
                (r"^/api/topics/([^/]+)$", "topics"),
                (r"^/api/study-sessions/([^/]+)$", "study_sessions"),
                (r"^/api/assignments/([^/]+)$", "assignments"),
                (r"^/api/exams/([^/]+)$", "exams"),
                (r"^/api/results/([^/]+)$", "semester_results"),
                (r"^/api/attendance/records/([^/]+)$", "attendance_records"),
            ]
            for pattern, table in table_map:
                m = re.match(pattern, path)
                if m:
                    rid = m.group(1)
                    cur = conn.execute(f"DELETE FROM {table} WHERE id = ? AND user_id = ?", (rid, uid))
                    if cur.rowcount == 0:
                        self._send_json({"error": "Item not found."}, status=404)
                        return
                    self._send_json({"ok": True})
                    return

            m = re.match(r"^/api/documents/([^/]+)$", path)
            if m:
                did = m.group(1)
                doc = conn.execute("SELECT stored_name FROM documents WHERE id = ? AND user_id = ?", (did, uid)).fetchone()
                if not doc:
                    self._send_json({"error": "Document not found."}, status=404)
                    return
                fpath = (db.UPLOADS_DIR / uid / doc["stored_name"]).resolve()
                try:
                    fpath.relative_to((db.UPLOADS_DIR / uid).resolve())
                    if fpath.exists():
                        fpath.unlink()
                except Exception:
                    pass
                conn.execute("DELETE FROM documents WHERE id = ? AND user_id = ?", (did, uid))
                self._send_json({"ok": True})
                return

        self._send_json({"error": "Endpoint not found."}, status=404)

    # ---------- Helpers ----------
    def _update_profile(self, conn: Any, uid: str, data: dict[str, Any]) -> None:
        current = get_profile(conn, uid)
        fields, vals = [], []
        scalar_keys = (
            "college_name",
            "degree",
            "branch",
            "year",
            "semester",
            "target_sgpa",
            "target_cgpa",
            "previous_sgpa",
            "previous_cgpa",
            "daily_study_hours",
            "weekend_study_hours",
            "preferred_timing",
            "reminder_lead_hours",
            "theme",
            "min_attendance_pct",
            "preferred_attendance_pct",
            "attendance_rounding",
        )
        for k in scalar_keys:
            if k in data:
                v = data[k]
                if k in ("previous_sgpa", "previous_cgpa") and v in ("", None):
                    v = None
                elif k in ("daily_study_hours", "weekend_study_hours"):
                    v = max(0.5, min(14.0, float(v)))
                elif k in ("year", "semester"):
                    v = max(1, min(12, int(v)))
                elif k == "theme" and v not in ("light", "dark"):
                    v = "light"
                fields.append(f"{k} = ?")
                vals.append(v)

        if "weekly_timetable" in data and isinstance(data["weekly_timetable"], dict):
            fields.append("weekly_timetable_json = ?")
            vals.append(json.dumps(data["weekly_timetable"]))
        if "grading_scale" in data and isinstance(data["grading_scale"], dict):
            fields.append("grading_scale_json = ?")
            vals.append(json.dumps(data["grading_scale"]))
        elif "grading_preset" in data and data["grading_preset"] in GRADING_PRESETS:
            preset = GRADING_PRESETS[data["grading_preset"]]
            fields.append("grading_scale_json = ?")
            vals.append(json.dumps(preset))
            if "target_sgpa" not in data and float(current.get("target_sgpa") or 0) > preset["max_points"]:
                fields.append("target_sgpa = ?")
                vals.append(preset["default_target_sgpa"])
                fields.append("target_cgpa = ?")
                vals.append(preset["default_target_cgpa"])
        if "reminders_enabled" in data:
            fields.append("reminders_enabled = ?")
            vals.append(1 if data["reminders_enabled"] else 0)
        if "onboarding_completed" in data:
            fields.append("onboarding_completed = ?")
            vals.append(1 if data["onboarding_completed"] else 0)
        if fields:
            fields.append("updated_at = ?")
            vals.extend([utc_now_iso(), uid])
            conn.execute(f"UPDATE profiles SET {', '.join(fields)} WHERE user_id = ?", tuple(vals))

    def _handle_upload(self, conn: Any, uid: str) -> None:
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype.lower():
            raise ValueError("Expected multipart/form-data upload.")
        body = self._read_body(MAX_UPLOAD_BYTES)
        fields, files = _parse_multipart(ctype, body)
        if not files:
            raise ValueError("No file provided in upload.")

        f = files[0]
        raw_data: bytes = f["data"]
        if not raw_data:
            raise ValueError("Uploaded file is empty.")
        if len(raw_data) > MAX_UPLOAD_BYTES:
            raise ValueError("Uploaded file exceeds 25 MB limit.")

        orig_name = Path(f["filename"] or "document.txt").name
        doc_type = (fields.get("doc_type") or "syllabus").strip()
        subject_id = (fields.get("subject_id") or "").strip() or None
        subject_name = "General"
        if subject_id:
            s_row = conn.execute("SELECT name FROM subjects WHERE id = ? AND user_id = ?", (subject_id, uid)).fetchone()
            if not s_row:
                raise ValueError("Selected subject not found.")
            subject_name = s_row["name"]

        # Save file strictly inside user-isolated uploads directory
        user_dir = db.UPLOADS_DIR / uid
        user_dir.mkdir(parents=True, exist_ok=True)
        doc_id = new_id("doc")
        stored_name = f"{doc_id}_{_safe_filename(orig_name)}"
        target = user_dir / stored_name
        target.write_bytes(raw_data)

        # Extract text natively + per-page warnings
        ext_res = extract_document(target, orig_name)
        text = ext_res.get("text", "")
        warnings = list(ext_res.get("warnings") or [])
        method = ext_res.get("method", "native")
        status = ext_res.get("status", "partial")

        # Optional Gemini multimodal OCR fallback if native extraction returned empty text
        if not text.strip() and get_ai_status()["provider"] == "gemini":
            mime = f["content_type"] or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
            if mime == "application/pdf" or mime.startswith("image/"):
                ocr_txt = ocr_file_with_gemini(target, mime)
                if ocr_txt:
                    text = ocr_txt
                    method = "gemini_ocr"
                    status = "partial"
                    warnings.append("Text extracted via Gemini multimodal OCR — please verify formulas and topic titles.")

        # Structure syllabus using AI if configured, otherwise deterministic heuristic parser
        ai_struct = extract_syllabus_with_ai(text, subject_name, doc_type) if text.strip() else None
        if ai_struct and ai_struct.get("modules"):
            modules_extracted = ai_struct["modules"]
            warnings.extend(ai_struct.get("warnings") or [])
            method = f"{method}+{ai_struct.get('method', 'ai')}"
        else:
            heur = parse_syllabus_heuristic(text, doc_type)
            modules_extracted = heur["modules"]
            warnings.extend(heur.get("warnings") or [])

        # If PYQ document uploaded for a subject, cross-check existing syllabus topics for evidence
        pyq_hits: list[dict[str, Any]] = []
        if doc_type == "pyq" and subject_id and text.strip():
            existing_topics = _load_topics(conn, uid, subject_id)
            pyq_hits = analyze_pyq_against_topics(text, existing_topics)
            now = utc_now_iso()
            for hit in pyq_hits:
                conn.execute(
                    "UPDATE topics SET weightage_source = 'pyq', weightage_score = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (hit["weightage_score"], now, hit["topic_id"], uid),
                )

        detected_subject = detect_subject_meta(text, orig_name)
        metadata = {
            "extracted_modules_count": len(modules_extracted),
            "extracted_topics_count": sum(len(m.get("topics") or []) for m in modules_extracted),
            "pyq_hits": pyq_hits,
            "preview_modules": modules_extracted,
            "detected_subject": detected_subject,
        }
        conn.execute(
            """
            INSERT INTO documents (
                id, user_id, subject_id, filename, stored_name, mime_type, doc_type,
                file_size, extraction_status, extraction_method, page_count,
                extracted_text, warnings_json, metadata_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                uid,
                subject_id,
                orig_name,
                stored_name,
                f["content_type"] or "application/octet-stream",
                doc_type,
                len(raw_data),
                status,
                method,
                int(ext_res.get("page_count") or 0),
                text[:100_000],
                json.dumps(warnings),
                json.dumps(metadata),
                utc_now_iso(),
            ),
        )

        # Save searchable chunks for grounded AI Academic Mentor
        for idx, ch in enumerate(chunk_text(text)):
            conn.execute(
                "INSERT INTO document_chunks (id, user_id, document_id, subject_id, chunk_index, page_label, content) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (new_id("chk"), uid, doc_id, subject_id, idx, ch["page_label"], ch["content"]),
            )

        self._send_json(
            {
                "document": {
                    "id": doc_id,
                    "subject_id": subject_id,
                    "filename": orig_name,
                    "doc_type": doc_type,
                    "file_size": len(raw_data),
                    "extraction_status": status,
                    "extraction_method": method,
                    "page_count": int(ext_res.get("page_count") or 0),
                    "warnings": warnings,
                    "extracted_text_preview": text[:2000],
                    "pyq_hits": pyq_hits,
                    "extracted_modules": modules_extracted,
                    "detected_subject": detected_subject,
                }
            },
            status=201,
        )

    def _build_analytics(self, conn: Any, uid: str) -> dict[str, Any]:
        today = date.today()
        profile = get_profile(conn, uid)
        subjects = _load_subjects_enriched(conn, uid)
        topics = _load_topics(conn, uid)
        assignments = [row_to_dict(r) for r in conn.execute("SELECT * FROM assignments WHERE user_id = ?", (uid,)).fetchall()]
        exams = [row_to_dict(r) for r in conn.execute("SELECT * FROM exams WHERE user_id = ? ORDER BY exam_date ASC", (uid,)).fetchall()]
        results = [row_to_dict(r) for r in conn.execute("SELECT * FROM semester_results WHERE user_id = ?", (uid,)).fetchall()]
        gpa = compute_gpa(results, profile["grading_scale"])

        # Weekly study consistency (last 7 days)
        week_start = today - timedelta(days=6)
        week_rows = conn.execute(
            "SELECT plan_date, status, duration_minutes FROM study_sessions WHERE user_id = ? AND plan_date >= ? AND plan_date <= ?",
            (uid, week_start.isoformat(), today.isoformat()),
        ).fetchall()
        daily_stats = []
        total_planned_week = 0
        total_done_week = 0
        streak = 0
        for i in range(6, -1, -1):
            d = today - timedelta(days=i)
            iso = d.isoformat()
            day_rows = [r for r in week_rows if r["plan_date"] == iso]
            planned_m = sum(int(r["duration_minutes"] or 0) for r in day_rows)
            done_m = sum(int(r["duration_minutes"] or 0) for r in day_rows if r["status"] == "completed")
            total_planned_week += planned_m
            total_done_week += done_m
            daily_stats.append(
                {
                    "date": iso,
                    "label": d.strftime("%a"),
                    "planned_minutes": planned_m,
                    "completed_minutes": done_m,
                    "completion_rate": round((done_m / planned_m) * 100) if planned_m > 0 else 0,
                }
            )
        for ds in reversed(daily_stats):
            if ds["completed_minutes"] > 0:
                streak += 1
            else:
                break

        # Today metrics
        today_rows = [r for r in week_rows if r["plan_date"] == today.isoformat()]
        today_planned = sum(int(r["duration_minutes"] or 0) for r in today_rows)
        today_done = sum(int(r["duration_minutes"] or 0) for r in today_rows if r["status"] == "completed")

        # Syllabus & revision coverage
        total_topics = len(topics)
        completed_topics = sum(1 for t in topics if t["status"] in ("completed", "confident"))
        confident_topics = sum(1 for t in topics if t["status"] == "confident")
        needs_rev_topics = sum(1 for t in topics if t["status"] == "needs_revision")
        syllabus_pct = round((completed_topics / total_topics) * 100) if total_topics else 0
        revision_coverage = round((confident_topics / max(1, completed_topics)) * 100) if completed_topics else 0

        # Assignments
        open_a = [a for a in assignments if a["status"] != "completed"]
        done_a = [a for a in assignments if a["status"] == "completed"]
        overdue_a = [a for a in open_a if a["due_date"] < today.isoformat()]

        # Missed sessions
        missed_sessions = conn.execute(
            "SELECT COUNT(*) AS c FROM study_sessions WHERE user_id = ? AND (status = 'missed' OR (status = 'planned' AND plan_date < ?))",
            (uid, today.isoformat()),
        ).fetchone()["c"]

        # Weak subjects (low progress or low confidence)
        weak_subjects = sorted(
            [s for s in subjects if s["topic_count"] > 0],
            key=lambda s: (s["avg_confidence"], s["progress_percent"]),
        )[:3]

        # Upcoming exams
        upcoming_exams = []
        for e in exams:
            if e["exam_date"] >= today.isoformat():
                d_left = (date.fromisoformat(e["exam_date"]) - today).days
                upcoming_exams.append({**e, "days_remaining": d_left})

        # "Am I academically on track?" readiness verdict
        weekly_rate = round((total_done_week / total_planned_week) * 100) if total_planned_week > 0 else 0
        if not subjects:
            verdict = {"status": "getting_started", "label": "Getting Started", "message": "Add your subjects and upload a syllabus to activate personalized tracking."}
        else:
            score = 0
            score += 40 * (syllabus_pct / 100)
            score += 30 * (weekly_rate / 100 if total_planned_week > 0 else 0.5)
            score += 20 * (1.0 - min(1.0, len(overdue_a) * 0.35))
            score += 10 * (1.0 - min(1.0, missed_sessions * 0.15))
            readiness = round(min(100, max(0, score)))
            if readiness >= 75 and not overdue_a:
                verdict = {"status": "on_track", "label": "On Track", "score": readiness, "message": "Consistent progress across syllabus, study sessions, and deadlines."}
            elif readiness >= 50:
                verdict = {"status": "needs_focus", "label": "Needs Focus", "score": readiness, "message": "You are progressing, but watch missed sessions or low-confidence topics before exams."}
            else:
                verdict = {"status": "at_risk", "label": "Behind Schedule", "score": readiness, "message": "Rebalance your schedule today — prioritize urgent deadlines and high-weight unfinished topics."}

        return {
            "verdict": verdict,
            "today": {"planned_minutes": today_planned, "completed_minutes": today_done, "session_count": len(today_rows)},
            "weekly": {"daily": daily_stats, "planned_minutes": total_planned_week, "completed_minutes": total_done_week, "completion_rate": weekly_rate, "streak_days": streak},
            "syllabus": {"total_topics": total_topics, "completed_topics": completed_topics, "confident_topics": confident_topics, "needs_revision": needs_rev_topics, "percent": syllabus_pct, "revision_coverage": revision_coverage},
            "assignments": {"total": len(assignments), "completed": len(done_a), "open": len(open_a), "overdue": len(overdue_a)},
            "missed_sessions": missed_sessions,
            "subjects": subjects,
            "weak_subjects": weak_subjects,
            "upcoming_exams": upcoming_exams[:6],
            "gpa": gpa,
            "target_sgpa": profile["target_sgpa"],
            "target_cgpa": profile["target_cgpa"],
        }

    def _export_backup(self, conn: Any, uid: str) -> dict[str, Any]:
        return {
            "exported_at": utc_now_iso(),
            "app": "Campus OS",
            "version": 1,
            "profile": get_profile(conn, uid),
            "subjects": [row_to_dict(r) for r in conn.execute("SELECT * FROM subjects WHERE user_id = ?", (uid,)).fetchall()],
            "modules": [row_to_dict(r) for r in conn.execute("SELECT * FROM modules WHERE user_id = ?", (uid,)).fetchall()],
            "topics": [row_to_dict(r) for r in conn.execute("SELECT * FROM topics WHERE user_id = ?", (uid,)).fetchall()],
            "assignments": [row_to_dict(r) for r in conn.execute("SELECT * FROM assignments WHERE user_id = ?", (uid,)).fetchall()],
            "exams": [row_to_dict(r) for r in conn.execute("SELECT * FROM exams WHERE user_id = ?", (uid,)).fetchall()],
            "semester_results": [row_to_dict(r) for r in conn.execute("SELECT * FROM semester_results WHERE user_id = ?", (uid,)).fetchall()],
            "study_sessions": [row_to_dict(r) for r in conn.execute("SELECT * FROM study_sessions WHERE user_id = ?", (uid,)).fetchall()],
        }

    def _import_backup(self, conn: Any, uid: str, data: dict[str, Any]) -> dict[str, int]:
        if isinstance(data.get("profile"), dict):
            self._update_profile(conn, uid, data["profile"])
        id_map: dict[str, str] = {}
        now = utc_now_iso()
        counts = {"subjects": 0, "modules": 0, "topics": 0, "assignments": 0, "exams": 0, "results": 0}

        for s in data.get("subjects") or []:
            old_id = s.get("id")
            nid = new_id("sub")
            if old_id:
                id_map[old_id] = nid
            conn.execute(
                "INSERT INTO subjects (id, user_id, name, code, credits, difficulty, color, instructor, target_grade, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (nid, uid, s.get("name", "Subject"), s.get("code", ""), float(s.get("credits") or 3), int(s.get("difficulty") or 3), s.get("color") or "#4f46e5", s.get("instructor", ""), s.get("target_grade", ""), s.get("notes", ""), now, now),
            )
            counts["subjects"] += 1

        for mod in data.get("modules") or []:
            sid = id_map.get(mod.get("subject_id", ""))
            if not sid:
                continue
            nid = new_id("mod")
            if mod.get("id"):
                id_map[mod["id"]] = nid
            conn.execute(
                "INSERT INTO modules (id, user_id, subject_id, title, module_number, description, order_index, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (nid, uid, sid, mod.get("title", "Module"), int(mod.get("module_number") or 1), mod.get("description", ""), int(mod.get("order_index") or 0), now),
            )
            counts["modules"] += 1

        for t in data.get("topics") or []:
            sid = id_map.get(t.get("subject_id", ""))
            mid = id_map.get(t.get("module_id", ""))
            if not sid or not mid:
                continue
            nid = new_id("top")
            conn.execute(
                """
                INSERT INTO topics (
                    id, user_id, subject_id, module_id, title, subtopics_json, topic_type,
                    status, confidence, difficulty, estimated_minutes, weightage_source,
                    weightage_score, practice_total, practice_done, notes, verified,
                    order_index, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    nid, uid, sid, mid, t.get("title", "Topic"), t.get("subtopics_json") or json.dumps(t.get("subtopics") or []),
                    t.get("topic_type", "concept"), t.get("status", "not_started"), int(t.get("confidence") or 2),
                    int(t.get("difficulty") or 3), int(t.get("estimated_minutes") or 45), t.get("weightage_source", "estimated"),
                    float(t.get("weightage_score") or 1.0), int(t.get("practice_total") or 5), int(t.get("practice_done") or 0),
                    t.get("notes", ""), 1 if t.get("verified", 1) else 0, int(t.get("order_index") or 0), now, now,
                ),
            )
            counts["topics"] += 1

        for a in data.get("assignments") or []:
            sid = id_map.get(a.get("subject_id", "")) if a.get("subject_id") else None
            conn.execute(
                "INSERT INTO assignments (id, user_id, subject_id, title, assignment_type, description, due_date, estimated_minutes, priority, status, completed_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id("asg"), uid, sid, a.get("title", "Assignment"), a.get("assignment_type", "homework"), a.get("description", ""), a.get("due_date", date.today().isoformat()), int(a.get("estimated_minutes") or 90), a.get("priority", "medium"), a.get("status", "todo"), a.get("completed_at"), now, now),
            )
            counts["assignments"] += 1

        for e in data.get("exams") or []:
            sid = id_map.get(e.get("subject_id", "")) if e.get("subject_id") else None
            conn.execute(
                "INSERT INTO exams (id, user_id, subject_id, title, exam_type, exam_date, start_time, syllabus_scope, weightage_percent, weightage_source, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id("exm"), uid, sid, e.get("title", "Exam"), e.get("exam_type", "endsem"), e.get("exam_date", date.today().isoformat()), e.get("start_time", ""), e.get("syllabus_scope", ""), e.get("weightage_percent"), e.get("weightage_source", "estimated"), e.get("notes", ""), now, now),
            )
            counts["exams"] += 1

        for r in data.get("semester_results") or []:
            conn.execute(
                "INSERT INTO semester_results (id, user_id, term_label, semester_number, subject_name, subject_code, credits, grade, grade_points, marks_percent, is_current, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id("res"), uid, r.get("term_label", "Semester 1"), int(r.get("semester_number") or 1), r.get("subject_name", "Course"), r.get("subject_code", ""), float(r.get("credits") or 3), r.get("grade", "A"), r.get("grade_points"), r.get("marks_percent"), 1 if r.get("is_current") else 0, now),
            )
            counts["results"] += 1

        return counts


def create_server(host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    ensure_dirs()
    init_db()
    bind_host = host or os.environ.get("CAMPUS_OS_HOST", "127.0.0.1")
    bind_port = int(port if port is not None else os.environ.get("CAMPUS_OS_PORT", "8000"))
    return ThreadingHTTPServer((bind_host, bind_port), CampusHandler)


if __name__ == "__main__":
    import webbrowser

    srv = create_server()
    host, port = srv.server_address
    url = f"http://{host}:{port}"
    ai = get_ai_status()
    print(f"Campus OS running at {url}", flush=True)
    print(f"AI engine: {ai['label']}", flush=True)
    print("Keep this window open while using Campus OS. (Press Ctrl+C to stop.)", flush=True)
    if "--no-browser" not in sys.argv and os.environ.get("CAMPUS_OS_NO_BROWSER") != "1":
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Campus OS...", flush=True)
        srv.server_close()
