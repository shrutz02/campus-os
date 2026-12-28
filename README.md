# Campus OS — AI-Powered University Planner

**Upload your syllabus. Set your academic target. Know exactly what to study every day.**

Campus OS is an AI-powered academic management platform (PWA) built specifically for engineering students. It combines syllabus extraction, adaptive daily study planning, smart attendance intelligence, assignment & exam management, configurable SGPA/CGPA tracking (with the **KJSCE 10-Point Grading System** as default), and a syllabus-grounded AI study assistant.

---

## Core Features

- **Student Onboarding & Profile** — College, degree/branch, year/semester, target SGPA/CGPA, weekly college timetable, available study hours, preferred timings (skippable & editable anytime).
- **AI Syllabus Integration** — Upload PDF, PPTX (slides + notes), DOCX, TXT/MD/CSV, or images (OCR hook). Extracts modules, topics, subtopics, topic types (`concept`, `derivation`, `numerical`, `programming`, `practical`), and prerequisites. Unreadable/scanned pages are **explicitly flagged**, never silently dropped.
- **Intelligent Daily Study Planner** — Weighted schedule based on exam countdowns, subject difficulty, credits, confidence, PYQ weightage, weekly timetable, and approaching assignment deadlines.
- **Smart Adaptive Scheduling** — Automatically redistributes missed/overdue sessions across future days respecting daily capacity caps (never dumps everything onto tomorrow).
- **Smart Attendance Intelligence** — Subject-wise & component-wise (`lecture`, `tutorial`, `practical`) tracker with exact skip/recovery math:
  - Max additional misses: `floor(A / T − C)` (default min `75%`, preferred `80%`, configurable).
  - Min consecutive classes to recover/reach target: `ceil((T × C − A) / (1 − T))`.
  - Interactive simulator (*Miss next 2/3*, *Attend next 10 days* from timetable, custom `Attend Y / Miss X`).
  - Timetable quick-mark (`Present` / `Absent` / `Cancelled` — cancelled lectures never count as absences).
  - Safety buffer warnings and plain-English formula explanations.
- **Assignments & Examinations** — Track homework, lab journals, practicals, projects, vivas, presentations, group work, internal/mid-sem/end-sem exams with countdowns and `official`/`pyq`/`estimated` evidence tags.
- **Target SGPA / CGPA Tracker** — Defaults to the **KJSCE 10-Point Grading System** (`AP/AA=10, AB=9, BB=8, BC=7, CC=6, CD=5, DD=4, FF=0`; `XX` Absent excluded from GPA denominator until cleared in a re-exam), with auto percentage-to-grade mapping, plus `10-Point CBCS`, `US 4.0`, and custom JSON grading rules.
- **AI Study Assistant (Grounded)** — Answers strictly from uploaded syllabus, notes, PYQs, exams, assignments, and daily plans; refuses to invent missing topics. Optional server-side **Gemini** (`GEMINI_API_KEY`) or **OpenAI** (`OPENAI_API_KEY`) upgrade.
- **Calendar, Analytics & Notifications** — Monthly calendar view with RFC 5545 `.ics` export, pure SVG charts (readiness verdict, weekly consistency, syllabus progress ring, SGPA trend), JSON backup export/import, and deadline/exam/missed-session alerts.
- **Premium Responsive PWA** — Minimal Notion/Linear/Todoist-inspired UI, Light & Dark modes, desktop sidebar + mobile bottom nav, service worker + `manifest.json`.

---

## Architecture & Folder Structure

```text
campus-os/
├── api/
│   └── index.py           # Vercel Python Serverless Function (Supabase-backed)
├── public/                # Static PWA assets served by Vercel
├── static/                # Static PWA assets served by local server.py
│   ├── index.html
│   ├── styles.css
│   ├── manifest.json
│   ├── sw.js
│   ├── icon.svg
│   └── js/                # api.js, charts.js, views.js, app.js
├── supabase/
│   └── schema.sql         # Postgres schema, indexes, RLS & Storage bucket rules
├── tests/
│   └── test_e2e.py        # 12 end-to-end automated verification suites
├── attendance.py          # Smart Attendance Intelligence math & simulation engine
├── ai_provider.py         # Optional server-side Gemini/OpenAI adapter + offline mentor
├── auth.py                # Local PBKDF2-HMAC-SHA256 + hashed session cookie auth
├── db.py                  # Local SQLite layer + KJSCE/CBCS/4.0 grading math
├── extractor.py           # PDF/DOCX/PPTX/TXT extraction + syllabus parser + chunker
├── scheduler.py           # Local weighted study planner & adaptive rescheduler
├── scheduler_cloud.py     # Cloud (Supabase PostgREST) adaptive scheduler
├── server.py              # Local threaded HTTP/REST server (auto-opens browser)
├── supabase_client.py     # Zero-dependency Supabase Auth/PostgREST/Storage client
├── vercel.json            # Vercel routing & Python function config (bom1 Mumbai)
├── start-campus-os.bat    # Windows one-click local launcher
├── .env.example           # Required/optional environment variables template
├── .gitignore
├── DEPLOY.md              # Cloud deployment guide (Vercel + Supabase)
└── README.md
```

---

## Clone & Run Locally

```bash
git clone https://github.com/shrutz02/campus-os.git
cd campus-os
cp .env.example .env   # optional: add GEMINI_API_KEY or OPENAI_API_KEY
python server.py
```

On Windows, double-click `start-campus-os.bat` or run:
```powershell
python server.py
```

Open **http://127.0.0.1:8000** (opens automatically when run directly). Zero external `pip` or `npm` dependencies are required.

### Run Verification Tests

```bash
python tests/test_e2e.py
```

Covers auth, onboarding, PDF (readable + scanned page warnings), DOCX/PPTX extraction, PYQ tagging, weighted study plan generation, completion persistence, adaptive missed-session redistribution, KJSCE 10-point (`XX` excluded) & US 4.0 GPA math, grounded mentor refusal of unknown topics, `.ics`/backup export, strict multi-user isolation, and Smart Attendance math/edge cases/simulator.

---

## Cloud Deployment (Vercel + Supabase)

See [DEPLOY.md](DEPLOY.md) for the complete guide. Summary:
1. Run `supabase/schema.sql` in your Supabase project (enables Row Level Security across all 14 tables + private `campus-os-documents` Storage bucket).
2. Import this repository at **https://vercel.com/new** (Framework Preset: **Other**).
3. Add environment variables in Vercel Project Settings:
   - `SUPABASE_URL`
   - `SUPABASE_PUBLISHABLE_KEY`
   - *(Optional)* `GEMINI_API_KEY` or `OPENAI_API_KEY`
4. Deploy! All student data, Auth, and uploaded files live strictly in Supabase cloud — nothing is stored on the student's PC.

---

## Security & Disclaimers

- Never commit `.env`, API keys, passwords, or `data/`.
- Cloud API forwards each student's own Supabase JWT (`HttpOnly; Secure; SameSite=Lax` cookies) so Postgres RLS and Storage RLS enforce data isolation inside the database itself — no `service_role` key is required.
- Target SGPA/CGPA values and attendance calculators support planning only and do **not** guarantee grades or university examination eligibility.

---

## License

Copyright © 2026 Shruti Panherkar. **All Rights Reserved.**

This repository is public for viewing and portfolio showcase only. You may **not** copy, modify, host, redistribute, or use any part of this codebase without prior written permission. See [LICENSE](LICENSE) for full terms.
