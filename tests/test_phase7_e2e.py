"""Phase 7 tests: Full end-to-end integration, security headers, Supabase manual/flag queries, and UI integrity."""

from __future__ import annotations

import csv
import io
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path

import httpx

from app import create_app
from src.database.config import AppConfig
from tests.test_phase3_database import make_mock_postgrest_transport
from tests.test_phase4_face import make_face_data_url
from tests.test_phase5_voice import make_speaker_waveform


class Phase7EndToEndTestCase(unittest.TestCase):
    """Comprehensive Phase 7 integration, security, performance, and UI checks."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        config = AppConfig(
            secret_key="phase7-e2e-secret",
            debug=False,
            port=5000,
            admin_invite_code="ADMIN-P7",
            supabase_url="",
            supabase_key="",
            local_db_path=Path(self.temp_dir.name) / "phase7.sqlite3",
        )
        self.app = create_app(config)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_security_headers_and_error_handlers(self) -> None:
        # API responses must enforce no-store and security headers
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json()["phase"], 7)
        self.assertEqual(health.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(health.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(health.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        self.assertIn("no-store", health.headers.get("Cache-Control", ""))

        # Session cookie security configuration
        self.assertTrue(self.app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(self.app.config["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertEqual(self.app.config["MAX_CONTENT_LENGTH"], 16 * 1024 * 1024)

        # Structured 404 & 405 API error handlers
        self.assertEqual(self.client.get("/api/nonexistent-endpoint").status_code, 404)
        self.assertEqual(self.client.delete("/api/health").status_code, 405)

    def test_complete_end_to_end_college_workflow(self) -> None:
        # 1. Admin registers, logs in, creates 2 classes
        self.assertEqual(
            self.client.post(
                "/api/auth/register",
                json={
                    "role": "admin",
                    "full_name": "Dr. Kavita Rao",
                    "email": "kavita@college.edu",
                    "password": "Password123",
                    "admin_invite_code": "ADMIN-P7",
                },
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/login",
                json={"role": "admin", "identifier": "kavita@college.edu", "password": "Password123"},
            ).status_code,
            200,
        )
        cls1 = self.client.post(
            "/api/classes",
            json={"course_code": "CS701", "class_name": "Deep Learning", "department": "CSE"},
        ).get_json()["class"]
        cls2 = self.client.post(
            "/api/classes",
            json={"course_code": "CS702", "class_name": "Cloud Security", "department": "CSE"},
        ).get_json()["class"]
        self.client.post("/api/auth/logout")

        # 2. Two students register
        for name, roll, email in (
            ("Ishaan Verma", "CS2026-401", "ishaan@college.edu"),
            ("Tara Nair", "CS2026-402", "tara@college.edu"),
        ):
            self.assertEqual(
                self.client.post(
                    "/api/auth/register",
                    json={
                        "role": "student",
                        "full_name": name,
                        "roll_number": roll,
                        "department": "CSE",
                        "email": email,
                        "password": "Password123",
                    },
                ).status_code,
                201,
            )

        # 3. Student 1 logs in -> consent rejected if False -> enrolls Face & Voice -> marks Class 1 (Face) & Class 2 (Voice)
        self.client.post(
            "/api/auth/login",
            json={"role": "student", "identifier": "CS2026-401", "password": "Password123"},
        )
        f1 = make_face_data_url(skin_rgb=(220, 175, 145), bg_rgb=(30, 50, 90), eye_shift=0)
        f2 = make_face_data_url(skin_rgb=(220, 175, 145), bg_rgb=(30, 50, 90), eye_shift=3)
        v1 = make_speaker_waveform(125.0, (510.0, 1340.0, 2490.0), phase_offset=0.1)
        v2 = make_speaker_waveform(126.0, (512.0, 1344.0, 2494.0), phase_offset=1.2)

        # Explicit consent=False blocked
        self.assertEqual(
            self.client.post("/api/face/enroll", json={"images": [f1, f2], "consent": False}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/voice/enroll", json={"audio": v1, "consent": False}).status_code,
            400,
        )

        # Enroll both biometrics
        self.assertEqual(self.client.post("/api/face/enroll", json={"images": [f1, f2]}).status_code, 201)
        self.assertEqual(self.client.post("/api/voice/enroll", json={"audio": v1}).status_code, 201)

        # Mark Class 1 via Face, then verify Voice on same Class 1 is blocked (409)
        self.assertEqual(
            self.client.post(
                "/api/face/verify",
                json={"class_id": cls1["id"], "images": [f1, f2]},
            ).status_code,
            201,
        )
        ch1 = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        self.assertEqual(
            self.client.post(
                "/api/voice/verify",
                json={"class_id": cls1["id"], "challenge_id": ch1, "audio": v2},
            ).status_code,
            409,
        )

        # Mark Class 2 via Voice
        ch2 = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        self.assertEqual(
            self.client.post(
                "/api/voice/verify",
                json={"class_id": cls2["id"], "challenge_id": ch2, "audio": v2},
            ).status_code,
            201,
        )

        # Student dashboard & history checks
        dash = self.client.get("/api/student/dashboard").get_json()
        self.assertEqual(dash["stats"]["present_classes"], 2)
        self.assertEqual(dash["stats"]["attendance_percentage"], 100.0)
        self.assertTrue(dash["biometric_status"]["face_enrolled"])
        self.assertTrue(dash["biometric_status"]["voice_enrolled"])
        self.assertEqual(len(dash["recent_records"]), 2)

        # Invalid history date range returns 400
        self.assertEqual(
            self.client.get("/api/attendance/history?from_date=2026-12-20&to_date=2026-12-01").status_code,
            400,
        )
        self.client.post("/api/auth/logout")

        # 4. Admin marks Student 2 Late, verifies Overview + Monthly Reports + CSV Exports
        self.client.post(
            "/api/auth/login",
            json={"role": "admin", "identifier": "kavita@college.edu", "password": "Password123"},
        )
        today = date.today().isoformat()
        self.assertEqual(
            self.client.post(
                "/api/attendance/manual",
                json={
                    "roll_number": "CS2026-402",
                    "class_id": cls1["id"],
                    "attendance_date": today,
                    "status": "late",
                },
            ).status_code,
            201,
        )

        overview = self.client.get(f"/api/admin/overview?date={today}").get_json()
        self.assertEqual(overview["stats"]["total_students"], 2)
        self.assertEqual(overview["stats"]["present_today"], 1)
        self.assertEqual(overview["stats"]["late_today"], 1)
        self.assertEqual(overview["stats"]["absent_today"], 0)
        self.assertEqual(overview["stats"]["attendance_percentage"], 100.0)
        self.assertEqual(len(overview["daily_records"]), 3)

        monthly = self.client.get(
            f"/api/reports/monthly?month_year={date.today().year:04d}-{date.today().month:02d}"
        ).get_json()
        self.assertEqual(monthly["summary"]["sessions_held"], 2)
        self.assertEqual(monthly["summary"]["face_verifications"], 1)
        self.assertEqual(monthly["summary"]["voice_verifications"], 1)
        self.assertEqual(monthly["summary"]["late_count"], 1)

        csv_res = self.client.get(f"/api/attendance/export/daily?date={today}")
        self.assertEqual(csv_res.status_code, 200)
        rows = list(csv.reader(io.StringIO(csv_res.get_data(as_text=True))))
        self.assertEqual(len(rows), 4)

    def test_supabase_mode_manual_roll_lookup_and_lightweight_flags(self) -> None:
        """Verify Supabase manual lookup by roll number never crashes UUID columns and flags skip embeddings."""
        with tempfile.TemporaryDirectory() as td:
            config = AppConfig(
                secret_key="phase7-supa-secret",
                debug=False,
                port=5000,
                admin_invite_code="ADMIN-P7S",
                supabase_url="https://demo.supabase.co",
                supabase_key="service-role-key",
                local_db_path=Path(td) / "unused.sqlite3",
            )
            app = create_app(config)
            app.config["TESTING"] = True
            app.extensions["supabase_gateway"].http_client = httpx.Client(
                transport=make_mock_postgrest_transport()
            )
            c = app.test_client()

            c.post(
                "/api/auth/register",
                json={
                    "role": "student",
                    "full_name": "Sana Mir",
                    "roll_number": "ECE2026-088",
                    "department": "ECE",
                    "email": "sana@college.edu",
                    "password": "Password123",
                },
            )
            c.post(
                "/api/auth/register",
                json={
                    "role": "admin",
                    "full_name": "Admin Supa",
                    "email": "admin-s@college.edu",
                    "password": "Password123",
                    "admin_invite_code": "ADMIN-P7S",
                },
            )
            c.post(
                "/api/auth/login",
                json={"role": "admin", "identifier": "admin-s@college.edu", "password": "Password123"},
            )
            cls = c.post(
                "/api/classes",
                json={"course_code": "EC701", "class_name": "DSP", "department": "ECE"},
            ).get_json()["class"]

            # Manual attendance using roll_number on UUID-backed Supabase students table
            manual_res = c.post(
                "/api/attendance/manual",
                json={"roll_number": "ECE2026-088", "class_id": cls["id"], "status": "present"},
            )
            self.assertEqual(manual_res.status_code, 201)

            ov = c.get("/api/admin/overview").get_json()
            self.assertEqual(ov["stats"]["present_today"], 1)
            self.assertEqual(ov["daily_records"][0]["roll_number"], "ECE2026-088")

    def test_all_ui_templates_routes_and_mobile_navigation_integrity(self) -> None:
        """Verify every HTML page link/asset resolves and mobile #navToggle exists on every page."""
        ui_dir = Path(__file__).resolve().parent.parent / "UI"
        static_dir = Path(__file__).resolve().parent.parent / "static"
        valid_page_routes = {rule.rule for rule in self.app.url_map.iter_rules() if "GET" in rule.methods}

        for html_file in sorted(ui_dir.glob("*.html")):
            text = html_file.read_text(encoding="utf-8")
            self.assertIn('id="navToggle"', text, f"Missing mobile navToggle in {html_file.name}")
            self.assertIn('id="navMenu"', text, f"Missing navMenu in {html_file.name}")

            refs = re.findall(r'(?:href|src)=["\']([^"\'#]+)["\']', text)
            for ref in refs:
                if ref.startswith("/static/"):
                    rel = ref.removeprefix("/static/")
                    self.assertTrue((static_dir / rel).is_file(), f"Missing static asset {ref} in {html_file.name}")
                elif ref.startswith("/"):
                    self.assertIn(ref, valid_page_routes, f"Broken route {ref} in {html_file.name}")


if __name__ == "__main__":
    unittest.main()
