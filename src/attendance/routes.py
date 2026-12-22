"""Attendance management, daily/monthly reports, search, and CSV export APIs."""

from __future__ import annotations

from datetime import date
from flask import Blueprint, Response, current_app, jsonify, request, session

from src.attendance.service import (
    build_daily_attendance_summary,
    build_monthly_attendance_report,
    export_daily_csv,
    export_monthly_csv,
    filter_records_in_memory,
)
from src.auth.decorators import login_required, role_required
from src.database.auth_store import DatabaseError, DuplicateUserError

attendance_bp = Blueprint("attendance", __name__, url_prefix="/api")


def _parse_int_param(raw: str | None, name: str, min_val: int, max_val: int) -> int | None:
    if raw is None or not raw.strip():
        return None
    try:
        val = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid {name}: must be an integer.") from exc
    if val < min_val or val > max_val:
        raise ValueError(f"Invalid {name}: must be between {min_val} and {max_val}.")
    return val


def _parse_month_year_params() -> tuple[int | None, int | None]:
    month_param = request.args.get("month", "").strip()
    year_param = request.args.get("year", "").strip()
    month_year_param = request.args.get("month_year", "").strip()

    # Support HTML <input type="month"> format "YYYY-MM" in either `month_year` or `month`
    combined = month_year_param or (month_param if "-" in month_param else "")
    if combined:
        parts = combined.split("-", 1)
        if len(parts) != 2:
            raise ValueError("Invalid month format. Expected YYYY-MM.")
        year = _parse_int_param(parts[0], "year", 2000, 2100)
        month = _parse_int_param(parts[1], "month", 1, 12)
        return month, year

    month = _parse_int_param(month_param or None, "month", 1, 12)
    year = _parse_int_param(year_param or None, "year", 2000, 2100)
    return month, year


def _validate_iso_date(raw: str | None, field_name: str = "date") -> str | None:
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid {field_name}. Expected YYYY-MM-DD.") from exc
    return cleaned


@attendance_bp.route("/student/dashboard", methods=["GET"])
@role_required("student")
def student_dashboard_data():
    """Return authenticated student profile and real attendance totals."""
    auth_repo = current_app.extensions["auth_repo"]
    data_repo = current_app.extensions["data_repo"]
    student_id = str(session["user_id"])

    try:
        student = auth_repo.get_public_user("student", student_id)
        if not student:
            return jsonify({"error": "Student account not found."}), 404
        stats = data_repo.count_student_attendance(student_id)
        biometric_status = data_repo.get_student_biometric_flags(student_id)
        recent_records = data_repo.list_student_recent_attendance(student_id, limit=5)
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify(
        {
            "student": student,
            "stats": stats,
            "recent_records": recent_records,
            "biometric_status": biometric_status,
        }
    )


@attendance_bp.route("/admin/overview", methods=["GET"])
@role_required("admin")
def admin_overview_data():
    """Return real student directory, daily attendance KPIs, and filtered daily records."""
    auth_repo = current_app.extensions["auth_repo"]
    data_repo = current_app.extensions["data_repo"]

    search = request.args.get("q", "").strip()
    method = request.args.get("method", "").strip() or None
    status = request.args.get("status", "").strip() or None
    class_id = request.args.get("class_id", "").strip() or None

    try:
        target_date = _validate_iso_date(request.args.get("date")) or date.today().isoformat()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        all_students = auth_repo.list_registered_students(search="")
        search_lower = search.lower()
        filtered_students = (
            [
                s
                for s in all_students
                if search_lower in str(s.get("full_name", "")).lower()
                or search_lower in str(s.get("roll_number", "")).lower()
            ]
            if search
            else [dict(s) for s in all_students]
        )
        classes = data_repo.list_classes()
        bio_flags = data_repo.list_all_biometric_flags()
        for student in filtered_students:
            flags = bio_flags.get(str(student.get("id")), {})
            student["face_enrolled"] = bool(flags.get("face_enrolled", False))
            student["voice_enrolled"] = bool(flags.get("voice_enrolled", False))

        all_day_records = data_repo.list_attendance_records(
            attendance_date=target_date,
            class_id=class_id,
        )
        daily_summary = build_daily_attendance_summary(all_day_records, all_students, target_date)
        filtered_records = filter_records_in_memory(
            all_day_records,
            method=method,
            status=status,
            search=search,
        )
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify(
        {
            "date": target_date,
            "stats": daily_summary["stats"],
            "students": filtered_students,
            "classes": classes,
            "daily_records": filtered_records,
        }
    )


@attendance_bp.route("/classes", methods=["GET"])
@login_required
def list_classes():
    """Return all registered classes from Supabase or local DB."""
    data_repo = current_app.extensions["data_repo"]
    try:
        classes = data_repo.list_classes()
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500
    return jsonify({"classes": classes})


