-- ============================================================================
-- SnapClass Supabase PostgreSQL Schema (Phase 3)
-- Run this script once in the Supabase Dashboard -> SQL Editor.
-- All statements are idempotent (CREATE TABLE IF NOT EXISTS).
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- 1. Students table (never stores plain-text passwords)
CREATE TABLE IF NOT EXISTS public.students (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name TEXT NOT NULL,
    roll_number TEXT NOT NULL UNIQUE,
    department TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Admins table
CREATE TABLE IF NOT EXISTS public.admins (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Teachers table (faculty / instructors assigned to classes)
CREATE TABLE IF NOT EXISTS public.teachers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    department TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. Classes table
CREATE TABLE IF NOT EXISTS public.classes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    course_code TEXT NOT NULL UNIQUE,
    class_name TEXT NOT NULL,
    department TEXT NOT NULL DEFAULT '',
    teacher_id UUID REFERENCES public.teachers(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 5. Attendance table (one record per student, class, and date)
CREATE TABLE IF NOT EXISTS public.attendance (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id UUID NOT NULL REFERENCES public.students(id) ON DELETE CASCADE,
    class_id UUID NOT NULL REFERENCES public.classes(id) ON DELETE CASCADE,
    attendance_date DATE NOT NULL DEFAULT CURRENT_DATE,
    marked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    verification_method TEXT NOT NULL CHECK (verification_method IN ('face', 'voice', 'manual')),
    confidence_score DOUBLE PRECISION,
    status TEXT NOT NULL DEFAULT 'present' CHECK (status IN ('present', 'absent', 'late')),
    CONSTRAINT uq_attendance_student_class_date UNIQUE (student_id, class_id, attendance_date)
);

-- 6. Biometric Profiles table (protected face & voice embeddings)
CREATE TABLE IF NOT EXISTS public.biometric_profiles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id UUID NOT NULL REFERENCES public.students(id) ON DELETE CASCADE,
    modality TEXT NOT NULL CHECK (modality IN ('face', 'voice')),
    embedding JSONB NOT NULL,
    sample_count INTEGER NOT NULL DEFAULT 1,
    model_name TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_biometric_student_modality UNIQUE (student_id, modality)
);

-- Helpful Indexes for search and reporting
CREATE INDEX IF NOT EXISTS idx_students_roll_number ON public.students (roll_number);
CREATE INDEX IF NOT EXISTS idx_students_email ON public.students (email);
CREATE INDEX IF NOT EXISTS idx_attendance_student_date ON public.attendance (student_id, attendance_date);
CREATE INDEX IF NOT EXISTS idx_attendance_class_date ON public.attendance (class_id, attendance_date);
CREATE INDEX IF NOT EXISTS idx_biometric_student ON public.biometric_profiles (student_id);

-- Security: Enable Row Level Security (backend uses SUPABASE_SERVICE_ROLE_KEY)
ALTER TABLE public.students ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.admins ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.teachers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.classes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attendance ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.biometric_profiles ENABLE ROW LEVEL SECURITY;

-- Phase 6 migration for existing Supabase tables (safe to re-run)
ALTER TABLE public.attendance DROP CONSTRAINT IF EXISTS attendance_verification_method_check;
ALTER TABLE public.attendance
    ADD CONSTRAINT attendance_verification_method_check
    CHECK (verification_method IN ('face', 'voice', 'manual'));

ALTER TABLE public.attendance DROP CONSTRAINT IF EXISTS attendance_status_check;
ALTER TABLE public.attendance
    ADD CONSTRAINT attendance_status_check
    CHECK (status IN ('present', 'absent', 'late'));
