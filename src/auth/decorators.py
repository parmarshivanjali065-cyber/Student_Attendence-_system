"""Session-based authentication and role authorization decorators."""

from __future__ import annotations

from functools import wraps
from typing import Callable

from flask import jsonify, redirect, request, session, url_for


def _wants_json() -> bool:
    return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"


def login_required(view_func: Callable) -> Callable:
    """Require an authenticated user session."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("user_id") or session.get("role") not in {"student", "admin"}:
            if _wants_json():
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("pages.login_page"))
        return view_func(*args, **kwargs)

    return wrapped


def role_required(*allowed_roles: str) -> Callable:
    """Restrict a route to one or more authenticated roles."""

    def decorator(view_func: Callable) -> Callable:
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            role = session.get("role")
            if not session.get("user_id") or role not in {"student", "admin"}:
                if _wants_json():
                    return jsonify({"error": "Authentication required."}), 401
                return redirect(url_for("pages.login_page"))

            if role not in allowed_roles:
                if _wants_json():
                    return jsonify({"error": "You do not have permission to access this resource."}), 403
                target = "pages.admin_dashboard" if role == "admin" else "pages.student_dashboard"
                return redirect(url_for(target))

            return view_func(*args, **kwargs)

        return wrapped

    return decorator
