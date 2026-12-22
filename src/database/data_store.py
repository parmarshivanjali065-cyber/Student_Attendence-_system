"""Academic & attendance data repository for SnapClass.

Manages `classes`, `teachers`, `attendance`, and `biometric_profiles` across
Supabase PostgreSQL (when configured) or the empty local SQLite mirror.
Never seeds fake attendance or class records.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from src.database.auth_store import DatabaseError, DuplicateUserError
from src.database.supabase_client import (
    DatabaseConnectionError,
    DatabasePermissionError,
    DatabaseSchemaError,
    DuplicateRecordError,
    SupabaseGateway,
)


class AcademicRepository:
    """Handles persistence for classes, teachers, attendance, and biometric profiles."""

    def __init__(self, db_path: Path, supabase_gateway: SupabaseGateway | None = None) -> None:
        self.db_path = db_path
        self.supabase_gateway = supabase_gateway
        if not self.use_supabase:
            self._init_local_schema()

    @property
    def use_supabase(self) -> bool:
        """Return True when Supabase credentials are configured."""
        return bool(self.supabase_gateway and self.supabase_gateway.is_configured)

    @contextmanager
    def _get_conn(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def _init_local_schema(self) -> None:
        """Create empty classes, attendance, and biometric_profiles tables if missing."""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS classes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        course_code TEXT NOT NULL UNIQUE,
                        class_name TEXT NOT NULL,
                        department TEXT NOT NULL DEFAULT '',
                        teacher_id INTEGER REFERENCES teachers(id) ON DELETE SET NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS attendance (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
                        class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
                        attendance_date TEXT NOT NULL DEFAULT CURRENT_DATE,
                        marked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        verification_method TEXT NOT NULL CHECK (verification_method IN ('face', 'voice', 'manual')),
                        confidence_score REAL,
                        status TEXT NOT NULL DEFAULT 'present' CHECK (status IN ('present', 'absent', 'late')),
                        UNIQUE (student_id, class_id, attendance_date)
                    )
                    """
                )
                self._migrate_sqlite_attendance_if_needed(conn)
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS biometric_profiles (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
                        modality TEXT NOT NULL CHECK (modality IN ('face', 'voice')),
                        embedding TEXT NOT NULL,
                        sample_count INTEGER NOT NULL DEFAULT 1,
                        model_name TEXT NOT NULL,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE (student_id, modality)
                    )
                    """
                )
                conn.commit()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to initialize academic tables: {exc}") from exc

    @staticmethod
    def _migrate_sqlite_attendance_if_needed(conn: sqlite3.Connection) -> None:
        """Upgrade older SQLite attendance table CHECK constraints to include 'late' and 'manual'."""
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'attendance'"
        ).fetchone()
        if not row or not row[0]:
            return
        ddl = str(row[0]).lower()
        if "'late'" in ddl and "'manual'" in ddl:
            return
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("ALTER TABLE attendance RENAME TO attendance_legacy")
        conn.execute(
            """
            CREATE TABLE attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
                class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
                attendance_date TEXT NOT NULL DEFAULT CURRENT_DATE,
                marked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                verification_method TEXT NOT NULL CHECK (verification_method IN ('face', 'voice', 'manual')),
                confidence_score REAL,
                status TEXT NOT NULL DEFAULT 'present' CHECK (status IN ('present', 'absent', 'late')),
                UNIQUE (student_id, class_id, attendance_date)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO attendance (id, student_id, class_id, attendance_date, marked_at, verification_method, confidence_score, status)
            SELECT id, student_id, class_id, attendance_date, marked_at, verification_method, confidence_score, status
            FROM attendance_legacy
            """
        )
        conn.execute("DROP TABLE attendance_legacy")
        conn.execute("PRAGMA foreign_keys = ON")

    def create_class(
        self,
        course_code: str,
        class_name: str,
        department: str = "",
        teacher_id: str | int | None = None,
    ) -> dict[str, Any]:
        """Create a new class/subject record."""
        normalized_code = course_code.strip().upper()
        cleaned_name = class_name.strip()
        cleaned_dept = department.strip()

        if self.use_supabase and self.supabase_gateway:
            try:
                existing = self.supabase_gateway.select(
                    "classes",
                    columns="id",
                    filters={"course_code": f"ilike.{normalized_code}"},
                    limit=1,
                )
                if existing:
                    raise DuplicateUserError(
                        f"Class with course code '{normalized_code}' already exists.",
                        "course_code",
                    )

                payload: dict[str, Any] = {
                    "course_code": normalized_code,
                    "class_name": cleaned_name,
                    "department": cleaned_dept,
                }
                if teacher_id is not None:
                    payload["teacher_id"] = teacher_id
                return self.supabase_gateway.insert("classes", payload)
            except DuplicateRecordError as exc:
                raise DuplicateUserError(
                    f"Class with course code '{normalized_code}' already exists.",
                    "course_code",
                ) from exc
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                existing = conn.execute(
                    "SELECT id FROM classes WHERE UPPER(course_code) = UPPER(?)",
                    (normalized_code,),
                ).fetchone()
                if existing:
                    raise DuplicateUserError(
                        f"Class with course code '{normalized_code}' already exists.",
                        "course_code",
                    )
                cursor = conn.execute(
                    """
                    INSERT INTO classes (course_code, class_name, department, teacher_id)
                    VALUES (?, ?, ?, ?)
                    """,
                    (normalized_code, cleaned_name, cleaned_dept, teacher_id),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT id, course_code, class_name, department, teacher_id, created_at FROM classes WHERE id = ?",
                    (cursor.lastrowid,),
                ).fetchone()
                return dict(row) if row else {}
        except DuplicateUserError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not create class: {exc}") from exc

    def list_classes(self) -> list[dict[str, Any]]:
        """List all configured classes ordered by course code."""
        if self.use_supabase and self.supabase_gateway:
            try:
                return self.supabase_gateway.select(
                    "classes",
                    columns="id,course_code,class_name,department,teacher_id,created_at",
                    order="course_code.asc",
                )
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                rows = conn.execute(
                    "SELECT id, course_code, class_name, department, teacher_id, created_at FROM classes ORDER BY course_code ASC"
                ).fetchall()
                return [dict(r) for r in rows]
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not load classes: {exc}") from exc

    def count_student_attendance(self, student_id: str | int) -> dict[str, Any]:
        """Compute real attendance counts for a student without fake numbers."""
        if self.use_supabase and self.supabase_gateway:
            try:
                total_classes = self.supabase_gateway.count("classes")
                present_classes = self.supabase_gateway.count(
                    "attendance",
                    filters={"student_id": f"eq.{student_id}", "status": "eq.present"},
                )
                late_classes = self.supabase_gateway.count(
                    "attendance",
                    filters={"student_id": f"eq.{student_id}", "status": "eq.late"},
                )
                absent_classes = self.supabase_gateway.count(
                    "attendance",
                    filters={"student_id": f"eq.{student_id}", "status": "eq.absent"},
                )
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc
        else:
            try:
                with self._get_conn() as conn:
                    total_classes = int(
                        conn.execute("SELECT COUNT(*) FROM classes").fetchone()[0]
                    )
                    present_classes = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM attendance WHERE student_id = ? AND status = 'present'",
                            (student_id,),
                        ).fetchone()[0]
                    )
                    late_classes = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM attendance WHERE student_id = ? AND status = 'late'",
                            (student_id,),
                        ).fetchone()[0]
                    )
                    absent_classes = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM attendance WHERE student_id = ? AND status = 'absent'",
                            (student_id,),
                        ).fetchone()[0]
                    )
            except sqlite3.Error as exc:
                raise DatabaseError(f"Failed to compute attendance stats: {exc}") from exc

        attended = present_classes + late_classes
        recorded = attended + absent_classes
        pct = round((attended / recorded) * 100, 1) if recorded > 0 else None
        return {
            "total_classes": total_classes,
            "present_classes": present_classes,
            "late_classes": late_classes,
            "absent_classes": absent_classes,
            "attendance_percentage": pct,
        }

    def get_class_by_id(self, class_id: str | int) -> dict[str, Any] | None:
        """Fetch a class record by ID."""
        if self.use_supabase and self.supabase_gateway:
            try:
                rows = self.supabase_gateway.select(
                    "classes",
                    columns="id,course_code,class_name,department,teacher_id,created_at",
                    filters={"id": f"eq.{class_id}"},
                    limit=1,
                )
                return rows[0] if rows else None
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                row = conn.execute(
                    "SELECT id, course_code, class_name, department, teacher_id, created_at FROM classes WHERE id = ?",
                    (class_id,),
                ).fetchone()
                return dict(row) if row else None
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not look up class: {exc}") from exc

    @staticmethod
    def _decode_embedding(raw: Any) -> list[float]:
        if isinstance(raw, list):
            return [float(x) for x in raw]
        if isinstance(raw, str):
            parsed = json.loads(raw)
            return [float(x) for x in parsed]
        return []

    def get_biometric_profile(
        self, student_id: str | int, modality: str
    ) -> dict[str, Any] | None:
        """Fetch a student's biometric profile for 'face' or 'voice'."""
        if self.use_supabase and self.supabase_gateway:
            try:
                rows = self.supabase_gateway.select(
                    "biometric_profiles",
                    columns="id,student_id,modality,embedding,sample_count,model_name,updated_at",
                    filters={"student_id": f"eq.{student_id}", "modality": f"eq.{modality}"},
                    limit=1,
                )
                if not rows:
                    return None
                row = dict(rows[0])
                row["embedding"] = self._decode_embedding(row.get("embedding"))
                return row
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                row = conn.execute(
                    """
                    SELECT id, student_id, modality, embedding, sample_count, model_name, updated_at
                    FROM biometric_profiles
                    WHERE student_id = ? AND modality = ?
                    """,
                    (student_id, modality),
                ).fetchone()
                if not row:
                    return None
                data = dict(row)
                data["embedding"] = self._decode_embedding(data.get("embedding"))
                return data
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to read biometric profile: {exc}") from exc

    def list_biometric_profiles(self, modality: str) -> list[dict[str, Any]]:
        """List all enrolled biometric profiles for a given modality ('face' or 'voice')."""
        if self.use_supabase and self.supabase_gateway:
            try:
                rows = self.supabase_gateway.select(
                    "biometric_profiles",
                    columns="id,student_id,modality,embedding,sample_count,model_name,updated_at",
                    filters={"modality": f"eq.{modality}"},
                )
                result = []
                for r in rows:
                    item = dict(r)
                    item["embedding"] = self._decode_embedding(item.get("embedding"))
                    result.append(item)
                return result
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT id, student_id, modality, embedding, sample_count, model_name, updated_at
                    FROM biometric_profiles
                    WHERE modality = ?
                    """,
                    (modality,),
                ).fetchall()
                result = []
                for r in rows:
                    item = dict(r)
                    item["embedding"] = self._decode_embedding(item.get("embedding"))
                    result.append(item)
                return result
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to list biometric profiles: {exc}") from exc

    def save_biometric_profile(
        self,
        student_id: str | int,
        modality: str,
        embedding: list[float],
        sample_count: int,
        model_name: str,
        allow_update: bool = False,
    ) -> dict[str, Any]:
        """Store a student's biometric embedding, preventing unintended duplicate enrollment."""
        existing = self.get_biometric_profile(student_id, modality)
        if existing and not allow_update:
            raise DuplicateUserError(
                f"A {modality} biometric profile is already registered for this student.",
                modality,
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        clean_vector = [float(x) for x in embedding]

        if self.use_supabase and self.supabase_gateway:
            try:
                saved = self.supabase_gateway.upsert(
                    "biometric_profiles",
                    {
                        "student_id": student_id,
                        "modality": modality,
                        "embedding": clean_vector,
                        "sample_count": sample_count,
                        "model_name": model_name,
                        "updated_at": now_iso,
                    },
                    on_conflict="student_id,modality",
                )
                return {
                    "id": saved.get("id"),
                    "student_id": saved.get("student_id", student_id),
                    "modality": modality,
                    "sample_count": saved.get("sample_count", sample_count),
                    "model_name": saved.get("model_name", model_name),
                    "updated_at": saved.get("updated_at", now_iso),
                }
            except DuplicateRecordError as exc:
                raise DuplicateUserError(
                    f"A {modality} biometric profile is already registered for this student.",
                    modality,
                ) from exc
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            serialized = json.dumps(clean_vector)
            with self._get_conn() as conn:
                if existing:
                    conn.execute(
                        """
                        UPDATE biometric_profiles
                        SET embedding = ?, sample_count = ?, model_name = ?, updated_at = ?
                        WHERE student_id = ? AND modality = ?
                        """,
                        (serialized, sample_count, model_name, now_iso, student_id, modality),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO biometric_profiles (student_id, modality, embedding, sample_count, model_name, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (student_id, modality, serialized, sample_count, model_name, now_iso),
                    )
                conn.commit()
                row = conn.execute(
                    """
                    SELECT id, student_id, modality, sample_count, model_name, updated_at
                    FROM biometric_profiles
                    WHERE student_id = ? AND modality = ?
                    """,
                    (student_id, modality),
                ).fetchone()
                return dict(row) if row else {}
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to save biometric profile: {exc}") from exc

    def get_student_biometric_flags(self, student_id: str | int) -> dict[str, bool]:
        """Return enrollment booleans for face and voice modalities without fetching embeddings."""
        if self.use_supabase and self.supabase_gateway:
            try:
                rows = self.supabase_gateway.select(
                    "biometric_profiles",
                    columns="modality",
                    filters={"student_id": f"eq.{student_id}"},
                )
                modalities = {str(r.get("modality", "")).lower() for r in rows}
                return {
                    "face_enrolled": "face" in modalities,
                    "voice_enrolled": "voice" in modalities,
                }
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                rows = conn.execute(
                    "SELECT modality FROM biometric_profiles WHERE student_id = ?",
                    (student_id,),
                ).fetchall()
                modalities = {str(r["modality"]).lower() for r in rows}
                return {
                    "face_enrolled": "face" in modalities,
                    "voice_enrolled": "voice" in modalities,
                }
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to check biometric status: {exc}") from exc

    def list_all_biometric_flags(self) -> dict[str, dict[str, bool]]:
        """Map student_id -> {face_enrolled, voice_enrolled} without loading embedding vectors."""
        flags: dict[str, dict[str, bool]] = {}
        if self.use_supabase and self.supabase_gateway:
            try:
                rows = self.supabase_gateway.select(
                    "biometric_profiles",
                    columns="student_id,modality",
                )
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc
        else:
            try:
                with self._get_conn() as conn:
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT student_id, modality FROM biometric_profiles"
                        ).fetchall()
                    ]
            except sqlite3.Error as exc:
                raise DatabaseError(f"Failed to load biometric flags: {exc}") from exc

        for row in rows:
            sid = str(row.get("student_id", ""))
            modality = str(row.get("modality", "")).lower()
            if not sid:
                continue
            entry = flags.setdefault(sid, {"face_enrolled": False, "voice_enrolled": False})
            if modality == "face":
                entry["face_enrolled"] = True
            elif modality == "voice":
                entry["voice_enrolled"] = True
        return flags

    def mark_attendance(
        self,
        student_id: str | int,
        class_id: str | int,
        verification_method: str,
        confidence_score: float | None = None,
        attendance_date: str | None = None,
        status: str = "present",
        allow_update: bool = False,
    ) -> dict[str, Any]:
        """Record attendance for a student, class, and date while preventing duplicates."""
        if verification_method not in {"face", "voice", "manual"}:
            raise ValueError("verification_method must be 'face', 'voice', or 'manual'.")
        normalized_status = status.strip().lower()
        if normalized_status not in {"present", "absent", "late"}:
            raise ValueError("status must be 'present', 'absent', or 'late'.")

        target_date = attendance_date or date.today().isoformat()
        rounded_score = round(float(confidence_score), 4) if confidence_score is not None else None
        marked_at_iso = datetime.now(timezone.utc).isoformat()

        if self.use_supabase and self.supabase_gateway:
            try:
                existing = self.supabase_gateway.select(
                    "attendance",
                    columns="id",
                    filters={
                        "student_id": f"eq.{student_id}",
                        "class_id": f"eq.{class_id}",
                        "attendance_date": f"eq.{target_date}",
                    },
                    limit=1,
                )
                if existing and not allow_update:
                    raise DuplicateUserError(
                        "Attendance has already been marked for this class today.",
                        "attendance",
                    )

                payload = {
                    "student_id": student_id,
                    "class_id": class_id,
                    "attendance_date": target_date,
                    "marked_at": marked_at_iso,
                    "verification_method": verification_method,
                    "confidence_score": rounded_score,
                    "status": normalized_status,
                }
                if allow_update:
                    return self.supabase_gateway.upsert(
                        "attendance",
                        payload,
                        on_conflict="student_id,class_id,attendance_date",
                    )
                return self.supabase_gateway.insert("attendance", payload)
            except DuplicateRecordError as exc:
                raise DuplicateUserError(
                    "Attendance has already been marked for this class today.",
                    "attendance",
                ) from exc
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                existing = conn.execute(
                    """
                    SELECT id FROM attendance
                    WHERE student_id = ? AND class_id = ? AND attendance_date = ?
                    """,
                    (student_id, class_id, target_date),
                ).fetchone()
                if existing and not allow_update:
                    raise DuplicateUserError(
                        "Attendance has already been marked for this class today.",
                        "attendance",
                    )

                if existing and allow_update:
                    conn.execute(
                        """
                        UPDATE attendance
                        SET verification_method = ?, confidence_score = ?, status = ?, marked_at = ?
                        WHERE id = ?
                        """,
                        (
                            verification_method,
                            rounded_score,
                            normalized_status,
                            marked_at_iso,
                            existing["id"],
                        ),
                    )
                    target_id = existing["id"]
                else:
                    cursor = conn.execute(
                        """
                        INSERT INTO attendance (student_id, class_id, attendance_date, marked_at, verification_method, confidence_score, status)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            student_id,
                            class_id,
                            target_date,
                            marked_at_iso,
                            verification_method,
                            rounded_score,
                            normalized_status,
                        ),
                    )
                    target_id = cursor.lastrowid
                conn.commit()
                row = conn.execute(
                    """
                    SELECT id, student_id, class_id, attendance_date, marked_at, verification_method, confidence_score, status
                    FROM attendance
                    WHERE id = ?
                    """,
                    (target_id,),
                ).fetchone()
                return dict(row) if row else {}
        except DuplicateUserError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not mark attendance: {exc}") from exc

    @staticmethod
    def _extract_time_str(marked_at: Any) -> str:
        text = str(marked_at or "").strip()
        if "T" in text:
            time_part = text.split("T", 1)[1]
            return time_part[:8]
        if " " in text:
            time_part = text.split(" ", 1)[1]
            return time_part[:8]
        return text[:8]

    def list_attendance_records(
        self,
        *,
        attendance_date: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        month: int | None = None,
        year: int | None = None,
        student_id: str | int | None = None,
        class_id: str | int | None = None,
        method: str | None = None,
        status: str | None = None,
        search: str = "",
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Query joined attendance records with flexible date, month, year, status & student filters."""
        month_prefix = f"{int(year):04d}-{int(month):02d}" if (year and month) else None
        year_prefix = f"{int(year):04d}-" if (year and not month) else None
        search_clean = search.strip().lower()

        if self.use_supabase and self.supabase_gateway:
            try:
                filters: dict[str, str] = {}
                if student_id is not None and str(student_id).strip():
                    filters["student_id"] = f"eq.{student_id}"
                if class_id is not None and str(class_id).strip():
                    filters["class_id"] = f"eq.{class_id}"
                if attendance_date:
                    filters["attendance_date"] = f"eq.{attendance_date}"
                if method:
                    filters["verification_method"] = f"eq.{method.lower()}"
                if status:
                    filters["status"] = f"eq.{status.lower()}"

                rows = self.supabase_gateway.select(
                    "attendance",
                    columns="id,student_id,class_id,attendance_date,marked_at,verification_method,confidence_score,status",
                    filters=filters,
                    order="attendance_date.desc,marked_at.desc",
                )
                students_rows = self.supabase_gateway.select(
                    "students",
                    columns="id,full_name,roll_number,department,email",
                )
                students_by_id = {str(s["id"]): s for s in students_rows}
                classes_by_id = {str(c["id"]): c for c in self.list_classes()}
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

            hydrated: list[dict[str, Any]] = []
            for r in rows:
                sid = str(r.get("student_id", ""))
                cid = str(r.get("class_id", ""))
                d_str = str(r.get("attendance_date", ""))
                if from_date and d_str < from_date:
                    continue
                if to_date and d_str > to_date:
                    continue
                if month_prefix and not d_str.startswith(month_prefix):
                    continue
                if year_prefix and not d_str.startswith(year_prefix):
                    continue
                if month and not year and len(d_str) >= 7:
                    try:
                        if int(d_str[5:7]) != int(month):
                            continue
                    except ValueError:
                        continue

                st = students_by_id.get(sid, {})
                cls = classes_by_id.get(cid, {})
                if search_clean:
                    haystack = " ".join(
                        [
                            sid.lower(),
                            str(st.get("full_name", "")).lower(),
                            str(st.get("roll_number", "")).lower(),
                        ]
                    )
                    if search_clean not in haystack:
                        continue

                item = dict(r)
                item["student_name"] = st.get("full_name", "")
                item["roll_number"] = st.get("roll_number", "")
                item["department"] = st.get("department", "")
                item["course_code"] = cls.get("course_code", "")
                item["class_name"] = cls.get("class_name", "")
                item["time"] = self._extract_time_str(item.get("marked_at"))
                hydrated.append(item)
                if limit is not None and len(hydrated) >= limit:
                    break
            return hydrated

        clauses: list[str] = []
        params: list[Any] = []
        if student_id is not None and str(student_id).strip():
            clauses.append("CAST(a.student_id AS TEXT) = ?")
            params.append(str(student_id).strip())
        if class_id is not None and str(class_id).strip():
            clauses.append("CAST(a.class_id AS TEXT) = ?")
            params.append(str(class_id).strip())
        if attendance_date:
            clauses.append("a.attendance_date = ?")
            params.append(attendance_date)
        if from_date:
            clauses.append("a.attendance_date >= ?")
            params.append(from_date)
        if to_date:
            clauses.append("a.attendance_date <= ?")
            params.append(to_date)
        if month_prefix:
            clauses.append("a.attendance_date LIKE ?")
            params.append(f"{month_prefix}%")
        elif year_prefix:
            clauses.append("a.attendance_date LIKE ?")
            params.append(f"{year_prefix}%")
        elif month:
            clauses.append("substr(a.attendance_date, 6, 2) = ?")
            params.append(f"{int(month):02d}")
        if method:
            clauses.append("LOWER(a.verification_method) = ?")
            params.append(method.strip().lower())
        if status:
            clauses.append("LOWER(a.status) = ?")
            params.append(status.strip().lower())
        if search_clean:
            term = f"%{search_clean}%"
            clauses.append(
                "(LOWER(s.full_name) LIKE ? OR LOWER(s.roll_number) LIKE ? OR LOWER(CAST(a.student_id AS TEXT)) LIKE ?)"
            )
            params.extend([term, term, term])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = f"LIMIT {int(limit)}" if limit is not None else ""

        try:
            with self._get_conn() as conn:
                rows = conn.execute(
                    f"""
                    SELECT a.id, a.student_id, a.class_id, a.attendance_date, a.marked_at,
                           a.verification_method, a.confidence_score, a.status,
                           s.full_name AS student_name, s.roll_number, s.department,
                           c.course_code, c.class_name
                    FROM attendance a
                    LEFT JOIN students s ON s.id = a.student_id
                    LEFT JOIN classes c ON c.id = a.class_id
                    {where_sql}
                    ORDER BY a.attendance_date DESC, a.marked_at DESC
                    {limit_sql}
                    """,
                    tuple(params),
                ).fetchall()
                result: list[dict[str, Any]] = []
                for row in rows:
                    item = dict(row)
                    item["time"] = self._extract_time_str(item.get("marked_at"))
                    result.append(item)
                return result
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not query attendance records: {exc}") from exc

    def list_student_recent_attendance(
        self, student_id: str | int, limit: int = 10
    ) -> list[dict[str, Any]]:
        """Return recent verified attendance entries for a student."""
        if self.use_supabase and self.supabase_gateway:
            try:
                rows = self.supabase_gateway.select(
                    "attendance",
                    columns="id,student_id,class_id,attendance_date,marked_at,verification_method,confidence_score,status",
                    filters={"student_id": f"eq.{student_id}"},
                    order="marked_at.desc",
                    limit=limit,
                )
                classes_by_id = {str(c["id"]): c for c in self.list_classes()}
                for r in rows:
                    cls = classes_by_id.get(str(r.get("class_id")), {})
                    r["course_code"] = cls.get("course_code", "")
                    r["class_name"] = cls.get("class_name", "")
                return rows
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT a.id, a.student_id, a.class_id, a.attendance_date, a.marked_at,
                           a.verification_method, a.confidence_score, a.status,
                           c.course_code, c.class_name
                    FROM attendance a
                    LEFT JOIN classes c ON c.id = a.class_id
                    WHERE a.student_id = ?
                    ORDER BY a.marked_at DESC
                    LIMIT ?
                    """,
                    (student_id, limit),
                ).fetchall()
                return [dict(r) for r in rows]
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not load attendance records: {exc}") from exc
