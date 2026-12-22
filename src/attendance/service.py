"""Attendance aggregation, filtering, monthly reporting, and CSV export helpers."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes while preserving readable text."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def filter_records_in_memory(
    records: list[dict[str, Any]],
    *,
    method: str | None = None,
    status: str | None = None,
    search: str = "",
) -> list[dict[str, Any]]:
    """Filter pre-loaded attendance records in memory to avoid duplicate DB queries."""
    method_clean = method.strip().lower() if method else ""
    status_clean = status.strip().lower() if status else ""
    search_clean = search.strip().lower()

    if not method_clean and not status_clean and not search_clean:
        return records

    filtered: list[dict[str, Any]] = []
    for rec in records:
        if method_clean and str(rec.get("verification_method", "")).lower() != method_clean:
            continue
        if status_clean and str(rec.get("status", "")).lower() != status_clean:
            continue
        if search_clean:
            haystack = " ".join(
                [
                    str(rec.get("student_id", "")).lower(),
                    str(rec.get("roll_number", "")).lower(),
                    str(rec.get("student_name", "")).lower(),
                ]
            )
            if search_clean not in haystack:
                continue
        filtered.append(rec)
    return filtered


def build_daily_attendance_summary(
    records: list[dict[str, Any]],
    students: list[dict[str, Any]],
    target_date: str | None = None,
) -> dict[str, Any]:
    """Compute real daily attendance KPIs from persisted student and attendance rows."""
    day_str = target_date or date.today().isoformat()
    total_students = len(students)

    present_ids: set[str] = set()
    late_ids: set[str] = set()
    explicit_absent_ids: set[str] = set()

    for rec in records:
        sid = str(rec.get("student_id", ""))
        if not sid:
            continue
        status = str(rec.get("status", "")).lower()
        if status == "present":
            present_ids.add(sid)
        elif status == "late":
            late_ids.add(sid)
        elif status == "absent":
            explicit_absent_ids.add(sid)

    # A student is only counted once in daily headcount (present overrides late/absent if multi-class)
    late_only_ids = late_ids - present_ids
    attended_ids = present_ids | late_only_ids
    present_count = len(present_ids)
    late_count = len(late_only_ids)

    if total_students > 0:
        absent_count = max(0, total_students - len(attended_ids))
        attendance_pct = round((len(attended_ids) / total_students) * 100, 1)
    else:
        absent_count = len(explicit_absent_ids - attended_ids)
        attendance_pct = None

    return {
        "date": day_str,
        "stats": {
            "total_students": total_students,
            "present_today": present_count,
            "late_today": late_count,
            "absent_today": absent_count,
            "recorded_entries": len(records),
            "attendance_percentage": attendance_pct,
        },
        "records": records,
    }


def build_monthly_attendance_report(
    records: list[dict[str, Any]],
    students: list[dict[str, Any]],
    month: int | None = None,
    year: int | None = None,
    student_query: str = "",
) -> dict[str, Any]:
    """Aggregate monthly attendance metrics per student from verified records."""
    query_clean = student_query.strip().lower()

    # Filter students if a student ID, roll number, or name search is specified
    filtered_students = []
    for st in students:
        if not query_clean:
            filtered_students.append(st)
            continue
        haystack = " ".join(
            [
                str(st.get("id", "")).lower(),
                str(st.get("roll_number", "")).lower(),
                str(st.get("full_name", "")).lower(),
            ]
        )
        if query_clean in haystack:
            filtered_students.append(st)

    # Count distinct class-date sessions that actually occurred in this filtered period
    distinct_sessions: set[tuple[str, str]] = set()
    by_student: dict[str, list[dict[str, Any]]] = {}
    face_total = 0
    voice_total = 0
    late_total = 0

    for rec in records:
        sid = str(rec.get("student_id", ""))
        cid = str(rec.get("class_id", ""))
        d_str = str(rec.get("attendance_date", ""))
        if cid and d_str:
            distinct_sessions.add((cid, d_str))
        by_student.setdefault(sid, []).append(rec)

        method = str(rec.get("verification_method", "")).lower()
        status = str(rec.get("status", "")).lower()
        if method == "face":
            face_total += 1
        elif method == "voice":
            voice_total += 1
        if status == "late":
            late_total += 1

    sessions_held = len(distinct_sessions)
    student_rows: list[dict[str, Any]] = []
    pct_values: list[float] = []

    for st in filtered_students:
        sid = str(st.get("id", ""))
        recs = by_student.get(sid, [])

        present_count = sum(1 for r in recs if str(r.get("status", "")).lower() == "present")
        late_count = sum(1 for r in recs if str(r.get("status", "")).lower() == "late")
        explicit_absent = sum(1 for r in recs if str(r.get("status", "")).lower() == "absent")
        face_count = sum(1 for r in recs if str(r.get("verification_method", "")).lower() == "face")
        voice_count = sum(1 for r in recs if str(r.get("verification_method", "")).lower() == "voice")

        total_for_student = max(sessions_held, len(recs))
        attended = present_count + late_count
        absent_count = max(explicit_absent, total_for_student - attended) if total_for_student > 0 else 0
        pct = round((attended / total_for_student) * 100, 1) if total_for_student > 0 else None
        if pct is not None:
            pct_values.append(pct)

        student_rows.append(
            {
                "student_id": sid,
                "roll_number": st.get("roll_number", ""),
                "student_name": st.get("full_name", ""),
                "department": st.get("department", ""),
                "total_classes": total_for_student,
                "present": present_count,
                "late": late_count,
                "absent": absent_count,
                "face_count": face_count,
                "voice_count": voice_count,
                "attendance_percentage": pct,
            }
        )

    avg_pct = round(sum(pct_values) / len(pct_values), 1) if pct_values else None

    return {
        "filters": {
            "month": month,
            "year": year,
            "q": student_query,
        },
        "summary": {
            "sessions_held": sessions_held,
            "average_attendance_percentage": avg_pct,
            "face_verifications": face_total,
            "voice_verifications": voice_total,
            "late_count": late_total,
            "student_count": len(student_rows),
        },
        "students": student_rows,
    }


def export_daily_csv(records: list[dict[str, Any]]) -> str:
    """Serialize daily or filtered attendance records into RFC-4180 CSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Student ID",
            "Roll Number",
            "Student Name",
            "Department",
            "Course Code",
            "Class Name",
            "Date",
            "Time",
            "Method",
            "Confidence",
            "Status",
        ]
    )
    for rec in records:
        conf = rec.get("confidence_score")
        conf_str = f"{round(float(conf) * 100, 1)}%" if isinstance(conf, (int, float)) else ""
        writer.writerow(
            [
                sanitize_csv_cell(rec.get("student_id", "")),
                sanitize_csv_cell(rec.get("roll_number", "")),
                sanitize_csv_cell(rec.get("student_name", "")),
                sanitize_csv_cell(rec.get("department", "")),
                sanitize_csv_cell(rec.get("course_code", "")),
                sanitize_csv_cell(rec.get("class_name", "")),
                sanitize_csv_cell(rec.get("attendance_date", "")),
                sanitize_csv_cell(rec.get("time", "")),
                sanitize_csv_cell(rec.get("verification_method", "")),
                sanitize_csv_cell(conf_str),
                sanitize_csv_cell(rec.get("status", "")),
            ]
        )
    return buf.getvalue()


