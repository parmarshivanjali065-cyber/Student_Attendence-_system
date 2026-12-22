"""Phase 6 tests: Full attendance management, duplicate prevention, reports, filters, and CSV export."""

from __future__ import annotations

import csv
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path

from app import create_app
from src.database.config import AppConfig
from tests.test_phase4_face import make_face_data_url
from tests.test_phase5_voice import make_speaker_waveform


class Phase6AttendanceTestCase(unittest.TestCase):
    """Test suite for SnapClass Phase 6 attendance management & reporting."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        config = AppConfig(
            secret_key="phase6-test-secret",
            debug=False,
            port=5000,
            admin_invite_code="ADMIN-P6",
            supabase_url="",
            supabase_key="",
            local_db_path=Path(self.temp_dir.name) / "phase6.sqlite3",
        )
        self.app = create_app(config)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

        # Register & login admin, create 2 classes
        self.client.post(
            "/api/auth/register",
            json={
                "role": "admin",
                "full_name": "Prof. Mehta",
                "email": "mehta@college.edu",
                "password": "Password123",
                "admin_invite_code": "ADMIN-P6",
            },
        )
        self.client.post(
            "/api/auth/login",
            json={"role": "admin", "identifier": "mehta@college.edu", "password": "Password123"},
        )
        c1 = self.client.post(
            "/api/classes",
            json={"course_code": "CS601", "class_name": "Machine Learning", "department": "CSE"},
        ).get_json()["class"]
        c2 = self.client.post(
            "/api/classes",
            json={"course_code": "CS602", "class_name": "Distributed Systems", "department": "CSE"},
        ).get_json()["class"]
        self.class_1_id = c1["id"]
        self.class_2_id = c2["id"]
        self.client.post("/api/auth/logout")

        # Register 3 students
        self.students = {}
        for name, roll, email in (
            ("Aarav Patel", "CS2026-301", "aarav@college.edu"),
            ("Diya Sen", "CS2026-302", "diya@college.edu"),
            ("Kabir Rao", "CS2026-303", "kabir@college.edu"),
        ):
            res = self.client.post(
                "/api/auth/register",
                json={
                    "role": "student",
                    "full_name": name,
                    "roll_number": roll,
                    "department": "CSE",
                    "email": email,
                    "password": "Password123",
                },
            )
            self.students[roll] = res.get_json()["user"]

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _login_student(self, roll: str) -> None:
        res = self.client.post(
            "/api/auth/login",
            json={"role": "student", "identifier": roll, "password": "Password123"},
        )
        self.assertEqual(res.status_code, 200)

    def _login_admin(self) -> None:
        res = self.client.post(
            "/api/auth/login",
            json={"role": "admin", "identifier": "mehta@college.edu", "password": "Password123"},
        )
        self.assertEqual(res.status_code, 200)

    def test_cross_modality_duplicate_prevention_and_independent_marking(self) -> None:
        # Student 301 enrolls BOTH face and voice
        self._login_student("CS2026-301")
        f1 = make_face_data_url(skin_rgb=(220, 175, 145), bg_rgb=(30, 50, 90), eye_shift=0)
        f2 = make_face_data_url(skin_rgb=(220, 175, 145), bg_rgb=(30, 50, 90), eye_shift=3)
        self.assertEqual(self.client.post("/api/face/enroll", json={"images": [f1, f2]}).status_code, 201)

        v_enr = make_speaker_waveform(120.0, (500.0, 1320.0, 2480.0), phase_offset=0.1)
        v_live = make_speaker_waveform(121.0, (505.0, 1325.0, 2485.0), phase_offset=1.1)
        self.assertEqual(self.client.post("/api/voice/enroll", json={"audio": v_enr}).status_code, 201)

        # Mark Class 1 via Face -> 201 Created
        face_mark = self.client.post(
            "/api/face/verify",
            json={"class_id": self.class_1_id, "images": [f1, f2]},
        )
        self.assertEqual(face_mark.status_code, 201)

        # Attempting Voice for SAME Class 1 today is blocked with 409 (no duplicate!)
        ch1 = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        dup_voice = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_1_id, "challenge_id": ch1, "audio": v_live},
        )
        self.assertEqual(dup_voice.status_code, 409)

        # Marking Class 2 via Voice succeeds independently -> 201 Created
        ch2 = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        v_live_2 = make_speaker_waveform(120.5, (502.0, 1322.0, 2482.0), phase_offset=1.9)
        voice_mark = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_2_id, "challenge_id": ch2, "audio": v_live_2},
        )
        self.assertEqual(voice_mark.status_code, 201)
        self.client.post("/api/auth/logout")

        # Student 302 enrolls ONLY Voice and marks Class 1 via Voice
        self._login_student("CS2026-302")
        v2_enr = make_speaker_waveform(230.0, (800.0, 2180.0, 3280.0), phase_offset=0.2)
        v2_live = make_speaker_waveform(231.0, (802.0, 2182.0, 3282.0), phase_offset=1.4)
        self.assertEqual(self.client.post("/api/voice/enroll", json={"audio": v2_enr}).status_code, 201)
        ch3 = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        self.assertEqual(
            self.client.post(
                "/api/voice/verify",
                json={"class_id": self.class_1_id, "challenge_id": ch3, "audio": v2_live},
            ).status_code,
            201,
        )

    def test_manual_statuses_daily_monthly_filters_and_csv_exports(self) -> None:
        today = date.today().isoformat()
        year_num = date.today().year
        month_num = date.today().month

        self._login_admin()

        # 1. Mark Student 301 Present, Student 302 Late, Student 303 Absent on 2026-12-10 & Today
        r1 = self.client.post(
            "/api/attendance/manual",
            json={
                "roll_number": "CS2026-301",
                "class_id": self.class_1_id,
                "attendance_date": today,
                "status": "present",
            },
        )
        self.assertEqual(r1.status_code, 201)

        # Duplicate manual mark without allow_update fails with 409
        dup = self.client.post(
            "/api/attendance/manual",
            json={
                "roll_number": "CS2026-301",
                "class_id": self.class_1_id,
                "attendance_date": today,
                "status": "late",
            },
        )
        self.assertEqual(dup.status_code, 409)

        # Mark Student 302 Late and Student 303 Absent today
        self.assertEqual(
            self.client.post(
                "/api/attendance/manual",
                json={
                    "roll_number": "CS2026-302",
                    "class_id": self.class_1_id,
                    "attendance_date": today,
                    "status": "late",
                },
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.post(
                "/api/attendance/manual",
                json={
                    "roll_number": "CS2026-303",
                    "class_id": self.class_1_id,
                    "attendance_date": today,
                    "status": "absent",
                },
            ).status_code,
            201,
        )

        # Also add an earlier date entry in the same month to verify multi-day monthly aggregation
        earlier_day = f"{year_num:04d}-{month_num:02d}-01"
        if earlier_day != today:
            self.assertEqual(
                self.client.post(
                    "/api/attendance/manual",
                    json={
                        "roll_number": "CS2026-301",
                        "class_id": self.class_2_id,
                        "attendance_date": earlier_day,
                        "status": "present",
                    },
                ).status_code,
                201,
            )

        # 2. Check Daily Attendance KPIs & Search
        daily = self.client.get(f"/api/attendance/daily?date={today}").get_json()
        self.assertEqual(daily["stats"]["total_students"], 3)
        self.assertEqual(daily["stats"]["present_today"], 1)
        self.assertEqual(daily["stats"]["late_today"], 1)
        self.assertEqual(daily["stats"]["absent_today"], 1)
        self.assertEqual(daily["stats"]["attendance_percentage"], 66.7)
        self.assertEqual(len(daily["records"]), 3)

        # Filter daily by status=late & search by roll number
        late_only = self.client.get(f"/api/attendance/daily?date={today}&status=late").get_json()
        self.assertEqual(len(late_only["records"]), 1)
        self.assertEqual(late_only["records"][0]["roll_number"], "CS2026-302")

        search_res = self.client.get(f"/api/attendance/history?q=Aarav&year={year_num}&month={month_num}").get_json()
        self.assertGreaterEqual(search_res["count"], 1)
        self.assertTrue(all("Aarav" in r["student_name"] for r in search_res["records"]))

        # 3. Check Monthly Report filtering by month, year, and student_id
        report = self.client.get(
            f"/api/reports/monthly?month={month_num}&year={year_num}&class_id={self.class_1_id}"
        ).get_json()
        self.assertEqual(report["summary"]["sessions_held"], 1)
        self.assertEqual(len(report["students"]), 3)

        aarav_id = self.students["CS2026-301"]["id"]
        single_report = self.client.get(
            f"/api/reports/monthly?month_year={year_num:04d}-{month_num:02d}&student_id={aarav_id}"
        ).get_json()
        self.assertEqual(len(single_report["students"]), 1)
        self.assertEqual(single_report["students"][0]["attendance_percentage"], 100.0)

        # 4. Verify Daily CSV Export
        daily_csv_res = self.client.get(f"/api/attendance/export/daily?date={today}")
        self.assertEqual(daily_csv_res.status_code, 200)
        self.assertIn("text/csv", daily_csv_res.content_type)
        daily_rows = list(csv.reader(io.StringIO(daily_csv_res.get_data(as_text=True))))
        self.assertEqual(daily_rows[0][0:3], ["Student ID", "Roll Number", "Student Name"])
        self.assertEqual(len(daily_rows), 4)  # header + 3 records

        # 5. Verify Monthly CSV Export
        monthly_csv_res = self.client.get(
            f"/api/attendance/export/monthly?month={month_num}&year={year_num}"
        )
        self.assertEqual(monthly_csv_res.status_code, 200)
        self.assertIn("text/csv", monthly_csv_res.content_type)
        monthly_rows = list(csv.reader(io.StringIO(monthly_csv_res.get_data(as_text=True))))
        self.assertEqual(monthly_rows[0][0:4], ["Period", "Student ID", "Roll Number", "Student Name"])
        self.assertEqual(len(monthly_rows), 4)  # header + 3 students

        # 6. Verify student role scoping on history & reports
        self.client.post("/api/auth/logout")
        self._login_student("CS2026-302")
        st_history = self.client.get("/api/attendance/history").get_json()
        self.assertEqual(len(st_history["records"]), 1)
        self.assertEqual(st_history["records"][0]["roll_number"], "CS2026-302")
        self.assertEqual(st_history["records"][0]["status"], "late")

        st_dash = self.client.get("/api/student/dashboard").get_json()
        self.assertEqual(st_dash["stats"]["late_classes"], 1)
        self.assertEqual(st_dash["stats"]["attendance_percentage"], 100.0)

        # Student cannot access admin-only manual mark or daily admin endpoint
        self.assertEqual(self.client.post("/api/attendance/manual", json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/attendance/daily").status_code, 403)

    def test_schema_supports_present_absent_and_late(self) -> None:
        schema_sql = (Path(__file__).resolve().parent.parent / "src" / "database" / "schema.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("'late'", schema_sql)
        self.assertIn("'manual'", schema_sql)


if __name__ == "__main__":
    unittest.main()
