"""Voice biometric API blueprint for SnapClass (Phase 5).

Provides randomized anti-replay spoken challenges, microphone audio enrollment,
SpeechBrain ECAPA-TDNN speaker verification, duplicate-voice prevention, and
attendance marking completely independent of face recognition.
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request, session

from src.auth.decorators import role_required
from src.database.auth_store import DatabaseError, DuplicateUserError
from src.voice.challenges import consume_voice_challenge, issue_voice_challenge
from src.voice.engine import VoiceEngine, VoiceProcessingError, decode_base64_audio
from src.voice.matcher import (
    average_embeddings,
    find_duplicate_voice_owner,
    match_registered_speaker,
)

voice_bp = Blueprint("voice", __name__, url_prefix="/api/voice")


def _get_engine() -> VoiceEngine:
    engine = current_app.extensions.get("voice_engine")
    if engine is None:
        engine = VoiceEngine()
        current_app.extensions["voice_engine"] = engine
    return engine


def _extract_audio_samples() -> list[bytes]:
    if request.files:
        uploaded = request.files.getlist("audio") or request.files.getlist("audios")
        raw_list = [f.read() for f in uploaded if f]
        if raw_list:
            return raw_list

    payload = request.get_json(silent=True) or {}
    if isinstance(payload.get("audios"), list):
        encoded_list = [str(item) for item in payload["audios"] if item]
    elif payload.get("audio"):
        encoded_list = [str(payload["audio"])]
    else:
        encoded_list = []

    if not encoded_list:
        raise VoiceProcessingError("Please record at least one microphone voice sample.")
    if len(encoded_list) > 5:
        encoded_list = encoded_list[:5]

    return [decode_base64_audio(item) for item in encoded_list]


@voice_bp.route("/status", methods=["GET"])
@role_required("student")
def voice_module_status():
    """Return voice biometric readiness and student enrollment status."""
    engine = _get_engine()
    data_repo = current_app.extensions["data_repo"]
    student_id = str(session["user_id"])

    try:
        profile = data_repo.get_biometric_profile(student_id, "voice")
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify(
        {
            "module": "voice_biometrics",
            "ready": True,
            "phase": 5,
            "backend": engine.backend_name,
            "enrolled": profile is not None,
            "profile": {
                "sample_count": profile["sample_count"],
                "model_name": profile["model_name"],
                "updated_at": profile["updated_at"],
            }
            if profile
            else None,
        }
    )


@voice_bp.route("/challenge", methods=["GET"])
@role_required("student")
def get_spoken_challenge():
    """Issue a single-use randomized spoken challenge for anti-replay protection."""
    challenge = issue_voice_challenge()
    return jsonify(challenge)


@voice_bp.route("/enroll", methods=["POST"])
@role_required("student")
def enroll_voice():
    """Enroll a student's voice embedding from 1–3 microphone samples."""
    payload = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    payload = payload or {}
    if payload.get("consent") is False or str(payload.get("consent", "")).lower() == "false":
        return jsonify({"error": "Explicit biometric consent is required before enrolling voice data."}), 400
    allow_update = str(payload.get("allow_update", "false")).lower() in {"1", "true", "yes"}

    engine = _get_engine()
    data_repo = current_app.extensions["data_repo"]
    student_id = str(session["user_id"])

    try:
        existing_self = data_repo.get_biometric_profile(student_id, "voice")
        if existing_self and not allow_update:
            return (
                jsonify(
                    {
                        "error": (
                            "Your voice profile is already registered. "
                            "Duplicate voice registrations are not allowed."
                        ),
                        "already_enrolled": True,
                    }
                ),
                409,
            )

        audio_samples = _extract_audio_samples()
        embeddings: list[list[float]] = []
        audio_hashes: list[str] = []
        last_quality = None

        for sample_bytes in audio_samples:
            vec, quality, audio_hash = engine.extract_embedding(sample_bytes)
            embeddings.append(vec)
            audio_hashes.append(audio_hash)
            last_quality = quality

        averaged = average_embeddings(embeddings)

        # Prevent duplicate voice registration across different student accounts
        all_profiles = data_repo.list_biometric_profiles("voice")
        duplicate_owner = find_duplicate_voice_owner(
            candidate_embedding=averaged,
            registered_profiles=all_profiles,
            current_student_id=student_id,
            duplicate_threshold=engine.duplicate_threshold,
        )
        if duplicate_owner:
            return (
                jsonify(
                    {
                        "error": (
                            "This voiceprint matches an existing registered student profile. "
                            "Duplicate speaker registration across accounts is blocked."
                        ),
                        "similarity": duplicate_owner["similarity"],
                    }
                ),
                409,
            )

        saved = data_repo.save_biometric_profile(
            student_id=student_id,
            modality="voice",
            embedding=averaged,
            sample_count=len(embeddings),
            model_name=engine.backend_name,
            allow_update=allow_update,
        )

        # Keep recent enrollment audio hashes in session to block exact audio file replay
        session["voice_enrolled_hashes"] = audio_hashes
        session.modified = True
    except VoiceProcessingError as exc:
        return jsonify({"error": str(exc)}), 400
    except DuplicateUserError as exc:
        return jsonify({"error": str(exc)}), 409
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return (
        jsonify(
            {
                "message": "Voice biometric profile enrolled securely.",
                "quality": last_quality,
                "profile": {
                    "id": saved.get("id"),
                    "modality": "voice",
                    "sample_count": saved.get("sample_count"),
                    "model_name": saved.get("model_name"),
                    "updated_at": saved.get("updated_at"),
                },
            }
        ),
        200 if allow_update and existing_self else 201,
    )


