"""Authentication API routes for SnapClass (Student & Admin)."""

from __future__ import annotations

import hmac
from flask import Blueprint, current_app, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from src.auth.decorators import login_required
from src.auth.validators import ValidationError, validate_login_payload, validate_registration_payload
from src.database.auth_store import DatabaseError, DuplicateUserError

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _extract_payload() -> dict:
    if request.is_json:
        return request.get_json(silent=True) or {}
    return request.form.to_dict()


def _set_session(user: dict) -> None:
    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["role"] = user["role"]
    session["full_name"] = user["full_name"]
    session["email"] = user["email"]
    if user.get("roll_number"):
        session["roll_number"] = user["roll_number"]
    if user.get("department"):
        session["department"] = user["department"]


@auth_bp.route("/register", methods=["POST"])
def register():
    """Register a student or invite-authorized admin account."""
    try:
        cleaned = validate_registration_payload(_extract_payload())
    except ValidationError as exc:
        return jsonify({"error": str(exc), "field": exc.field}), 400

    repo = current_app.extensions["auth_repo"]
    config = current_app.extensions["app_config"]
    password_hash = generate_password_hash(cleaned["password"], method="pbkdf2:sha256")

    try:
        if cleaned["role"] == "admin":
            expected_code = config.admin_invite_code
            provided_code = cleaned["admin_invite_code"]
            if not expected_code:
                return (
                    jsonify(
                        {
                            "error": (
                                "Admin registration is disabled until ADMIN_INVITE_CODE "
                                "is configured on the server."
                            )
                        }
                    ),
                    403,
                )
            if not provided_code or not hmac.compare_digest(provided_code, expected_code):
                return jsonify({"error": "Invalid admin invite code.", "field": "admin_invite_code"}), 403

            user = repo.create_admin(
                full_name=cleaned["full_name"],
                email=cleaned["email"],
                password_hash=password_hash,
            )
        else:
            user = repo.create_student(
                full_name=cleaned["full_name"],
                roll_number=cleaned["roll_number"],
                department=cleaned["department"],
                email=cleaned["email"],
                password_hash=password_hash,
            )
    except DuplicateUserError as exc:
        return jsonify({"error": str(exc), "field": exc.field}), 409
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return (
        jsonify(
            {
                "message": "Account registered successfully. You can now log in.",
                "user": user,
            }
        ),
        201,
    )


@auth_bp.route("/login", methods=["POST"])
def login():
    """Authenticate a student or admin using hashed password verification."""
    try:
        cleaned = validate_login_payload(_extract_payload())
    except ValidationError as exc:
        return jsonify({"error": str(exc), "field": exc.field}), 400

    repo = current_app.extensions["auth_repo"]

    try:
        if cleaned["role"] == "admin":
            record = repo.find_admin_by_email(cleaned["identifier"])
        else:
            record = repo.find_student_by_identifier(cleaned["identifier"])
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    if not record or not check_password_hash(record["password_hash"], cleaned["password"]):
        return jsonify({"error": "Invalid credentials. Please check your login details."}), 401

    public_user = {k: v for k, v in record.items() if k != "password_hash"}
    _set_session(public_user)

    redirect_to = "/admin-dashboard" if public_user["role"] == "admin" else "/student-dashboard"
    return jsonify(
        {
            "message": "Login successful.",
            "user": public_user,
            "redirect_to": redirect_to,
        }
    )


@auth_bp.route("/logout", methods=["POST"])
def logout():
    """Clear the authenticated Flask session."""
    session.clear()
    return jsonify({"message": "Signed out successfully.", "redirect_to": "/login"})


@auth_bp.route("/me", methods=["GET"])
@login_required
def current_user():
    """Return the currently signed-in student or admin profile."""
    repo = current_app.extensions["auth_repo"]
    try:
        user = repo.get_public_user(session["role"], str(session["user_id"]))
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500
    if not user:
        session.clear()
        return jsonify({"error": "Session user no longer exists."}), 401
    return jsonify({"user": user})
