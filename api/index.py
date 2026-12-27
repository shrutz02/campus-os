"""Campus OS — Vercel Python Serverless Function backed 100% by Supabase.

All user data (Auth, Postgres tables with RLS, private Storage bucket for PDFs/PPTX/DOCX/notes)
lives in Supabase cloud — nothing is stored on the student's PC.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

# Ensure sibling modules resolve inside Vercel function bundle
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ai_provider import (
    analyze_pyq_against_topics,
    ask_mentor,
    extract_syllabus_from_file_with_gemini,
    extract_syllabus_with_ai,
    get_ai_status,
    ocr_file_with_gemini,
)
from attendance import build_attendance_summary, project_attendance
from db import (
    DEFAULT_GRADING_PRESET,
    DEFAULT_TIMETABLE,
    GRADING_PRESETS,
    SUBJECT_COLORS,
    compute_gpa,
    new_id,
    resolve_grade_from_percent,
    utc_now_iso,
)
from extractor import chunk_text, detect_subject_meta, extract_document, parse_syllabus_heuristic
from scheduler_cloud import generate_study_plan_cloud, reschedule_missed_cloud
from supabase_client import SupabaseClient, SupabaseError

ACCESS_COOKIE = "campus_os_access"
REFRESH_COOKIE = "campus_os_refresh"
MAX_CLOUD_UPLOAD_BYTES = 4 * 1024 * 1024  # 4 MB safe under Vercel Hobby 4.5 MB request body cap
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_filename(name: str) -> str:
    base = Path(name or "upload").name
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned[:100] if cleaned else "document.bin"


def _parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], list[dict[str, Any]]]:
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
        cd_match = re.search(r"Content-Disposition:[^\r\n]*", header_text, re.I)
        if not cd_match:
            continue
        cd = cd_match.group(0)
        name_m = re.search(r'name="([^"]+)"', cd)
        if not name_m:
            continue
        field_name = name_m.group(1)
        fn_m = re.search(r'filename="([^"]*)"', cd)
        if fn_m is not None:
            ct_m = re.search(r"Content-Type:\s*([^\r\n]+)", header_text, re.I)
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


def _is_https(headers: Any) -> bool:
    proto = (headers.get("X-Forwarded-Proto") or headers.get("x-forwarded-proto") or "").lower()
    return proto == "https" or bool(os.environ.get("VERCEL"))


def _request_origin(headers: Any) -> str:
    host = (headers.get("X-Forwarded-Host") or headers.get("Host") or "").split(",")[0].strip()
    if not host or not re.match(r"^[A-Za-z0-9.\-:]+$", host):
        return ""
    scheme = "https" if _is_https(headers) else "http"
    return f"{scheme}://{host}"


def _cookie_str(name: str, value: str, max_age: int, secure: bool) -> str:
    sec = "; Secure" if secure else ""
    return f"{name}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax{sec}"


def _format_user(sb_user: dict[str, Any]) -> dict[str, Any]:
    meta = sb_user.get("user_metadata") or {}
    email = sb_user.get("email") or ""
    name = meta.get("full_name") or meta.get("name") or (email.split("@")[0] if email else "Student")
    return {
        "id": sb_user["id"],
        "email": email,
        "name": name,
        "created_at": sb_user.get("created_at") or "",
    }


def _ensure_profile(sb: SupabaseClient, user: dict[str, Any]) -> dict[str, Any]:
    rows = sb.select("profiles", filters={"user_id": f"eq.{user['id']}"})
    if rows:
        return rows[0]
    scale = GRADING_PRESETS[DEFAULT_GRADING_PRESET]
    new_row = {
        "user_id": user["id"],
        "full_name": user.get("name", ""),
        "email": user.get("email", ""),
        "degree": "B.Tech / B.E.",
        "target_sgpa": scale["default_target_sgpa"],
        "target_cgpa": scale["default_target_cgpa"],
        "daily_study_hours": 3.5,
        "weekend_study_hours": 5.0,
        "preferred_timing": "evening",
        "weekly_timetable": DEFAULT_TIMETABLE,
        "grading_scale": scale,
        "reminders_enabled": True,
        "reminder_lead_hours": 24,
        "theme": "light",
        "onboarding_completed": False,
        "updated_at": utc_now_iso(),
    }
    inserted = sb.insert("profiles", new_row, upsert=True, on_conflict="user_id")
    return inserted[0] if inserted else new_row


def _enrich_subjects(sb: SupabaseClient) -> list[dict[str, Any]]:
    subjects = sb.select("subjects", order="created_at.asc")
    modules = sb.select("modules", order="order_index.asc,module_number.asc")
    topics = sb.select("topics", order="order_index.asc,created_at.asc")
    today = date.today()
    exams = sb.select("exams", filters={"exam_date": f"gte.{today.isoformat()}"}, order="exam_date.asc")

    out = []
    for s in subjects:
        sid = s["id"]
        sm = [m for m in modules if m["subject_id"] == sid]
        st = [t for t in topics if t["subject_id"] == sid]
        done = sum(1 for t in st if t["status"] in ("completed", "confident"))
        learning = sum(1 for t in st if t["status"] == "learning")
        rev = sum(1 for t in st if t["status"] == "needs_revision")
        confident = sum(1 for t in st if t["status"] == "confident")
        unverified = sum(1 for t in st if not t.get("verified"))
        prac_total = sum(int(t.get("practice_total") or 0) for t in st)
        prac_done = sum(int(t.get("practice_done") or 0) for t in st)
        avg_conf = round(sum(float(t.get("confidence") or 0) for t in st) / len(st), 1) if st else 0.0
        completed_modules = sum(
            1
            for m in sm
            if (mt := [t for t in st if t["module_id"] == m["id"]])
            and all(t["status"] in ("completed", "confident") for t in mt)
        )
        next_ex = next((e for e in exams if e.get("subject_id") == sid), None)
        days_to_exam = (date.fromisoformat(next_ex["exam_date"]) - today).days if next_ex else None
        out.append(
            {
                **s,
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
    return out


def _apply_extracted_modules_cloud(
    sb: SupabaseClient,
    uid: str,
    subject_id: str,
    doc_id: str | None,
    modules_payload: list[dict[str, Any]],
    mark_verified: bool = True,
    replace_existing: bool = False,
) -> dict[str, int]:
    if replace_existing:
        sb.delete("modules", {"subject_id": f"eq.{subject_id}"})

    existing_mods = sb.select("modules", columns="id", filters={"subject_id": f"eq.{subject_id}"})
    base_idx = len(existing_mods)
    now = utc_now_iso()
    mod_rows = []
    topic_rows = []
    title_to_topic_id: dict[str, str] = {}
    pending_prereqs: list[tuple[str, str]] = []

    for m_idx, mod in enumerate(modules_payload):
        m_title = str(mod.get("title") or f"Module {m_idx + 1}").strip()
        if not m_title:
            continue
        m_id = new_id("mod")
        mod_rows.append(
            {
                "id": m_id,
                "user_id": uid,
                "subject_id": subject_id,
                "title": m_title,
                "module_number": int(mod.get("module_number") or (base_idx + m_idx + 1)),
                "description": str(mod.get("description") or ""),
                "source_document_id": doc_id,
                "order_index": base_idx + m_idx,
                "created_at": now,
            }
        )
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
            topic_rows.append(
                {
                    "id": t_id,
                    "user_id": uid,
                    "subject_id": subject_id,
                    "module_id": m_id,
                    "title": t_title,
                    "subtopics": subs,
                    "topic_type": t_type,
                    "status": status,
                    "confidence": max(1, min(5, int(t.get("confidence") or 2))),
                    "difficulty": max(1, min(5, int(t.get("difficulty") or 3))),
                    "estimated_minutes": max(15, min(240, int(t.get("estimated_minutes") or 45))),
                    "weightage_source": ev,
                    "weightage_score": float(t.get("weightage_score") or (1.25 if ev == "pyq" else 1.0)),
                    "practice_total": max(1, int(t.get("practice_total") or 5)),
                    "practice_done": max(0, int(t.get("practice_done") or 0)),
                    "notes": str(t.get("notes") or ""),
                    "verified": bool(mark_verified),
                    "source_document_id": doc_id,
                    "order_index": t_idx,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            title_to_topic_id[t_title.lower()] = t_id
            if t.get("prerequisite_title"):
                pending_prereqs.append((t_id, str(t["prerequisite_title"]).lower()))

    if mod_rows:
        sb.insert("modules", mod_rows)
    if topic_rows:
        sb.insert("topics", topic_rows)
    for tid, p_title in pending_prereqs:
        pid = title_to_topic_id.get(p_title)
        if pid and pid != tid:
            sb.update("topics", {"prerequisite_topic_id": pid}, {"id": f"eq.{tid}"})

    return {"modules_created": len(mod_rows), "topics_created": len(topic_rows)}


def _sync_notifications_cloud(sb: SupabaseClient, uid: str) -> None:
    today = date.today()
    today_iso = today.isoformat()
    soon_iso = (today + timedelta(days=3)).isoformat()
    exam_soon_iso = (today + timedelta(days=7)).isoformat()
    now = utc_now_iso()

    existing_keys = {
        n.get("dedupe_key")
        for n in sb.select("notifications", columns="dedupe_key", limit=200)
        if n.get("dedupe_key")
    }
    to_insert = []

    def add_if_new(dedupe: str, kind: str, title: str, message: str, target: str) -> None:
        if dedupe not in existing_keys:
            existing_keys.add(dedupe)
            to_insert.append(
                {
                    "id": new_id("ntf"),
                    "user_id": uid,
                    "kind": kind,
                    "title": title,
                    "message": message,
                    "target_view": target,
                    "dedupe_key": dedupe,
                    "is_read": False,
                    "created_at": now,
                }
            )

    assignments = sb.select("assignments", filters={"status": "neq.completed"})
    for a in assignments:
        due = a.get("due_date") or ""
        if due and due < today_iso:
            add_if_new(f"overdue_a:{a['id']}:{today_iso}", "warning", f"Overdue: {a['title']}", f"Due {due}. Update status or reschedule time to finish it.", "assignments")
        elif today_iso <= due <= soon_iso:
            days_left = (date.fromisoformat(due) - today).days
            add_if_new(f"soon_a:{a['id']}:{due}", "deadline", f"Deadline in {days_left}d: {a['title']}", f"Due on {due}. Check Study Planner for reserved prep time.", "assignments")

    exams = sb.select("exams", filters={"exam_date": f"gte.{today_iso}", "and": f"(exam_date.lte.{exam_soon_iso})"})
    for e in exams:
        days_left = (date.fromisoformat(e["exam_date"]) - today).days
        add_if_new(f"soon_e:{e['id']}:{e['exam_date']}", "exam", f"Exam in {days_left}d: {e['title']}", f"Scheduled for {e['exam_date']}. Focus on active recall, PYQs, and weak topics.", "exams")

    missed = sb.select("study_sessions", columns="id", filters={"or": f"(status.eq.missed,and(status.eq.planned,plan_date.lt.{today_iso}))"})
    if missed:
        add_if_new(f"missed:{today_iso}:{len(missed)}", "schedule", f"{len(missed)} missed study session(s)", "Use Adaptive Reschedule in Study Planner to redistribute them safely across coming days.", "planner")

    if to_insert:
        sb.insert("notifications", to_insert)


def _ics_escape(val: str) -> str:
    return (val or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _build_ics_cloud(sb: SupabaseClient) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Campus OS//Academic Planner//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Campus OS Study Plan",
    ]
    subj_map = {s["id"]: s["name"] for s in sb.select("subjects", columns="id,name")}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    for s in sb.select("study_sessions", order="plan_date.asc"):
        d_clean = (s.get("plan_date") or "").replace("-", "")
        st = (s.get("start_time") or "18:00").replace(":", "")
        if len(d_clean) != 8 or len(st) != 4:
            continue
        start_dt = datetime.strptime(f"{d_clean}{st}", "%Y%m%d%H%M")
        end_dt = start_dt + timedelta(minutes=int(s.get("duration_minutes") or 45))
        summary = f"[{subj_map.get(s.get('subject_id'), 'General')}] {s['title']}"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{s['id']}@campus-os.app",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%S')}",
                f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%S')}",
                f"SUMMARY:{_ics_escape(summary)}",
                f"DESCRIPTION:{_ics_escape(s.get('learning_objectives') or '')}",
                "END:VEVENT",
            ]
        )

    for a in sb.select("assignments"):
        d_clean = (a.get("due_date") or "").replace("-", "")
        if len(d_clean) != 8:
            continue
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{a['id']}@campus-os.app",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{d_clean}",
                f"SUMMARY:{_ics_escape('DUE: ' + a['title'])}",
                f"DESCRIPTION:{_ics_escape(a.get('description') or '')}",
                "END:VEVENT",
            ]
        )

    for e in sb.select("exams"):
        d_clean = (e.get("exam_date") or "").replace("-", "")
        if len(d_clean) != 8:
            continue
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{e['id']}@campus-os.app",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{d_clean}",
                f"SUMMARY:{_ics_escape('EXAM: ' + e['title'])}",
                f"DESCRIPTION:{_ics_escape(e.get('syllabus_scope') or '')}",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _join_subjects(rows: list[dict[str, Any]], subj_map: dict[str, dict[str, Any]], mod_map: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        s = subj_map.get(r.get("subject_id") or "")
        obj = {
            **r,
            "subject_name": s["name"] if s else None,
            "subject_color": s["color"] if s else None,
        }
        if mod_map is not None:
            m = mod_map.get(r.get("module_id") or "")
            obj["module_title"] = m["title"] if m else None
        out.append(obj)
    return out


class handler(BaseHTTPRequestHandler):
    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")

    def _send_json(self, payload: Any, status: int = 200, extra_cookies: list[str] | None = None) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        for c in extra_cookies or []:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, data: bytes, content_type: str, filename: str | None = None, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{_safe_filename(filename)}"')
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self, limit: int = MAX_CLOUD_UPLOAD_BYTES) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise ValueError(f"File too large for cloud upload (max {limit // (1024 * 1024)} MB).")
        return self.rfile.read(length) if length > 0 else b""

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body(2 * 1024 * 1024)
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object.")
        return data

    def _get_cookies(self) -> tuple[str | None, str | None]:
        raw = self.headers.get("Cookie")
        if not raw:
            return None, None
        jar = cookies.SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return None, None
        acc = jar.get(ACCESS_COOKIE)
        ref = jar.get(REFRESH_COOKIE)
        return (acc.value if acc else None), (ref.value if ref else None)

    def _session_cookies(self, access: str, refresh: str | None) -> list[str]:
        sec = _is_https(self.headers)
        out = [_cookie_str(ACCESS_COOKIE, access, 3600, sec)]
        if refresh:
            out.append(_cookie_str(REFRESH_COOKIE, refresh, 14 * 86400, sec))
        return out

    def _clear_cookies(self) -> list[str]:
        sec = _is_https(self.headers)
        return [_cookie_str(ACCESS_COOKIE, "", 0, sec), _cookie_str(REFRESH_COOKIE, "", 0, sec)]

    def _resolve_session(self) -> tuple[SupabaseClient | None, dict[str, Any] | None, list[str]]:
        access, refresh = self._get_cookies()
        new_cookies: list[str] = []
        if access:
            sb = SupabaseClient(access)
            sb_user = sb.auth_get_user(access)
            if sb_user:
                return sb, _format_user(sb_user), new_cookies
        if refresh:
            try:
                ref_res = SupabaseClient().auth_refresh(refresh)
                new_acc = ref_res.get("access_token")
                new_ref = ref_res.get("refresh_token") or refresh
                sb_user = ref_res.get("user")
                if new_acc and sb_user:
                    new_cookies = self._session_cookies(new_acc, new_ref)
                    return SupabaseClient(new_acc), _format_user(sb_user), new_cookies
            except SupabaseError:
                pass
        return None, None, []

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        try:
            if path == "/api/health" and method == "GET":
                has_sb = bool(os.environ.get("SUPABASE_URL") and (os.environ.get("SUPABASE_PUBLISHABLE_KEY") or os.environ.get("SUPABASE_ANON_KEY")))
                self._send_json({"ok": True, "cloud": True, "supabase_configured": has_sb, "ai": get_ai_status()})
                return
            if path == "/api/config/status" and method == "GET":
                self._send_json({"ai": get_ai_status(), "grading_presets": GRADING_PRESETS, "cloud": True})
                return

            # Public Auth Routes
            if method == "POST" and path == "/api/auth/register":
                data = self._read_json()
                name = str(data.get("name") or "").strip()
                email = str(data.get("email") or "").strip().lower()
                pw = str(data.get("password") or "")
                if len(name) < 2:
                    raise ValueError("Please enter your full name (at least 2 characters).")
                if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
                    raise ValueError("Please enter a valid email address.")
                if len(pw) < 6:
                    raise ValueError("Password must be at least 6 characters.")
                origin = _request_origin(self.headers)
                try:
                    res = SupabaseClient().auth_signup(name, email, pw, redirect_to=origin or None)
                except SupabaseError as exc:
                    low = str(exc).lower()
                    if exc.code in ("user_already_exists", "email_exists") or "already registered" in low or "23505" in low:
                        self._send_json(
                            {"error": "An account with this email already exists. Please sign in or use Forgot password.", "code": "user_already_exists"},
                            status=409,
                        )
                        return
                    raise
                access = res.get("access_token")
                refresh = res.get("refresh_token")
                sb_user = res.get("user") or (res if res.get("id") else None)
                # Supabase returns empty identities[] when email is already registered & confirmation is enabled
                if sb_user and isinstance(sb_user.get("identities"), list) and len(sb_user["identities"]) == 0:
                    self._send_json(
                        {
                            "error": "An account with this email already exists. Please sign in (or click Forgot password if you don't remember your password).",
                            "code": "user_already_exists",
                        },
                        status=409,
                    )
                    return
                if not access:
                    self._send_json(
                        {
                            "email_confirmation_required": True,
                            "email": email,
                            "message": f"Account created for {email}! Check your inbox (and Spam/Junk folder) for the confirmation link, then sign in.",
                        },
                        status=202,
                    )
                    return
                user = _format_user(sb_user)
                sb = SupabaseClient(access)
                try:
                    profile = _ensure_profile(sb, user)
                except SupabaseError as pexc:
                    self._send_json(
                        {"error": f"Account created, but profile setup failed: {pexc}", "code": pexc.code or "profile_error"},
                        status=500,
                        extra_cookies=self._session_cookies(access, refresh),
                    )
                    return
                self._send_json(
                    {"user": user, "profile": profile, "ai": get_ai_status()},
                    status=201,
                    extra_cookies=self._session_cookies(access, refresh),
                )
                return

            if method == "POST" and path == "/api/auth/login":
                data = self._read_json()
                email = str(data.get("email") or "").strip().lower()
                pw = str(data.get("password") or "")
                if not email or not pw:
                    raise ValueError("Please enter both your email address and password.")
                res = SupabaseClient().auth_login(email, pw)
                access = res.get("access_token")
                refresh = res.get("refresh_token")
                sb_user = res.get("user")
                if not access or not sb_user:
                    self._send_json({"error": "Supabase did not return a session token. Please check your credentials and email confirmation status.", "code": "no_session"}, status=401)
                    return
                user = _format_user(sb_user)
                sb = SupabaseClient(access)
                try:
                    profile = _ensure_profile(sb, user)
                except SupabaseError as pexc:
                    self._send_json(
                        {"error": f"Sign-in succeeded, but profile loading failed: {pexc}", "code": pexc.code or "profile_error"},
                        status=500,
                        extra_cookies=self._session_cookies(access, refresh),
                    )
                    return
                self._send_json(
                    {"user": user, "profile": profile, "ai": get_ai_status()},
                    extra_cookies=self._session_cookies(access, refresh),
                )
                return

            if method == "POST" and path == "/api/auth/resend":
                data = self._read_json()
                email = str(data.get("email") or "").strip().lower()
                if not email:
                    raise ValueError("Please enter your email address first.")
                origin = _request_origin(self.headers)
                SupabaseClient().auth_resend_confirmation(email, redirect_to=origin or None)
                self._send_json({"ok": True, "message": f"Confirmation email resent to {email}. Check your inbox and Spam/Junk folder."})
                return

            if method == "POST" and path == "/api/auth/reset-password":
                data = self._read_json()
                email = str(data.get("email") or "").strip().lower()
                if not email:
                    raise ValueError("Please enter your email address.")
                origin = _request_origin(self.headers)
                SupabaseClient().auth_reset_password(email, redirect_to=origin or None)
                self._send_json({"ok": True, "message": f"If an account exists for {email}, a password reset link has been sent."})
                return

            if method == "POST" and path == "/api/auth/session-from-hash":
                data = self._read_json()
                access = str(data.get("access_token") or "").strip()
                refresh = str(data.get("refresh_token") or "").strip() or None
                if not access:
                    raise ValueError("Missing access token.")
                sb = SupabaseClient(access)
                sb_user = sb.auth_get_user(access)
                if not sb_user:
                    self._send_json({"error": "Email link token is invalid or expired. Please sign in or request a new link."}, status=401)
                    return
                user = _format_user(sb_user)
                profile = _ensure_profile(sb, user)
                self._send_json(
                    {"user": user, "profile": profile, "ai": get_ai_status()},
                    extra_cookies=self._session_cookies(access, refresh),
                )
                return

            if method == "POST" and path == "/api/auth/logout":
                access, _ = self._get_cookies()
                if access:
                    SupabaseClient(access).auth_logout()
                self._send_json({"ok": True}, extra_cookies=self._clear_cookies())
                return

            sb, user, refresh_cookies = self._resolve_session()
            if method == "GET" and path == "/api/auth/me":
                if not sb or not user:
                    self._send_json({"authenticated": False, "user": None}, extra_cookies=refresh_cookies)
                    return
                profile = _ensure_profile(sb, user)
                self._send_json({"authenticated": True, "user": user, "profile": profile, "ai": get_ai_status()}, extra_cookies=refresh_cookies)
                return

            if not sb or not user:
                self._send_json({"error": "Authentication required."}, status=401)
                return

            uid = user["id"]
            if method == "GET":
                self._route_get(sb, uid, user, path, qs, refresh_cookies)
            elif method == "POST":
                if path == "/api/auth/update-password":
                    data = self._read_json()
                    new_pw = str(data.get("password") or "")
                    if len(new_pw) < 6:
                        raise ValueError("New password must be at least 6 characters.")
                    sb.auth_update_password(new_pw)
                    self._send_json({"ok": True, "message": "Password updated successfully."}, extra_cookies=refresh_cookies)
                    return
                self._route_post(sb, uid, user, path, refresh_cookies)
            elif method == "PUT":
                self._route_put(sb, uid, user, path, refresh_cookies)
            elif method == "DELETE":
                self._route_delete(sb, uid, path, refresh_cookies)
            else:
                self._send_json({"error": "Method not allowed."}, status=405)

        except SupabaseError as exc:
            status = exc.status if 400 <= exc.status < 600 else 500
            self._send_json({"error": str(exc), "code": exc.code}, status=status)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"error": f"Server error: {exc}"}, status=500)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    # ---------- GET ----------
    def _route_get(self, sb: SupabaseClient, uid: str, user: dict[str, Any], path: str, qs: dict[str, list[str]], rc: list[str]) -> None:
        if path == "/api/profile":
            self._send_json({"profile": _ensure_profile(sb, user), "ai": get_ai_status(), "grading_presets": GRADING_PRESETS}, extra_cookies=rc)
            return

        if path == "/api/subjects":
            self._send_json({"subjects": _enrich_subjects(sb)}, extra_cookies=rc)
            return

        m = re.match(r"^/api/subjects/([^/]+)$", path)
        if m:
            sid = m.group(1)
            rows = sb.select("subjects", filters={"id": f"eq.{sid}"})
            if not rows:
                self._send_json({"error": "Subject not found."}, status=404, extra_cookies=rc)
                return
            modules = sb.select("modules", filters={"subject_id": f"eq.{sid}"}, order="order_index.asc,module_number.asc")
            topics = sb.select("topics", filters={"subject_id": f"eq.{sid}"}, order="order_index.asc,created_at.asc")
            docs = sb.select(
                "documents",
                columns="id,subject_id,filename,mime_type,doc_type,file_size,extraction_status,extraction_method,page_count,warnings,metadata,created_at",
                filters={"subject_id": f"eq.{sid}"},
                order="created_at.desc",
            )
            for mod in modules:
                mod["topics"] = [t for t in topics if t["module_id"] == mod["id"]]
            self._send_json({"subject": rows[0], "modules": modules, "documents": docs}, extra_cookies=rc)
            return

        if path == "/api/documents":
            docs = sb.select(
                "documents",
                columns="id,subject_id,filename,mime_type,doc_type,file_size,extraction_status,extraction_method,page_count,warnings,metadata,created_at",
                order="created_at.desc",
            )
            self._send_json({"documents": docs}, extra_cookies=rc)
            return

        m = re.match(r"^/api/documents/([^/]+)/download$", path)
        if m:
            rows = sb.select("documents", filters={"id": f"eq.{m.group(1)}"})
            if not rows:
                self._send_json({"error": "Document not found."}, status=404, extra_cookies=rc)
                return
            doc = rows[0]
            raw = sb.storage_download(doc["stored_name"])
            self._send_bytes(raw, doc.get("mime_type") or "application/octet-stream", filename=doc["filename"])
            return

        m = re.match(r"^/api/documents/([^/]+)$", path)
        if m:
            rows = sb.select("documents", filters={"id": f"eq.{m.group(1)}"})
            if not rows:
                self._send_json({"error": "Document not found."}, status=404, extra_cookies=rc)
                return
            self._send_json({"document": rows[0]}, extra_cookies=rc)
            return

        if path == "/api/study-plan":
            start = (qs.get("start") or [date.today().isoformat()])[0]
            end = (qs.get("end") or [(date.today() + timedelta(days=13)).isoformat()])[0]
            sessions = sb.select(
                "study_sessions",
                filters={"plan_date": f"gte.{start}", "and": f"(plan_date.lte.{end})"},
                order="plan_date.asc,start_time.asc,created_at.asc",
            )
            subj_map = {s["id"]: s for s in sb.select("subjects", columns="id,name,color")}
            mod_map = {m["id"]: m for m in sb.select("modules", columns="id,title")}
            missed = sb.select(
                "study_sessions",
                columns="id",
                filters={"or": f"(status.eq.missed,and(status.eq.planned,plan_date.lt.{date.today().isoformat()}))"},
            )
            self._send_json(
                {
                    "sessions": _join_subjects(sessions, subj_map, mod_map),
                    "start": start,
                    "end": end,
                    "missed_count": len(missed),
                },
                extra_cookies=rc,
            )
            return

        if path == "/api/assignments":
            rows = sb.select("assignments", order="due_date.asc")
            rows.sort(key=lambda a: (1 if a.get("status") == "completed" else 0, a.get("due_date") or ""))
            subj_map = {s["id"]: s for s in sb.select("subjects", columns="id,name,color")}
            self._send_json({"assignments": _join_subjects(rows, subj_map)}, extra_cookies=rc)
            return

        if path == "/api/exams":
            rows = sb.select("exams", order="exam_date.asc")
            subj_map = {s["id"]: s for s in sb.select("subjects", columns="id,name,color")}
            today = date.today()
            items = []
            for r in _join_subjects(rows, subj_map):
                try:
                    r["days_remaining"] = (date.fromisoformat(r["exam_date"]) - today).days
                except Exception:
                    r["days_remaining"] = None
                items.append(r)
            self._send_json({"exams": items}, extra_cookies=rc)
            return

        if path == "/api/results":
            results = sb.select("semester_results", order="semester_number.asc,created_at.asc")
            profile = _ensure_profile(sb, user)
            summary = compute_gpa(results, profile["grading_scale"])
            self._send_json(
                {"results": results, "summary": summary, "target_sgpa": profile["target_sgpa"], "target_cgpa": profile["target_cgpa"]},
                extra_cookies=rc,
            )
            return

        if path == "/api/attendance":
            profile = _ensure_profile(sb, user)
            subjects = _enrich_subjects(sb)
            records = sb.select("attendance_records", order="session_date.desc,created_at.desc", limit=300)
            baselines = sb.select("attendance_baselines")
            summary = build_attendance_summary(subjects, records, baselines, profile)
            self._send_json({**summary, "records": records, "weekly_timetable": profile.get("weekly_timetable") or {}}, extra_cookies=rc)
            return

        if path == "/api/mentor/messages":
            msgs = sb.select("mentor_messages", order="created_at.asc", limit=100)
            self._send_json({"messages": msgs, "ai": get_ai_status()}, extra_cookies=rc)
            return

        if path == "/api/calendar":
            start = (qs.get("start") or [date.today().replace(day=1).isoformat()])[0]
            end = (qs.get("end") or [(date.today() + timedelta(days=35)).isoformat()])[0]
            subj_map = {s["id"]: s for s in sb.select("subjects", columns="id,name,color")}
            sessions = _join_subjects(sb.select("study_sessions", filters={"plan_date": f"gte.{start}", "and": f"(plan_date.lte.{end})"}), subj_map)
            assignments = _join_subjects(sb.select("assignments", filters={"due_date": f"gte.{start}", "and": f"(due_date.lte.{end})"}), subj_map)
            exams = _join_subjects(sb.select("exams", filters={"exam_date": f"gte.{start}", "and": f"(exam_date.lte.{end})"}), subj_map)
            self._send_json({"sessions": sessions, "assignments": assignments, "exams": exams, "start": start, "end": end}, extra_cookies=rc)
            return

        if path == "/api/calendar/export.ics":
            self._send_bytes(_build_ics_cloud(sb).encode("utf-8"), "text/calendar; charset=utf-8", filename="campus-os-calendar.ics")
            return

        if path == "/api/analytics":
            self._send_json(self._build_analytics_cloud(sb, user), extra_cookies=rc)
            return

        if path == "/api/notifications":
            _sync_notifications_cloud(sb, uid)
            notifs = sb.select("notifications", order="created_at.desc", limit=40)
            self._send_json({"notifications": notifs, "unread_count": sum(1 for n in notifs if not n.get("is_read"))}, extra_cookies=rc)
            return

        if path == "/api/export/backup.json":
            backup = {
                "exported_at": utc_now_iso(),
                "app": "Campus OS",
                "version": 2,
                "storage": "supabase",
                "profile": _ensure_profile(sb, user),
                "subjects": sb.select("subjects"),
                "modules": sb.select("modules"),
                "topics": sb.select("topics"),
                "assignments": sb.select("assignments"),
                "exams": sb.select("exams"),
                "semester_results": sb.select("semester_results"),
                "study_sessions": sb.select("study_sessions"),
            }
            self._send_bytes(json.dumps(backup, indent=2, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", filename=f"campus-os-backup-{date.today().isoformat()}.json")
            return

        self._send_json({"error": "Endpoint not found."}, status=404, extra_cookies=rc)

    # ---------- POST ----------
    def _route_post(self, sb: SupabaseClient, uid: str, user: dict[str, Any], path: str, rc: list[str]) -> None:
        if path == "/api/onboarding/complete":
            data = self._read_json()
            self._update_profile_cloud(sb, uid, user, {**data, "onboarding_completed": True})
            existing = {s["name"].lower() for s in sb.select("subjects", columns="name")}
            now = utc_now_iso()
            for idx, s in enumerate(data.get("initial_subjects") or []):
                sname = str(s.get("name") or "").strip()
                if not sname or sname.lower() in existing:
                    continue
                sid = new_id("sub")
                sb.insert(
                    "subjects",
                    {
                        "id": sid,
                        "user_id": uid,
                        "name": sname,
                        "code": str(s.get("code") or ""),
                        "credits": float(s.get("credits") or 3.0),
                        "difficulty": max(1, min(5, int(s.get("difficulty") or 3))),
                        "color": SUBJECT_COLORS[idx % len(SUBJECT_COLORS)],
                        "created_at": now,
                        "updated_at": now,
                    },
                )
                existing.add(sname.lower())
                if s.get("exam_date"):
                    sb.insert(
                        "exams",
                        {
                            "id": new_id("exm"),
                            "user_id": uid,
                            "subject_id": sid,
                            "title": f"{sname} End-Sem Exam",
                            "exam_type": "endsem",
                            "exam_date": s["exam_date"],
                            "weightage_source": "official",
                            "created_at": now,
                            "updated_at": now,
                        },
                    )
            self._send_json({"profile": _ensure_profile(sb, user), "subjects": _enrich_subjects(sb)}, extra_cookies=rc)
            return

        if path == "/api/subjects":
            data = self._read_json()
            name = str(data.get("name") or "").strip()
            if not name:
                raise ValueError("Subject name is required.")
            count = len(sb.select("subjects", columns="id"))
            now = utc_now_iso()
            inserted = sb.insert(
                "subjects",
                {
                    "id": new_id("sub"),
                    "user_id": uid,
                    "name": name,
                    "code": str(data.get("code") or "").strip(),
                    "credits": max(0.5, float(data.get("credits") or 3.0)),
                    "difficulty": max(1, min(5, int(data.get("difficulty") or 3))),
                    "color": str(data.get("color") or SUBJECT_COLORS[count % len(SUBJECT_COLORS)]),
                    "instructor": str(data.get("instructor") or "").strip(),
                    "target_grade": str(data.get("target_grade") or "").strip(),
                    "notes": str(data.get("notes") or "").strip(),
                    "created_at": now,
                    "updated_at": now,
                },
            )
            self._send_json({"subject": inserted[0]}, status=201, extra_cookies=rc)
            return

        m = re.match(r"^/api/subjects/([^/]+)/modules$", path)
        if m:
            sid = m.group(1)
            if not sb.select("subjects", columns="id", filters={"id": f"eq.{sid}"}):
                self._send_json({"error": "Subject not found."}, status=404, extra_cookies=rc)
                return
            data = self._read_json()
            title = str(data.get("title") or "").strip()
            if not title:
                raise ValueError("Module title is required.")
            cnt = len(sb.select("modules", columns="id", filters={"subject_id": f"eq.{sid}"}))
            inserted = sb.insert(
                "modules",
                {
                    "id": new_id("mod"),
                    "user_id": uid,
                    "subject_id": sid,
                    "title": title,
                    "module_number": int(data.get("module_number") or cnt + 1),
                    "description": str(data.get("description") or ""),
                    "order_index": cnt,
                    "created_at": utc_now_iso(),
                },
            )
            self._send_json({"module": inserted[0]}, status=201, extra_cookies=rc)
            return

        m = re.match(r"^/api/modules/([^/]+)/topics$", path)
        if m:
            mid = m.group(1)
            mods = sb.select("modules", filters={"id": f"eq.{mid}"})
            if not mods:
                self._send_json({"error": "Module not found."}, status=404, extra_cookies=rc)
                return
            data = self._read_json()
            title = str(data.get("title") or "").strip()
            if not title:
                raise ValueError("Topic title is required.")
            subs = data.get("subtopics") or []
            if isinstance(subs, str):
                subs = [s.strip() for s in subs.split(",") if s.strip()]
            cnt = len(sb.select("topics", columns="id", filters={"module_id": f"eq.{mid}"}))
            now = utc_now_iso()
            inserted = sb.insert(
                "topics",
                {
                    "id": new_id("top"),
                    "user_id": uid,
                    "subject_id": mods[0]["subject_id"],
                    "module_id": mid,
                    "title": title,
                    "subtopics": subs,
                    "topic_type": data.get("topic_type") if data.get("topic_type") in ("concept", "derivation", "numerical", "programming", "practical") else "concept",
                    "status": data.get("status") if data.get("status") in ("not_started", "learning", "completed", "needs_revision", "confident") else "not_started",
                    "confidence": max(1, min(5, int(data.get("confidence") or 2))),
                    "difficulty": max(1, min(5, int(data.get("difficulty") or 3))),
                    "estimated_minutes": max(15, min(240, int(data.get("estimated_minutes") or 45))),
                    "weightage_source": data.get("weightage_source") if data.get("weightage_source") in ("official", "pyq", "estimated") else "official",
                    "weightage_score": float(data.get("weightage_score") or 1.0),
                    "practice_total": max(1, int(data.get("practice_total") or 5)),
                    "practice_done": max(0, int(data.get("practice_done") or 0)),
                    "notes": str(data.get("notes") or ""),
                    "verified": True,
                    "order_index": cnt,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            self._send_json({"topic": inserted[0]}, status=201, extra_cookies=rc)
            return

        m = re.match(r"^/api/subjects/([^/]+)/verify-syllabus$", path)
        if m:
            sb.update("topics", {"verified": True, "updated_at": utc_now_iso()}, {"subject_id": f"eq.{m.group(1)}"})
            self._send_json({"ok": True}, extra_cookies=rc)
            return

        if path == "/api/documents/upload":
            self._handle_upload_cloud(sb, uid, rc)
            return

        m = re.match(r"^/api/documents/([^/]+)/apply-syllabus$", path)
        if m:
            doc_id = m.group(1)
            docs = sb.select("documents", filters={"id": f"eq.{doc_id}"})
            if not docs:
                self._send_json({"error": "Document not found."}, status=404, extra_cookies=rc)
                return
            data = self._read_json()
            sid = data.get("subject_id") or docs[0].get("subject_id")
            new_subj_name = str(data.get("new_subject_name") or "").strip()
            created_subject = None
            if (not sid or sid == "__new__") and new_subj_name:
                all_subs = sb.select("subjects")
                found = next((s for s in all_subs if s["name"].lower() == new_subj_name.lower()), None)
                if found:
                    sid = found["id"]
                    created_subject = found
                else:
                    sid = new_id("sub")
                    now = utc_now_iso()
                    inserted = sb.insert(
                        "subjects",
                        {
                            "id": sid,
                            "user_id": uid,
                            "name": new_subj_name,
                            "code": str(data.get("new_subject_code") or "").strip().upper(),
                            "credits": max(0.5, float(data.get("new_subject_credits") or 3.0)),
                            "difficulty": max(1, min(5, int(data.get("new_subject_difficulty") or 3))),
                            "color": SUBJECT_COLORS[len(all_subs) % len(SUBJECT_COLORS)],
                            "instructor": "",
                            "target_grade": "",
                            "notes": "",
                            "created_at": now,
                            "updated_at": now,
                        },
                    )
                    created_subject = inserted[0] if inserted else None
            if not sid or not sb.select("subjects", columns="id", filters={"id": f"eq.{sid}"}):
                raise ValueError("Please select an existing subject or enter a new subject name to create.")
            summary = _apply_extracted_modules_cloud(
                sb, uid, sid, doc_id, data.get("modules") or [], mark_verified=True, replace_existing=bool(data.get("replace_existing", False))
            )
            sb.update("documents", {"subject_id": sid, "extraction_status": "verified"}, {"id": f"eq.{doc_id}"})
            sb.update("document_chunks", {"subject_id": sid}, {"document_id": f"eq.{doc_id}"})
            self._send_json({"ok": True, "subject_id": sid, "created_subject": created_subject, **summary}, extra_cookies=rc)
            return

        if path == "/api/study-plan/generate":
            data = self._read_json()
            profile = _ensure_profile(sb, user)
            res = generate_study_plan_cloud(
                sb,
                uid,
                profile,
                _enrich_subjects(sb),
                sb.select("modules"),
                sb.select("topics"),
                sb.select("assignments"),
                sb.select("exams"),
                start_date_str=data.get("start_date"),
                days=int(data.get("days") or 14),
                replace_future=bool(data.get("replace_future", True)),
            )
            self._send_json(res, extra_cookies=rc)
            return

        if path == "/api/study-plan/reschedule":
            data = self._read_json()
            profile = _ensure_profile(sb, user)
            res = reschedule_missed_cloud(sb, uid, profile, sb.select("exams"), horizon_days=int(data.get("horizon_days") or 14))
            self._send_json(res, extra_cookies=rc)
            return

        if path == "/api/study-sessions":
            data = self._read_json()
            title = str(data.get("title") or "").strip()
            if not title:
                raise ValueError("Session title is required.")
            now = utc_now_iso()
            inserted = sb.insert(
                "study_sessions",
                {
                    "id": new_id("plan"),
                    "user_id": uid,
                    "subject_id": data.get("subject_id") or None,
                    "topic_id": data.get("topic_id") or None,
                    "plan_date": data.get("plan_date") or date.today().isoformat(),
                    "start_time": data.get("start_time") or "18:00",
                    "title": title,
                    "task_type": data.get("task_type") or "learn",
                    "duration_minutes": max(10, min(300, int(data.get("duration_minutes") or 45))),
                    "learning_objectives": str(data.get("learning_objectives") or ""),
                    "practice_prompt": str(data.get("practice_prompt") or ""),
                    "rationale": "Manually added by student.",
                    "status": "planned",
                    "created_at": now,
                    "updated_at": now,
                },
            )
            self._send_json({"session": inserted[0]}, status=201, extra_cookies=rc)
            return

        if path == "/api/assignments":
            data = self._read_json()
            title = str(data.get("title") or "").strip()
            due = str(data.get("due_date") or "").strip()
            if not title or not due:
                raise ValueError("Assignment title and deadline are required.")
            now = utc_now_iso()
            status = data.get("status") if data.get("status") in ("todo", "in_progress", "completed") else "todo"
            inserted = sb.insert(
                "assignments",
                {
                    "id": new_id("asg"),
                    "user_id": uid,
                    "subject_id": data.get("subject_id") or None,
                    "title": title,
                    "assignment_type": data.get("assignment_type") or "homework",
                    "description": str(data.get("description") or "").strip(),
                    "due_date": due,
                    "estimated_minutes": max(15, min(2400, int(data.get("estimated_minutes") or 90))),
                    "priority": data.get("priority") if data.get("priority") in ("low", "medium", "high") else "medium",
                    "status": status,
                    "completed_at": now if status == "completed" else None,
                    "created_at": now,
                    "updated_at": now,
                },
            )
            self._send_json({"assignment": inserted[0]}, status=201, extra_cookies=rc)
            return

        if path == "/api/exams":
            data = self._read_json()
            title = str(data.get("title") or "").strip()
            exam_date = str(data.get("exam_date") or "").strip()
            if not title or not exam_date:
                raise ValueError("Exam title and date are required.")
            now = utc_now_iso()
            inserted = sb.insert(
                "exams",
                {
                    "id": new_id("exm"),
                    "user_id": uid,
                    "subject_id": data.get("subject_id") or None,
                    "title": title,
                    "exam_type": data.get("exam_type") or "endsem",
                    "exam_date": exam_date,
                    "start_time": str(data.get("start_time") or "").strip(),
                    "syllabus_scope": str(data.get("syllabus_scope") or "").strip(),
                    "weightage_percent": float(data["weightage_percent"]) if data.get("weightage_percent") not in (None, "") else None,
                    "weightage_source": data.get("weightage_source") if data.get("weightage_source") in ("official", "pyq", "estimated") else "estimated",
                    "notes": str(data.get("notes") or "").strip(),
                    "created_at": now,
                    "updated_at": now,
                },
            )
            self._send_json({"exam": inserted[0]}, status=201, extra_cookies=rc)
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
                mapped = resolve_grade_from_percent(mp, _ensure_profile(sb, user)["grading_scale"])
                if mapped:
                    grade, gp = mapped
            if not grade:
                raise ValueError("Grade (or percentage marks) is required.")
            sem_num = max(1, int(data.get("semester_number") or 1))
            inserted = sb.insert(
                "semester_results",
                {
                    "id": new_id("res"),
                    "user_id": uid,
                    "term_label": str(data.get("term_label") or f"Semester {sem_num}").strip(),
                    "semester_number": sem_num,
                    "subject_name": subj_name,
                    "subject_code": str(data.get("subject_code") or "").strip(),
                    "credits": max(0.5, float(data.get("credits") or 3.0)),
                    "grade": grade,
                    "grade_points": gp,
                    "marks_percent": mp,
                    "is_current": bool(data.get("is_current")),
                    "created_at": utc_now_iso(),
                },
            )
            self._send_json({"result": inserted[0]}, status=201, extra_cookies=rc)
            return

        if path == "/api/mentor/ask":
            data = self._read_json()
            question = str(data.get("question") or "").strip()
            if not question:
                raise ValueError("Please enter a question.")
            profile = _ensure_profile(sb, user)
            subjects = _enrich_subjects(sb)
            topics = sb.select("topics")
            assignments = sb.select("assignments")
            exams = sb.select("exams", order="exam_date.asc")
            today_sessions = sb.select("study_sessions", filters={"plan_date": f"eq.{date.today().isoformat()}"}, order="start_time.asc")
            docs_map = {d["id"]: d for d in sb.select("documents", columns="id,filename,doc_type")}
            raw_chunks = sb.select("document_chunks", limit=250)
            chunks = [
                {
                    "content": c["content"],
                    "page_label": c.get("page_label", ""),
                    "subject_id": c.get("subject_id"),
                    "filename": docs_map.get(c["document_id"], {}).get("filename", "Document"),
                    "doc_type": docs_map.get(c["document_id"], {}).get("doc_type", "uploaded"),
                }
                for c in raw_chunks
            ]
            gpa_summary = compute_gpa(sb.select("semester_results"), profile["grading_scale"])
            sb.insert(
                "mentor_messages",
                {"id": new_id("msg"), "user_id": uid, "role": "user", "content": question, "citations": [], "mode": "user", "created_at": utc_now_iso()},
            )
            reply = ask_mentor(question, profile, subjects, topics, assignments, exams, today_sessions, chunks, gpa_summary)
            aid = new_id("msg")
            sb.insert(
                "mentor_messages",
                {"id": aid, "user_id": uid, "role": "assistant", "content": reply["answer"], "citations": reply["citations"], "mode": reply["mode"], "created_at": utc_now_iso()},
            )
            self._send_json({"id": aid, "answer": reply["answer"], "citations": reply["citations"], "mode": reply["mode"]}, extra_cookies=rc)
            return

        if path == "/api/notifications/mark-read":
            data = self._read_json()
            if data.get("id"):
                sb.update("notifications", {"is_read": True}, {"id": f"eq.{data['id']}"})
            else:
                sb.update("notifications", {"is_read": True}, {"is_read": "eq.false"})
            self._send_json({"ok": True}, extra_cookies=rc)
            return

        if path == "/api/import/backup.json":
            data = self._read_json()
            summary = self._import_backup_cloud(sb, uid, user, data)
            self._send_json({"ok": True, **summary}, extra_cookies=rc)
            return

        if path == "/api/attendance/baseline":
            data = self._read_json()
            sid = str(data.get("subject_id") or "").strip()
            if not sid or not sb.select("subjects", columns="id", filters={"id": f"eq.{sid}"}):
                raise ValueError("Valid subject is required.")
            stype = str(data.get("session_type") or "all").strip().lower()
            if stype not in ("all", "lecture", "tutorial", "practical"):
                stype = "all"
            att_off = max(0, int(data.get("attended_offset") or 0))
            cond_off = max(att_off, int(data.get("conducted_offset") or 0))
            rem = int(data["remaining_classes"]) if data.get("remaining_classes") not in (None, "") else None
            min_o = float(data["min_pct_override"]) if data.get("min_pct_override") not in (None, "") else None
            pref_o = float(data["pref_pct_override"]) if data.get("pref_pct_override") not in (None, "") else None
            sb.insert(
                "attendance_baselines",
                {
                    "id": new_id("atb"),
                    "user_id": uid,
                    "subject_id": sid,
                    "session_type": stype,
                    "attended_offset": att_off,
                    "conducted_offset": cond_off,
                    "remaining_classes": rem,
                    "min_pct_override": min_o,
                    "pref_pct_override": pref_o,
                    "updated_at": utc_now_iso(),
                },
                upsert=True,
                on_conflict="user_id,subject_id,session_type",
            )
            self._send_json({"ok": True}, extra_cookies=rc)
            return

        if path == "/api/attendance/records":
            data = self._read_json()
            sid = str(data.get("subject_id") or "").strip()
            if not sid or not sb.select("subjects", columns="id", filters={"id": f"eq.{sid}"}):
                raise ValueError("Valid subject is required.")
            status = str(data.get("status") or "present").strip().lower()
            if status not in ("present", "absent", "cancelled"):
                raise ValueError("Status must be present, absent, or cancelled.")
            stype = str(data.get("session_type") or "lecture").strip().lower()
            if stype not in ("lecture", "tutorial", "practical"):
                stype = "lecture"
            inserted = sb.insert(
                "attendance_records",
                {
                    "id": new_id("atr"),
                    "user_id": uid,
                    "subject_id": sid,
                    "session_date": str(data.get("session_date") or date.today().isoformat()).strip(),
                    "start_time": str(data.get("start_time") or "").strip(),
                    "session_type": stype,
                    "status": status,
                    "notes": str(data.get("notes") or "").strip(),
                    "created_at": utc_now_iso(),
                },
            )
            self._send_json({"record": inserted[0]}, status=201, extra_cookies=rc)
            return

        if path == "/api/attendance/simulate":
            data = self._read_json()
            profile = _ensure_profile(sb, user)
            sid = str(data.get("subject_id") or "").strip()
            attend_next = int(data.get("attend_next") or 0)
            miss_next = int(data.get("miss_next") or 0)
            min_pct = float(data.get("min_pct") or profile.get("min_attendance_pct") or 75.0)
            pref_pct = float(data.get("pref_pct") or profile.get("preferred_attendance_pct") or 80.0)
            rounding = str(profile.get("attendance_rounding") or "exact")
            if sid:
                subs = sb.select("subjects", filters={"id": f"eq.{sid}"})
                if not subs:
                    raise ValueError("Subject not found.")
                recs = sb.select("attendance_records", filters={"subject_id": f"eq.{sid}"})
                bases = sb.select("attendance_baselines", filters={"subject_id": f"eq.{sid}"})
                s_stat = build_attendance_summary(subs, recs, bases, profile)["subjects"][0]
                att, cond = s_stat["attended"], s_stat["conducted"]
                min_pct, pref_pct = s_stat["min_pct"], s_stat["pref_pct"]
            else:
                att = max(0, int(data.get("attended") or 0))
                cond = max(att, int(data.get("conducted") or 0))
            proj = project_attendance(att, cond, attend_next, miss_next, min_pct, pref_pct, rounding)
            self._send_json({"projection": proj, "base": {"attended": att, "conducted": cond, "min_pct": min_pct, "pref_pct": pref_pct}}, extra_cookies=rc)
            return

        self._send_json({"error": "Endpoint not found."}, status=404, extra_cookies=rc)

    # ---------- PUT ----------
    def _route_put(self, sb: SupabaseClient, uid: str, user: dict[str, Any], path: str, rc: list[str]) -> None:
        data = self._read_json()
        if path == "/api/profile":
            self._update_profile_cloud(sb, uid, user, data)
            self._send_json({"profile": _ensure_profile(sb, user)}, extra_cookies=rc)
            return

        m = re.match(r"^/api/subjects/([^/]+)$", path)
        if m:
            updates = {k: data[k] for k in ("name", "code", "credits", "difficulty", "color", "instructor", "target_grade", "notes") if k in data}
            if "difficulty" in updates:
                updates["difficulty"] = max(1, min(5, int(updates["difficulty"])))
            if "credits" in updates:
                updates["credits"] = max(0.5, float(updates["credits"]))
            updates["updated_at"] = utc_now_iso()
            rows = sb.update("subjects", updates, {"id": f"eq.{m.group(1)}"})
            if not rows:
                self._send_json({"error": "Subject not found."}, status=404, extra_cookies=rc)
                return
            self._send_json({"subject": rows[0]}, extra_cookies=rc)
            return

        m = re.match(r"^/api/modules/([^/]+)$", path)
        if m:
            updates = {k: data[k] for k in ("title", "description", "module_number", "order_index") if k in data}
            rows = sb.update("modules", updates, {"id": f"eq.{m.group(1)}"}) if updates else sb.select("modules", filters={"id": f"eq.{m.group(1)}"})
            if not rows:
                self._send_json({"error": "Module not found."}, status=404, extra_cookies=rc)
                return
            self._send_json({"module": rows[0]}, extra_cookies=rc)
            return

        m = re.match(r"^/api/topics/([^/]+)$", path)
        if m:
            tid = m.group(1)
            allowed = ("title", "topic_type", "status", "confidence", "difficulty", "estimated_minutes", "weightage_source", "weightage_score", "prerequisite_topic_id", "practice_total", "practice_done", "notes", "verified")
            updates = {k: data[k] for k in allowed if k in data}
            if "confidence" in updates:
                updates["confidence"] = max(1, min(5, int(updates["confidence"])))
            if "difficulty" in updates:
                updates["difficulty"] = max(1, min(5, int(updates["difficulty"])))
            if "subtopics" in data:
                subs = data["subtopics"]
                updates["subtopics"] = [s.strip() for s in subs.split(",") if s.strip()] if isinstance(subs, str) else subs
            if data.get("status") in ("completed", "confident", "learning"):
                updates["last_studied_at"] = utc_now_iso()
            updates["updated_at"] = utc_now_iso()
            rows = sb.update("topics", updates, {"id": f"eq.{tid}"})
            if not rows:
                self._send_json({"error": "Topic not found."}, status=404, extra_cookies=rc)
                return
            self._send_json({"topic": rows[0]}, extra_cookies=rc)
            return

        m = re.match(r"^/api/study-sessions/([^/]+)$", path)
        if m:
            ssid = m.group(1)
            existing_rows = sb.select("study_sessions", filters={"id": f"eq.{ssid}"})
            if not existing_rows:
                self._send_json({"error": "Study session not found."}, status=404, extra_cookies=rc)
                return
            existing = existing_rows[0]
            updates = {k: data[k] for k in ("plan_date", "start_time", "title", "duration_minutes", "actual_minutes", "status", "learning_objectives", "practice_prompt") if k in data}
            now = utc_now_iso()
            if data.get("status") == "completed":
                updates["completed_at"] = now
                if existing.get("topic_id"):
                    t_rows = sb.select("topics", filters={"id": f"eq.{existing['topic_id']}"})
                    if t_rows:
                        t = t_rows[0]
                        if existing.get("task_type") == "learn" and t["status"] in ("not_started", "learning"):
                            sb.update("topics", {"status": "completed", "last_studied_at": now, "updated_at": now}, {"id": f"eq.{t['id']}"})
                        elif existing.get("task_type") in ("revision", "mock"):
                            sb.update(
                                "topics",
                                {
                                    "confidence": min(5, int(t.get("confidence") or 2) + 1),
                                    "status": "completed" if t["status"] == "needs_revision" else t["status"],
                                    "last_studied_at": now,
                                    "updated_at": now,
                                },
                                {"id": f"eq.{t['id']}"},
                            )
            elif data.get("status") == "planned":
                updates["completed_at"] = None
            updates["updated_at"] = now
            rows = sb.update("study_sessions", updates, {"id": f"eq.{ssid}"})
            self._send_json({"session": rows[0]}, extra_cookies=rc)
            return

        m = re.match(r"^/api/assignments/([^/]+)$", path)
        if m:
            updates = {k: (data[k] or None if k == "subject_id" else data[k]) for k in ("subject_id", "title", "assignment_type", "description", "due_date", "estimated_minutes", "priority", "status") if k in data}
            now = utc_now_iso()
            if data.get("status") == "completed":
                updates["completed_at"] = now
            elif "status" in data:
                updates["completed_at"] = None
            updates["updated_at"] = now
            rows = sb.update("assignments", updates, {"id": f"eq.{m.group(1)}"})
            if not rows:
                self._send_json({"error": "Assignment not found."}, status=404, extra_cookies=rc)
                return
            self._send_json({"assignment": rows[0]}, extra_cookies=rc)
            return

        m = re.match(r"^/api/exams/([^/]+)$", path)
        if m:
            updates = {k: (None if k in ("subject_id", "weightage_percent") and data[k] == "" else data[k]) for k in ("subject_id", "title", "exam_type", "exam_date", "start_time", "syllabus_scope", "weightage_percent", "weightage_source", "notes") if k in data}
            updates["updated_at"] = utc_now_iso()
            rows = sb.update("exams", updates, {"id": f"eq.{m.group(1)}"})
            if not rows:
                self._send_json({"error": "Exam not found."}, status=404, extra_cookies=rc)
                return
            self._send_json({"exam": rows[0]}, extra_cookies=rc)
            return

        m = re.match(r"^/api/results/([^/]+)$", path)
        if m:
            updates = {k: data[k] for k in ("term_label", "semester_number", "subject_name", "subject_code", "credits", "grade", "grade_points", "marks_percent", "is_current") if k in data}
            if "grade" in updates:
                updates["grade"] = str(updates["grade"]).strip().upper()
            rows = sb.update("semester_results", updates, {"id": f"eq.{m.group(1)}"})
            if not rows:
                self._send_json({"error": "Result not found."}, status=404, extra_cookies=rc)
                return
            self._send_json({"result": rows[0]}, extra_cookies=rc)
            return

        self._send_json({"error": "Endpoint not found."}, status=404, extra_cookies=rc)

    # ---------- DELETE ----------
    def _route_delete(self, sb: SupabaseClient, uid: str, path: str, rc: list[str]) -> None:
        if path == "/api/mentor/messages":
            sb.delete("mentor_messages", {"user_id": f"eq.{uid}"})
            self._send_json({"ok": True}, extra_cookies=rc)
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
                deleted = sb.delete(table, {"id": f"eq.{m.group(1)}"})
                if not deleted:
                    self._send_json({"error": "Item not found."}, status=404, extra_cookies=rc)
                    return
                self._send_json({"ok": True}, extra_cookies=rc)
                return

        m = re.match(r"^/api/documents/([^/]+)$", path)
        if m:
            deleted = sb.delete("documents", {"id": f"eq.{m.group(1)}"})
            if not deleted:
                self._send_json({"error": "Document not found."}, status=404, extra_cookies=rc)
                return
            sb.storage_delete(deleted[0]["stored_name"])
            self._send_json({"ok": True}, extra_cookies=rc)
            return

        self._send_json({"error": "Endpoint not found."}, status=404, extra_cookies=rc)

    # ---------- Helpers ----------
    def _update_profile_cloud(self, sb: SupabaseClient, uid: str, user: dict[str, Any], data: dict[str, Any]) -> None:
        current = _ensure_profile(sb, user)
        updates: dict[str, Any] = {}
        for k in ("college_name", "degree", "branch", "year", "semester", "target_sgpa", "target_cgpa", "previous_sgpa", "previous_cgpa", "daily_study_hours", "weekend_study_hours", "preferred_timing", "reminder_lead_hours", "theme", "min_attendance_pct", "preferred_attendance_pct", "attendance_rounding"):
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
                updates[k] = v
        if isinstance(data.get("weekly_timetable"), dict):
            updates["weekly_timetable"] = data["weekly_timetable"]
        if isinstance(data.get("grading_scale"), dict):
            updates["grading_scale"] = data["grading_scale"]
        elif data.get("grading_preset") in GRADING_PRESETS:
            preset = GRADING_PRESETS[data["grading_preset"]]
            updates["grading_scale"] = preset
            if "target_sgpa" not in data and float(current.get("target_sgpa") or 0) > preset["max_points"]:
                updates["target_sgpa"] = preset["default_target_sgpa"]
                updates["target_cgpa"] = preset["default_target_cgpa"]
        if "reminders_enabled" in data:
            updates["reminders_enabled"] = bool(data["reminders_enabled"])
        if "onboarding_completed" in data:
            updates["onboarding_completed"] = bool(data["onboarding_completed"])
        if updates:
            updates["updated_at"] = utc_now_iso()
            sb.update("profiles", updates, {"user_id": f"eq.{uid}"})

    def _handle_upload_cloud(self, sb: SupabaseClient, uid: str, rc: list[str]) -> None:
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype.lower():
            raise ValueError("Expected multipart/form-data upload.")
        body = self._read_body(MAX_CLOUD_UPLOAD_BYTES)
        fields, files = _parse_multipart(ctype, body)
        if not files:
            raise ValueError("No file provided in upload.")

        f = files[0]
        raw_data: bytes = f["data"]
        if not raw_data:
            raise ValueError("Uploaded file is empty.")
        orig_name = Path(f["filename"] or "document.txt").name
        doc_type = (fields.get("doc_type") or "syllabus").strip()
        subject_id = (fields.get("subject_id") or "").strip() or None
        subject_name = "General"
        if subject_id:
            s_rows = sb.select("subjects", columns="name", filters={"id": f"eq.{subject_id}"})
            if not s_rows:
                raise ValueError("Selected subject not found.")
            subject_name = s_rows[0]["name"]

        doc_id = new_id("doc")
        object_path = f"{uid}/{doc_id}_{_safe_filename(orig_name)}"
        mime = f["content_type"] or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"

        # Extract directly via Gemini Vision first when configured (best table/photo accuracy!),
        # otherwise use fast O(N) native parser + heuristic unit/table analyzer.
        tmp_path = Path("/tmp") / f"{doc_id}_{_safe_filename(orig_name)}"
        ext_res: dict[str, Any] = {"text": "", "page_count": 0, "warnings": [], "method": "none", "status": "needs_ocr"}
        vision_struct: dict[str, Any] | None = None
        try:
            tmp_path.write_bytes(raw_data)
            if get_ai_status()["provider"] == "gemini" and doc_type == "syllabus" and (mime == "application/pdf" or mime.startswith("image/")):
                vision_struct = extract_syllabus_from_file_with_gemini(tmp_path, mime, subject_name, doc_type)
            try:
                ext_res = extract_document(tmp_path, orig_name)
            except Exception as parse_exc:
                ext_res = {
                    "text": "",
                    "page_count": 0,
                    "warnings": [f"Automatic text extraction encountered an issue ({parse_exc}). File saved safely — add modules manually or enable GEMINI_API_KEY for OCR."],
                    "method": "parser_error",
                    "status": "needs_ocr",
                }
            text = ext_res.get("text", "")
            warnings = list(ext_res.get("warnings") or [])
            method = ext_res.get("method", "native")
            status = ext_res.get("status", "partial")

            if not text.strip() and not vision_struct and get_ai_status()["provider"] == "gemini":
                if mime == "application/pdf" or mime.startswith("image/"):
                    ocr_txt = ocr_file_with_gemini(tmp_path, mime)
                    if ocr_txt:
                        text = ocr_txt
                        method = "gemini_ocr"
                        status = "partial"
                        warnings.append("Text extracted via Gemini multimodal OCR — please verify formulas and topic titles.")
        finally:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except Exception:
                pass

        # Clean NUL bytes that Postgres TEXT columns reject!
        text = text.replace("\x00", "")

        # Upload binary to private Supabase Storage bucket (RLS enforced)
        sb.storage_upload(object_path, raw_data, content_type=mime)

        if vision_struct and vision_struct.get("modules"):
            modules_extracted = vision_struct["modules"]
            warnings = [w for w in warnings if "OCR" not in w and "no readable text" not in w.lower()]
            warnings.extend(vision_struct.get("warnings") or [])
            method = "gemini_vision"
            status = "extracted"
            ai_struct = vision_struct
        else:
            ai_struct = extract_syllabus_with_ai(text, subject_name, doc_type) if text.strip() else None
            if ai_struct and ai_struct.get("modules"):
                modules_extracted = ai_struct["modules"]
                warnings.extend(ai_struct.get("warnings") or [])
                method = f"{method}+{ai_struct.get('method', 'ai')}"
            else:
                heur = parse_syllabus_heuristic(text, doc_type)
                modules_extracted = heur["modules"]
                warnings.extend(heur.get("warnings") or [])

        pyq_hits: list[dict[str, Any]] = []
        if doc_type == "pyq" and subject_id and text.strip():
            existing_topics = sb.select("topics", filters={"subject_id": f"eq.{subject_id}"})
            pyq_hits = analyze_pyq_against_topics(text, existing_topics)
            now = utc_now_iso()
            for hit in pyq_hits:
                sb.update("topics", {"weightage_source": "pyq", "weightage_score": hit["weightage_score"], "updated_at": now}, {"id": f"eq.{hit['topic_id']}"})

        detected_subject = detect_subject_meta(text, orig_name)
        if ai_struct:
            if ai_struct.get("subject_name"):
                detected_subject["name"] = str(ai_struct["subject_name"]).strip()
            if ai_struct.get("subject_code"):
                detected_subject["code"] = str(ai_struct["subject_code"]).strip().upper()
            if ai_struct.get("credits"):
                detected_subject["credits"] = ai_struct["credits"]
        metadata = {
            "extracted_modules_count": len(modules_extracted),
            "extracted_topics_count": sum(len(m.get("topics") or []) for m in modules_extracted),
            "pyq_hits": pyq_hits,
            "preview_modules": modules_extracted,
            "detected_subject": detected_subject,
        }
        sb.insert(
            "documents",
            {
                "id": doc_id,
                "user_id": uid,
                "subject_id": subject_id,
                "filename": orig_name,
                "stored_name": object_path,
                "mime_type": mime,
                "doc_type": doc_type,
                "file_size": len(raw_data),
                "extraction_status": status,
                "extraction_method": method,
                "page_count": int(ext_res.get("page_count") or 0),
                "extracted_text": text[:100_000],
                "warnings": warnings,
                "metadata": metadata,
                "created_at": utc_now_iso(),
            },
        )
        chunks = chunk_text(text)
        if chunks:
            sb.insert(
                "document_chunks",
                [
                    {
                        "id": new_id("chk"),
                        "user_id": uid,
                        "document_id": doc_id,
                        "subject_id": subject_id,
                        "chunk_index": idx,
                        "page_label": ch["page_label"],
                        "content": ch["content"],
                    }
                    for idx, ch in enumerate(chunks[:150])
                ],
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
            extra_cookies=rc,
        )

    def _build_analytics_cloud(self, sb: SupabaseClient, user: dict[str, Any]) -> dict[str, Any]:
        today = date.today()
        profile = _ensure_profile(sb, user)
        subjects = _enrich_subjects(sb)
        topics = sb.select("topics")
        assignments = sb.select("assignments")
        exams = sb.select("exams", order="exam_date.asc")
        gpa = compute_gpa(sb.select("semester_results"), profile["grading_scale"])

        week_start = today - timedelta(days=6)
        week_rows = sb.select("study_sessions", filters={"plan_date": f"gte.{week_start.isoformat()}", "and": f"(plan_date.lte.{today.isoformat()})"})
        daily_stats = []
        total_planned_week = 0
        total_done_week = 0
        for i in range(6, -1, -1):
            d = today - timedelta(days=i)
            iso = d.isoformat()
            day_rows = [r for r in week_rows if r.get("plan_date") == iso]
            pm = sum(int(r.get("duration_minutes") or 0) for r in day_rows)
            dm = sum(int(r.get("duration_minutes") or 0) for r in day_rows if r.get("status") == "completed")
            total_planned_week += pm
            total_done_week += dm
            daily_stats.append({"date": iso, "label": d.strftime("%a"), "planned_minutes": pm, "completed_minutes": dm, "completion_rate": round((dm / pm) * 100) if pm > 0 else 0})
        streak = 0
        for ds in reversed(daily_stats):
            if ds["completed_minutes"] > 0:
                streak += 1
            else:
                break

        today_rows = [r for r in week_rows if r.get("plan_date") == today.isoformat()]
        today_planned = sum(int(r.get("duration_minutes") or 0) for r in today_rows)
        today_done = sum(int(r.get("duration_minutes") or 0) for r in today_rows if r.get("status") == "completed")

        total_topics = len(topics)
        completed_topics = sum(1 for t in topics if t["status"] in ("completed", "confident"))
        confident_topics = sum(1 for t in topics if t["status"] == "confident")
        needs_rev_topics = sum(1 for t in topics if t["status"] == "needs_revision")
        syllabus_pct = round((completed_topics / total_topics) * 100) if total_topics else 0
        revision_coverage = round((confident_topics / max(1, completed_topics)) * 100) if completed_topics else 0

        open_a = [a for a in assignments if a.get("status") != "completed"]
        done_a = [a for a in assignments if a.get("status") == "completed"]
        overdue_a = [a for a in open_a if (a.get("due_date") or "") < today.isoformat()]
        missed_sessions = len(sb.select("study_sessions", columns="id", filters={"or": f"(status.eq.missed,and(status.eq.planned,plan_date.lt.{today.isoformat()}))"}))
        weak_subjects = sorted([s for s in subjects if s["topic_count"] > 0], key=lambda s: (s["avg_confidence"], s["progress_percent"]))[:3]
        upcoming_exams = [{**e, "days_remaining": (date.fromisoformat(e["exam_date"]) - today).days} for e in exams if (e.get("exam_date") or "") >= today.isoformat()]
        weekly_rate = round((total_done_week / total_planned_week) * 100) if total_planned_week > 0 else 0

        if not subjects:
            verdict = {"status": "getting_started", "label": "Getting Started", "message": "Add your subjects and upload a syllabus to activate personalized cloud tracking."}
        else:
            score = 40 * (syllabus_pct / 100) + 30 * (weekly_rate / 100 if total_planned_week > 0 else 0.5) + 20 * (1.0 - min(1.0, len(overdue_a) * 0.35)) + 10 * (1.0 - min(1.0, missed_sessions * 0.15))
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

    def _import_backup_cloud(self, sb: SupabaseClient, uid: str, user: dict[str, Any], data: dict[str, Any]) -> dict[str, int]:
        if isinstance(data.get("profile"), dict):
            self._update_profile_cloud(sb, uid, user, data["profile"])
        id_map: dict[str, str] = {}
        now = utc_now_iso()
        sub_rows, mod_rows, top_rows, asg_rows, exm_rows, res_rows = [], [], [], [], [], []
        for s in data.get("subjects") or []:
            nid = new_id("sub")
            if s.get("id"):
                id_map[s["id"]] = nid
            sub_rows.append({"id": nid, "user_id": uid, "name": s.get("name", "Subject"), "code": s.get("code", ""), "credits": float(s.get("credits") or 3), "difficulty": int(s.get("difficulty") or 3), "color": s.get("color") or "#4f46e5", "instructor": s.get("instructor", ""), "target_grade": s.get("target_grade", ""), "notes": s.get("notes", ""), "created_at": now, "updated_at": now})
        for mod in data.get("modules") or []:
            sid = id_map.get(mod.get("subject_id", ""))
            if not sid:
                continue
            nid = new_id("mod")
            if mod.get("id"):
                id_map[mod["id"]] = nid
            mod_rows.append({"id": nid, "user_id": uid, "subject_id": sid, "title": mod.get("title", "Module"), "module_number": int(mod.get("module_number") or 1), "description": mod.get("description", ""), "order_index": int(mod.get("order_index") or 0), "created_at": now})
        for t in data.get("topics") or []:
            sid = id_map.get(t.get("subject_id", ""))
            mid = id_map.get(t.get("module_id", ""))
            if not sid or not mid:
                continue
            subs = t.get("subtopics")
            if subs is None and t.get("subtopics_json"):
                try:
                    subs = json.loads(t["subtopics_json"])
                except Exception:
                    subs = []
            top_rows.append({"id": new_id("top"), "user_id": uid, "subject_id": sid, "module_id": mid, "title": t.get("title", "Topic"), "subtopics": subs or [], "topic_type": t.get("topic_type", "concept"), "status": t.get("status", "not_started"), "confidence": int(t.get("confidence") or 2), "difficulty": int(t.get("difficulty") or 3), "estimated_minutes": int(t.get("estimated_minutes") or 45), "weightage_source": t.get("weightage_source", "estimated"), "weightage_score": float(t.get("weightage_score") or 1.0), "practice_total": int(t.get("practice_total") or 5), "practice_done": int(t.get("practice_done") or 0), "notes": t.get("notes", ""), "verified": bool(t.get("verified", True)), "order_index": int(t.get("order_index") or 0), "created_at": now, "updated_at": now})
        for a in data.get("assignments") or []:
            sid = id_map.get(a.get("subject_id", "")) if a.get("subject_id") else None
            asg_rows.append({"id": new_id("asg"), "user_id": uid, "subject_id": sid, "title": a.get("title", "Assignment"), "assignment_type": a.get("assignment_type", "homework"), "description": a.get("description", ""), "due_date": a.get("due_date", date.today().isoformat()), "estimated_minutes": int(a.get("estimated_minutes") or 90), "priority": a.get("priority", "medium"), "status": a.get("status", "todo"), "completed_at": a.get("completed_at"), "created_at": now, "updated_at": now})
        for e in data.get("exams") or []:
            sid = id_map.get(e.get("subject_id", "")) if e.get("subject_id") else None
            exm_rows.append({"id": new_id("exm"), "user_id": uid, "subject_id": sid, "title": e.get("title", "Exam"), "exam_type": e.get("exam_type", "endsem"), "exam_date": e.get("exam_date", date.today().isoformat()), "start_time": e.get("start_time", ""), "syllabus_scope": e.get("syllabus_scope", ""), "weightage_percent": e.get("weightage_percent"), "weightage_source": e.get("weightage_source", "estimated"), "notes": e.get("notes", ""), "created_at": now, "updated_at": now})
        for r in data.get("semester_results") or []:
            res_rows.append({"id": new_id("res"), "user_id": uid, "term_label": r.get("term_label", "Semester 1"), "semester_number": int(r.get("semester_number") or 1), "subject_name": r.get("subject_name", "Course"), "subject_code": r.get("subject_code", ""), "credits": float(r.get("credits") or 3), "grade": r.get("grade", "AA"), "grade_points": r.get("grade_points"), "marks_percent": r.get("marks_percent"), "is_current": bool(r.get("is_current")), "created_at": now})
        if sub_rows:
            sb.insert("subjects", sub_rows)
        if mod_rows:
            sb.insert("modules", mod_rows)
        if top_rows:
            sb.insert("topics", top_rows)
        if asg_rows:
            sb.insert("assignments", asg_rows)
        if exm_rows:
            sb.insert("exams", exm_rows)
        if res_rows:
            sb.insert("semester_results", res_rows)
        return {"subjects": len(sub_rows), "modules": len(mod_rows), "topics": len(top_rows), "assignments": len(asg_rows), "exams": len(exm_rows), "results": len(res_rows)}