@attendance_bp.route("/classes", methods=["POST"])
@role_required("admin")
def create_class():
    """Create a new class/subject in Supabase or local DB."""
    payload = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(payload, dict):
        return jsonify({"error": "Invalid request payload."}), 400

    course_code = str(payload.get("course_code", "")).strip()
    class_name = str(payload.get("class_name", "")).strip()
    department = str(payload.get("department", "")).strip()

    if len(course_code) < 2 or len(course_code) > 24:
        return jsonify({"error": "Course code must be between 2 and 24 characters."}), 400
    if len(class_name) < 2 or len(class_name) > 100:
        return jsonify({"error": "Class name must be between 2 and 100 characters."}), 400

    data_repo = current_app.extensions["data_repo"]
    try:
        created = data_repo.create_class(
            course_code=course_code,
            class_name=class_name,
            department=department,
        )
    except DuplicateUserError as exc:
        return jsonify({"error": str(exc)}), 409
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify({"message": "Class created successfully.", "class": created}), 201


@attendance_bp.route("/attendance/daily", methods=["GET"])
@role_required("admin")
def daily_attendance():
    """Return daily attendance records and headcount KPIs for a target date."""
    auth_repo = current_app.extensions["auth_repo"]
    data_repo = current_app.extensions["data_repo"]

    search = request.args.get("q", "").strip()
    method = request.args.get("method", "").strip() or None
    status = request.args.get("status", "").strip() or None
    class_id = request.args.get("class_id", "").strip() or None

    try:
        target_date = _validate_iso_date(request.args.get("date")) or date.today().isoformat()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        all_students = auth_repo.list_registered_students(search="")
        day_records = data_repo.list_attendance_records(
            attendance_date=target_date,
            class_id=class_id,
        )
        summary = build_daily_attendance_summary(day_records, all_students, target_date)
        records = filter_records_in_memory(
            day_records,
            method=method,
            status=status,
            search=search,
        )
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify({"date": summary["date"], "stats": summary["stats"], "records": records})


@attendance_bp.route("/attendance/manual", methods=["POST"])
@role_required("admin")
def mark_manual_attendance():
    """Allow Admin to mark or update Present, Absent, or Late attendance for a session."""
    payload = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(payload, dict):
        return jsonify({"error": "Invalid request payload."}), 400

    student_ref = str(payload.get("student_id") or payload.get("roll_number") or "").strip()
    class_id = str(payload.get("class_id", "")).strip()
    status = str(payload.get("status", "present")).strip().lower()
    allow_update = str(payload.get("allow_update", "false")).lower() in {"1", "true", "yes"}

    if not student_ref:
        return jsonify({"error": "Student ID or roll number is required."}), 400
    if not class_id:
        return jsonify({"error": "Class selection is required."}), 400
    if status not in {"present", "absent", "late"}:
        return jsonify({"error": "Status must be 'present', 'absent', or 'late'."}), 400

    try:
        target_date = _validate_iso_date(payload.get("attendance_date"), "attendance_date") or date.today().isoformat()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    auth_repo = current_app.extensions["auth_repo"]
    data_repo = current_app.extensions["data_repo"]

    try:
        # Look up by roll number or email first so non-UUID refs never trigger UUID cast errors on Postgres.
        found = auth_repo.find_student_by_identifier(student_ref)
        if found:
            found.pop("password_hash", None)
            student = found
        else:
            is_uuid_or_int = student_ref.isdigit() or (len(student_ref) == 36 and student_ref.count("-") == 4)
            student = auth_repo.get_public_user("student", student_ref) if is_uuid_or_int else None
        if not student:
            return jsonify({"error": "Student was not found."}), 404

        cls = data_repo.get_class_by_id(class_id)
        if not cls:
            return jsonify({"error": "Selected class was not found."}), 404

        record = data_repo.mark_attendance(
            student_id=student["id"],
            class_id=cls["id"],
            verification_method="manual",
            confidence_score=None,
            attendance_date=target_date,
            status=status,
            allow_update=allow_update,
        )
    except DuplicateUserError as exc:
        return jsonify({"error": str(exc), "already_marked": True}), 409
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return (
        jsonify(
            {
                "message": f"Attendance marked '{status}' for {student['full_name']} ({cls['course_code']}).",
                "record": record,
            }
        ),
        201,
    )


