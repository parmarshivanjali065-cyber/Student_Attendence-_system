"""SnapClass Flask Application Entry Point."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from flask import Blueprint, Flask, jsonify, redirect, render_template, request, session

from src.attendance.routes import attendance_bp
from src.auth.decorators import login_required, role_required
from src.auth.routes import auth_bp
from src.database.auth_store import AuthRepository
from src.database.config import AppConfig
from src.database.data_store import AcademicRepository
from src.database.supabase_client import SupabaseGateway
from src.face.routes import face_bp
from src.voice.routes import voice_bp

BASE_DIR = Path(__file__).resolve().parent

pages_bp = Blueprint("pages", __name__)


@pages_bp.route("/")
@pages_bp.route("/index.html")
def index_page():
    """Render SnapClass landing page."""
    return render_template("index.html")


@pages_bp.route("/login")
@pages_bp.route("/login.html")
def login_page():
    """Render login page or redirect authenticated users to their dashboard."""
    role = session.get("role")
    if session.get("user_id") and role == "student":
        return redirect("/student-dashboard")
    if session.get("user_id") and role == "admin":
        return redirect("/admin-dashboard")
    return render_template("login.html")


@pages_bp.route("/register")
@pages_bp.route("/register.html")
def register_page():
    """Render account registration page."""
    return render_template("register.html")


@pages_bp.route("/student-dashboard")
@pages_bp.route("/student-dashboard.html")
@role_required("student")
def student_dashboard():
    """Render authenticated Student Dashboard."""
    return render_template("student-dashboard.html")


@pages_bp.route("/admin-dashboard")
@pages_bp.route("/admin-dashboard.html")
@role_required("admin")
def admin_dashboard():
    """Render authenticated Admin Dashboard."""
    return render_template("admin-dashboard.html")


@pages_bp.route("/face-attendance")
@pages_bp.route("/face-attendance.html")
@role_required("student")
def face_attendance_page():
    """Render Face Recognition Attendance page for signed-in students."""
    return render_template("face-attendance.html")


@pages_bp.route("/voice-attendance")
@pages_bp.route("/voice-attendance.html")
@role_required("student")
def voice_attendance_page():
    """Render Voice Biometric Attendance page for signed-in students."""
    return render_template("voice-attendance.html")


@pages_bp.route("/attendance-history")
@pages_bp.route("/attendance-history.html")
@login_required
def attendance_history_page():
    """Render Attendance History page for signed-in users."""
    return render_template("attendance-history.html")


@pages_bp.route("/attendance-reports")
@pages_bp.route("/attendance-reports.html")
@login_required
def attendance_reports_page():
    """Render Attendance Reports page for signed-in users."""
    return render_template("attendance-reports.html")


def create_app(config_override: AppConfig | None = None) -> Flask:
    """Create and configure the SnapClass Flask application."""
    config = config_override or AppConfig.from_env()

    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "UI"),
        static_folder=str(BASE_DIR / "static"),
        static_url_path="/static",
    )

    app.config["SECRET_KEY"] = config.secret_key
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB request cap

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return response

    supabase_gateway = SupabaseGateway(url=config.supabase_url, key=config.supabase_key)
    auth_repo = AuthRepository(db_path=config.local_db_path, supabase_gateway=supabase_gateway)
    data_repo = AcademicRepository(db_path=config.local_db_path, supabase_gateway=supabase_gateway)

    app.extensions["app_config"] = config
    app.extensions["supabase_gateway"] = supabase_gateway
    app.extensions["auth_repo"] = auth_repo
    app.extensions["data_repo"] = data_repo

    # Register modular blueprints
    app.register_blueprint(pages_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(face_bp)
    app.register_blueprint(voice_bp)
    app.register_blueprint(attendance_bp)

    @app.route("/api/health", methods=["GET"])
    def health_check():
        """Expose non-sensitive backend and database readiness info."""
        return jsonify(
            {
                "status": "ok",
                "app": "SnapClass",
                "phase": 7,
                "supabase": supabase_gateway.status_summary(),
                "modules": {
                    "auth": "ready",
                    "database": "supabase" if supabase_gateway.is_configured else "local_sqlite_fallback",
                    "face": "ready",
                    "voice": "ready",
                    "attendance_reports": "ready",
                },
            }
        )

    @app.route("/api/db/status", methods=["GET"])
    def database_status():
        """Verify database configuration and optional live Supabase connectivity."""
        verify_live = request.args.get("check_connection", "false").lower() in {"1", "true", "yes"}
        if verify_live:
            report = supabase_gateway.test_connection()
            status_code = 200 if report["ready"] or not report["configured"] else 503
            return jsonify(report), status_code
        return jsonify(supabase_gateway.status_summary())

    @app.errorhandler(404)
    def handle_not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "API endpoint not found."}), 404
        return render_template("index.html"), 404

    @app.errorhandler(405)
    def handle_method_not_allowed(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "HTTP method not allowed for this endpoint."}), 405
        return redirect("/")

    @app.errorhandler(413)
    def handle_payload_too_large(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Uploaded biometric payload exceeds 16 MB limit."}), 413
        return "Request payload too large.", 413

    @app.errorhandler(500)
    def handle_internal_error(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Internal server error."}), 500
        return "An unexpected server error occurred.", 500

    return app


if __name__ == "__main__":
    app_config = AppConfig.from_env()
    application = create_app(app_config)
    application.run(host="127.0.0.1", port=app_config.port, debug=app_config.debug)
