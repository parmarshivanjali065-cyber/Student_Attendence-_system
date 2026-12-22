"""Phase 4 tests: Face enrollment, duplicate prevention, detection, liveness, and verification."""

from __future__ import annotations

import base64
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from app import create_app
from src.database.config import AppConfig


def make_face_data_url(
    skin_rgb: tuple[int, int, int] = (224, 178, 148),
    bg_rgb: tuple[int, int, int] = (35, 55, 95),
    eye_shift: int = 0,
    smile_width: int = 36,
) -> str:
    """Create a structured synthetic face-like image encoded as a JPEG data URL."""
    img = Image.new("RGB", (240, 240), bg_rgb)
    draw = ImageDraw.Draw(img)

    # Head oval
    draw.ellipse([58, 36, 182, 194], fill=skin_rgb, outline=(80, 50, 40), width=3)
    # Hair cap
    draw.chord([58, 32, 182, 110], start=180, end=360, fill=(32, 28, 36))
    # Eyes
    draw.ellipse([86 + eye_shift, 96, 106 + eye_shift, 112], fill=(245, 245, 245))
    draw.ellipse([134 + eye_shift, 96, 154 + eye_shift, 112], fill=(245, 245, 245))
    draw.ellipse([93 + eye_shift, 100, 101 + eye_shift, 108], fill=(25, 25, 35))
    draw.ellipse([141 + eye_shift, 100, 149 + eye_shift, 108], fill=(25, 25, 35))
    # Eyebrows & nose
    draw.line([84, 88, 108, 86], fill=(40, 30, 30), width=4)
    draw.line([132, 86, 156, 88], fill=(40, 30, 30), width=4)
    draw.polygon([(120, 106), (112, 138), (128, 138)], fill=(195, 145, 120))
    # Mouth
    draw.arc([120 - smile_width // 2, 146, 120 + smile_width // 2, 168], start=10, end=170, fill=(140, 45, 55), width=4)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def make_blank_data_url() -> str:
    """Create a solid blank image that must fail face detection."""
    img = Image.new("RGB", (240, 240), (120, 120, 120))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


class Phase4FaceTestCase(unittest.TestCase):
    """Test suite for SnapClass Phase 4 face recognition integration."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        config = AppConfig(
            secret_key="phase4-face-test-secret",
            debug=False,
            port=5000,
            admin_invite_code="ADMIN-P4",
            supabase_url="",
            supabase_key="",
            local_db_path=Path(self.temp_dir.name) / "phase4.sqlite3",
        )
        self.app = create_app(config)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

        # Create admin + class
        self.client.post(
            "/api/auth/register",
            json={
                "role": "admin",
                "full_name": "Admin One",
                "email": "admin@college.edu",
                "password": "Password123",
                "admin_invite_code": "ADMIN-P4",
            },
        )
        self.client.post(
            "/api/auth/login",
            json={"role": "admin", "identifier": "admin@college.edu", "password": "Password123"},
        )
        cls_res = self.client.post(
            "/api/classes",
            json={"course_code": "CS501", "class_name": "Computer Vision", "department": "CSE"},
        )
        self.class_id = cls_res.get_json()["class"]["id"]
        self.client.post("/api/auth/logout")

        # Register Student A and Student B
        self.client.post(
            "/api/auth/register",
            json={
                "role": "student",
                "full_name": "Student Alpha",
                "roll_number": "CS2026-101",
                "department": "CSE",
                "email": "alpha@college.edu",
                "password": "Password123",
            },
        )
        self.client.post(
            "/api/auth/register",
            json={
                "role": "student",
                "full_name": "Student Beta",
                "roll_number": "CS2026-102",
                "department": "CSE",
                "email": "beta@college.edu",
                "password": "Password123",
            },
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _login_student(self, roll_number: str) -> None:
        res = self.client.post(
            "/api/auth/login",
            json={"role": "student", "identifier": roll_number, "password": "Password123"},
        )
        self.assertEqual(res.status_code, 200)

    def test_detect_liveness_duplicate_and_verify_flow(self) -> None:
        self._login_student("CS2026-101")

        # 1. Blank frame fails detection
        blank = make_blank_data_url()
        det_blank = self.client.post("/api/face/detect", json={"image": blank})
        self.assertEqual(det_blank.status_code, 200)
        self.assertFalse(det_blank.get_json()["detected"])

        # 2. Valid face frame succeeds detection
        frame_a1 = make_face_data_url(skin_rgb=(225, 180, 150), bg_rgb=(35, 55, 95), eye_shift=0)
        frame_a2 = make_face_data_url(skin_rgb=(225, 180, 150), bg_rgb=(35, 55, 95), eye_shift=3)
        det_ok = self.client.post("/api/face/detect", json={"image": frame_a1})
        self.assertEqual(det_ok.status_code, 200)
        self.assertTrue(det_ok.get_json()["detected"])

        # 3. Static identical frames fail liveness check
        static_res = self.client.post("/api/face/enroll", json={"images": [frame_a1, frame_a1]})
        self.assertEqual(static_res.status_code, 400)
        self.assertIn("Static frame", static_res.get_json()["error"])

        # 4. Enroll Student Alpha cleanly
        enroll_res = self.client.post("/api/face/enroll", json={"images": [frame_a1, frame_a2]})
        self.assertEqual(enroll_res.status_code, 201)
        status_res = self.client.get("/api/face/status").get_json()
        self.assertTrue(status_res["ready"])
        self.assertTrue(status_res["enrolled"])
        self.assertNotIn("embedding", status_res)

        # 5. Same student duplicate enrollment rejected with 409
        dup_self = self.client.post("/api/face/enroll", json={"images": [frame_a1, frame_a2]})
        self.assertEqual(dup_self.status_code, 409)

        # 6. Different student trying to register Student Alpha's face is blocked (409)
        self.client.post("/api/auth/logout")
        self._login_student("CS2026-102")
        dup_cross = self.client.post("/api/face/enroll", json={"images": [frame_a1, frame_a2]})
        self.assertEqual(dup_cross.status_code, 409)

        # 7. Student Beta enrolls their own distinct face
        frame_b1 = make_face_data_url(skin_rgb=(135, 95, 75), bg_rgb=(210, 220, 235), eye_shift=0, smile_width=52)
        frame_b2 = make_face_data_url(skin_rgb=(135, 95, 75), bg_rgb=(210, 220, 235), eye_shift=-3, smile_width=52)
        enroll_b = self.client.post("/api/face/enroll", json={"images": [frame_b1, frame_b2]})
        self.assertEqual(enroll_b.status_code, 201)

        # 8. Student Beta cannot verify with Student Alpha's face
        impostor_verify = self.client.post(
            "/api/face/verify",
            json={"class_id": self.class_id, "images": [frame_a1, frame_a2]},
        )
        self.assertEqual(impostor_verify.status_code, 401)

        # 9. Student Beta verifies with their own face and marks attendance
        verify_ok = self.client.post(
            "/api/face/verify",
            json={"class_id": self.class_id, "images": [frame_b1, frame_b2]},
        )
        self.assertEqual(verify_ok.status_code, 201)
        verify_json = verify_ok.get_json()
        self.assertTrue(verify_json["verified"])
        self.assertEqual(verify_json["attendance"]["verification_method"], "face")

        # 10. Duplicate attendance on same class & day rejected with 409
        dup_att = self.client.post(
            "/api/face/verify",
            json={"class_id": self.class_id, "images": [frame_b1, frame_b2]},
        )
        self.assertEqual(dup_att.status_code, 409)

        # 11. Student dashboard reflects real enrollment + 1 present class (voice remains unaffected)
        dash = self.client.get("/api/student/dashboard").get_json()
        self.assertEqual(dash["stats"]["present_classes"], 1)
        self.assertTrue(dash["biometric_status"]["face_enrolled"])
        self.assertFalse(dash["biometric_status"]["voice_enrolled"])
        self.assertEqual(len(dash["recent_records"]), 1)

        # 12. Voice module remains independent (student has no voice enrollment; /api/voice/verify rejects without voice profile)
        self.assertEqual(self.client.post("/api/voice/verify", json={}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
