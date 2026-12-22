"""Input validation helpers for SnapClass authentication endpoints."""

from __future__ import annotations

import re
from typing import Any

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
ROLL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,31}$")


class ValidationError(ValueError):
    """Raised when request payload validation fails."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def _clean_str(data: dict[str, Any], key: str) -> str:
    value = data.get(key, "")
    return value.strip() if isinstance(value, str) else ""


def validate_registration_payload(data: dict[str, Any]) -> dict[str, str]:
    """Validate and normalize student or admin registration fields."""
    if not isinstance(data, dict):
        raise ValidationError("Invalid request body.")

    role = _clean_str(data, "role").lower() or "student"
    if role not in {"student", "admin"}:
        raise ValidationError("Role must be 'student' or 'admin'.", "role")

    full_name = _clean_str(data, "full_name")
    if len(full_name) < 2 or len(full_name) > 100:
        raise ValidationError("Full name must be between 2 and 100 characters.", "full_name")

    email = _clean_str(data, "email").lower()
    if not EMAIL_RE.match(email):
        raise ValidationError("Please provide a valid college email address.", "email")

    password = data.get("password", "")
    if not isinstance(password, str) or len(password) < 8:
        raise ValidationError("Password must be at least 8 characters long.", "password")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValidationError("Password must contain at least one letter and one number.", "password")

    confirm_password = data.get("confirm_password")
    if confirm_password is not None and password != confirm_password:
        raise ValidationError("Passwords do not match.", "confirm_password")

    roll_number = _clean_str(data, "roll_number").upper()
    department = _clean_str(data, "department")
    admin_invite_code = _clean_str(data, "admin_invite_code")

    if role == "student":
        if not roll_number or not ROLL_RE.match(roll_number):
            raise ValidationError(
                "Valid roll number is required (2–32 letters, numbers, '-' or '_').",
                "roll_number",
            )
        if len(department) > 80:
            raise ValidationError("Department must be 80 characters or fewer.", "department")

    return {
        "role": role,
        "full_name": full_name,
        "email": email,
        "password": password,
        "roll_number": roll_number,
        "department": department,
        "admin_invite_code": admin_invite_code,
    }


def validate_login_payload(data: dict[str, Any]) -> dict[str, str]:
    """Validate and normalize student or admin login fields."""
    if not isinstance(data, dict):
        raise ValidationError("Invalid request body.")

    role = _clean_str(data, "role").lower() or "student"
    if role not in {"student", "admin"}:
        raise ValidationError("Role must be 'student' or 'admin'.", "role")

    identifier = _clean_str(data, "identifier") or _clean_str(data, "email")
    if not identifier:
        raise ValidationError("Email or roll number is required.", "identifier")

    if role == "admin" and not EMAIL_RE.match(identifier):
        raise ValidationError("Please enter a valid admin email address.", "identifier")

    password = data.get("password", "")
    if not isinstance(password, str) or not password:
        raise ValidationError("Password is required.", "password")

    return {
        "role": role,
        "identifier": identifier,
        "password": password,
    }