def export_monthly_csv(student_rows: list[dict[str, Any]], month: int | None, year: int | None) -> str:
    """Serialize monthly student attendance summary rows into CSV text."""
    period_label = (
        f"{int(year):04d}-{int(month):02d}"
        if (month and year)
        else (f"{int(year):04d}" if year else "All")
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Period",
            "Student ID",
            "Roll Number",
            "Student Name",
            "Department",
            "Total Classes",
            "Present",
            "Late",
            "Absent",
            "Face Count",
            "Voice Count",
            "Attendance %",
        ]
    )
    for row in student_rows:
        pct = row.get("attendance_percentage")
        pct_str = f"{pct}%" if pct is not None else "N/A"
        writer.writerow(
            [
                sanitize_csv_cell(period_label),
                sanitize_csv_cell(row.get("student_id", "")),
                sanitize_csv_cell(row.get("roll_number", "")),
                sanitize_csv_cell(row.get("student_name", "")),
                sanitize_csv_cell(row.get("department", "")),
                row.get("total_classes", 0),
                row.get("present", 0),
                row.get("late", 0),
                row.get("absent", 0),
                row.get("face_count", 0),
                row.get("voice_count", 0),
                sanitize_csv_cell(pct_str),
            ]
        )
    return buf.getvalue()
