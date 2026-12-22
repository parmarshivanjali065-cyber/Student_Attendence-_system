"""Phase 2 tests: Flask backend, validation, student/admin auth, and route protection."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app import create_app
from src.database.config import AppConfig


class Phase2AuthTestCase(unittest.TestCase):
    """Test suite for SnapClass Phase 2 Flask authentication & API boundaries."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self.temp_dir.name) / "test_auth.sqlite3"
        config = AppConfig(
            secret_key="test-secret-key-for-unit-tests",
            debug=False,
            port=5000,
            admin_invite_code="SNAP-ADMIN-2026",
            supabase_url="",
            supabase_key="",
            local_db_path=db_path,
        )
        self.app = create_app(config)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_health_and_public_pages(self) -> None:
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertGreaterEqual(data["phase"], 2)
        self.assertFalse(data["supabase"]["configured"])

        for route in ("/", "/login", "/register"):
            page_res = self.client.get(route)
            self.assertEqual(page_res.status_code, 200, f"Expected 200 for {route}")

    def test_unauthenticated_protection(self) -> None:
        for api_route in ("/api/auth/me", "/api/student/dashboard", "/api/admin/overview"):
            res = self.client.get(api_route)
            self.assertEqual(res.status_code, 401, f"Expected 401 for {api_route}")

        for page_route in ("/student-dashboard", "/admin-dashboard", "/face-attendance", "/voice-attendance"):
            res = self.client.get(page_route)
            self.assertEqual(res.status_code, 302)
            self.assertIn("/login", res.headers["Location"])

    def test_registration_validation_errors(self) -> None:
        bad_payloads = [
            {
                "role": "student",
                "full_name": "A",
                "roll_number": "CS01",
                "email": "bad-email",
                "password": "Password1",
            },
            {
                "role": "student",
                "full_name": "Aarav Sharma",
                "roll_number": "",
                "email": "aarav@college.edu",
                "password": "Password1",
            },
            {
                "role": "student",
                "full_name": "Aarav Sharma",
                "roll_number": "CS2026-001",
                "email": "aarav@college.edu",
                "password": "short",
            },
            {
                "role": "student",
                "full_name": "Aarav Sharma",
                "roll_number": "CS2026-001",
                "email": "aarav@college.edu",
                "password": "Password1",
                "confirm_password": "Password2",
            },
        ]
        for payload in bad_payloads:
            res = self.client.post("/api/auth/register", json=payload)
            self.assertEqual(res.status_code, 400)

    def test_student_register_login_access_and_logout(self) -> None:
        # 1. Register student
        reg_res = self.client.post(
            "/api/auth/register",
            json={
                "role": "student",
                "full_name": "Aarav Sharma",
                "roll_number": "cs2026-042",
                "department": "CSE",
                "email": "aarav@college.edu",
                "password": "Password123",
                "confirm_password": "Password123",
            },
        )
        self.assertEqual(reg_res.status_code, 201)
        user_data = reg_res.get_json()["user"]
        self.assertEqual(user_data["roll_number"], "CS2026-042")
        self.assertNotIn("password_hash", user_data)

        # 2. Duplicate email/roll rejected
        dup_res = self.client.post(
            "/api/auth/register",
            json={
                "role": "student",
                "full_name": "Another Student",
                "roll_number": "CS2026-042",
                "email": "other@college.edu",
                "password": "Password123",
            },
        )
        self.assertEqual(dup_res.status_code, 409)

        # 3. Wrong password rejected
        bad_login = self.client.post(
            "/api/auth/login",
            json={"role": "student", "identifier": "CS2026-042", "password": "WrongPassword1"},
        )
        self.assertEqual(bad_login.status_code, 401)

        # 4. Login by roll number succeeds
        login_res = self.client.post(
            "/api/auth/login",
            json={"role": "student", "identifier": "cs2026-042", "password": "Password123"},
        )
        self.assertEqual(login_res.status_code, 200)
        self.assertEqual(login_res.get_json()["redirect_to"], "/student-dashboard")

        # 5. Access student dashboard & APIs
        self.assertEqual(self.client.get("/student-dashboard").status_code, 200)
        self.assertEqual(self.client.get("/face-attendance").status_code, 200)
        self.assertEqual(self.client.get("/voice-attendance").status_code, 200)

        dash_api = self.client.get("/api/student/dashboard")
        self.assertEqual(dash_api.status_code, 200)
        dash_json = dash_api.get_json()
        self.assertEqual(dash_json["student"]["full_name"], "Aarav Sharma")
        self.assertEqual(dash_json["stats"]["total_classes"], 0)
        self.assertIsNone(dash_json["stats"]["attendance_percentage"])

        # 6. Face & Voice modules are independent and validate empty payloads with 400
        self.assertEqual(self.client.post("/api/face/verify", json={}).status_code, 400)
        self.assertEqual(self.client.post("/api/voice/verify", json={}).status_code, 400)

        # 7. Student cannot access Admin API
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 403)

        # 8. Logout clears session
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_admin_auth_and_student_search(self) -> None:
        # Register a student first
        self.client.post(
            "/api/auth/register",
            json={
                "role": "student",
                "full_name": "Priya Nair",
                "roll_number": "ECE2026-011",
                "department": "ECE",
                "email": "priya@college.edu",
                "password": "Password123",
            },
        )

        # Admin registration without valid invite code is rejected
        bad_admin = self.client.post(
            "/api/auth/register",
            json={
                "role": "admin",
                "full_name": "Dr. Rao",
                "email": "rao@college.edu",
                "password": "Password123",
                "admin_invite_code": "WRONG-CODE",
            },
        )
        self.assertEqual(bad_admin.status_code, 403)

        # Admin registration with valid invite code succeeds
        ok_admin = self.client.post(
            "/api/auth/register",
            json={
                "role": "admin",
                "full_name": "Dr. Rao",
                "email": "rao@college.edu",
                "password": "Password123",
                "admin_invite_code": "SNAP-ADMIN-2026",
            },
        )
        self.assertEqual(ok_admin.status_code, 201)

        # Admin login succeeds
        login_res = self.client.post(
            "/api/auth/login",
            json={"role": "admin", "identifier": "rao@college.edu", "password": "Password123"},
        )
        self.assertEqual(login_res.status_code, 200)
        self.assertEqual(login_res.get_json()["redirect_to"], "/admin-dashboard")

        # Admin dashboard & overview search
        self.assertEqual(self.client.get("/admin-dashboard").status_code, 200)
        overview = self.client.get("/api/admin/overview?q=Priya").get_json()
        self.assertEqual(overview["stats"]["total_students"], 1)
        self.assertEqual(len(overview["students"]), 1)
        self.assertEqual(overview["students"][0]["roll_number"], "ECE2026-011")

        # Admin cannot access student-only dashboard API
        self.assertEqual(self.client.get("/api/student/dashboard").status_code, 403)


if __name__ == "__main__":
    unittest.main()
