"""Comprehensive end-to-end tests for Campus OS.

Spins up the real HTTP server against an isolated temporary SQLite database and
verifies every requirement listed in the project brief.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
import zlib
from datetime import date, timedelta
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))

os.environ["CAMPUS_OS_QUIET"] = "1"

import db
import server


class Client:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.cookie = ""

    def request(self, method: str, path: str, data: dict | None = None, raw_body: bytes | None = None, content_type: str | None = None):
        url = self.base_url + path
        headers = {}
        if self.cookie:
            headers["Cookie"] = self.cookie
        body = None
        if raw_body is not None:
            body = raw_body
            if content_type:
                headers["Content-Type"] = content_type
        elif data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                sc = resp.headers.get("Set-Cookie")
                if sc and "campus_os_session=" in sc:
                    self.cookie = sc.split(";", 1)[0]
                raw = resp.read()
                ct = resp.headers.get("Content-Type", "")
                if "application/json" in ct:
                    return resp.status, json.loads(raw.decode("utf-8")), resp.headers
                return resp.status, raw.decode("utf-8", errors="replace"), resp.headers
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = raw.decode("utf-8", errors="replace")
            return e.code, payload, e.headers

    def upload(self, path: str, filename: str, file_bytes: bytes, fields: dict[str, str], mime: str = "application/octet-stream"):
        boundary = "----CampusOSTestBoundary7MA4YWxkTrZu0gW"
        parts = []
        for k, v in fields.items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n".encode("utf-8")
            + file_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)
        return self.request("POST", path, raw_body=body, content_type=f"multipart/form-data; boundary={boundary}")


def make_synthetic_pdf(text_lines: list[str], include_blank_scanned_page: bool = True) -> bytes:
    """Build a valid multi-page PDF with real FlateDecode text stream + optional blank/image page."""
    stream_cmds = ["BT", "/F1 12 Tf", "72 720 Td"]
    for i, ln in enumerate(text_lines):
        escaped = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if i > 0:
            stream_cmds.append("0 -18 Td")
        stream_cmds.append(f"({escaped}) Tj")
    stream_cmds.append("ET")
    compressed = zlib.compress("\n".join(stream_cmds).encode("latin-1"))

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        (b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>\nendobj\n" if include_blank_scanned_page else b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"),
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Filter /FlateDecode /Length " + str(len(compressed)).encode() + b" >>\nstream\n" + compressed + b"\nendstream\nendobj\n",
    ]
    if include_blank_scanned_page:
        objs.append(b"5 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << /XObject << /Im1 6 0 R >> >> >>\nendobj\n")
        objs.append(b"6 0 obj\n<< /Type /XObject /Subtype /Image /Filter /DCTDecode /Length 4 >>\nstream\nABCD\nendstream\nendobj\n")
    return b"%PDF-1.4\n" + b"".join(objs) + b"%%EOF\n"


def make_synthetic_docx(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
        xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def make_synthetic_pptx(slides: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i, txt in enumerate(slides, 1):
            xml = f'<?xml version="1.0" encoding="UTF-8"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{txt}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
            zf.writestr(f"ppt/slides/slide{i}.xml", xml)
    return buf.getvalue()


def run_all() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db.configure_paths(tmp)
        srv = server.create_server("127.0.0.1", 0)
        port = srv.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        try:
            # 1) Static & health check
            anon = Client(base)
            st, html, _ = anon.request("GET", "/")
            assert st == 200 and "Campus OS" in html, f"Static index failed: {st}"
            st, health, _ = anon.request("GET", "/api/health")
            assert st == 200 and health["ok"] is True

            # Unauthenticated access blocked
            st, _, _ = anon.request("GET", "/api/subjects")
            assert st == 401, f"Expected 401 for anon, got {st}"

            # 2) Register User A & verify default KJSCE 10-point grading scale
            alice = Client(base)
            st, res, _ = alice.request("POST", "/api/auth/register", {"name": "Alice Eng", "email": "alice@uni.edu", "password": "password123"})
            assert st == 201 and res["profile"]["grading_scale"]["id"] == "kjsce_10" and res["profile"]["grading_scale"]["max_points"] == 10.0, f"Default scale wrong: {res}"

            # Onboarding with initial subjects & timetable
            today = date.today()
            exam_soon = (today + timedelta(days=10)).isoformat()
            exam_later = (today + timedelta(days=40)).isoformat()
            st, ob, _ = alice.request(
                "POST",
                "/api/onboarding/complete",
                {
                    "college_name": "K. J. Somaiya College of Engineering",
                    "degree": "B.Tech",
                    "branch": "Computer Engineering",
                    "year": 2,
                    "semester": 3,
                    "daily_study_hours": 3.0,
                    "weekend_study_hours": 4.0,
                    "preferred_timing": "evening",
                    "target_sgpa": 9.5,
                    "weekly_timetable": {"Monday": [{"subject": "Math Lecture", "start": "09:00", "end": "10:00"}]},
                    "initial_subjects": [
                        {"name": "Engineering Mathematics", "code": "MA201", "credits": 4, "difficulty": 5, "exam_date": exam_soon},
                        {"name": "C Programming", "code": "CS202", "credits": 3, "difficulty": 3, "exam_date": exam_later},
                    ],
                },
            )
            assert st == 200 and ob["profile"]["onboarding_completed"] is True
            subjects = {s["name"]: s for s in ob["subjects"]}
            math_id = subjects["Engineering Mathematics"]["id"]
            c_id = subjects["C Programming"]["id"]

            # 3) Real PDF upload with 1 readable page + 1 scanned/image page -> must WARN, never silently skip!
            pdf_bytes = make_synthetic_pdf(
                [
                    "Module 1: Matrices and Eigenvalues",
                    "- Rank of a Matrix: echelon form, normal form",
                    "- Eigenvalues and Eigenvectors numerical problems",
                    "- Cayley-Hamilton Theorem derivation and inverse",
                    "Module 2: Differential Equations",
                    "- Exact differential equations and integrating factors",
                ],
                include_blank_scanned_page=True,
            )
            st, up, _ = alice.upload("/api/documents/upload", "math_syllabus.pdf", pdf_bytes, {"subject_id": math_id, "doc_type": "syllabus"}, "application/pdf")
            assert st == 201, f"PDF upload failed: {st} {up}"
            doc = up["document"]
            assert doc["extraction_status"] == "partial", f"Expected partial status for scanned page warning, got {doc}"
            assert any("blank, scanned" in w or "scanned" in w.lower() for w in doc["warnings"]), f"Missing scanned warning: {doc['warnings']}"
            assert len(doc["extracted_modules"]) >= 2, f"Expected >=2 modules extracted from PDF: {doc['extracted_modules']}"

            # Edit extracted syllabus before applying!
            edited_mods = doc["extracted_modules"]
            edited_mods[0]["topics"][0]["title"] = "Rank of Matrix (Verified)"
            st, app_res, _ = alice.request("POST", f"/api/documents/{doc['id']}/apply-syllabus", {"subject_id": math_id, "modules": edited_mods})
            assert st == 200 and app_res["topics_created"] >= 3, f"apply-syllabus failed: {st} {app_res}"

            # Verify edit persisted
            st, math_det, _ = alice.request("GET", f"/api/subjects/{math_id}")
            titles = [t["title"] for m in math_det["modules"] for t in m["topics"]]
            assert "Rank of Matrix (Verified)" in titles, f"Edited topic not persisted: {titles}"

            # Also verify DOCX & PPTX extraction
            docx_bytes = make_synthetic_docx(["Module 1: Pointers and Structures", "- Structures in C: nested structures, arrays of structures", "- Dynamic memory allocation programming"])
            st, dup, _ = alice.upload("/api/documents/upload", "c_notes.docx", docx_bytes, {"subject_id": c_id, "doc_type": "syllabus"}, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            assert st == 201 and dup["document"]["extracted_modules"], f"DOCX extraction failed: {dup}"
            alice.request("POST", f"/api/documents/{dup['document']['id']}/apply-syllabus", {"subject_id": c_id, "modules": dup["document"]["extracted_modules"]})

            pptx_bytes = make_synthetic_pptx(["Unit 1: File Handling\n- Sequential files and random access"])
            st, pup, _ = alice.upload("/api/documents/upload", "c_slides.pptx", pptx_bytes, {"subject_id": c_id, "doc_type": "ppt"})
            assert st == 201 and pup["document"]["page_count"] == 1 and "File Handling" in pup["document"]["extracted_text_preview"]

            # PYQ upload boosts topic evidence
            pyq_text = b"Q1. Find eigenvalues and eigenvectors of the given 3x3 matrix. Q2. Verify Cayley-Hamilton theorem."
            st, pyq_up, _ = alice.upload("/api/documents/upload", "math_pyq_2025.txt", pyq_text, {"subject_id": math_id, "doc_type": "pyq"}, "text/plain")
            assert st == 201 and len(pyq_up["document"]["pyq_hits"]) >= 1, f"PYQ hits missing: {pyq_up}"

            # 4) Assignment deadline influences scheduling
            due_soon = (today + timedelta(days=2)).isoformat()
            st, asg_res, _ = alice.request("POST", "/api/assignments", {"subject_id": c_id, "title": "C Struct Lab Journal", "assignment_type": "journal", "due_date": due_soon, "estimated_minutes": 60, "priority": "high"})
            assert st == 201

            # 5) Generate weighted daily study plan from actual syllabus
            st, plan, _ = alice.request("POST", "/api/study-plan/generate", {"days": 7})
            assert st == 200 and plan["created_count"] > 0, f"Plan generation failed: {plan}"
            assert any(s["task_type"] == "assignment" and "C Struct Lab Journal" in s["title"] for s in plan["sessions"]), "Assignment deadline did not influence study schedule!"
            # Math (diff 5, 4cr, exam in 10d, PYQ hits) should get MORE minutes than C (diff 3, 3cr, exam in 40d)
            sm = plan["subject_minutes"]
            assert sm.get("Engineering Mathematics", 0) >= sm.get("C Programming", 0), f"Expected non-equal weighting favoring Math: {sm}"

            # 6) Complete a session & verify persistence
            first_sess = plan["sessions"][0]
            st, upd, _ = alice.request("PUT", f"/api/study-sessions/{first_sess['id']}", {"status": "completed"})
            assert st == 200 and upd["session"]["status"] == "completed"
            st, reloaded, _ = alice.request("GET", f"/api/study-plan?start={today.isoformat()}&end={(today + timedelta(days=6)).isoformat()}")
            matched = [s for s in reloaded["sessions"] if s["id"] == first_sess["id"]]
            assert matched and matched[0]["status"] == "completed", "Completed session did not persist!"

            # 7) Adaptive rescheduling: mark 3 sessions missed -> redistributed across multiple days (never dumped onto tomorrow!)
            to_miss = [s for s in reloaded["sessions"] if s["status"] == "planned"][:3]
            for s in to_miss:
                alice.request("PUT", f"/api/study-sessions/{s['id']}", {"status": "missed"})
            st, resched, _ = alice.request("POST", "/api/study-plan/reschedule", {"horizon_days": 14})
            assert st == 200 and resched["moved_count"] + resched["overflow_count"] == len(to_miss), f"Reschedule mismatch: {resched}"
            # Verify no single day received more than 2 rescheduled sessions in pass 1 (unless impossible)
            assert max(resched["distribution"].values(), default=0) <= 2, f"Missed tasks dumped on one day: {resched['distribution']}"

            # 8) SGPA/CGPA calculations — verify KJSCE 10-point scale (auto % mapping + letter grades) AND US 4.0 switch
            alice.request("POST", "/api/results", {"term_label": "Sem 1", "semester_number": 1, "subject_name": "Math I", "credits": 4, "marks_percent": 96})  # AP = 10
            alice.request("POST", "/api/results", {"term_label": "Sem 1", "semester_number": 1, "subject_name": "Physics", "credits": 3, "grade": "AA"})  # AA = 10
            alice.request("POST", "/api/results", {"term_label": "Sem 1", "semester_number": 1, "subject_name": "Chemistry", "credits": 3, "marks_percent": 78})  # AB = 9
            alice.request("POST", "/api/results", {"term_label": "Sem 1", "semester_number": 1, "subject_name": "C Prog", "credits": 2, "grade": "BB"})  # BB = 8
            alice.request("POST", "/api/results", {"term_label": "Sem 1", "semester_number": 1, "subject_name": "Drawing", "credits": 2, "grade": "XX"})  # Absent -> excluded from denominator!
            st, rk, _ = alice.request("GET", "/api/results")
            expected_kjsce = round((4 * 10.0 + 3 * 10.0 + 3 * 9.0 + 2 * 8.0) / 12, 2)  # 113 / 12 = 9.42 (XX excluded!)
            assert rk["summary"]["cgpa"] == expected_kjsce, f"KJSCE GPA math wrong: got {rk['summary']['cgpa']} expected {expected_kjsce}"
            assert rk["summary"]["total_credits"] == 12.0, f"XX credits should be excluded: {rk['summary']}"
            assert len(rk["summary"]["excluded_results"]) == 1 and rk["summary"]["excluded_results"][0]["subject_name"] == "Drawing"
            assert any(r["grade"] == "AP" for r in rk["results"]), f"96% did not auto-map to AP: {rk['results']}"
            assert any(r["grade"] == "AB" for r in rk["results"]), f"78% did not auto-map to AB: {rk['results']}"

            # Verify US 4.0 scale preset switching also works cleanly
            alice.request("PUT", "/api/profile", {"grading_preset": "us_4_0"})
            for r in rk["results"]:
                alice.request("DELETE", f"/api/results/{r['id']}")
            alice.request("POST", "/api/results", {"term_label": "Sem 1", "semester_number": 1, "subject_name": "Calc I", "credits": 4, "grade": "A"})
            alice.request("POST", "/api/results", {"term_label": "Sem 1", "semester_number": 1, "subject_name": "Physics", "credits": 3, "grade": "B+"})
            st, r4, _ = alice.request("GET", "/api/results")
            expected_4 = round((4 * 4.0 + 3 * 3.3) / 7, 2)  # 3.70
            assert r4["summary"]["cgpa"] == expected_4, f"4.0 GPA math wrong: got {r4['summary']['cgpa']} expected {expected_4}"

            # Switch back to KJSCE 10-point scale
            alice.request("PUT", "/api/profile", {"grading_preset": "kjsce_10"})

            # 9) Grounded AI Mentor — answers from syllabus & refuses unknown topic
            st, m1, _ = alice.request("POST", "/api/mentor/ask", {"question": "What should I study today?"})
            assert st == 200 and m1["answer"]
            st, m2, _ = alice.request("POST", "/api/mentor/ask", {"question": "Explain astrophysics black holes quantum gravity"})
            assert st == 200 and "could not find evidence" in m2["answer"].lower(), f"Mentor hallucinated unknown topic: {m2['answer']}"
            st, m3, _ = alice.request("POST", "/api/mentor/ask", {"question": "Analyse my previous year question papers"})
            assert st == 200 and "pyq" in m3["answer"].lower() and m3["citations"], f"Mentor PYQ check failed: {m3}"

            # 10) Analytics, Notifications, ICS Calendar, Backup JSON
            st, ana, _ = alice.request("GET", "/api/analytics")
            assert st == 200 and "verdict" in ana and ana["syllabus"]["total_topics"] >= 4
            st, notifs, _ = alice.request("GET", "/api/notifications")
            assert st == 200 and len(notifs["notifications"]) >= 1
            st, ics, _ = alice.request("GET", "/api/calendar/export.ics")
            assert st == 200 and "BEGIN:VCALENDAR" in ics and "EXAM:" in ics and "DUE:" in ics
            st, bkp, _ = alice.request("GET", "/api/export/backup.json")
            assert st == 200 and len(bkp["subjects"]) == 2

            # 11) STRICT MULTI-USER DATA ISOLATION: User B cannot view/modify/delete User A's data!
            bob = Client(base)
            st, _, _ = bob.request("POST", "/api/auth/register", {"name": "Bob Student", "email": "bob@uni.edu", "password": "password456"})
            assert st == 201
            st, b_subs, _ = bob.request("GET", "/api/subjects")
            assert st == 200 and b_subs["subjects"] == [], "Isolation leak: Bob saw Alice's subjects!"
            st, _, _ = bob.request("GET", f"/api/subjects/{math_id}")
            assert st == 404, f"Isolation leak: Bob accessed Alice's subject detail ({st})!"
            st, _, _ = bob.request("DELETE", f"/api/subjects/{math_id}")
            assert st == 404, f"Isolation leak: Bob deleted Alice's subject ({st})!"
            st, _, _ = bob.request("GET", f"/api/documents/{doc['id']}/download")
            assert st == 404, f"Isolation leak: Bob downloaded Alice's document ({st})!"
            st, _, _ = bob.request("PUT", f"/api/assignments/{asg_res['assignment']['id']}", {"status": "completed"})
            assert st == 404, f"Isolation leak: Bob updated Alice's assignment ({st})!"

            # Import Alice's backup into Bob's account -> creates isolated copies
            st, imp, _ = bob.request("POST", "/api/import/backup.json", bkp)
            assert st == 200 and imp["subjects"] == 2 and imp["topics"] >= 4

            # 12) Smart Attendance Intelligence — exact math, cancelled exclusion, edge cases, simulator, isolation
            import attendance as att_mod
            # Zero classes edge case
            z = att_mod.analyze_bucket(0, 0, 75, 80)
            assert z["current_pct"] is None and z["can_miss_min"] == 0 and z["must_attend_min"] == 0
            # Impossible 100% target edge case
            imp100 = att_mod.analyze_bucket(9, 10, 100, 100)
            assert imp100["must_attend_min_info"]["impossible"] is True and imp100["can_miss_min"] == 0
            # Exact boundary: A=18, C=20 (90%):
            #   75%: floor(18/0.75 - 20) = floor(24 - 20) = 4 -> 18/24 = 75.0%
            #   80%: floor(18/0.80 - 20) = floor(22.5 - 20) = 2 -> 18/22 = 81.82%
            b90 = att_mod.analyze_bucket(18, 20, 75, 80)
            assert b90["can_miss_min"] == 4 and b90["can_miss_pref"] == 2, f"Skip math wrong: {b90}"
            # Recovery below 75%: A=14, C=20 (70%):
            #   75%: ceil((0.75*20 - 14)/0.25) = ceil(1/0.25) = 4 -> 18/24 = 75.0%
            #   80%: ceil((0.80*20 - 14)/0.20) = ceil(2/0.20) = 10 -> 24/30 = 80.0%
            b70 = att_mod.analyze_bucket(14, 20, 75, 80)
            assert b70["must_attend_min"] == 4 and b70["must_attend_pref"] == 10, f"Recovery math wrong: {b70}"

            # API end-to-end with cancelled exclusion & component breakdown
            st, _ = alice.request("POST", "/api/attendance/baseline", {"subject_id": math_id, "session_type": "all", "attended_offset": 17, "conducted_offset": 19, "remaining_classes": 12})[:2]
            assert st == 200
            alice.request("POST", "/api/attendance/records", {"subject_id": math_id, "session_date": today.isoformat(), "session_type": "lecture", "status": "present"})
            alice.request("POST", "/api/attendance/records", {"subject_id": math_id, "session_date": today.isoformat(), "session_type": "lecture", "status": "cancelled"})  # MUST NOT count!
            st, att_res, _ = alice.request("GET", "/api/attendance")
            assert st == 200
            math_att = next(x for x in att_res["subjects"] if x["subject_id"] == math_id)
            assert math_att["attended"] == 18 and math_att["conducted"] == 20 and math_att["cancelled"] == 1, f"Cancelled counted wrongly: {math_att}"
            assert math_att["can_miss_min"] == 4 and math_att["can_miss_pref"] == 2
            # Simulator check: miss next 5 -> 18/25 = 72.0% (below 75%)
            st, sim, _ = alice.request("POST", "/api/attendance/simulate", {"subject_id": math_id, "attend_next": 0, "miss_next": 5})
            assert st == 200 and sim["projection"]["raw_percent"] == 72.0 and sim["projection"]["status"] == "below_min"
            # User B cannot access Alice's attendance records
            st, b_att, _ = bob.request("GET", "/api/attendance")
            assert st == 200 and all(x["subject_id"] != math_id for x in b_att["subjects"])

            # 13) Auto-detect & one-click Auto-Create Subject from uploaded syllabus (no pre-existing subject needed!)
            chem_syl = b"Course Code: CH101\nSubject: Engineering Chemistry\nModule 1: Water Treatment\n- Lime soda process\n- Reverse osmosis"
            st, cup, _ = bob.upload("/api/documents/upload", "CH101_Chemistry_Syllabus.txt", chem_syl, {"doc_type": "syllabus"}, "text/plain")
            assert st == 201, f"Auto-detect upload failed: {st} {cup}"
            det = cup["document"].get("detected_subject") or {}
            assert det.get("code") == "CH101" and "Chemistry" in (det.get("name") or ""), f"Subject detection wrong: {det}"
            st, auto_app, _ = bob.request("POST", f"/api/documents/{cup['document']['id']}/apply-syllabus", {"subject_id": "__new__", "new_subject_name": det["name"], "new_subject_code": det["code"], "new_subject_credits": 4, "modules": cup["document"]["extracted_modules"]})
            assert st == 200 and auto_app["created_subject"]["name"] == "Engineering Chemistry" and auto_app["topics_created"] >= 2, f"Auto-create subject failed: {auto_app}"

            print("ALL 13 END-TO-END VERIFICATION SUITES PASSED!")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    run_all()
