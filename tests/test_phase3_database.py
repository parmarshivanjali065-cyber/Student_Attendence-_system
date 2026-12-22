"""Phase 3 tests: Supabase connection, error handling, schema readiness, and classes CRUD."""

from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from app import create_app
from src.database.config import AppConfig
from src.database.supabase_client import (
    SUPABASE_TABLES,
    DatabaseConnectionError,
    DatabasePermissionError,
    DatabaseSchemaError,
    SupabaseGateway,
)


def make_mock_postgrest_transport(missing_tables: set[str] | None = None, auth_fail: bool = False):
    """Create an in-memory PostgREST MockTransport simulating Supabase REST responses."""
    missing = missing_tables or set()
    store: dict[str, list[dict]] = {name: [] for name in SUPABASE_TABLES}

    def handler(request: httpx.Request) -> httpx.Response:
        if auth_fail:
            return httpx.Response(401, json={"message": "Invalid API key"})

        parsed = urlparse(str(request.url))
        table = parsed.path.rsplit("/", 1)[-1]
        if table in missing or table not in store:
            return httpx.Response(
                404,
                json={"code": "PGRST205", "message": f"Could not find table '{table}'"},
            )

        rows = store[table]
        params = parse_qs(parsed.query)

        if request.method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            new_row = {"id": str(uuid.uuid4()), "created_at": "2026-12-18T12:00:00Z", **body}
            rows.append(new_row)
            return httpx.Response(201, json=[new_row])

        if request.method == "GET":
            filtered = list(rows)
            for key, values in params.items():
                val = values[0]
                if key in {"select", "order", "limit", "or"}:
                    continue
                if val.startswith("eq."):
                    target = val[3:]
                    filtered = [r for r in filtered if str(r.get(key, "")) == target]
                elif val.startswith("ilike."):
                    target = val[6:].lower()
                    filtered = [r for r in filtered if str(r.get(key, "")).lower() == target]

            if "or" in params:
                expr = params["or"][0].strip("()")
                matched = []
                for row in filtered:
                    for cond in expr.split(","):
                        col, _, pattern = cond.partition(".ilike.")
                        clean_pat = pattern.strip("*").lower()
                        val = str(row.get(col, "")).lower()
                        if (pattern.startswith("*") and clean_pat in val) or val == clean_pat:
                            matched.append(row)
                            break
                filtered = matched

            total = len(filtered)
            if "limit" in params:
                filtered = filtered[: int(params["limit"][0])]
            return httpx.Response(
                200,
                json=filtered,
                headers={"Content-Range": f"0-{max(len(filtered) - 1, 0)}/{total}"},
            )

        return httpx.Response(405, json={"message": "Method not allowed"})

    return httpx.MockTransport(handler)