@attendance_bp.route("/attendance/history", methods=["GET"])
@login_required
def attendance_history_data():
    """Return filtered attendance history records scoped by user role."""
    data_repo = current_app.extensions["data_repo"]

    search = request.args.get("q", "").strip()
    method = request.args.get("method", "").strip() or None
    status = request.args.get("status", "").strip() or None
    class_id = request.args.get("class_id", "").strip() or None

    if status and status.lower() not in {"present", "absent", "late"}:
        return jsonify({"error": "Invalid status filter."}), 400
    if method and method.lower() not in {"face", "voice", "manual"}:
        return jsonify({"error": "Invalid verification method filter."}), 400

    try:
        target_date = _validate_iso_date(request.args.get("date"))
        from_date = _validate_iso_date(request.args.get("from_date"), "from_date")
        to_date = _validate_iso_date(request.args.get("to_date"), "to_date")
        if from_date and to_date and from_date > to_date:
            raise ValueError("Start date cannot be after end date.")
        month, year = _parse_month_year_params()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    # Students only view their own attendance history; admins can filter by any student_id
    if session.get("role") == "student":
        student_id = str(session["user_id"])
    else:
        student_id = request.args.get("student_id", "").strip() or None

    try:
        records = data_repo.list_attendance_records(
            attendance_date=target_date,
            from_date=from_date,
            to_date=to_date,
            month=month,
            year=year,
            student_id=student_id,
            class_id=class_id,
            method=method,
            status=status,
            search=search,
        )
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify({"records": records, "count": len(records)})


@attendance_bp.route("/reports/monthly", methods=["GET"])
@login_required
def monthly_attendance_report():
    """Generate monthly attendance reports per student with month, year & student filters."""
    auth_repo = current_app.extensions["auth_repo"]
    data_repo = current_app.extensions["data_repo"]

    search = request.args.get("q", "").strip()
    class_id = request.args.get("class_id", "").strip() or None

    try:
        month, year = _parse_month_year_params()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    if session.get("role") == "student":
        student_id = str(session["user_id"])
    else:
        student_id = request.args.get("student_id", "").strip() or None

    try:
        if student_id:
            st = auth_repo.get_public_user("student", student_id)
            students = [st] if st else []
        else:
            students = auth_repo.list_registered_students(search="")

        records = data_repo.list_attendance_records(
            month=month,
            year=year,
            student_id=student_id,
            class_id=class_id,
            search=search,
        )
        report = build_monthly_attendance_report(
            records=records,
            students=students,
            month=month,
            year=year,
            student_query=search,
        )
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify(report)


@attendance_bp.route("/attendance/export/daily", methods=["GET"])
@login_required
def export_daily_attendance_csv():
    """Export daily or filtered attendance records as a CSV download."""
    data_repo = current_app.extensions["data_repo"]

    search = request.args.get("q", "").strip()
    method = request.args.get("method", "").strip() or None
    status = request.args.get("status", "").strip() or None
    class_id = request.args.get("class_id", "").strip() or None

    try:
        target_date = _validate_iso_date(request.args.get("date"))
        from_date = _validate_iso_date(request.args.get("from_date"), "from_date")
        to_date = _validate_iso_date(request.args.get("to_date"), "to_date")
        if from_date and to_date and from_date > to_date:
            raise ValueError("Start date cannot be after end date.")
        month, year = _parse_month_year_params()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    # Default to today when exporting daily sheet with no date range or month/year filter
    if not any([target_date, from_date, to_date, month, year]):
        target_date = date.today().isoformat()

    if session.get("role") == "student":
        student_id = str(session["user_id"])
    else:
        student_id = request.args.get("student_id", "").strip() or None

    try:
        records = data_repo.list_attendance_records(
            attendance_date=target_date,
            from_date=from_date,
            to_date=to_date,
            month=month,
            year=year,
            student_id=student_id,
            class_id=class_id,
            method=method,
            status=status,
            search=search,
        )
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    csv_text = export_daily_csv(records)
    filename_suffix = target_date or f"{from_date or 'start'}_to_{to_date or 'end'}"
    return Response(
        csv_text,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="snapclass_daily_attendance_{filename_suffix}.csv"'
        },
    )


@attendance_bp.route("/attendance/export/monthly", methods=["GET"])
@login_required
def export_monthly_attendance_csv():
    """Export monthly attendance report rows as a CSV download."""
    auth_repo = current_app.extensions["auth_repo"]
    data_repo = current_app.extensions["data_repo"]

    search = request.args.get("q", "").strip()
    class_id = request.args.get("class_id", "").strip() or None

    try:
        month, year = _parse_month_year_params()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    if session.get("role") == "student":
        student_id = str(session["user_id"])
    else:
        student_id = request.args.get("student_id", "").strip() or None

    try:
        if student_id:
            st = auth_repo.get_public_user("student", student_id)
            students = [st] if st else []
        else:
            students = auth_repo.list_registered_students(search="")

        records = data_repo.list_attendance_records(
            month=month,
            year=year,
            student_id=student_id,
            class_id=class_id,
            search=search,
        )
        report = build_monthly_attendance_report(
            records=records,
            students=students,
            month=month,
            year=year,
            student_query=search,
        )
    except DatabaseError as exc:
        return jsonify({"error": str(exc)}), 500

    csv_text = export_monthly_csv(report["students"], month=month, year=year)
    label = f"{year:04d}-{month:02d}" if (month and year) else (f"{year:04d}" if year else "all")
    return Response(
        csv_text,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="snapclass_monthly_report_{label}.csv"'
        },
    )
