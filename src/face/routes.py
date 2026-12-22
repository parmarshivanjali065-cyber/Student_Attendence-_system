"""Face recognition API blueprint for SnapClass (Phase 4).

Provides real-time face detection, duplicate-safe student enrollment,
liveness verification, cosine similarity matching, and attendance marking.
Remains completely independent of the voice biometric module.
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request, session

from src.auth.decorators import role_required
from src.database.auth_store import DatabaseError, DuplicateUserError
from src.face.engine import FaceEngine, FaceProcessingError, decode_base64_image
from src.face.matcher import (
    average_embeddings,
    find_duplicate_face_owner,
    match_registered_student,
)

face_bp = Blueprint("face", __name__, url_prefix="/api/face")


def _get_engine() -> FaceEngine:
    engine = current_app.extensions.get("face_engine")
    if engine is None:
        engine = FaceEngine()
        current_app.extensions["face_engine"] = engine
    return engine


def _extract_frames(payload: dict) -> list:
    raw_frames: list[str] = []
    if isinstance(payload.get("images"), list):
        raw_frames = [str(item) for item in payload["images"] if item]
    elif payload.get("image"):
        raw_frames = [str(payload["image"])]

    if not raw_frames:
        raise FaceProcessingError("Please capture at least one webcam frame.")
    if len(raw_frames) > 5:
        raw_frames = raw_frames[:5]

    return [decode_base64_image(frame) for frame in raw_frames]


@face_bp.route("/status", methods=["GET"])
@role_required("student")
def face_module_status():
    """Return face module readiness and the signed-in student's enrollment state."""
    engine = _get_engine()
    data_repo = current_app.extensions["data_repo"]
    student_id = str(session["user_id"])

    try:
        profile = data_repo.get_biometric_profile(student_id, "face")
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify(
        {
            "module": "face_recognition",
            "ready": True,
            "phase": 4,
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


@face_bp.route("/detect", methods=["POST"])
@role_required("student")
def detect_face_frame():
    """Detect face bounding box in a live webcam frame."""
    payload = request.get_json(silent=True) or {}
    engine = _get_engine()

    try:
        frames = _extract_frames(payload)
        boxes = engine.detect_faces(frames[0])
    except FaceProcessingError as exc:
        return jsonify({"detected": False, "face_count": 0, "bbox": None, "message": str(exc)}), 400

    if not boxes:
        return jsonify(
            {
                "detected": False,
                "face_count": 0,
                "bbox": None,
                "message": "No face detected. Align your face inside the oval.",
            }
        )
    if len(boxes) > 1:
        return jsonify(
            {
                "detected": False,
                "face_count": len(boxes),
                "bbox": boxes[0].to_dict(),
                "message": "Multiple faces detected. Only one person should be in frame.",
            }
        )

    return jsonify(
        {
            "detected": True,
            "face_count": 1,
            "bbox": boxes[0].to_dict(),
            "message": "Face detected cleanly.",
        }
    )


@face_bp.route("/enroll", methods=["POST"])
@role_required("student")
def enroll_face():
    """Enroll a student's face embedding while preventing duplicate registrations."""
    payload = request.get_json(silent=True) or {}
    if payload.get("consent") is False:
        return jsonify({"error": "Explicit biometric consent is required before enrolling facial data."}), 400
    allow_update = bool(payload.get("allow_update", False))
    engine = _get_engine()
    data_repo = current_app.extensions["data_repo"]
    student_id = str(session["user_id"])

    try:
        existing_self = data_repo.get_biometric_profile(student_id, "face")
        if existing_self and not allow_update:
            return (
                jsonify(
                    {
                        "error": (
                            "Your face profile is already registered. "
                            "Duplicate face registrations are not allowed."
                        ),
                        "already_enrolled": True,
                    }
                ),
                409,
            )

        frames = _extract_frames(payload)
        extracted_vectors = []
        primary_box = None

        for frame in frames:
            box, vector = engine.extract_embedding(frame)
            if primary_box is None:
                primary_box = box
            extracted_vectors.append(vector)

        assert primary_box is not None
        liveness = engine.evaluate_liveness(frames, primary_box)
        averaged = average_embeddings(extracted_vectors)

        # Prevent registering the same face under a different student account
        all_profiles = data_repo.list_biometric_profiles("face")
        duplicate_owner = find_duplicate_face_owner(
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
                            "This face matches an existing registered student profile. "
                            "Duplicate face registration across accounts is blocked."
                        ),
                        "similarity": duplicate_owner["similarity"],
                    }
                ),
                409,
            )

        saved = data_repo.save_biometric_profile(
            student_id=student_id,
            modality="face",
            embedding=averaged,
            sample_count=len(extracted_vectors),
            model_name=engine.backend_name,
            allow_update=allow_update,
        )
    except FaceProcessingError as exc:
        return jsonify({"error": str(exc)}), 400
    except DuplicateUserError as exc:
        return jsonify({"error": str(exc)}), 409
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return (
        jsonify(
            {
                "message": "Face profile enrolled securely.",
                "liveness": liveness,
                "profile": {
                    "id": saved.get("id"),
                    "modality": "face",
                    "sample_count": saved.get("sample_count"),
                    "model_name": saved.get("model_name"),
                    "updated_at": saved.get("updated_at"),
                },
            }
        ),
        200 if allow_update and existing_self else 201,
    )


