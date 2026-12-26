# Campus OS — Cloud Deployment Guide (Vercel + Supabase)

Deploy **Campus OS** with 100% cloud persistence so nothing is stored on your PC.

## 1. Supabase Backend Setup

1. Create a Supabase project (recommended region: **`ap-south-1` Mumbai**).
2. Run [`supabase/schema.sql`](supabase/schema.sql) in the SQL Editor (creates all tables with strict **Row Level Security**, covering indexes, and the private `campus-os-documents` Storage bucket with per-user RLS policies).
3. Optional: In **Authentication → Sign In / Providers → Email**, toggle **Confirm email** off if you want instant sign-up without email verification links.

## 2. Required Vercel Environment Variables

Set these in **Vercel → Project Settings → Environment Variables** (Production, Preview, Development):

| Variable | Description |
|---|---|
| `SUPABASE_URL` | Your Supabase project URL (`https://<ref>.supabase.co`) |
| `SUPABASE_PUBLISHABLE_KEY` | Your Supabase publishable key (`sb_publishable_...`) |

Optional server-side AI / OCR upgrades (never exposed to browsers):
- `GEMINI_API_KEY` — live LLM syllabus extraction, **multimodal OCR** on scanned PDFs/images, and enhanced AI mentor
- `OPENAI_API_KEY` — alternative LLM provider

> **No `service_role` key is needed.** Every request forwards the signed-in student's own Supabase JWT from `HttpOnly; Secure; SameSite=Lax` cookies, so Postgres RLS and Storage RLS enforce tenant isolation inside Supabase itself.

## 3. Deploy to Vercel

1. Go to **https://vercel.com/new**.
2. Import the **`campus-os`** GitHub repository.
3. Keep Framework Preset as **Other** (reads `vercel.json`, deploys Python serverless API in `bom1` Mumbai region + `public/` PWA assets).
4. Add the environment variables above and click **Deploy**.

## Upload Size Note

Vercel Hobby Serverless Functions cap incoming request bodies at **4.5 MB**, so cloud document uploads are limited to **4 MB** per file (stored securely in private Supabase Storage). Local mode (`server.py`) supports up to **25 MB**.