class Phase3SupabaseTestCase(unittest.TestCase):
    """Test suite for SnapClass Phase 3 Supabase integration and error handling."""

    def test_gateway_config_validation_and_error_handling(self) -> None:
        invalid_gw = SupabaseGateway(url="not-a-url", key="abc")
        self.assertFalse(invalid_gw.is_configured)
        report = invalid_gw.test_connection()
        self.assertFalse(report["configured"])
        self.assertEqual(report["mode"], "local_sqlite_fallback")

        # Permission error (401)
        perm_gw = SupabaseGateway(
            url="https://demo.supabase.co",
            key="bad-key",
            http_client=httpx.Client(transport=make_mock_postgrest_transport(auth_fail=True)),
        )
        self.assertTrue(perm_gw.is_configured)
        with self.assertRaises(DatabasePermissionError):
            perm_gw.select("students")

        # Missing table error (PGRST205)
        schema_gw = SupabaseGateway(
            url="https://demo.supabase.co",
            key="valid-key",
            http_client=httpx.Client(transport=make_mock_postgrest_transport(missing_tables={"attendance"})),
        )
        with self.assertRaises(DatabaseSchemaError):
            schema_gw.select("attendance")

        conn_report = schema_gw.test_connection()
        self.assertTrue(conn_report["reachable"])
        self.assertFalse(conn_report["ready"])
        self.assertEqual(conn_report["tables"]["attendance"], "missing")
        self.assertEqual(conn_report["tables"]["students"], "ready")

        # Network connection error
        def failing_handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("DNS lookup failed")

        net_gw = SupabaseGateway(
            url="https://demo.supabase.co",
            key="valid-key",
            http_client=httpx.Client(transport=httpx.MockTransport(failing_handler)),
        )
        with self.assertRaises(DatabaseConnectionError):
            net_gw.select("students")

    def test_supabase_mode_end_to_end_students_admins_classes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = AppConfig(
                secret_key="phase3-test-secret",
                debug=False,
                port=5000,
                admin_invite_code="ADMIN-PHASE3",
                supabase_url="https://demo.supabase.co",
                supabase_key="service-role-test-key",
                local_db_path=Path(temp_dir) / "unused.sqlite3",
            )
            app = create_app(config)
            app.config["TESTING"] = True

            # Attach mock PostgREST transport to gateway
            mock_client = httpx.Client(transport=make_mock_postgrest_transport())
            app.extensions["supabase_gateway"].http_client = mock_client
            client = app.test_client()

            # 1. Verify /api/db/status?check_connection=true confirms all 6 tables ready
            db_res = client.get("/api/db/status?check_connection=true")
            self.assertEqual(db_res.status_code, 200)
            db_json = db_res.get_json()
            self.assertTrue(db_json["ready"])
            for table in SUPABASE_TABLES:
                self.assertEqual(db_json["tables"][table], "ready")

            # 2. Register and login student using UUID primary key from Supabase
            reg_res = client.post(
                "/api/auth/register",
                json={
                    "role": "student",
                    "full_name": "Neha Verma",
                    "roll_number": "IT2026-009",
                    "department": "IT",
                    "email": "neha@college.edu",
                    "password": "Password123",
                },
            )
            self.assertEqual(reg_res.status_code, 201)
            student_id = reg_res.get_json()["user"]["id"]
            self.assertIsInstance(student_id, str)
            self.assertIn("-", student_id)

            login_res = client.post(
                "/api/auth/login",
                json={"role": "student", "identifier": "IT2026-009", "password": "Password123"},
            )
            self.assertEqual(login_res.status_code, 200)
            self.assertEqual(client.get("/api/auth/me").status_code, 200)

            dash_res = client.get("/api/student/dashboard")
            self.assertEqual(dash_res.status_code, 200)
            self.assertEqual(dash_res.get_json()["student"]["full_name"], "Neha Verma")
            client.post("/api/auth/logout")

            # 3. Register and login admin, then create and list classes
            client.post(
                "/api/auth/register",
                json={
                    "role": "admin",
                    "full_name": "Prof. Kapoor",
                    "email": "kapoor@college.edu",
                    "password": "Password123",
                    "admin_invite_code": "ADMIN-PHASE3",
                },
            )
            client.post(
                "/api/auth/login",
                json={"role": "admin", "identifier": "kapoor@college.edu", "password": "Password123"},
            )

            cls_res = client.post(
                "/api/classes",
                json={
                    "course_code": "CS501",
                    "class_name": "Artificial Intelligence",
                    "department": "CSE",
                },
            )
            self.assertEqual(cls_res.status_code, 201)
            self.assertEqual(cls_res.get_json()["class"]["course_code"], "CS501")

            # Duplicate course code rejected
            dup_cls = client.post(
                "/api/classes",
                json={"course_code": "cs501", "class_name": "Duplicate", "department": "CSE"},
            )
            self.assertEqual(dup_cls.status_code, 409)

            overview = client.get("/api/admin/overview?q=Neha").get_json()
            self.assertEqual(overview["stats"]["total_students"], 1)
            self.assertEqual(len(overview["classes"]), 1)

    def test_schema_sql_contains_required_tables(self) -> None:
        schema_path = Path(__file__).resolve().parent.parent / "src" / "database" / "schema.sql"
        sql = schema_path.read_text(encoding="utf-8")
        for table in SUPABASE_TABLES:
            self.assertIn(f"CREATE TABLE IF NOT EXISTS public.{table}", sql)


if __name__ == "__main__":
    unittest.main()