@voice_bp.route("/verify", methods=["POST"])
@role_required("student")
def verify_voice_and_mark_attendance():
    """Verify speaker identity against enrolled voiceprint + randomized challenge."""
    payload = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    payload = payload or {}

    class_id = str(payload.get("class_id", "")).strip()
    challenge_id = str(payload.get("challenge_id", "")).strip()

    if not class_id:
        return jsonify({"error": "Please select a class/subject before verifying attendance."}), 400

    challenge_ok, challenge_msg = consume_voice_challenge(challenge_id)
    if not challenge_ok:
        return jsonify({"verified": False, "error": challenge_msg}), 400

    engine = _get_engine()
    data_repo = current_app.extensions["data_repo"]
    student_id = str(session["user_id"])

    try:
        cls = data_repo.get_class_by_id(class_id)
        if not cls:
            return jsonify({"error": "Selected class session was not found."}), 404

        enrolled = data_repo.get_biometric_profile(student_id, "voice")
        if not enrolled:
            return (
                jsonify(
                    {
                        "error": "No voice profile registered yet. Please enroll your voice samples first.",
                        "enrolled": False,
                    }
                ),
                400,
            )

        audio_samples = _extract_audio_samples()
        live_embedding, quality, audio_hash = engine.extract_embedding(audio_samples[0])

        prior_hashes = set(session.get("voice_enrolled_hashes", []))
        last_verify_hash = session.get("voice_last_verify_hash")
        if audio_hash in prior_hashes or audio_hash == last_verify_hash:
            return (
                jsonify(
                    {
                        "verified": False,
                        "error": "Replay protection triggered: identical audio recording cannot be reused.",
                    }
                ),
                400,
            )

        all_profiles = data_repo.list_biometric_profiles("voice")
        match_result = match_registered_speaker(
            live_embedding=live_embedding,
            enrolled_embedding=enrolled["embedding"],
            all_voice_profiles=all_profiles,
            student_id=student_id,
            verify_threshold=engine.verify_threshold,
        )

        if not match_result["matched"]:
            return (
                jsonify(
                    {
                        "verified": False,
                        "error": "Voice verification failed. Speaker did not match your registered voiceprint.",
                        "confidence": match_result["confidence"],
                        "threshold": match_result["threshold"],
                        "quality": quality,
                    }
                ),
                401,
            )

        attendance_row = data_repo.mark_attendance(
            student_id=student_id,
            class_id=cls["id"],
            verification_method="voice",
            confidence_score=match_result["confidence"],
        )

        session["voice_last_verify_hash"] = audio_hash
        session.modified = True
    except VoiceProcessingError as exc:
        return jsonify({"verified": False, "error": str(exc)}), 400
    except DuplicateUserError as exc:
        return jsonify({"verified": True, "error": str(exc), "already_marked": True}), 409
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return (
        jsonify(
            {
                "verified": True,
                "message": f"Voiceprint verified! Attendance marked for {cls['course_code']} · {cls['class_name']}.",
                "confidence": match_result["confidence"],
                "quality": quality,
                "attendance": attendance_row,
                "class": cls,
            }
        ),
        201,
    )