@face_bp.route("/verify", methods=["POST"])
@role_required("student")
def verify_face_and_mark_attendance():
    """Verify student identity & liveness via webcam, then mark attendance."""
    payload = request.get_json(silent=True) or {}
    class_id = str(payload.get("class_id", "")).strip()
    if not class_id:
        return jsonify({"error": "Please select a class/subject before marking attendance."}), 400

    engine = _get_engine()
    data_repo = current_app.extensions["data_repo"]
    student_id = str(session["user_id"])

    try:
        cls = data_repo.get_class_by_id(class_id)
        if not cls:
            return jsonify({"error": "Selected class session was not found."}), 404

        enrolled = data_repo.get_biometric_profile(student_id, "face")
        if not enrolled:
            return (
                jsonify(
                    {
                        "error": "No face profile registered yet. Please enroll your face first.",
                        "enrolled": False,
                    }
                ),
                400,
            )

        frames = _extract_frames(payload)
        extracted_vectors = []
        primary_box = None
        for frame in frames:
            box, vector = engine.extract_embedding(frame)
            if primary_box is None:
                primary_box = box
            extracted_vectors.append(vector)

        assert primary_box is not None
        liveness = engine.evaluate_liveness(frames, primary_box)
        live_embedding = average_embeddings(extracted_vectors)

        all_profiles = data_repo.list_biometric_profiles("face")
        match_result = match_registered_student(
            live_embedding=live_embedding,
            enrolled_embedding=enrolled["embedding"],
            all_face_profiles=all_profiles,
            student_id=student_id,
            verify_threshold=engine.verify_threshold,
        )

        if not match_result["matched"]:
            return (
                jsonify(
                    {
                        "verified": False,
                        "error": "Face verification failed. Identity did not match your registered profile.",
                        "confidence": match_result["confidence"],
                        "threshold": match_result["threshold"],
                        "liveness": liveness,
                    }
                ),
                401,
            )

        attendance_row = data_repo.mark_attendance(
            student_id=student_id,
            class_id=cls["id"],
            verification_method="face",
            confidence_score=match_result["confidence"],
        )
    except FaceProcessingError as exc:
        return jsonify({"verified": False, "error": str(exc)}), 400
    except DuplicateUserError as exc:
        return jsonify({"verified": True, "error": str(exc), "already_marked": True}), 409
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return (
        jsonify(
            {
                "verified": True,
                "message": f"Face verified! Attendance marked for {cls['course_code']} · {cls['class_name']}.",
                "confidence": match_result["confidence"],
                "liveness": liveness,
                "attendance": attendance_row,
                "class": cls,
            }
        ),
        201,
    )
