"""Optional server-side AI provider adapter + strictly grounded offline mentor.

Reads GEMINI_API_KEY / OPENAI_API_KEY strictly from server environment or .env.
Keys are never returned to the frontend. When no API key is configured, every
feature falls back cleanly to a deterministic, strictly grounded engine that
cites only the student's actual uploaded syllabus/notes and database state.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ENV_LOADED = False


def load_dotenv(env_path: Path | None = None) -> None:
    global ENV_LOADED
    if ENV_LOADED and env_path is None:
        return
    path = env_path or (Path(__file__).resolve().parent / ".env")
    if path.exists():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
        except Exception:
            pass
    ENV_LOADED = True


def get_ai_status() -> dict[str, Any]:
    load_dotenv()
    gemini_key = bool(os.environ.get("GEMINI_API_KEY", "").strip())
    openai_key = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    if gemini_key:
        return {
            "configured": True,
            "provider": "gemini",
            "model": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
            "ocr_supported": True,
            "label": "Google Gemini (Server-side)",
        }
    if openai_key:
        return {
            "configured": True,
            "provider": "openai",
            "model": os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
            "ocr_supported": False,
            "label": "OpenAI (Server-side)",
        }
    return {
        "configured": False,
        "provider": "offline_grounded",
        "model": "deterministic-parser-v1",
        "ocr_supported": False,
        "label": "Built-in Offline Grounded Engine (no API key set)",
    }


def _call_gemini(prompt: str, system_prompt: str = "", inline_file: tuple[bytes, str] | None = None, json_mode: bool = False) -> str:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    parts: list[dict[str, Any]] = []
    if inline_file is not None:
        raw_bytes, mime = inline_file
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(raw_bytes).decode("ascii")}})
    parts.append({"text": prompt})
    body: dict[str, Any] = {"contents": [{"role": "user", "parts": parts}]}
    if system_prompt:
        body["system_instruction"] = {"parts": [{"text": system_prompt}]}
    if json_mode:
        body["generationConfig"] = {"response_mime_type": "application/json", "temperature": 0.2}
    else:
        body["generationConfig"] = {"temperature": 0.35}
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("Empty Gemini response")
    text_parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in text_parts).strip()


def _call_openai(prompt: str, system_prompt: str = "", json_mode: bool = False) -> str:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()
    url = "https://api.openai.com/v1/chat/completions"
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    body: dict[str, Any] = {"model": model, "messages": messages, "temperature": 0.25}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return payload["choices"][0]["message"]["content"].strip()


def ocr_file_with_gemini(file_path: Path, mime_type: str) -> str | None:
    """Optional multimodal OCR for scanned PDFs/images when GEMINI_API_KEY is configured."""
    status = get_ai_status()
    if status["provider"] != "gemini":
        return None
    if file_path.stat().st_size > 12 * 1024 * 1024:
        return None
    try:
        raw = file_path.read_bytes()
        prompt = (
            "Transcribe ALL readable text verbatim from this academic document/image. "
            "Preserve module/unit headings, topic lists, formulas, and page numbers. "
            "Mark any unreadable lines explicitly as [UNREADABLE]. Do not invent missing content."
        )
        return _call_gemini(prompt, inline_file=(raw, mime_type))
    except Exception:
        return None


SYLLABUS_SCHEMA_PROMPT = (
    "You are an expert engineering university syllabus parser. Extract ONLY what is explicitly present "
    "in the syllabus table/document — NEVER invent topics or omit '# Self-learning' topics. "
    "Skip headers/footers, recommended books, and grading tables. Preserve exact unit numbers (1.1, 1.2, ...), "
    "module hours & CO in module description (e.g. '9 Hrs · CO1'), and '# Self-learning:' prefixes. "
    "Return strict JSON matching this schema:\n"
    '{"subject_name": "", "subject_code": "", "credits": null, "modules": ['
    '{"module_number": 1, "title": "...", "description": "9 Hrs · CO1", "topics": ['
    '{"title": "1.1 ...", "subtopics": ["..."], '
    '"topic_type": "concept|derivation|numerical|programming|practical", '
    '"estimated_minutes": 60, "difficulty": 3, "prerequisite_title": null, '
    '"notes": "", "weightage_source": "official"}]}], "warnings": []}'
)


def extract_syllabus_from_file_with_gemini(
    file_path: Path, mime_type: str, subject_name: str = "", doc_type: str = "syllabus"
) -> dict[str, Any] | None:
    """Send PDF or syllabus photo directly to Gemini multimodal vision for accurate table extraction."""
    status = get_ai_status()
    if status["provider"] != "gemini":
        return None
    if file_path.stat().st_size > 10 * 1024 * 1024:
        return None
    try:
        raw = file_path.read_bytes()
        prompt = (
            f"Subject hint: {subject_name or 'Auto-detect from document'}\n"
            f"Document type: {doc_type}\n"
            "Read the entire table carefully column by column (Module No., Unit No., Details/Contents, Hrs., CO) "
            "and return the structured JSON syllabus."
        )
        out = _call_gemini(prompt, system_prompt=SYLLABUS_SCHEMA_PROMPT, inline_file=(raw, mime_type), json_mode=True)
        parsed = json.loads(out)
        if isinstance(parsed, dict) and isinstance(parsed.get("modules"), list) and parsed["modules"]:
            parsed["method"] = "gemini_vision"
            return parsed
    except Exception:
        return None
    return None


def extract_syllabus_with_ai(text: str, subject_name: str, doc_type: str = "syllabus") -> dict[str, Any] | None:
    """Try server-side LLM extraction if configured. Returns None on fallback."""
    status = get_ai_status()
    if not status["configured"] or not text.strip():
        return None

    prompt = f"Subject: {subject_name}\nDocument type: {doc_type}\n\nDocument text:\n{text[:28000]}"
    try:
        if status["provider"] == "gemini":
            raw = _call_gemini(prompt, system_prompt=SYLLABUS_SCHEMA_PROMPT, json_mode=True)
        else:
            raw = _call_openai(prompt, system_prompt=SYLLABUS_SCHEMA_PROMPT, json_mode=True)
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get("modules"), list):
            parsed["method"] = status["provider"]
            return parsed
    except Exception:
        return None
    return None


def _tokenize(text: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "what",
        "which", "when", "where", "how", "why", "who", "should", "study", "today", "plan",
        "about", "into", "your", "have", "has", "will", "can", "could", "give", "make",
        "tell", "please", "explain", "me", "my", "on", "in", "of", "to", "a", "an", "is",
        "be", "am", "by", "at", "or", "as", "it", "do", "does", "next", "days",
        "sem", "semester", "start", "started", "starting", "before", "after", "new",
        "everything", "everythings", "uploaded", "upload", "subject", "subjects",
        "module", "modules", "topic", "topics", "syllabus", "basis", "lectures", "lecture",
        "havent", "haven", "dont", "don", "isnt", "isn", "yet", "soo", "so", "tht", "like",
        "just", "whose", "been", "all", "any", "some", "also", "more", "most", "really",
        "help", "need", "want", "know", "first", "begin", "read", "readable", "readale",
    }
    return {w for w in re.findall(r"[a-zA-Z0-9+#]{2,}", (text or "").lower()) if w not in stop}


def _is_clean_chunk(text: str) -> bool:
    """Reject garbled CID-encoded PDF text, control characters, and cover/book-list boilerplate."""
    if not text or len(text.strip()) < 30:
        return False
    # Control chars (other than newline/tab) or common broken font glyph symbols like '¶'
    bad_chars = sum(1 for ch in text if (ord(ch) < 32 and ch not in "\n\r\t") or ch in "¶\x03")
    if bad_chars >= 2 or (bad_chars / len(text)) > 0.01:
        return False
    low = text.lower()
    boilerplate = (
        "teaching and credit scheme",
        "name/s of author/s",
        "title of book",
        "recommended books",
        "foet dated",
        "branch - specific core engineering courses",
    )
    if any(b in low for b in boilerplate):
        return False
    return True


def retrieve_relevant_chunks(
    question: str, chunks: list[dict[str, Any]], topics: list[dict[str, Any]], limit: int = 5
) -> list[dict[str, Any]]:
    q_tokens = _tokenize(question)
    if not q_tokens:
        return []
    scored: list[tuple[float, dict[str, Any]]] = []
    for ch in chunks:
        content = ch.get("content", "")
        if not _is_clean_chunk(content):
            continue
        c_tokens = _tokenize(content)
        overlap = len(q_tokens & c_tokens)
        if overlap > 0:
            scored.append((overlap / max(len(q_tokens), 1), ch))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:limit]]


def _build_offline_mentor_reply(
    question: str,
    profile: dict[str, Any],
    subjects: list[dict[str, Any]],
    topics: list[dict[str, Any]],
    assignments: list[dict[str, Any]],
    exams: list[dict[str, Any]],
    today_sessions: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    gpa_summary: dict[str, Any],
) -> tuple[str, list[dict[str, str]]]:
    q = (question or "").strip()
    ql = q.lower()
    today = date.today()
    subj_map = {s["id"]: s for s in subjects}
    citations: list[dict[str, str]] = []

    def subj_name(sid: str | None) -> str:
        if sid and sid in subj_map:
            return subj_map[sid]["name"]
        return "General"

    def _starting_topics_per_subject() -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Return each subject's earliest foundational (not yet completed) topic sorted by importance."""
        picks = []
        ranked_subjs = sorted(
            subjects,
            key=lambda s: (-(float(s.get("credits") or 3)), -(int(s.get("difficulty") or 3)), s.get("name", "")),
        )
        for s in ranked_subjs:
            st = [t for t in topics if t["subject_id"] == s["id"] and t["status"] not in ("completed", "confident")]
            if not st:
                continue
            # Prefer Unit 1.1 / Module 1 / earliest order_index & no prerequisite
            st.sort(key=lambda t: (0 if re.match(r"^(1\.1|1\b)", str(t.get("title") or "").strip()) else 1, 0 if not t.get("prerequisite_topic_id") else 1, int(t.get("order_index") or 0), str(t.get("title") or "")))
            picks.append((s, st[0]))
        return picks

    # 0) Feedback about readability / confusion
    if any(k in ql for k in ("not readable", "isnt readable", "isn't readable", "isnt readale", "unreadable", "garbled", "confusing", "confused", "make sense", "gibberish")):
        picks = _starting_topics_per_subject()
        if not picks:
            return (
                "Sorry about that — that earlier excerpt came from raw PDF text encoding. "
                "Add subjects/topics cleanly under **My Subjects** (or add `GEMINI_API_KEY` in Vercel for full AI explanations), and I'll give you clear answers.",
                [],
            )
        lines = [
            "Sorry about that! My previous reply accidentally pulled raw text straight from an encoded PDF page instead of your structured syllabus.",
            "\nHere is a **clean, readable starting list** from your actual subjects:",
        ]
        for s, t in picks[:5]:
            lines.append(f"- **{s['name']}** ({s.get('credits', 3)} cr) → start with **{t['title']}** (~{t.get('estimated_minutes', 45)} min)")
        lines.append("\n*(Tip: Adding `GEMINI_API_KEY` in Vercel Environment Variables upgrades me from offline lookup to full conversational tutoring.)*")
        return "\n".join(lines), []

    # 0b) "Where should I start before semester starts?" / "Everything is new"
    if any(k in ql for k in ("before sem", "haven't started", "havent started", "everything is new", "everythings new", "where to start", "what should i start", "head start", "beginner", "start with", "first topic", "all new", "lectures haven")):
        picks = _starting_topics_per_subject()
        if not picks:
            return "Upload or add your syllabus modules under **My Subjects** first, and I'll map out exactly where to start!", []
        lines = [
            "Since everything is brand-new, **don't jump into later modules yet** — start with the **highest-credit / hardest subjects** at **Module 1** in this exact order:"
        ]
        for idx, (s, t) in enumerate(picks, 1):
            subs = t.get("subtopics") or []
            sub_hint = f" *(cover: {', '.join(subs[:3])})*" if subs else ""
            lines.append(f"{idx}. **{s['name']}** ({s.get('credits', 3)} cr, diff {s.get('difficulty', 3)}/5) → **{t['title']}** (~{t.get('estimated_minutes', 45)} min){sub_hint}")
            citations.append({"label": f"{s['name']} · {t['title']}", "source": "Verified syllabus"})
        lines.append(
            "\n**Recommended first-week strategy:** Spend ~70% of your study time on your top 3–4 core subjects above "
            "(heavy numericals/coding/derivations) and keep lighter subjects (2 cr) for short 30-min sessions once classes begin. "
            "Hit **Study Planner → Generate Plan** to turn this into your daily schedule!"
        )
        return "\n".join(lines), citations

    # 1) "What should I study today?"
    if any(k in ql for k in ("today", "what should i study", "study now")):
        if not today_sessions:
            pending = [t for t in topics if t["status"] not in ("completed", "confident")]
            if not pending:
                return (
                    "You have no study sessions scheduled for today and no remaining incomplete topics yet. "
                    "Upload a syllabus or add subjects/topics, then click **Generate Study Plan** in the Study Planner.",
                    [],
                )
            lines = ["You don't have a generated plan for today yet, but based on your current syllabus these topics need attention first:"]
            for t in pending[:4]:
                lines.append(f"- **{subj_name(t['subject_id'])}** — {t['title']} ({t['estimated_minutes']} min, status: {t['status'].replace('_', ' ')})")
            lines.append("\nOpen **Study Planner → Generate Plan** to turn these into a balanced daily schedule.")
            return "\n".join(lines), []

        total_min = sum(s["duration_minutes"] for s in today_sessions)
        done_min = sum(s["duration_minutes"] for s in today_sessions if s["status"] == "completed")
        lines = [f"Here is your scheduled plan for today (**{total_min} min total**, {done_min} min completed):"]
        for s in today_sessions:
            check = "[x]" if s["status"] == "completed" else "[ ]"
            lines.append(f"- {check} **{subj_name(s['subject_id'])}** — {s['title']} ({s['duration_minutes']} min · {s['task_type']})")
        due_soon = [a for a in assignments if a["status"] != "completed" and a["due_date"] <= (today + timedelta(days=3)).isoformat()]
        if due_soon:
            lines.append("\n**Approaching deadlines (next 3 days):**")
            for a in due_soon[:4]:
                lines.append(f"- {a['title']} ({subj_name(a['subject_id'])}) — due {a['due_date']}")
        return "\n".join(lines), []

    # 2) "Which topics are remaining?"
    if any(k in ql for k in ("remaining", "left", "incomplete", "pending topic", "unfinished")):
        remaining = [t for t in topics if t["status"] in ("not_started", "learning", "needs_revision")]
        if not remaining:
            if not topics:
                return "No syllabus topics are stored yet. Upload your syllabus PDF/PPTX/DOCX/TXT under **My Subjects** to populate your tracker.", []
            return "All tracked syllabus topics are currently marked **Completed** or **Confident**. Consider doing mock tests and PYQ revision.", []
        by_subj: dict[str, list[dict[str, Any]]] = {}
        for t in remaining:
            by_subj.setdefault(subj_name(t["subject_id"]), []).append(t)
        lines = [f"You have **{len(remaining)} topic(s)** still remaining or needing revision:"]
        for sn, tlist in by_subj.items():
            preview = ", ".join(f"{t['title']} ({t['status'].replace('_', ' ')})" for t in tlist[:5])
            extra = f" (+{len(tlist)-5} more)" if len(tlist) > 5 else ""
            lines.append(f"- **{sn}** ({len(tlist)}): {preview}{extra}")
        return "\n".join(lines), []

    # 3) "Am I on track?" / "Which subject needs more attention?"
    if any(k in ql for k in ("on track", "attention", "weak", "behind", "risk", "focus")):
        if not subjects:
            return "Add your subjects and syllabus first so I can evaluate your exam readiness and progress.", []
        rows = []
        for s in subjects:
            st = [t for t in topics if t["subject_id"] == s["id"]]
            done = sum(1 for t in st if t["status"] in ("completed", "confident"))
            rev = sum(1 for t in st if t["status"] == "needs_revision")
            pct = round((done / len(st)) * 100) if st else 0
            avg_conf = round(sum(t["confidence"] for t in st) / len(st), 1) if st else 0
            s_exams = sorted(
                [e for e in exams if e["subject_id"] == s["id"] and e["exam_date"] >= today.isoformat()],
                key=lambda e: e["exam_date"],
            )
            days_left = (date.fromisoformat(s_exams[0]["exam_date"]) - today).days if s_exams else None
            urgency = (100 - pct) * (1.4 if days_left is not None and days_left <= 14 else 1.0) + rev * 10 + (3.5 - avg_conf) * 8
            rows.append((urgency, s["name"], pct, len(st), done, rev, avg_conf, days_left))
        rows.sort(reverse=True)
        overall_done = sum(1 for t in topics if t["status"] in ("completed", "confident"))
        overall_pct = round((overall_done / len(topics)) * 100) if topics else 0
        lines = [f"Overall syllabus completion: **{overall_pct}%** ({overall_done}/{len(topics)} topics)."]
        target = profile.get("target_sgpa")
        scale_max = gpa_summary.get("max_points", 4.0)
        if gpa_summary.get("cgpa") is not None:
            lines.append(f"Current CGPA: **{gpa_summary['cgpa']} / {scale_max}** · Target SGPA: **{target} / {scale_max}** (planning target, not a guarantee).")
        lines.append("\n**Priority ranking (highest attention first):**")
        for _, name, pct, tot, done, rev, conf, dleft in rows[:5]:
            exam_note = f"{dleft}d to next exam" if dleft is not None else "no exam date set"
            lines.append(f"- **{name}**: {pct}% ({done}/{tot}), confidence {conf}/5, {rev} needing revision — {exam_note}")
        return "\n".join(lines), []

    # 4) "7-day revision plan"
    if any(k in ql for k in ("7 day", "seven day", "7-day", "revision plan", "week plan")):
        rev_pool = sorted(
            [t for t in topics if t["status"] in ("needs_revision", "learning", "not_started", "completed")],
            key=lambda t: (
                0 if t["status"] == "needs_revision" else 1 if t["confidence"] <= 2 else 2 if t["status"] != "confident" else 3,
                t["confidence"],
            ),
        )
        if not rev_pool:
            return "Add syllabus topics first so I can build a 7-day revision plan grounded in your actual subjects.", []
        daily_min = int(float(profile.get("daily_study_hours", 3.5)) * 60)
        per_day = max(2, min(4, daily_min // 50))
        lines = ["Here is a **7-day active-recall revision plan** drawn strictly from your saved syllabus:"]
        idx = 0
        for d in range(7):
            day_date = today + timedelta(days=d)
            day_label = day_date.strftime("%a %b %d")
            day_items = []
            for _ in range(per_day):
                if not rev_pool:
                    break
                t = rev_pool[idx % len(rev_pool)]
                idx += 1
                day_items.append(f"{subj_name(t['subject_id'])}: {t['title']} (active recall + practice)")
            lines.append(f"- **{day_label}**: " + " · ".join(day_items))
        lines.append("\nTip: Mark low-confidence topics as **Needs Revision** in **My Subjects** so the Study Planner prioritizes them automatically.")
        return "\n".join(lines), []

    # 5) "Quiz me" / "Practice questions"
    if any(k in ql for k in ("quiz", "practice question", "test me", "viva")):
        matched_topics = _match_topics(q, topics, subjects)
        pool = matched_topics or [t for t in topics if t["status"] != "confident"][:4] or topics[:4]
        if not pool:
            return "I can't generate syllabus-grounded quiz questions yet because no syllabus topics are uploaded.", []
        lines = ["Here are grounded active-recall & practice prompts from your actual syllabus (without inventing external topics):"]
        for i, t in enumerate(pool[:5], 1):
            subs = t.get("subtopics") or []
            sub_hint = f" (focus: {', '.join(subs[:3])})" if subs else ""
            if t["topic_type"] == "derivation":
                prompt = f"Derive the core formulation of **{t['title']}**{sub_hint} step-by-step, stating every assumption."
            elif t["topic_type"] == "numerical":
                prompt = f"Set up and solve one standard numerical problem on **{t['title']}**{sub_hint}, then verify units and edge cases."
            elif t["topic_type"] == "programming":
                prompt = f"Write and dry-run a clean implementation for **{t['title']}**{sub_hint}, and state its time/space complexity."
            elif t["topic_type"] == "practical":
                prompt = f"Outline the apparatus/setup, procedure, observations, and likely viva questions for **{t['title']}**{sub_hint}."
            else:
                prompt = f"Explain **{t['title']}**{sub_hint} in your own words without notes, including one real engineering application."
            lines.append(f"{i}. [{subj_name(t['subject_id'])}] {prompt}")
            citations.append({"label": f"{subj_name(t['subject_id'])} · {t['title']}", "source": "Syllabus tracker"})
        lines.append("\n*(Configure `GEMINI_API_KEY` or `OPENAI_API_KEY` in `.env` for interactive graded quizzes and worked solutions.)*")
        return "\n".join(lines), citations

    # 6) PYQ analysis
    if any(k in ql for k in ("pyq", "previous year", "past paper", "weightage", "important question")):
        pyq_topics = [t for t in topics if t.get("weightage_source") == "pyq"]
        pyq_chunks = [c for c in chunks if "pyq" in (c.get("doc_type") or "").lower() or "question" in (c.get("filename") or "").lower()]
        if not pyq_topics and not pyq_chunks:
            return (
                "No Previous Year Question (PYQ) papers are uploaded yet. Upload your PYQ PDFs/TXT under **My Subjects** "
                "with document type **PYQ / Past Paper** so I can analyze real exam evidence instead of guessing weightage.",
                [],
            )
        lines = ["**Evidence-based PYQ analysis (from your uploaded files only):**"]
        if pyq_topics:
            for t in pyq_topics[:8]:
                lines.append(f"- **{subj_name(t['subject_id'])}** — {t['title']} (tagged from PYQ evidence)")
                citations.append({"label": t["title"], "source": "PYQ evidence"})
        if pyq_chunks:
            lines.append("\n**Relevant excerpts from uploaded PYQs:**")
            for c in pyq_chunks[:3]:
                snippet = c["content"][:220].replace("\n", " ")
                lines.append(f"- *{c.get('filename', 'PYQ')} ({c.get('page_label', '')})*: \"{snippet}...\"")
                citations.append({"label": f"{c.get('filename', 'PYQ')} · {c.get('page_label', '')}", "source": "Uploaded PYQ"})
        return "\n".join(lines), citations

    # 7) Grounded lookup in uploaded document chunks & syllabus topics
    relevant = retrieve_relevant_chunks(q, chunks, topics, limit=4)
    matched_topics = _match_topics(q, topics, subjects)
    if relevant or matched_topics:
        lines = ["Based strictly on your uploaded materials and syllabus:"]
        for t in matched_topics[:3]:
            subs = t.get("subtopics") or []
            sub_txt = f" — subtopics: {', '.join(subs)}" if subs else ""
            lines.append(
                f"- **Syllabus topic:** {subj_name(t['subject_id'])} → **{t['title']}**{sub_txt} "
                f"(status: {t['status'].replace('_', ' ')}, confidence: {t['confidence']}/5, type: {t['topic_type']}, source: {t['weightage_source']})"
            )
            citations.append({"label": f"{subj_name(t['subject_id'])} · {t['title']}", "source": f"Syllabus ({t['weightage_source']})"})
        for ch in relevant:
            snippet = ch["content"][:320].replace("\n", " ")
            label = f"{ch.get('filename', 'Uploaded doc')} · {ch.get('page_label', '')}"
            lines.append(f"- **{label}**: \"{snippet}{'...' if len(ch['content']) > 320 else ''}\"")
            citations.append({"label": label, "source": "Uploaded document"})
        lines.append("\n*(Running in Offline Grounded mode — add `GEMINI_API_KEY` or `OPENAI_API_KEY` in `.env` for deeper step-by-step explanations grounded in these same excerpts.)*")
        return "\n".join(lines), citations

    # Honest refusal — never invent syllabus content!
    return (
        "I could not find evidence for that topic in your uploaded syllabus, notes, or subjects. "
        "I will not invent syllabus content. Try uploading the relevant syllabus/notes PDF under **My Subjects**, "
        "or ask me one of:\n"
        "- *What should I study today?*\n"
        "- *Which topics are still remaining?*\n"
        "- *Am I on track for my examinations?*\n"
        "- *Make a revision plan for the next 7 days*\n"
        "- *Quiz me on my weak topics*",
        [],
    )


def _match_topics(query: str, topics: list[dict[str, Any]], subjects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []
    subj_map = {s["id"]: s["name"] for s in subjects}
    scored = []
    for t in topics:
        hay = f"{t['title']} {' '.join(t.get('subtopics') or [])} {subj_map.get(t['subject_id'], '')}"
        t_tokens = _tokenize(hay)
        overlap = len(q_tokens & t_tokens)
        if overlap > 0:
            scored.append((overlap, t))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [t for _, t in scored[:5]]


def ask_mentor(
    question: str,
    profile: dict[str, Any],
    subjects: list[dict[str, Any]],
    topics: list[dict[str, Any]],
    assignments: list[dict[str, Any]],
    exams: list[dict[str, Any]],
    today_sessions: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    gpa_summary: dict[str, Any],
) -> dict[str, Any]:
    """Answer student question strictly grounded in their uploaded materials and live data."""
    ai_status = get_ai_status()
    if ai_status["configured"]:
        relevant = retrieve_relevant_chunks(question, chunks, topics, limit=6)
        citations = [
            {"label": f"{c.get('filename', 'Document')} · {c.get('page_label', '')}", "source": c.get("doc_type", "uploaded")}
            for c in relevant
        ]
        subj_map = {s["id"]: s["name"] for s in subjects}
        syllabus_compact = [
            {
                "subject": subj_map.get(t["subject_id"], "General"),
                "title": t["title"],
                "type": t["topic_type"],
                "status": t["status"],
                "confidence": t["confidence"],
                "evidence": t["weightage_source"],
            }
            for t in topics[:60]
        ]
        context_obj = {
            "today": date.today().isoformat(),
            "target_sgpa": profile.get("target_sgpa"),
            "scale_max": gpa_summary.get("max_points", 4.0),
            "current_cgpa": gpa_summary.get("cgpa"),
            "today_sessions": [{"title": s["title"], "duration": s["duration_minutes"], "status": s["status"]} for s in today_sessions],
            "upcoming_exams": [{"title": e["title"], "date": e["exam_date"], "subject": subj_map.get(e["subject_id"], "")} for e in exams[:12]],
            "open_assignments": [{"title": a["title"], "due": a["due_date"], "priority": a["priority"]} for a in assignments if a["status"] != "completed"][:12],
            "syllabus_topics": syllabus_compact,
            "uploaded_excerpts": [{"doc": c.get("filename"), "page": c.get("page_label"), "text": c["content"][:500]} for c in relevant],
        }
        system_prompt = (
            "You are Campus OS, a grounded AI Academic Mentor for engineering students. "
            "Use ONLY the provided student data and uploaded excerpts for syllabus-specific claims. "
            "If something is not in the uploaded syllabus/excerpts, say so plainly — never fabricate topics or syllabus weightage. "
            "Never promise that following the plan guarantees a specific SGPA. Be concise, structured, and encouraging."
        )
        prompt = f"Student context JSON:\n{json.dumps(context_obj, ensure_ascii=False)}\n\nStudent question: {question}"
        try:
            if ai_status["provider"] == "gemini":
                reply = _call_gemini(prompt, system_prompt=system_prompt)
            else:
                reply = _call_openai(prompt, system_prompt=system_prompt)
            if reply:
                return {"answer": reply, "citations": citations, "mode": ai_status["provider"]}
        except Exception:
            pass

    answer, citations = _build_offline_mentor_reply(
        question, profile, subjects, topics, assignments, exams, today_sessions, chunks, gpa_summary
    )
    return {"answer": answer, "citations": citations, "mode": "offline_grounded"}


def analyze_pyq_against_topics(pyq_text: str, subject_topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Find syllabus topics explicitly evidenced in uploaded PYQ text."""
    text_low = (pyq_text or "").lower()
    hits = []
    for t in subject_topics:
        keywords = [w for w in _tokenize(t["title"]) if len(w) >= 4]
        if not keywords:
            continue
        match_count = sum(len(re.findall(r"\b" + re.escape(kw) + r"\b", text_low)) for kw in keywords)
        if match_count > 0:
            score = min(2.0, round(1.0 + 0.15 * match_count, 2))
            hits.append({"topic_id": t["id"], "title": t["title"], "hits": match_count, "weightage_score": score})
    hits.sort(key=lambda x: x["hits"], reverse=True)
    return hits
