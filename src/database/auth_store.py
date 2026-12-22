"""Authentication storage repository for SnapClass.

Provides clean persistence for `students` and `admins` without seeding any
fake records. In Phase 2 (before Phase 3 Supabase tables are provisioned),
uses an empty-by-default local SQLite database so registration and login APIs
work securely with cryptographic password hashes.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from src.database.supabase_client import (
    DatabaseConnectionError,
    DatabasePermissionError,
    DatabaseSchemaError,
    DuplicateRecordError,
    SupabaseGateway,
)


class DatabaseError(RuntimeError):
    """Raised on unexpected storage failures."""


class DuplicateUserError(ValueError):
    """Raised when email or roll number is already registered."""

    def __init__(self, message: str, field: str = "email") -> None:
        super().__init__(message)
        self.field = field


class AuthRepository:
    """Handles student, admin, and teacher account persistence."""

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
        try:
            yield conn
        finally:
            conn.close()

    def _init_local_schema(self) -> None:
        """Create empty students and admins tables if they do not exist."""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS students (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        full_name TEXT NOT NULL,
                        roll_number TEXT NOT NULL UNIQUE,
                        department TEXT NOT NULL DEFAULT '',
                        email TEXT NOT NULL UNIQUE,
                        password_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS admins (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        full_name TEXT NOT NULL,
                        email TEXT NOT NULL UNIQUE,
                        password_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS teachers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        full_name TEXT NOT NULL,
                        email TEXT NOT NULL UNIQUE,
                        department TEXT NOT NULL DEFAULT '',
                        password_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.commit()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to initialize auth storage: {exc}") from exc

    @staticmethod
    def _row_to_user(row: sqlite3.Row | None, role: str) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        data["role"] = role
        return data

    @staticmethod
    def _sanitize_or_term(value: str) -> str:
        return value.replace(",", "").replace("(", "").replace(")", "").strip()

    def create_student(
        self,
        full_name: str,
        roll_number: str,
        department: str,
        email: str,
        password_hash: str,
    ) -> dict[str, Any]:
        """Insert a new student record with hashed password."""
        if self.use_supabase and self.supabase_gateway:
            try:
                existing_email = self.supabase_gateway.select(
                    "students", columns="id", filters={"email": f"ilike.{email.lower()}"}, limit=1
                )
                if existing_email:
                    raise DuplicateUserError("A student with this email is already registered.", "email")

                existing_roll = self.supabase_gateway.select(
                    "students",
                    columns="id",
                    filters={"roll_number": f"ilike.{roll_number.upper()}"},
                    limit=1,
                )
                if existing_roll:
                    raise DuplicateUserError(
                        "A student with this roll number is already registered.", "roll_number"
                    )

                created = self.supabase_gateway.insert(
                    "students",
                    {
                        "full_name": full_name,
                        "roll_number": roll_number.upper(),
                        "department": department,
                        "email": email.lower(),
                        "password_hash": password_hash,
                    },
                )
                created.pop("password_hash", None)
                created["role"] = "student"
                return created
            except DuplicateRecordError as exc:
                raise DuplicateUserError("Email or roll number is already registered.", "email") from exc
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                existing_email = conn.execute(
                    "SELECT id FROM students WHERE LOWER(email) = LOWER(?)",
                    (email,),
                ).fetchone()
                if existing_email:
                    raise DuplicateUserError("A student with this email is already registered.", "email")

                existing_roll = conn.execute(
                    "SELECT id FROM students WHERE UPPER(roll_number) = UPPER(?)",
                    (roll_number,),
                ).fetchone()
                if existing_roll:
                    raise DuplicateUserError(
                        "A student with this roll number is already registered.", "roll_number"
                    )

                cursor = conn.execute(
                    """
                    INSERT INTO students (full_name, roll_number, department, email, password_hash)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (full_name, roll_number.upper(), department, email.lower(), password_hash),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT id, full_name, roll_number, department, email, created_at FROM students WHERE id = ?",
                    (cursor.lastrowid,),
                ).fetchone()
                return self._row_to_user(row, "student") or {}
        except DuplicateUserError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not register student: {exc}") from exc

    def create_admin(
        self,
        full_name: str,
        email: str,
        password_hash: str,
    ) -> dict[str, Any]:
        """Insert a new admin record with hashed password."""
        if self.use_supabase and self.supabase_gateway:
            try:
                existing = self.supabase_gateway.select(
                    "admins", columns="id", filters={"email": f"ilike.{email.lower()}"}, limit=1
                )
                if existing:
                    raise DuplicateUserError("An admin with this email is already registered.", "email")

                created = self.supabase_gateway.insert(
                    "admins",
                    {
                        "full_name": full_name,
                        "email": email.lower(),
                        "password_hash": password_hash,
                    },
                )
                created.pop("password_hash", None)
                created["role"] = "admin"
                return created
            except DuplicateRecordError as exc:
                raise DuplicateUserError("An admin with this email is already registered.", "email") from exc
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                existing = conn.execute(
                    "SELECT id FROM admins WHERE LOWER(email) = LOWER(?)",
                    (email,),
                ).fetchone()
                if existing:
                    raise DuplicateUserError("An admin with this email is already registered.", "email")

                cursor = conn.execute(
                    """
                    INSERT INTO admins (full_name, email, password_hash)
                    VALUES (?, ?, ?)
                    """,
                    (full_name, email.lower(), password_hash),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT id, full_name, email, created_at FROM admins WHERE id = ?",
                    (cursor.lastrowid,),
                ).fetchone()
                return self._row_to_user(row, "admin") or {}
        except DuplicateUserError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not register admin: {exc}") from exc

    def find_student_by_identifier(self, identifier: str) -> dict[str, Any] | None:
        """Look up a student by college email or roll number."""
        cleaned = identifier.strip()
        if self.use_supabase and self.supabase_gateway:
            safe = self._sanitize_or_term(cleaned)
            try:
                rows = self.supabase_gateway.select(
                    "students",
                    columns="id,full_name,roll_number,department,email,password_hash,created_at",
                    or_filter=f"email.ilike.{safe},roll_number.ilike.{safe}",
                    limit=1,
                )
                if not rows:
                    return None
                row = dict(rows[0])
                row["role"] = "student"
                return row
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                row = conn.execute(
                    """
                    SELECT id, full_name, roll_number, department, email, password_hash, created_at
                    FROM students
                    WHERE LOWER(email) = LOWER(?) OR UPPER(roll_number) = UPPER(?)
                    """,
                    (cleaned, cleaned),
                ).fetchone()
                return self._row_to_user(row, "student")
        except sqlite3.Error as exc:
            raise DatabaseError(f"Database query failed: {exc}") from exc

    def find_admin_by_email(self, email: str) -> dict[str, Any] | None:
        """Look up an admin by email."""
        cleaned = email.strip()
        if self.use_supabase and self.supabase_gateway:
            try:
                rows = self.supabase_gateway.select(
                    "admins",
                    columns="id,full_name,email,password_hash,created_at",
                    filters={"email": f"ilike.{cleaned.lower()}"},
                    limit=1,
                )
                if not rows:
                    return None
                row = dict(rows[0])
                row["role"] = "admin"
                return row
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                row = conn.execute(
                    """
                    SELECT id, full_name, email, password_hash, created_at
                    FROM admins
                    WHERE LOWER(email) = LOWER(?)
                    """,
                    (cleaned,),
                ).fetchone()
                return self._row_to_user(row, "admin")
        except sqlite3.Error as exc:
            raise DatabaseError(f"Database query failed: {exc}") from exc

    def get_public_user(self, role: str, user_id: str | int) -> dict[str, Any] | None:
        """Fetch sanitized user details (never returns password_hash)."""
        if self.use_supabase and self.supabase_gateway:
            try:
                if role == "student":
                    rows = self.supabase_gateway.select(
                        "students",
                        columns="id,full_name,roll_number,department,email,created_at",
                        filters={"id": f"eq.{user_id}"},
                        limit=1,
                    )
                elif role == "admin":
                    rows = self.supabase_gateway.select(
                        "admins",
                        columns="id,full_name,email,created_at",
                        filters={"id": f"eq.{user_id}"},
                        limit=1,
                    )
                else:
                    return None
                if not rows:
                    return None
                row = dict(rows[0])
                row["role"] = role
                return row
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                if role == "student":
                    row = conn.execute(
                        "SELECT id, full_name, roll_number, department, email, created_at FROM students WHERE id = ?",
                        (user_id,),
                    ).fetchone()
                    return self._row_to_user(row, "student")
                if role == "admin":
                    row = conn.execute(
                        "SELECT id, full_name, email, created_at FROM admins WHERE id = ?",
                        (user_id,),
                    ).fetchone()
                    return self._row_to_user(row, "admin")
                return None
        except sqlite3.Error as exc:
            raise DatabaseError(f"Database query failed: {exc}") from exc

    def count_registered_students(self) -> int:
        """Return actual count of registered students (0 when empty)."""
        if self.use_supabase and self.supabase_gateway:
            try:
                return self.supabase_gateway.count("students")
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                row = conn.execute("SELECT COUNT(*) AS total FROM students").fetchone()
                return int(row["total"]) if row else 0
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to count students: {exc}") from exc

    def list_registered_students(self, search: str = "") -> list[dict[str, Any]]:
        """Return real registered students filtered optionally by name or roll number."""
        if self.use_supabase and self.supabase_gateway:
            try:
                or_filter = None
                if search.strip():
                    safe = self._sanitize_or_term(search)
                    or_filter = f"full_name.ilike.*{safe}*,roll_number.ilike.*{safe}*"
                return self.supabase_gateway.select(
                    "students",
                    columns="id,full_name,roll_number,department,email,created_at",
                    or_filter=or_filter,
                    order="created_at.desc",
                )
            except (DatabaseConnectionError, DatabasePermissionError, DatabaseSchemaError) as exc:
                raise DatabaseError(str(exc)) from exc

        try:
            with self._get_conn() as conn:
                if search.strip():
                    term = f"%{search.strip()}%"
                    rows = conn.execute(
                        """
                        SELECT id, full_name, roll_number, department, email, created_at
                        FROM students
                        WHERE full_name LIKE ? OR roll_number LIKE ?
                        ORDER BY created_at DESC
                        """,
                        (term, term),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, full_name, roll_number, department, email, created_at
                        FROM students
                        ORDER BY created_at DESC
                        """
                    ).fetchall()
                return [dict(r) for r in rows]
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to list students: {exc}") from exc
