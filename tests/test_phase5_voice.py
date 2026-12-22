"""Phase 5 tests: Voice enrollment, SpeechBrain ECAPA-TDNN path, spoken challenges, and verification."""

from __future__ import annotations

import base64
import io
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
import torch

from app import create_app
from src.database.config import AppConfig
from src.voice.engine import VoiceEngine


def encode_pcm_wav_data_url(samples: np.ndarray, sample_rate: int = 16000) -> str:
    """Encode float32 [-1, 1] mono audio into a base64 WAV data URL."""
    clipped = np.clip(samples, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:audio/wav;base64,{encoded}"


def make_speaker_waveform(
    f0_hz: float,
    formants_hz: tuple[float, float, float],
    duration_s: float = 1.6,
    phase_offset: float = 0.0,
    rate_scale: float = 1.0,
    sample_rate: int = 16000,
) -> str:
    """Synthesize a speech-like voiced harmonic signal with distinct vocal tract formants."""
    t = np.linspace(0.0, duration_s, int(sample_rate * duration_s), endpoint=False)
    # Syllabic amplitude envelope (simulates reading words rather than a flat tone)
    envelope = 0.55 + 0.45 * np.sin(2.0 * np.pi * 2.8 * rate_scale * t + phase_offset)
    envelope = np.clip(envelope, 0.08, 1.0)

    signal = np.zeros_like(t, dtype=np.float64)
    # Harmonic series up to 24th harmonic shaped by speaker formants
    for k in range(1, 25):
        freq = f0_hz * k
        if freq >= sample_rate * 0.45:
            break
        # Gaussian formant resonance weighting
        resonance = 0.25 / (k ** 0.7)
        for idx, f_hz in enumerate(formants_hz):
            bw = 180.0 + idx * 90.0
            resonance += (1.2 / (idx + 1)) * np.exp(-0.5 * ((freq - f_hz) / bw) ** 2)
        signal += resonance * np.sin(2.0 * np.pi * freq * t + phase_offset * k * 0.1)

    signal *= envelope
    max_amp = np.max(np.abs(signal)) or 1.0
    normalized = (signal / max_amp * 0.65).astype(np.float32)
    return encode_pcm_wav_data_url(normalized, sample_rate=sample_rate)


def make_silent_wav_data_url(duration_s: float = 1.2, sample_rate: int = 16000) -> str:
    """Create a silent WAV recording that must fail VAD checks."""
    samples = np.zeros(int(sample_rate * duration_s), dtype=np.float32)
    return encode_pcm_wav_data_url(samples, sample_rate=sample_rate)


def make_pure_tone_wav_data_url(freq_hz: float = 440.0, duration_s: float = 1.2, sample_rate: int = 16000) -> str:
    """Create a synthetic single-frequency sine wave lacking speech harmonics."""
    t = np.linspace(0.0, duration_s, int(sample_rate * duration_s), endpoint=False)
    samples = (0.4 * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    return encode_pcm_wav_data_url(samples, sample_rate=sample_rate)


class Phase5VoiceTestCase(unittest.TestCase):
    """Test suite for SnapClass Phase 5 voice biometric integration."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        config = AppConfig(
            secret_key="phase5-voice-test-secret",
            debug=False,
            port=5000,
            admin_invite_code="ADMIN-P5",
            supabase_url="",
            supabase_key="",
            local_db_path=Path(self.temp_dir.name) / "phase5.sqlite3",
        )
        self.app = create_app(config)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

        # Create admin and a class session
        self.client.post(
            "/api/auth/register",
            json={
                "role": "admin",
                "full_name": "Admin Voice",
                "email": "admin-v@college.edu",
                "password": "Password123",
                "admin_invite_code": "ADMIN-P5",
            },
        )
        self.client.post(
            "/api/auth/login",
            json={"role": "admin", "identifier": "admin-v@college.edu", "password": "Password123"},
        )
        cls_res = self.client.post(
            "/api/classes",
            json={"course_code": "CS505", "class_name": "Speech Processing", "department": "CSE"},
        )
        self.class_id = cls_res.get_json()["class"]["id"]
        self.client.post("/api/auth/logout")

        # Register two independent students
        self.client.post(
            "/api/auth/register",
            json={
                "role": "student",
                "full_name": "Rohan Kulkarni",
                "roll_number": "CS2026-201",
                "department": "CSE",
                "email": "rohan@college.edu",
                "password": "Password123",
            },
        )
        self.client.post(
            "/api/auth/register",
            json={
                "role": "student",
                "full_name": "Meera Iyer",
                "roll_number": "CS2026-202",
                "department": "CSE",
                "email": "meera@college.edu",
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

    def test_spoken_challenge_and_audio_validation(self) -> None:
        self._login_student("CS2026-201")

        # 1. Status reports module ready and not yet enrolled
        status = self.client.get("/api/voice/status").get_json()
        self.assertTrue(status["ready"])
        self.assertEqual(status["phase"], 5)
        self.assertFalse(status["enrolled"])

        # 2. Issue randomized spoken challenges
        c1 = self.client.get("/api/voice/challenge").get_json()
        c2 = self.client.get("/api/voice/challenge").get_json()
        self.assertIn("challenge_id", c1)
        self.assertTrue(c1["phrase"].startswith("SnapClass verify "))
        self.assertNotEqual(c1["challenge_id"], c2["challenge_id"])

        # 3. Silent and pure-tone recordings are rejected during enrollment
        silent_res = self.client.post("/api/voice/enroll", json={"audio": make_silent_wav_data_url()})
        self.assertEqual(silent_res.status_code, 400)
        self.assertIn("silent", silent_res.get_json()["error"].lower())

        tone_res = self.client.post("/api/voice/enroll", json={"audio": make_pure_tone_wav_data_url()})
        self.assertEqual(tone_res.status_code, 400)
        self.assertIn("harmonics", tone_res.get_json()["error"].lower())

    def test_voice_enrollment_duplicate_blocking_replay_and_verification(self) -> None:
        # Speaker A (lower pitch & formants) vs Speaker B (higher pitch & shifted formants)
        a_enroll_1 = make_speaker_waveform(115.0, (480.0, 1250.0, 2450.0), phase_offset=0.1, rate_scale=1.0)
        a_enroll_2 = make_speaker_waveform(118.0, (490.0, 1270.0, 2470.0), phase_offset=0.6, rate_scale=1.1)
        a_live = make_speaker_waveform(116.0, (485.0, 1260.0, 2460.0), phase_offset=1.3, rate_scale=0.95)

        b_enroll_1 = make_speaker_waveform(225.0, (780.0, 2150.0, 3250.0), phase_offset=0.2, rate_scale=1.0)
        b_enroll_2 = make_speaker_waveform(228.0, (790.0, 2170.0, 3270.0), phase_offset=0.8, rate_scale=1.05)
        b_live = make_speaker_waveform(226.0, (785.0, 2160.0, 3260.0), phase_offset=1.5, rate_scale=0.9)

        # 1. Student A enrolls voice independently (no face profile needed)
        self._login_student("CS2026-201")
        enroll_a = self.client.post(
            "/api/voice/enroll",
            json={"audios": [a_enroll_1, a_enroll_2]},
        )
        self.assertEqual(enroll_a.status_code, 201)
        self.assertNotIn("embedding", enroll_a.get_json())

        status_a = self.client.get("/api/voice/status").get_json()
        self.assertTrue(status_a["enrolled"])
        self.assertEqual(status_a["profile"]["sample_count"], 2)
        self.assertNotIn("embedding", status_a)

        # 2. Same student duplicate voice enrollment blocked (409)
        dup_self = self.client.post("/api/voice/enroll", json={"audio": a_live})
        self.assertEqual(dup_self.status_code, 409)

        # 3. Student B cannot register Student A's voice (409 cross-account duplicate protection)
        self.client.post("/api/auth/logout")
        self._login_student("CS2026-202")
        dup_cross = self.client.post(
            "/api/voice/enroll",
            json={"audios": [a_enroll_1, a_enroll_2]},
        )
        self.assertEqual(dup_cross.status_code, 409)

        # 4. Student B enrolls their own voiceprint
        enroll_b = self.client.post(
            "/api/voice/enroll",
            json={"audios": [b_enroll_1, b_enroll_2]},
        )
        self.assertEqual(enroll_b.status_code, 201)

        # 5. Missing/invalid challenge is rejected (400)
        bad_ch = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_id, "challenge_id": "forged-id", "audio": b_live},
        )
        self.assertEqual(bad_ch.status_code, 400)

        # 6. Replay attack using exact enrollment sample is rejected (400)
        ch_replay = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        replay_res = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_id, "challenge_id": ch_replay, "audio": b_enroll_1},
        )
        self.assertEqual(replay_res.status_code, 400)
        self.assertIn("replay", replay_res.get_json()["error"].lower())

        # 7. Reusing the already-consumed challenge ID is rejected (400)
        reuse_ch = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_id, "challenge_id": ch_replay, "audio": b_live},
        )
        self.assertEqual(reuse_ch.status_code, 400)

        # 8. Impostor speaker (Student A's voice under Student B's account) is rejected (401)
        ch_imp = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        impostor_res = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_id, "challenge_id": ch_imp, "audio": a_live},
        )
        self.assertEqual(impostor_res.status_code, 401)
        self.assertFalse(impostor_res.get_json()["verified"])

        # 9. Genuine speaker (Student B) verifies with fresh challenge and marks attendance (201)
        ch_ok = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        verify_ok = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_id, "challenge_id": ch_ok, "audio": b_live},
        )
        self.assertEqual(verify_ok.status_code, 201)
        verify_json = verify_ok.get_json()
        self.assertTrue(verify_json["verified"])
        self.assertEqual(verify_json["attendance"]["verification_method"], "voice")

        # 10. Duplicate attendance for same student + class + date is blocked (409)
        ch_dup = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        b_live_2 = make_speaker_waveform(227.0, (786.0, 2162.0, 3258.0), phase_offset=2.1, rate_scale=1.02)
        dup_att = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_id, "challenge_id": ch_dup, "audio": b_live_2},
        )
        self.assertEqual(dup_att.status_code, 409)

        # 11. Student dashboard confirms voice_enrolled=True, face_enrolled=False, present=1
        dash = self.client.get("/api/student/dashboard").get_json()
        self.assertTrue(dash["biometric_status"]["voice_enrolled"])
        self.assertFalse(dash["biometric_status"]["face_enrolled"])
        self.assertEqual(dash["stats"]["present_classes"], 1)

    def test_speechbrain_ecapa_tdnn_pipeline_path(self) -> None:
        """Verify the SpeechBrain ECAPA-TDNN inference code path executes cleanly."""

        class FakeECAPAClassifier:
            def encode_batch(self, waveform: torch.Tensor) -> torch.Tensor:
                # Deterministic 192-d speaker vector derived from spectral energy
                fft = torch.abs(torch.fft.rfft(waveform.squeeze(0)))
                bins = torch.nn.functional.adaptive_avg_pool1d(fft.view(1, 1, -1), 192).view(1, 192)
                return bins

        engine = VoiceEngine()
        engine.backend_name = "speechbrain_ecapa_tdnn"
        engine.verify_threshold = 0.62
        engine.duplicate_threshold = 0.72
        engine._ecapa_classifier = FakeECAPAClassifier()
        self.app.extensions["voice_engine"] = engine

        self._login_student("CS2026-201")
        sample1 = make_speaker_waveform(130.0, (520.0, 1380.0, 2520.0), phase_offset=0.2)
        sample2 = make_speaker_waveform(132.0, (525.0, 1390.0, 2530.0), phase_offset=0.9)

        enroll_res = self.client.post("/api/voice/enroll", json={"audio": sample1})
        self.assertEqual(enroll_res.status_code, 201)
        self.assertEqual(enroll_res.get_json()["profile"]["model_name"], "speechbrain_ecapa_tdnn")

        ch_id = self.client.get("/api/voice/challenge").get_json()["challenge_id"]
        verify_res = self.client.post(
            "/api/voice/verify",
            json={"class_id": self.class_id, "challenge_id": ch_id, "audio": sample2},
        )
        self.assertEqual(verify_res.status_code, 201)
        self.assertTrue(verify_res.get_json()["verified"])


if __name__ == "__main__":
    unittest.main()
