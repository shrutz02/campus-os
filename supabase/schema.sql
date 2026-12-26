-- Campus OS Cloud Schema (Supabase Postgres + Strict Row Level Security)
-- Applied to Supabase project: campus-os (njrkzxhbnujxekqjcmmo, ap-south-1 Mumbai)

CREATE TABLE IF NOT EXISTS public.profiles (
    user_id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    full_name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    college_name TEXT NOT NULL DEFAULT '',
    degree TEXT NOT NULL DEFAULT 'B.Tech / B.E.',
    branch TEXT NOT NULL DEFAULT '',
    year INTEGER NOT NULL DEFAULT 1,
    semester INTEGER NOT NULL DEFAULT 1,
    target_sgpa DOUBLE PRECISION NOT NULL DEFAULT 9.5,
    target_cgpa DOUBLE PRECISION NOT NULL DEFAULT 9.0,
    previous_sgpa DOUBLE PRECISION,
    previous_cgpa DOUBLE PRECISION,
    daily_study_hours DOUBLE PRECISION NOT NULL DEFAULT 3.5,
    weekend_study_hours DOUBLE PRECISION NOT NULL DEFAULT 5.0,
    preferred_timing TEXT NOT NULL DEFAULT 'evening',
    weekly_timetable JSONB NOT NULL DEFAULT '{"Monday":[],"Tuesday":[],"Wednesday":[],"Thursday":[],"Friday":[],"Saturday":[],"Sunday":[]}'::jsonb,
    grading_scale JSONB NOT NULL DEFAULT '{"id":"kjsce_10","name":"KJSCE 10-Point Grading System","max_points":10.0,"formula":"weighted_average","default_target_sgpa":9.5,"default_target_cgpa":9.0,"grades":[{"grade":"AP","label":"AP (Outstanding)","points":10.0,"min_percent":95,"max_percent":100},{"grade":"AA","label":"AA","points":10.0,"min_percent":85,"max_percent":94.99},{"grade":"AB","label":"AB","points":9.0,"min_percent":75,"max_percent":84.99},{"grade":"BB","label":"BB","points":8.0,"min_percent":70,"max_percent":74.99},{"grade":"BC","label":"BC","points":7.0,"min_percent":60,"max_percent":69.99},{"grade":"CC","label":"CC","points":6.0,"min_percent":50,"max_percent":59.99},{"grade":"CD","label":"CD","points":5.0,"min_percent":45,"max_percent":49.99},{"grade":"DD","label":"DD","points":4.0,"min_percent":40,"max_percent":44.99},{"grade":"FF","label":"FF (Fail)","points":0.0,"min_percent":0,"max_percent":39.99},{"grade":"XX","label":"XX (Absent)","points":null,"exclude_from_gpa":true,"min_percent":null,"max_percent":null}]}'::jsonb,
    reminders_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    reminder_lead_hours INTEGER NOT NULL DEFAULT 24,
    theme TEXT NOT NULL DEFAULT 'light',
    onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.subjects (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    credits DOUBLE PRECISION NOT NULL DEFAULT 3.0,
    difficulty INTEGER NOT NULL DEFAULT 3,
    color TEXT NOT NULL DEFAULT '#4f46e5',
    instructor TEXT NOT NULL DEFAULT '',
    target_grade TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.documents (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    subject_id TEXT REFERENCES public.subjects(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    doc_type TEXT NOT NULL DEFAULT 'syllabus',
    file_size INTEGER NOT NULL DEFAULT 0,
    extraction_status TEXT NOT NULL DEFAULT 'pending',
    extraction_method TEXT NOT NULL DEFAULT 'heuristic',
    page_count INTEGER NOT NULL DEFAULT 0,
    extracted_text TEXT NOT NULL DEFAULT '',
    warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.document_chunks (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
    subject_id TEXT REFERENCES public.subjects(id) ON DELETE SET NULL,
    chunk_index INTEGER NOT NULL,
    page_label TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.modules (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES public.subjects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    module_number INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    source_document_id TEXT REFERENCES public.documents(id) ON DELETE SET NULL,
    order_index INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.topics (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES public.subjects(id) ON DELETE CASCADE,
    module_id TEXT NOT NULL REFERENCES public.modules(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    subtopics JSONB NOT NULL DEFAULT '[]'::jsonb,
    topic_type TEXT NOT NULL DEFAULT 'concept',
    status TEXT NOT NULL DEFAULT 'not_started',
    confidence INTEGER NOT NULL DEFAULT 2,
    difficulty INTEGER NOT NULL DEFAULT 3,
    estimated_minutes INTEGER NOT NULL DEFAULT 45,
    weightage_source TEXT NOT NULL DEFAULT 'estimated',
    weightage_score DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    prerequisite_topic_id TEXT REFERENCES public.topics(id) ON DELETE SET NULL,
    practice_total INTEGER NOT NULL DEFAULT 5,
    practice_done INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    last_studied_at TIMESTAMPTZ,
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    source_document_id TEXT REFERENCES public.documents(id) ON DELETE SET NULL,
    order_index INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.assignments (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    subject_id TEXT REFERENCES public.subjects(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    assignment_type TEXT NOT NULL DEFAULT 'homework',
    description TEXT NOT NULL DEFAULT '',
    due_date TEXT NOT NULL,
    estimated_minutes INTEGER NOT NULL DEFAULT 90,
    priority TEXT NOT NULL DEFAULT 'medium',
    status TEXT NOT NULL DEFAULT 'todo',
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.study_sessions (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    subject_id TEXT REFERENCES public.subjects(id) ON DELETE SET NULL,
    module_id TEXT REFERENCES public.modules(id) ON DELETE SET NULL,
    topic_id TEXT REFERENCES public.topics(id) ON DELETE SET NULL,
    assignment_id TEXT REFERENCES public.assignments(id) ON DELETE SET NULL,
    plan_date TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    task_type TEXT NOT NULL DEFAULT 'learn',
    duration_minutes INTEGER NOT NULL DEFAULT 45,
    actual_minutes INTEGER,
    learning_objectives TEXT NOT NULL DEFAULT '',
    practice_prompt TEXT NOT NULL DEFAULT '',
    revision_prompt TEXT NOT NULL DEFAULT '',
    rationale TEXT NOT NULL DEFAULT '',
    priority_score DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    status TEXT NOT NULL DEFAULT 'planned',
    rescheduled_count INTEGER NOT NULL DEFAULT 0,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.exams (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    subject_id TEXT REFERENCES public.subjects(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    exam_type TEXT NOT NULL DEFAULT 'endsem',
    exam_date TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    syllabus_scope TEXT NOT NULL DEFAULT '',
    weightage_percent DOUBLE PRECISION,
    weightage_source TEXT NOT NULL DEFAULT 'estimated',
    notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.semester_results (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    term_label TEXT NOT NULL,
    semester_number INTEGER NOT NULL DEFAULT 1,
    subject_name TEXT NOT NULL,
    subject_code TEXT NOT NULL DEFAULT '',
    credits DOUBLE PRECISION NOT NULL,
    grade TEXT NOT NULL,
    grade_points DOUBLE PRECISION,
    marks_percent DOUBLE PRECISION,
    is_current BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.mentor_messages (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    citations JSONB NOT NULL DEFAULT '[]'::jsonb,
    mode TEXT NOT NULL DEFAULT 'offline_grounded',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.notifications (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'info',
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    target_view TEXT NOT NULL DEFAULT 'dashboard',
    dedupe_key TEXT,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.attendance_baselines (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES public.subjects(id) ON DELETE CASCADE,
    session_type TEXT NOT NULL DEFAULT 'all',
    attended_offset INTEGER NOT NULL DEFAULT 0,
    conducted_offset INTEGER NOT NULL DEFAULT 0,
    remaining_classes INTEGER,
    min_pct_override DOUBLE PRECISION,
    pref_pct_override DOUBLE PRECISION,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, subject_id, session_type)
);

CREATE TABLE IF NOT EXISTS public.attendance_records (
    id TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES public.subjects(id) ON DELETE CASCADE,
    session_date TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    session_type TEXT NOT NULL DEFAULT 'lecture',
    status TEXT NOT NULL DEFAULT 'present',
    notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
