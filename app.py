"""
app.py — Smart Attendance Management System (Flask + SQLite).

Main application containing:
- Authentication routes (Admin login, Student registration, Student login, Logout)
- Role-based dashboards (Admin dashboard & Student dashboard)
- Attendance management (Mark attendance, Smart check-in codes, Daily view)
- Analytics & reporting (Attendance percentage reports, History, CSV export)
- Student directory management for administrators
"""

from __future__ import annotations

import calendar
import csv
import html
import io
import os
import re
import secrets
import smtplib
import sqlite3
from email.message import EmailMessage
from email.utils import formataddr
from dotenv import load_dotenv
import string
load_dotenv()
from datetime import date, datetime, timedelta
from functools import wraps
from typing import Callable

from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    COLLEGE_NAME,
    COLLEGE_SHORT_NAME,
    DEPARTMENTS,
    DEPARTMENT_ALIASES,
    SEMESTERS,
    SUBJECTS,
    YEARS_OF_STUDY,
    calculate_percentage,
    attendance_targets,
    get_all_students_report,
    get_classes,
    get_connection,
    get_department_codes,
    get_departments,
    get_standing,
    get_student_summary,
    get_subject_names,
    get_subjects,
    init_db,
    normalize_department,
    normalize_semester,
    normalize_year,
)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY", "smart-attendance-local-secret-key-change-in-production"
)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VALID_STATUSES = ("Present", "Absent", "Late")
VALID_LEAVE_TYPES = ("Medical", "Personal", "Family", "Other")
VALID_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@app.before_request
def protect_state_changes() -> None:
    """Reject form submissions without a session-bound CSRF token."""
    if request.method != "POST":
        return

    expected = session.get("_csrf_token")
    supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    if not expected or not supplied or not secrets.compare_digest(expected, supplied):
        abort(400, description="The form expired or its security token is invalid. Reload and try again.")


# ---------------------------------------------------------------------------
# Helpers & Decorators
# ---------------------------------------------------------------------------

def is_valid_email(value: str) -> bool:
    """Validate an email address before attempting SMTP delivery."""
    return bool(value and EMAIL_PATTERN.match(value.strip()))


def get_smtp_config() -> tuple[str, str, str, int] | tuple[None, None, None, None]:
    """Read Gmail SMTP settings from environment variables."""
    username = os.environ.get("SMTP_USERNAME", "").strip()
    app_password = os.environ.get("SMTP_PASSWORD", "").strip()
    host = "smtp.gmail.com"
    port_raw = os.environ.get("SMTP_PORT", "587").strip()

    if not username or not app_password:
        return None, None, None, None

    try:
        port = int(port_raw)
    except ValueError:
        return None, None, None, None

    return username, app_password, host, port


def send_gmail_email(to_email: str, subject: str, text_body: str, html_body: str) -> tuple[bool, str]:
    """Send one email through Gmail SMTP using an app password from .env."""
    if not is_valid_email(to_email):
        return False, "The recipient email address is invalid."

    username, app_password, host, port = get_smtp_config()
    if not username or not app_password or not host or port is None:
        return False, "Gmail SMTP is not configured. Set SMTP_USERNAME and SMTP_PASSWORD in .env."

    message = EmailMessage()
    message["From"] = formataddr(("Smart Attendance", username))
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(text_body)
    message.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(username, app_password)
            smtp.send_message(message)
    except smtplib.SMTPAuthenticationError:
        return False, "Gmail authentication failed. Check SMTP_USERNAME and SMTP_PASSWORD."
    except smtplib.SMTPRecipientsRefused:
        return False, "Gmail refused the recipient address."
    except smtplib.SMTPException as exc:
        return False, f"Gmail SMTP error: {exc}"
    except OSError as exc:
        return False, f"Could not connect to Gmail SMTP: {exc}"

    return True, "Email sent successfully."


def build_leave_decision_email(leave_request: dict, status: str) -> tuple[str, str, str]:
    """Build the student email sent after an administrator decides a leave request."""
    subject = f"Leave Request {status} - {leave_request['roll_number']}"
    full_name = leave_request["full_name"]
    roll_number = leave_request["roll_number"]
    start_date = leave_request["start_date"]
    end_date = leave_request["end_date"]
    text_body = (
        f"Hello {full_name},\n\n"
        f"Your leave request has been {status.lower()}.\n\n"
        f"Student: {full_name}\n"
        f"Register Number: {roll_number}\n"
        f"Leave Dates: {start_date} to {end_date}\n"
        f"Status: {status}\n"
    )
    html_body = (
        f"<p>Hello {html.escape(full_name)},</p>"
        f"<p>Your leave request has been {status.lower()}.</p>"
        "<ul>"
        f"<li><strong>Student:</strong> {html.escape(full_name)}</li>"
        f"<li><strong>Register Number:</strong> {html.escape(roll_number)}</li>"
        f"<li><strong>Leave Dates:</strong> {html.escape(start_date)} to {html.escape(end_date)}</li>"
        f"<li><strong>Status:</strong> {html.escape(status)}</li>"
        "</ul>"
    )
    return subject, text_body, html_body


def build_student_report_email(student: dict) -> tuple[str, str, str]:
    """Build plain-text and HTML attendance report bodies for one student."""
    subject = f"Attendance Report - {student['roll_number']}"
    text_body = (
        f"Hello {student['full_name']},\n\n"
        f"Your attendance percentage is {student['percentage']}%.\n"
        f"Present: {student['present']}\n"
        f"Late: {student['late']}\n"
        f"Absent: {student['absent']}\n"
        f"Total: {student['total']}\n"
        f"Standing: {student['standing']['label']}\n\n"
        "This is an automated message from Smart Attendance."
    )
    html_body = (
        "<h2>Attendance Report</h2>"
        f"<p>Hello <strong>{html.escape(student['full_name'])}</strong>,</p>"
        f"<p>Your attendance percentage is <strong>{student['percentage']}%</strong>.</p>"
        "<table border='1' cellpadding='6' cellspacing='0'>"
        f"<tr><td>Present</td><td>{student['present']}</td></tr>"
        f"<tr><td>Late</td><td>{student['late']}</td></tr>"
        f"<tr><td>Absent</td><td>{student['absent']}</td></tr>"
        f"<tr><td>Total</td><td>{student['total']}</td></tr>"
        f"<tr><td>Standing</td><td>{html.escape(student['standing']['label'])}</td></tr>"
        "</table>"
        "<p>This is an automated message from Smart Attendance.</p>"
    )
    return subject, text_body, html_body


def build_warning_email(student: dict) -> tuple[str, str, str]:
    """Build a low-attendance warning email for one student."""
    subject = "Attendance Warning - Below 75%"
    text_body = (
        f"Hello {student['full_name']},\n\n"
        f"Your current attendance percentage is {student['percentage']}%, which is below the required 75%.\n"
        f"Present: {student['present']}, Late: {student['late']}, Absent: {student['absent']}, "
        f"Total: {student['total']}.\n\n"
        "Please improve your attendance and contact your faculty advisor if needed."
    )
    html_body = (
        "<h2>Attendance Warning</h2>"
        f"<p>Hello <strong>{html.escape(student['full_name'])}</strong>,</p>"
        f"<p>Your current attendance is <strong>{student['percentage']}%</strong>, "
        "which is below the required <strong>75%</strong>.</p>"
        f"<p>Present: {student['present']} | Late: {student['late']} | "
        f"Absent: {student['absent']} | Total: {student['total']}</p>"
        "<p>Please improve your attendance and contact your faculty advisor if needed.</p>"
    )
    return subject, text_body, html_body


def build_parent_absence_email(student: dict, attendance: dict) -> tuple[str, str, str]:
    """Build an absent notice addressed to a student's parent or guardian."""
    subject = f"Attendance Absence Notice - {student['roll_number']}"
    text_body = (
        f"Hello,\n\n{student['full_name']} ({student['roll_number']}) was marked Absent "
        f"for {attendance['subject']} on {attendance['date']}.\n\n"
        "This is an automated message from Smart Attendance."
    )
    html_body = (
        "<h2>Attendance Absence Notice</h2>"
        f"<p>{html.escape(student['full_name'])} ({html.escape(student['roll_number'])}) "
        f"was marked Absent for <strong>{html.escape(attendance['subject'])}</strong> "
        f"on {html.escape(attendance['date'])}.</p>"
        "<p>This is an automated message from Smart Attendance.</p>"
    )
    return subject, text_body, html_body


def build_parent_warning_email(student: dict, summary: dict) -> tuple[str, str, str]:
    """Build a low-attendance alert addressed to a student's parent or guardian."""
    subject = f"Low Attendance Warning - {student['roll_number']}"
    text_body = (
        f"Hello,\n\n{student['full_name']} ({student['roll_number']}) currently has "
        f"{summary['percentage']}% attendance, below the required 75%.\n"
        f"Present: {summary['present']}, Late: {summary['late']}, "
        f"Absent: {summary['absent']}, Total: {summary['total']}.\n\n"
        "This is an automated message from Smart Attendance."
    )
    html_body = (
        "<h2>Low Attendance Warning</h2>"
        f"<p>{html.escape(student['full_name'])} ({html.escape(student['roll_number'])}) "
        f"currently has <strong>{summary['percentage']}%</strong> attendance, below 75%.</p>"
        f"<p>Present: {summary['present']} | Late: {summary['late']} | "
        f"Absent: {summary['absent']} | Total: {summary['total']}</p>"
        "<p>This is an automated message from Smart Attendance.</p>"
    )
    return subject, text_body, html_body


def notify_parent_attendance_event(
    event_key: str, attendance_id: int, student_id: int, status: str
) -> int:
    """Send and deduplicate parent alerts for one committed attendance change."""
    conn = get_connection()
    try:
        student = conn.execute(
            "SELECT id, roll_number, full_name, parent_email FROM students WHERE id = ?",
            (student_id,),
        ).fetchone()
        attendance = conn.execute(
            "SELECT date, subject FROM attendance WHERE id = ? AND student_id = ?",
            (attendance_id, student_id),
        ).fetchone()
        if not student or not attendance or not student["parent_email"]:
            return 0

        summary = get_student_summary(conn, student_id)
        alert_types = []
        if status == "Absent":
            alert_types.append("Absent")
        if summary["total"] and summary["percentage"] < 75:
            alert_types.append("Low Attendance")

        failed_count = 0
        student_data = dict(student)
        attendance_data = dict(attendance)
        for alert_type in alert_types:
            inserted = conn.execute(
                """
                INSERT INTO parent_notification_log (
                    event_key, attendance_id, student_id, notification_type, recipient_email
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(event_key, notification_type) DO NOTHING
                """,
                (event_key, attendance_id, student_id, alert_type, student["parent_email"]),
            ).rowcount
            conn.commit()
            if not inserted:
                continue

            if alert_type == "Absent":
                subject, text_body, html_body = build_parent_absence_email(
                    student_data, attendance_data
                )
            else:
                subject, text_body, html_body = build_parent_warning_email(student_data, summary)

            sent, result_message = send_gmail_email(
                student["parent_email"], subject, text_body, html_body
            )
            conn.execute(
                """
                UPDATE parent_notification_log
                SET delivery_status = ?, result_message = ?,
                    sent_at = CASE WHEN ? = 1 THEN datetime('now', 'localtime') ELSE '' END
                WHERE event_key = ? AND notification_type = ?
                """,
                (
                    "Sent" if sent else "Failed",
                    result_message,
                    int(sent),
                    event_key,
                    alert_type,
                ),
            )
            conn.commit()
            if not sent:
                failed_count += 1
                app.logger.warning(
                    "Parent attendance email failed for attendance record %s (%s): %s",
                    attendance_id,
                    alert_type,
                    result_message,
                )
        return failed_count
    finally:
        conn.close()


def build_staff_report_email(rows: list[dict]) -> tuple[str, str, str]:
    """Build the complete attendance report email for staff."""
    subject = f"Complete Attendance Report - {date.today().isoformat()}"
    text_lines = [
        "Complete Attendance Report",
        f"Generated: {date.today().isoformat()}",
        "",
    ]
    table_rows = []
    for row in rows:
        text_lines.append(
            f"{row['roll_number']} | {row['full_name']} | {row['department_code']} | "
            f"{row['percentage']}% | Present {row['present']} | Late {row['late']} | "
            f"Absent {row['absent']} | Total {row['total']}"
        )
        table_rows.append(
            "<tr>"
            f"<td>{html.escape(row['roll_number'])}</td>"
            f"<td>{html.escape(row['full_name'])}</td>"
            f"<td>{html.escape(row['department_code'])}</td>"
            f"<td>{row['present']}</td><td>{row['late']}</td><td>{row['absent']}</td>"
            f"<td>{row['total']}</td><td>{row['percentage']}%</td>"
            f"<td>{html.escape(row['standing']['label'])}</td>"
            "</tr>"
        )

    text_body = "\n".join(text_lines)
    html_body = (
        "<h2>Complete Attendance Report</h2>"
        f"<p>Generated: {date.today().isoformat()}</p>"
        "<table border='1' cellpadding='5' cellspacing='0'>"
        "<tr><th>Register No.</th><th>Student</th><th>Department</th><th>Present</th>"
        "<th>Late</th><th>Absent</th><th>Total</th><th>Percentage</th><th>Standing</th></tr>"
        f"{''.join(table_rows)}</table>"
    )
    return subject, text_body, html_body


def safe_csv_cell(value: object) -> str:
    """Guard exported CSV cells against spreadsheet formula injection."""
    text = str(value if value is not None else "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def generate_checkin_code(length: int = 6) -> str:
    """Generate a short uppercase alphanumeric code for Smart Self Check-In."""
    alphabet = string.ascii_uppercase + string.digits
    # Remove visually ambiguous characters (O, 0, I, 1)
    alphabet = alphabet.replace("O", "").replace("0", "").replace("I", "").replace("1", "")
    return "".join(secrets.choice(alphabet) for _ in range(length))


def clean_phone(value: str | None) -> str:
    """Normalize a phone number string while keeping digits and optional leading '+'."""
    raw = str(value or "").strip()
    if raw.endswith(".0"):
        # Handle Excel storing phone numbers as floats (e.g. 9876543210.0)
        raw = raw[:-2]
    cleaned = re.sub(r"[\s\-()]+", "", raw)
    return cleaned[:20]


def clean_section(value: str | None) -> str:
    """Normalize a short class section identifier."""
    section = str(value or "").strip().upper()
    return section if re.fullmatch(r"[A-Z0-9_-]{1,5}", section) else ""


def parse_timetable_entry(form) -> dict | None:
    """Validate a timetable form and return normalized values for parameterized SQL."""
    department_code = normalize_department(form.get("department_code", "").strip())
    year_of_study = normalize_year(form.get("year_of_study", ""))
    section = clean_section(form.get("section", ""))
    subject = form.get("subject", "").strip()
    staff_name = form.get("staff_name", "").strip()[:100]
    day_of_week = form.get("day_of_week", "").strip()
    start_time = form.get("start_time", "").strip()
    end_time = form.get("end_time", "").strip()

    try:
        period = int(form.get("period", ""))
    except ValueError:
        period = 0

    try:
        start_parsed = datetime.strptime(start_time, "%H:%M")
        end_parsed = datetime.strptime(end_time, "%H:%M")
    except ValueError:
        start_parsed = end_parsed = None

    if department_code not in current_department_codes():
        flash("Choose a valid department for this timetable entry.", "danger")
    elif year_of_study not in YEARS_OF_STUDY or not section:
        flash("Choose a valid year and section.", "danger")
    elif subject not in current_subject_names():
        flash("Choose a valid subject.", "danger")
    elif not staff_name:
        flash("Enter the staff member's name.", "danger")
    elif day_of_week not in VALID_WEEKDAYS:
        flash("Choose a valid weekday.", "danger")
    elif not 1 <= period <= 20:
        flash("Period must be between 1 and 20.", "danger")
    elif (
        not start_parsed
        or not end_parsed
        or start_parsed.strftime("%H:%M") != start_time
        or end_parsed.strftime("%H:%M") != end_time
        or end_parsed <= start_parsed
    ):
        flash("Enter valid 24-hour start and end times, with the end after the start.", "danger")
    else:
        return {
            "department_code": department_code,
            "year_of_study": year_of_study,
            "section": section,
            "subject": subject,
            "staff_name": staff_name,
            "day_of_week": day_of_week,
            "period": period,
            "start_time": start_time,
            "end_time": end_time,
        }
    return None


def is_valid_phone(value: str) -> bool:
    """Allow empty phone (optional) or 7-15 digits with optional leading '+'."""
    if not value:
        return True
    return bool(re.match(r"^\+?[0-9]{7,15}$", value))


def map_import_headers(headers: list[str]) -> dict[str, int]:
    """Map flexible CSV/Excel column header names to canonical student fields."""
    key_aliases = {
        "full_name": ("studentname", "name", "fullname", "student"),
        "roll_number": ("registernumber", "registerno", "regno", "rollnumber", "rollno", "register", "roll"),
        "department": ("department", "dept", "branch"),
        "year_of_study": ("yearofstudy", "year", "studyyear", "yr"),
        "semester": ("semester", "sem"),
        "email": ("emailid", "email", "emailaddress", "mail"),
        "phone_number": ("phonenumber", "phone", "mobile", "mobilenumber", "contact", "contactnumber"),
        "parent_email": ("parentemail", "guardianemail", "familyemail"),
        "section": ("section", "classsection"),
        "college_name": ("collegename", "college", "institution"),
        "password": ("password", "pass"),
    }
    mapping: dict[str, int] = {}
    for idx, header in enumerate(headers):
        norm = re.sub(r"[^a-z0-9]", "", str(header or "").strip().lower())
        if not norm:
            continue
        for field, aliases in key_aliases.items():
            if field not in mapping and norm in aliases:
                mapping[field] = idx
                break
    return mapping


def read_uploaded_student_rows(file_storage) -> tuple[list[dict[str, str]], str | None]:
    """Parse an uploaded .csv or .xlsx student roster file into row dicts."""
    filename = (file_storage.filename or "").strip()
    ext = os.path.splitext(filename)[1].lower()
    if ext not in (".csv", ".xlsx"):
        return [], "Unsupported file format. Please upload a .csv or .xlsx (Excel) file."

    raw_rows: list[list[object]] = []
    try:
        if ext == ".csv":
            data = file_storage.read()
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("latin-1")
            reader = csv.reader(io.StringIO(text))
            raw_rows = [list(r) for r in reader]
        else:
            from openpyxl import load_workbook

            wb = load_workbook(io.BytesIO(file_storage.read()), data_only=True, read_only=True)
            try:
                ws = wb.active
                for row in ws.iter_rows(values_only=True):
                    raw_rows.append(list(row))
            finally:
                wb.close()
    except Exception as exc:
        return [], f"Could not read the uploaded file: {exc}"

    # Drop leading empty rows before looking for headers
    raw_rows = [r for r in raw_rows if any(cell is not None and str(cell).strip() != "" for cell in r)]
    if not raw_rows:
        return [], "The uploaded file is empty."

    headers = [str(h or "") for h in raw_rows[0]]
    col_map = map_import_headers(headers)

    required_cols = ("full_name", "roll_number", "email")
    missing = [c for c in required_cols if c not in col_map]
    if missing:
        return (
            [],
            "Missing required column header(s). Please include: Student Name, Register Number, "
            "Department, Year of Study, Semester, Email ID, Phone Number.",
        )

    parsed: list[dict[str, str]] = []
    for row in raw_rows[1:]:
        def cell(field: str) -> str:
            idx = col_map.get(field)
            if idx is None or idx >= len(row) or row[idx] is None:
                return ""
            return str(row[idx]).strip()

        parsed.append(
            {
                "full_name": cell("full_name"),
                "roll_number": cell("roll_number").upper(),
                "department": cell("department"),
                "year_of_study": cell("year_of_study"),
                "semester": cell("semester"),
                "email": cell("email").lower(),
                "parent_email": cell("parent_email").lower(),
                "section": clean_section(cell("section")) or "A",
                "phone_number": clean_phone(cell("phone_number")),
                "college_name": cell("college_name") or COLLEGE_NAME,
                "password": cell("password") or "student123",
            }
        )
    return parsed, None


def admin_required(view: Callable) -> Callable:
    """Ensure the current user is logged in as an admin."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            flash("Please sign in as an administrator to access that page.", "warning")
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)
    return wrapped


def student_required(view: Callable) -> Callable:
    """Ensure the current user is logged in as a student."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "student":
            flash("Please sign in as a student to access that page.", "warning")
            return redirect(url_for("student_login"))
        return view(*args, **kwargs)
    return wrapped


def login_required(view: Callable) -> Callable:
    """Ensure any authenticated user (admin or student) is logged in."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") not in ("admin", "student"):
            flash("Please log in to continue.", "warning")
            return redirect(url_for("index"))
        return view(*args, **kwargs)
    return wrapped


def parse_iso_date(value: str | None, fallback: str) -> str:
    """Return a valid YYYY-MM-DD date string or fallback."""
    if not value:
        return fallback
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        return fallback


def find_college_logo() -> str | None:
    """Return the static URL path for the AVS College logo image if present."""
    images_dir = os.path.join(app.static_folder or "", "images")
    candidates = (
        "avs_logo.png",
        "avs_logo.jpg",
        "avs_logo.jpeg",
        "avs_logo.webp",
        "logo.png",
        "logo.jpg",
        "logo.jpeg",
    )
    for filename in candidates:
        if os.path.isfile(os.path.join(images_dir, filename)):
            return url_for("static", filename=f"images/{filename}")
    return None


def make_excel_response(
    sheet_title: str,
    headers: list[str],
    rows: list[list[object]],
    filename: str,
) -> Response:
    """Build a styled AVS blue-header .xlsx workbook HTTP download response."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]
    ws.append(headers)

    header_fill = PatternFill(start_color="0B4DB8", end_color="0B4DB8", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[cell.column_letter].width = max(14, len(str(headers[col_idx - 1])) + 6)

    for row in rows:
        ws.append(row)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return Response(
        buf.getvalue(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def record_attendance_change(
    conn: sqlite3.Connection,
    attendance_id: int,
    student_id: int,
    attendance_date: str,
    subject: str,
    previous_status: str | None,
    updated_status: str,
    previous_remarks: str = "",
    updated_remarks: str = "",
) -> int:
    """Append an immutable attendance-change record in the attendance transaction."""
    actor_role = session.get("role")
    if actor_role not in ("admin", "student"):
        raise PermissionError("An authenticated user is required to change attendance.")

    student = conn.execute(
        "SELECT roll_number, full_name FROM students WHERE id = ?", (student_id,)
    ).fetchone()
    if not student:
        raise ValueError("Cannot audit an attendance change for a missing student.")

    cursor = conn.execute(
        """
        INSERT INTO attendance_audit (
            attendance_id, student_id, student_roll_number, student_name,
            attendance_date, subject, previous_status, updated_status,
            previous_remarks, updated_remarks, actor_id, actor_name, actor_role
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            attendance_id,
            student_id,
            student["roll_number"],
            student["full_name"],
            attendance_date,
            subject,
            previous_status,
            updated_status,
            previous_remarks or "",
            updated_remarks or "",
            session.get("user_id"),
            session.get("user_name") or "Authenticated user",
            actor_role,
        ),
    )
    return cursor.lastrowid


def perform_student_checkin(student_id: int, code: str, marked_by: str = "Self Check-In") -> tuple[bool, str, str]:
    """
    Validate today's active code/QR session and record Present attendance safely.
    Returns (success, flash_category, message).
    """
    clean_code = (code or "").strip().upper()
    if not clean_code:
        return False, "danger", "Please enter the attendance check-in code."

    today_str = date.today().isoformat()
    now_time = datetime.now().strftime("%H:%M:%S")
    conn = get_connection()
    try:
        active = conn.execute(
            "SELECT * FROM checkin_sessions WHERE UPPER(code) = ? AND date = ? AND is_active = 1",
            (clean_code, today_str),
        ).fetchone()
        if not active:
            return False, "danger", "Invalid or expired QR / check-in code for today."

        # Enforce department restriction when the session targets a specific department.
        if active["department_code"]:
            student = conn.execute("SELECT department FROM students WHERE id = ?", (student_id,)).fetchone()
            if student and normalize_department(student["department"]) != normalize_department(active["department_code"]):
                return (
                    False,
                    "warning",
                    f"This session is restricted to the {active['department_code']} department.",
                )

        existing = conn.execute(
            "SELECT status, recorded_time FROM attendance WHERE student_id = ? AND date = ? AND subject = ?",
            (student_id, today_str, active["subject"]),
        ).fetchone()
        if existing:
            time_note = f" at {existing['recorded_time']}" if existing["recorded_time"] else ""
            return (
                True,
                "info",
                f"Duplicate prevented: your attendance for {active['subject']} today is already marked as {existing['status']}{time_note}.",
            )

        attendance_cursor = conn.execute(
            """
            INSERT INTO attendance (student_id, date, subject, status, remarks, marked_by, recorded_time)
            VALUES (?, ?, ?, 'Present', ?, ?, ?)
            """,
            (student_id, today_str, active["subject"], f"Code: {active['code']}", marked_by, now_time),
        )
        audit_id = record_attendance_change(
            conn,
            attendance_cursor.lastrowid,
            student_id,
            today_str,
            active["subject"],
            None,
            "Present",
            updated_remarks=f"Code: {active['code']}",
        )
        conn.commit()
        notification_failures = notify_parent_attendance_event(
            str(audit_id), attendance_cursor.lastrowid, student_id, "Present"
        )
        message = f"Checked in! Marked Present for {active['subject']} on {today_str} at {now_time}."
        if notification_failures:
            message += " A parent notification could not be delivered and was logged."
        return True, "success", message
    finally:
        conn.close()


def current_department_codes() -> list[str]:
    conn = get_connection()
    try:
        return get_department_codes(conn)
    finally:
        conn.close()


def current_subject_names() -> list[str]:
    conn = get_connection()
    try:
        return get_subject_names(conn)
    finally:
        conn.close()


@app.context_processor
def inject_globals() -> dict:
    """Make shared navigation constants, dynamic DB lists, branding, and date available everywhere."""
    conn = get_connection()
    try:
        dept_codes = get_department_codes(conn)
        subject_names = get_subject_names(conn)
    except sqlite3.Error:
        dept_codes = list(DEPARTMENTS)
        subject_names = list(SUBJECTS)
    finally:
        conn.close()

    csrf_token_value = session.get("_csrf_token")
    if not csrf_token_value:
        csrf_token_value = secrets.token_urlsafe(32)
        session["_csrf_token"] = csrf_token_value

    return {
        "today_iso": date.today().isoformat(),
        "current_month": date.today().strftime("%Y-%m"),
        "college_name": COLLEGE_NAME,
        "college_short_name": COLLEGE_SHORT_NAME,
        "college_logo_url": find_college_logo(),
        "subjects": subject_names,
        "departments": dept_codes,
        "years_of_study": YEARS_OF_STUDY,
        "semesters": SEMESTERS,
        "current_role": session.get("role"),
        "current_user_name": session.get("user_name"),
        "current_roll": session.get("roll_number"),
        "csrf_token_value": csrf_token_value,
    }


# ---------------------------------------------------------------------------
# PWA Routes (Manifest, Service Worker & Offline Fallback)
# ---------------------------------------------------------------------------

@app.route("/manifest.json")
def manifest():
    """Serve the Progressive Web App manifest at root scope."""
    manifest_path = os.path.join(app.static_folder or "", "manifest.json")
    with open(manifest_path, "r", encoding="utf-8") as fh:
        return Response(fh.read(), mimetype="application/manifest+json")


@app.route("/service-worker.js")
def service_worker():
    """Serve the service worker with root scope allowed."""
    sw_path = os.path.join(app.static_folder or "", "service-worker.js")
    with open(sw_path, "r", encoding="utf-8") as fh:
        return Response(
            fh.read(),
            mimetype="application/javascript",
            headers={
                "Service-Worker-Allowed": "/",
                "Cache-Control": "no-cache, no-store, must-revalidate",
            },
        )


@app.route("/offline")
def offline():
    """Friendly offline fallback page cached by the service worker."""
    return render_template("offline.html")


# ---------------------------------------------------------------------------
# Public & Authentication Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    """Landing page — redirects signed-in users straight to their dashboard."""
    if session.get("role") == "admin":
        return redirect(url_for("admin_dashboard"))
    if session.get("role") == "student":
        return redirect(url_for("student_dashboard"))

    conn = get_connection()
    try:
        total_students = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        total_records = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
        active_codes = conn.execute(
            "SELECT COUNT(*) FROM checkin_sessions WHERE date = ? AND is_active = 1",
            (date.today().isoformat(),),
        ).fetchone()[0]
    finally:
        conn.close()

    return render_template(
        "index.html",
        total_students=total_students,
        total_records=total_records,
        active_codes=active_codes,
    )


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    """Administrator login page."""
    if session.get("role") == "admin":
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Please enter both your username and password.", "danger")
            return render_template("admin_login.html")

        conn = get_connection()
        try:
            admin = conn.execute(
                "SELECT * FROM admins WHERE username = ? OR email = ?",
                (username, username.lower()),
            ).fetchone()
        finally:
            conn.close()

        if admin and check_password_hash(admin["password_hash"], password):
            session.clear()
            session["role"] = "admin"
            session["user_id"] = admin["id"]
            session["user_name"] = admin["full_name"]
            session["username"] = admin["username"]
            flash(f"Welcome back, {admin['full_name']}!", "success")
            return redirect(url_for("admin_dashboard"))

        flash("Invalid administrator username or password.", "danger")

    return render_template("admin_login.html")


@app.route("/student/register", methods=["GET", "POST"])
def student_register():
    """Self-registration page for new students."""
    if session.get("role") == "student":
        return redirect(url_for("student_dashboard"))

    form_data = {
        "roll_number": "",
        "full_name": "",
        "email": "",
        "parent_email": "",
        "phone_number": "",
        "section": "A",
        "college_name": COLLEGE_NAME,
        "department": DEPARTMENTS[0],
        "year_of_study": YEARS_OF_STUDY[0],
        "semester": SEMESTERS[0],
    }

    if request.method == "POST":
        roll_number = request.form.get("roll_number", "").strip().upper()
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        parent_email = request.form.get("parent_email", "").strip().lower()
        phone_number = clean_phone(request.form.get("phone_number", ""))
        section = clean_section(request.form.get("section", "A"))
        college_name = request.form.get("college_name", COLLEGE_NAME).strip() or COLLEGE_NAME
        department = normalize_department(request.form.get("department", "").strip())
        year_of_study = normalize_year(request.form.get("year_of_study", "1st"))
        semester = normalize_semester(request.form.get("semester", "Semester 1"))
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        form_data = {
            "roll_number": roll_number,
            "full_name": full_name,
            "email": email,
            "parent_email": parent_email,
            "phone_number": phone_number,
            "section": section,
            "college_name": college_name,
            "department": department,
            "year_of_study": year_of_study,
            "semester": semester,
        }

        if not all([roll_number, full_name, email, college_name, department, year_of_study, semester, section, password]):
            flash("All required fields must be filled to complete registration.", "danger")
            return render_template("student_register.html", form_data=form_data)

        if not re.match(r"^[A-Z0-9_-]{3,24}$", roll_number):
            flash("Register number must be 3–24 letters, numbers, dashes, or underscores.", "danger")
            return render_template("student_register.html", form_data=form_data)

        if not EMAIL_PATTERN.match(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("student_register.html", form_data=form_data)

        if parent_email and not is_valid_email(parent_email):
            flash("Please enter a valid parent/guardian email address.", "danger")
            return render_template("student_register.html", form_data=form_data)

        if not is_valid_phone(phone_number):
            flash("Please enter a valid phone number (7–15 digits).", "danger")
            return render_template("student_register.html", form_data=form_data)

        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "danger")
            return render_template("student_register.html", form_data=form_data)

        if password != confirm_password:
            flash("Passwords do not match. Please re-enter them.", "danger")
            return render_template("student_register.html", form_data=form_data)

        if department not in DEPARTMENTS:
            department = DEPARTMENTS[0]
        if year_of_study not in YEARS_OF_STUDY:
            year_of_study = YEARS_OF_STUDY[0]
        if semester not in SEMESTERS:
            semester = SEMESTERS[0]

        conn = get_connection()
        try:
            existing = conn.execute(
                "SELECT roll_number, email FROM students WHERE roll_number = ? OR email = ?",
                (roll_number, email),
            ).fetchone()

            if existing:
                if existing["roll_number"] == roll_number:
                    flash(f"Register number {roll_number} is already registered.", "warning")
                else:
                    flash("That email address is already registered.", "warning")
                return render_template("student_register.html", form_data=form_data)

            conn.execute(
                """
                INSERT INTO students (
                    roll_number, full_name, email, college_name,
                    department, year_of_study, semester, phone_number, parent_email, section, password_hash
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    roll_number,
                    full_name,
                    email,
                    college_name[:120],
                    department,
                    year_of_study,
                    semester,
                    phone_number,
                    parent_email,
                    section,
                    generate_password_hash(password),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        flash("Registration successful! You can now sign in with your roll number or email.", "success")
        return redirect(url_for("student_login"))

    return render_template("student_register.html", form_data=form_data)


@app.route("/student/login", methods=["GET", "POST"])
def student_login():
    """Student login page (accepts either roll number or email)."""
    if session.get("role") == "student":
        return redirect(url_for("student_dashboard"))

    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")

        if not identifier or not password:
            flash("Please enter your roll number/email and password.", "danger")
            return render_template("student_login.html")

        conn = get_connection()
        try:
            student = conn.execute(
                "SELECT * FROM students WHERE UPPER(roll_number) = ? OR LOWER(email) = ?",
                (identifier.upper(), identifier.lower()),
            ).fetchone()
        finally:
            conn.close()

        if student and check_password_hash(student["password_hash"], password):
            pending_code = session.pop("pending_checkin_code", None)
            session.clear()
            session["role"] = "student"
            session["user_id"] = student["id"]
            session["user_name"] = student["full_name"]
            session["roll_number"] = student["roll_number"]
            if pending_code:
                session["pending_checkin_code"] = pending_code
                flash(f"Welcome, {student['full_name']}! Confirm the attendance check-in to continue.", "info")
                return redirect(url_for("qr_checkin_scan", code=pending_code))
            flash(f"Welcome, {student['full_name']}!", "success")
            return redirect(url_for("student_dashboard"))

        flash("Invalid roll number/email or password.", "danger")

    return render_template("student_login.html")


@app.route("/logout", methods=["POST"])
def logout():
    """Clear session and return to the landing page."""
    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Admin Dashboard & Student Management
# ---------------------------------------------------------------------------

@app.route("/admin/dashboard")
@admin_required
def admin_dashboard():
    """Modern admin overview with KPIs, 7-day trend chart, and alerts."""
    today_str = date.today().isoformat()
    conn = get_connection()
    try:
        total_students = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]

        today_row = conn.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END), 0) AS present_count,
                COALESCE(SUM(CASE WHEN status = 'Late' THEN 1 ELSE 0 END), 0) AS late_count,
                COALESCE(SUM(CASE WHEN status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent_count,
                COUNT(*) AS total_count
            FROM attendance
            WHERE date = ?
            """,
            (today_str,),
        ).fetchone()

        today_present = today_row["present_count"]
        today_late = today_row["late_count"]
        today_absent = today_row["absent_count"]
        today_total = today_row["total_count"]
        today_pct = calculate_percentage(today_present, today_late, today_absent)

        overall_row = conn.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END), 0) AS present_count,
                COALESCE(SUM(CASE WHEN status = 'Late' THEN 1 ELSE 0 END), 0) AS late_count,
                COALESCE(SUM(CASE WHEN status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent_count
            FROM attendance
            """
        ).fetchone()
        overall_pct = calculate_percentage(
            overall_row["present_count"],
            overall_row["late_count"],
            overall_row["absent_count"],
        )

        # Last 7 calendar days attendance trend for the visual bar chart.
        trend_data = []
        for offset in range(6, -1, -1):
            d = date.today() - timedelta(days=offset)
            d_str = d.isoformat()
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END), 0) AS p,
                    COALESCE(SUM(CASE WHEN status = 'Late' THEN 1 ELSE 0 END), 0) AS l,
                    COALESCE(SUM(CASE WHEN status = 'Absent' THEN 1 ELSE 0 END), 0) AS a
                FROM attendance
                WHERE date = ?
                """,
                (d_str,),
            ).fetchone()
            pct = calculate_percentage(row["p"], row["l"], row["a"])
            trend_data.append(
                {
                    "date": d_str,
                    "label": d.strftime("%a"),
                    "short_date": d.strftime("%d %b"),
                    "present": row["p"],
                    "late": row["l"],
                    "absent": row["a"],
                    "total": row["p"] + row["l"] + row["a"],
                    "percentage": pct,
                }
            )

        # Students below 75% threshold.
        all_reports = get_all_students_report(conn)
        low_attendance = [
            s for s in all_reports if s["total"] > 0 and s["percentage"] < 75.0
        ]
        low_attendance.sort(key=lambda s: s["percentage"])

        # Recent attendance entries.
        recent_records = conn.execute(
            """
            SELECT a.date, a.subject, a.status, a.marked_by, s.roll_number, s.full_name, s.department
            FROM attendance a
            JOIN students s ON s.id = a.student_id
            ORDER BY a.date DESC, a.updated_at DESC, a.id DESC
            LIMIT 8
            """
        ).fetchall()

        # Active Smart Check-In session for today (if any).
        active_session = conn.execute(
            """
            SELECT * FROM checkin_sessions
            WHERE date = ? AND is_active = 1
            ORDER BY id DESC
            LIMIT 1
            """,
            (today_str,),
        ).fetchone()
    finally:
        conn.close()

    return render_template(
        "admin_dashboard.html",
        total_students=total_students,
        today_present=today_present,
        today_late=today_late,
        today_absent=today_absent,
        today_total=today_total,
        today_pct=today_pct,
        overall_pct=overall_pct,
        trend_data=trend_data,
        low_attendance=low_attendance,
        student_details=all_reports,
        recent_records=recent_records,
        active_session=active_session,
    )


@app.route("/admin/students", methods=["GET", "POST"])
@admin_required
def manage_students():
    """Manage Students section: add, search, filter, edit, delete, and bulk import."""
    conn = get_connection()
    try:
        if request.method == "POST":
            roll_number = request.form.get("roll_number", "").strip().upper()
            full_name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            parent_email = request.form.get("parent_email", "").strip().lower()
            phone_number = clean_phone(request.form.get("phone_number", ""))
            section = clean_section(request.form.get("section", "A"))
            college_name = request.form.get("college_name", COLLEGE_NAME).strip() or COLLEGE_NAME
            department = normalize_department(request.form.get("department", "").strip())
            year_of_study = normalize_year(request.form.get("year_of_study", "1st"))
            semester = normalize_semester(request.form.get("semester", "Semester 1"))
            password = request.form.get("password", "").strip() or "student123"

            if not all([roll_number, full_name, email, college_name, department, year_of_study, semester, section]):
                flash("Please fill out all required student fields.", "danger")
            elif not re.match(r"^[A-Z0-9_-]{3,24}$", roll_number):
                flash("Register number must be 3–24 letters, numbers, dashes, or underscores.", "danger")
            elif not EMAIL_PATTERN.match(email):
                flash("Please provide a valid email address.", "danger")
            elif parent_email and not is_valid_email(parent_email):
                flash("Please provide a valid parent/guardian email address.", "danger")
            elif not is_valid_phone(phone_number):
                flash("Please enter a valid phone number (7–15 digits).", "danger")
            elif len(password) < 6:
                flash("Password must be at least 6 characters.", "danger")
            else:
                try:
                    conn.execute(
                        """
                        INSERT INTO students (
                            roll_number, full_name, email, college_name,
                            department, year_of_study, semester, phone_number, parent_email, section, password_hash
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            roll_number,
                            full_name,
                            email,
                            college_name[:120],
                            department if department in DEPARTMENTS else DEPARTMENTS[0],
                            year_of_study if year_of_study in YEARS_OF_STUDY else YEARS_OF_STUDY[0],
                            semester if semester in SEMESTERS else SEMESTERS[0],
                            phone_number,
                            parent_email,
                            section,
                            generate_password_hash(password),
                        ),
                    )
                    conn.commit()
                    flash(f"Added student {full_name} ({roll_number}).", "success")
                except sqlite3.IntegrityError:
                    flash("A student with that register number or email already exists.", "warning")
            return redirect(url_for("manage_students"))

        search = request.args.get("search", "").strip()
        department = request.args.get("department", "").strip()
        year_filter = request.args.get("year", "").strip()
        students = get_all_students_report(
            conn, department=department, search=search, year_of_study=year_filter
        )
        total_students_all = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
    finally:
        conn.close()

    return render_template(
        "students.html",
        students=students,
        total_students_all=total_students_all,
        search=search,
        selected_department=department,
        selected_year=year_filter,
    )


@app.route("/admin/students/<int:student_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_student(student_id: int):
    """Edit an existing student's details while preserving all attendance records."""
    conn = get_connection()
    try:
        student = conn.execute(
            """
            SELECT id, roll_number, full_name, email, college_name, department,
                   year_of_study, semester, phone_number, parent_email, section, created_at
            FROM students
            WHERE id = ?
            """,
            (student_id,),
        ).fetchone()
        if not student:
            flash("Student not found.", "warning")
            return redirect(url_for("manage_students"))

        if request.method == "POST":
            roll_number = request.form.get("roll_number", "").strip().upper()
            full_name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            parent_email = request.form.get("parent_email", "").strip().lower()
            phone_number = clean_phone(request.form.get("phone_number", ""))
            section = clean_section(request.form.get("section", student["section"] or "A"))
            college_name = request.form.get("college_name", COLLEGE_NAME).strip() or COLLEGE_NAME
            raw_dept = request.form.get("department", "").strip()
            department = normalize_department(raw_dept) if raw_dept else student["department"]
            year_of_study = normalize_year(request.form.get("year_of_study", student["year_of_study"] or "1st"))
            semester = normalize_semester(request.form.get("semester", student["semester"]))
            new_password = request.form.get("password", "").strip()

            if not all([roll_number, full_name, email, college_name, department, year_of_study, semester, section]):
                flash("All required fields must be filled.", "danger")
            elif not re.match(r"^[A-Z0-9_-]{3,24}$", roll_number):
                flash("Register number must be 3–24 letters, numbers, dashes, or underscores.", "danger")
            elif not EMAIL_PATTERN.match(email):
                flash("Please provide a valid email address.", "danger")
            elif parent_email and not is_valid_email(parent_email):
                flash("Please provide a valid parent/guardian email address.", "danger")
            elif not is_valid_phone(phone_number):
                flash("Please enter a valid phone number (7–15 digits).", "danger")
            elif new_password and len(new_password) < 6:
                flash("New password must be at least 6 characters.", "danger")
            else:
                duplicate = conn.execute(
                    "SELECT id FROM students WHERE (roll_number = ? OR email = ?) AND id != ?",
                    (roll_number, email, student_id),
                ).fetchone()
                if duplicate:
                    flash("Another student already uses that register number or email ID.", "warning")
                else:
                    if new_password:
                        conn.execute(
                            """
                            UPDATE students
                            SET roll_number = ?, full_name = ?, email = ?, college_name = ?,
                                department = ?, year_of_study = ?, semester = ?, phone_number = ?, parent_email = ?, section = ?,
                                password_hash = ?
                            WHERE id = ?
                            """,
                            (
                                roll_number,
                                full_name,
                                email,
                                college_name[:120],
                                department,
                                year_of_study,
                                semester,
                                phone_number,
                                parent_email,
                                section,
                                generate_password_hash(new_password),
                                student_id,
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE students
                            SET roll_number = ?, full_name = ?, email = ?, college_name = ?,
                                department = ?, year_of_study = ?, semester = ?, phone_number = ?, parent_email = ?, section = ?
                            WHERE id = ?
                            """,
                            (
                                roll_number,
                                full_name,
                                email,
                                college_name[:120],
                                department,
                                year_of_study,
                                semester,
                                phone_number,
                                parent_email,
                                section,
                                student_id,
                            ),
                        )
                    conn.commit()
                    flash(f"Updated details for {full_name} ({roll_number}).", "success")
                    return redirect(url_for("manage_students"))

            # Keep user's submitted values on validation error
            student = {
                "id": student_id,
                "roll_number": roll_number,
                "full_name": full_name,
                "email": email,
                "parent_email": parent_email,
                "section": section,
                "college_name": college_name,
                "department": department,
                "year_of_study": year_of_study,
                "semester": semester,
                "phone_number": phone_number,
            }

        summary = get_student_summary(conn, student_id)
    finally:
        conn.close()

    selected_dept_code = normalize_department(student["department"])
    return render_template(
        "edit_student.html",
        student=student,
        selected_dept_code=selected_dept_code,
        summary=summary,
    )


@app.route("/admin/students/import", methods=["POST"])
@admin_required
def import_students():
    """Bulk import students from an uploaded Excel (.xlsx) or CSV (.csv) file."""
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        flash("Please choose a CSV or Excel (.xlsx) file to import.", "danger")
        return redirect(url_for("manage_students"))

    rows, error = read_uploaded_student_rows(uploaded)
    if error:
        flash(error, "danger")
        return redirect(url_for("manage_students"))

    added = 0
    skipped_dup = 0
    skipped_invalid = 0
    default_hash = generate_password_hash("student123")

    conn = get_connection()
    try:
        for row in rows:
            roll = row["roll_number"]
            name = row["full_name"]
            email = row["email"]
            parent_email = row["parent_email"]
            section = row["section"]
            phone = row["phone_number"]
            college = row["college_name"][:120] or COLLEGE_NAME
            dept = normalize_department(row["department"]) or DEPARTMENTS[0]
            if dept not in DEPARTMENTS:
                dept = DEPARTMENTS[0]
            year = normalize_year(row["year_of_study"])
            sem = normalize_semester(row["semester"])
            pwd = row["password"]

            if not name and not roll and not email:
                continue

            if not (name and roll and email and EMAIL_PATTERN.match(email)):
                skipped_invalid += 1
                continue
            if parent_email and not is_valid_email(parent_email):
                skipped_invalid += 1
                continue
            if not re.match(r"^[A-Z0-9_-]{3,24}$", roll):
                skipped_invalid += 1
                continue
            if not is_valid_phone(phone):
                skipped_invalid += 1
                continue

            pwd_hash = default_hash if pwd == "student123" else generate_password_hash(pwd)
            try:
                conn.execute(
                    """
                    INSERT INTO students (
                        roll_number, full_name, email, college_name,
                        department, year_of_study, semester, phone_number, parent_email, section, password_hash
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (roll, name, email, college, dept, year, sem, phone, parent_email, section, pwd_hash),
                )
                added += 1
            except sqlite3.IntegrityError:
                skipped_dup += 1

        conn.commit()
    finally:
        conn.close()

    parts = [f"Imported {added} new student(s)"]
    if skipped_dup:
        parts.append(f"skipped {skipped_dup} duplicate(s)")
    if skipped_invalid:
        parts.append(f"skipped {skipped_invalid} invalid row(s)")
    flash(". ".join(parts) + ".", "success" if added > 0 else "warning")
    return redirect(url_for("manage_students"))


@app.route("/admin/students/template/<fmt>")
@admin_required
def download_student_template(fmt: str):
    """Download a sample CSV or Excel (.xlsx) template for bulk student import."""
    headers = [
        "Student Name",
        "Register Number",
        "Department",
        "Year of Study",
        "Semester",
        "Email ID",
        "Parent Email",
        "Section",
        "Phone Number",
    ]
    sample_rows = [
        ["Kavya Raman", "620124104001", "CSE", "2nd", "Semester 4", "kavya.raman@avsengg.ac.in", "parent1@example.com", "A", "9876543210"],
        ["Surya Prakash", "620124205002", "IT", "3rd", "Semester 5", "surya.prakash@avsengg.ac.in", "parent2@example.com", "A", "9876543211"],
    ]

    if fmt.lower() == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(headers)
        writer.writerows(sample_rows)
        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=avs_students_template.csv"},
        )

    if fmt.lower() == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill

        wb = Workbook()
        ws = wb.active
        ws.title = "Students"
        ws.append(headers)
        header_fill = PatternFill(start_color="0B4DB8", end_color="0B4DB8", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            ws.column_dimensions[cell.column_letter].width = 22
        for sample in sample_rows:
            ws.append(sample)

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return Response(
            buf.getvalue(),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=avs_students_template.xlsx"},
        )

    flash("Unknown template format requested.", "warning")
    return redirect(url_for("manage_students"))


@app.route("/admin/students/<int:student_id>/delete", methods=["POST"])
@admin_required
def delete_student(student_id: int):
    """Remove a student and cascade-delete their attendance history."""
    conn = get_connection()
    try:
        student = conn.execute(
            "SELECT full_name, roll_number FROM students WHERE id = ?",
            (student_id,),
        ).fetchone()
        if not student:
            flash("Student not found.", "warning")
            return redirect(url_for("manage_students"))

        conn.execute("DELETE FROM students WHERE id = ?", (student_id,))
        conn.commit()
        flash(
            f"Removed {student['full_name']} ({student['roll_number']}) and their records.",
            "info",
        )
    finally:
        conn.close()

    return redirect(url_for("manage_students"))


# ---------------------------------------------------------------------------
# Attendance Marking & Smart Check-In Codes
# ---------------------------------------------------------------------------

@app.route("/admin/mark", methods=["GET", "POST"])
@admin_required
def mark_attendance():
    """Admin page to mark or update attendance for a selected date and subject."""
    today_str = date.today().isoformat()
    selected_date = parse_iso_date(request.values.get("date"), today_str)
    valid_subjects = current_subject_names()
    requested_subject = request.values.get("subject", "").strip()
    selected_subject = requested_subject if requested_subject in valid_subjects else (
        valid_subjects[0] if valid_subjects else "General"
    )
    selected_department = request.values.get("department", "").strip()
    raw_year = request.values.get("year", "").strip()
    selected_year = raw_year if raw_year in YEARS_OF_STUDY else ""
    selected_section = clean_section(request.values.get("section", "")) or ""

    conn = get_connection()
    try:
        suggested_subject = ""
        if (
            request.method == "GET"
            and not requested_subject
            and selected_date == today_str
            and selected_department
            and selected_year
            and selected_section
        ):
            current_time = datetime.now().strftime("%H:%M")
            current_period = conn.execute(
                """
                SELECT subject FROM timetable_entries
                WHERE department_code = ? AND year_of_study = ? AND section = ?
                  AND day_of_week = ? AND start_time <= ? AND end_time > ?
                ORDER BY period LIMIT 1
                """,
                (
                    normalize_department(selected_department),
                    selected_year,
                    selected_section,
                    date.today().strftime("%A"),
                    current_time,
                    current_time,
                ),
            ).fetchone()
            if current_period and current_period["subject"] in valid_subjects:
                selected_subject = current_period["subject"]
                suggested_subject = selected_subject

        if request.method == "POST":
            student_ids = request.form.getlist("student_id")
            if not student_ids:
                flash("No students selected to mark attendance.", "warning")
                return redirect(
                    url_for(
                        "mark_attendance",
                        date=selected_date,
                        subject=selected_subject,
                        department=selected_department,
                        year=selected_year,
                        section=selected_section,
                    )
                )

            now_time = datetime.now().strftime("%H:%M:%S")
            saved_count = 0
            notification_events: list[tuple[str, int, int, str]] = []
            for raw_id in student_ids:
                try:
                    sid = int(raw_id)
                except ValueError:
                    continue

                status = request.form.get(f"status_{sid}", "Present")
                if status not in VALID_STATUSES:
                    status = "Present"
                remarks = request.form.get(f"remarks_{sid}", "").strip()[:120]

                existing = conn.execute(
                    """
                    SELECT id, status, remarks FROM attendance
                    WHERE student_id = ? AND date = ? AND subject = ?
                    """,
                    (sid, selected_date, selected_subject),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE attendance
                        SET status = ?, remarks = ?, marked_by = ?, recorded_time = ?,
                            updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (
                            status,
                            remarks,
                            session.get("user_name", "Admin"),
                            now_time,
                            existing["id"],
                        ),
                    )
                    attendance_id = existing["id"]
                    audit_id = record_attendance_change(
                        conn,
                        attendance_id,
                        sid,
                        selected_date,
                        selected_subject,
                        existing["status"],
                        status,
                        existing["remarks"],
                        remarks,
                    )
                    changed = existing["status"] != status
                else:
                    cursor = conn.execute(
                        """
                        INSERT INTO attendance (
                            student_id, date, subject, status, remarks, marked_by, recorded_time
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sid,
                            selected_date,
                            selected_subject,
                            status,
                            remarks,
                            session.get("user_name", "Admin"),
                            now_time,
                        ),
                    )
                    attendance_id = cursor.lastrowid
                    audit_id = record_attendance_change(
                        conn,
                        attendance_id,
                        sid,
                        selected_date,
                        selected_subject,
                        None,
                        status,
                        updated_remarks=remarks,
                    )
                    changed = True
                if changed:
                    notification_events.append(
                        (str(audit_id), attendance_id, sid, status)
                    )
                saved_count += 1

            conn.commit()
            notification_failures = sum(
                notify_parent_attendance_event(*event) for event in notification_events
            )
            flash(
                f"Attendance saved for {saved_count} student(s) on {selected_date} at {now_time} ({selected_subject}).",
                "success",
            )
            if notification_failures:
                flash(
                    f"{notification_failures} parent attendance notification(s) could not be delivered; failures were logged.",
                    "warning",
                )
            return redirect(
                url_for(
                    "mark_attendance",
                    date=selected_date,
                    subject=selected_subject,
                    department=selected_department,
                    year=selected_year,
                    section=selected_section,
                )
            )

        query = """
            SELECT id, roll_number, full_name, department, year_of_study, semester, section
            FROM students
        """
        params: list[str] = []
        conditions = []
        if selected_department:
            aliases = DEPARTMENT_ALIASES.get(selected_department.upper())
            if aliases:
                placeholders = ", ".join("?" for _ in aliases)
                conditions.append(f"department IN ({placeholders})")
                params.extend(aliases)
            else:
                conditions.append("department = ?")
                params.append(selected_department)
        if selected_year:
            conditions.append("year_of_study = ?")
            params.append(selected_year)
        if selected_section:
            conditions.append("section = ?")
            params.append(selected_section)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY roll_number ASC"
        students = conn.execute(query, params).fetchall()

        existing_rows = conn.execute(
            "SELECT student_id, status, remarks FROM attendance WHERE date = ? AND subject = ?",
            (selected_date, selected_subject),
        ).fetchall()
        existing_map = {
            row["student_id"]: {"status": row["status"], "remarks": row["remarks"]}
            for row in existing_rows
        }

        active_sessions = conn.execute(
            """
            SELECT * FROM checkin_sessions
            WHERE date = ? AND is_active = 1
            ORDER BY id DESC
            """,
            (today_str,),
        ).fetchall()
    finally:
        conn.close()

    return render_template(
        "mark_attendance.html",
        students=students,
        existing_map=existing_map,
        selected_date=selected_date,
        selected_subject=selected_subject,
        selected_department=selected_department,
        selected_year=selected_year,
        selected_section=selected_section,
        suggested_subject=suggested_subject,
        active_sessions=active_sessions,
    )


@app.route("/admin/checkin-code/create", methods=["POST"])
@admin_required
def create_checkin_code():
    """Generate a new active QR & Smart Check-In code for today."""
    valid_subjects = current_subject_names()
    subject = request.form.get("subject", "General").strip()
    if subject not in valid_subjects:
        subject = valid_subjects[0] if valid_subjects else "General"
    dept_code = request.form.get("department_code", "").strip().upper()
    class_name = request.form.get("class_name", "").strip()
    today_str = date.today().isoformat()

    conn = get_connection()
    try:
        code = generate_checkin_code(6)
        while conn.execute("SELECT 1 FROM checkin_sessions WHERE code = ?", (code,)).fetchone():
            code = generate_checkin_code(6)

        conn.execute(
            """
            INSERT INTO checkin_sessions (code, subject, date, department_code, class_name, is_active, created_by)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (code, subject, today_str, dept_code, class_name, session.get("user_name", "Admin")),
        )
        conn.commit()
    finally:
        conn.close()

    flash(f"QR Check-In session {code} created for {subject} (valid today).", "success")
    return redirect(request.form.get("next") or url_for("qr_attendance", subject=subject))


@app.route("/admin/qr")
@admin_required
def qr_attendance():
    """Admin QR Code attendance generator & active session manager."""
    today_str = date.today().isoformat()
    conn = get_connection()
    try:
        active_sessions = conn.execute(
            """
            SELECT * FROM checkin_sessions
            WHERE date = ? AND is_active = 1
            ORDER BY id DESC
            """,
            (today_str,),
        ).fetchall()
        recent_sessions = conn.execute(
            """
            SELECT * FROM checkin_sessions
            ORDER BY id DESC
            LIMIT 10
            """
        ).fetchall()
        classes_list = get_classes(conn)
        checked_in_counts = {}
        for s in active_sessions:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM attendance WHERE date = ? AND subject = ? AND remarks = ?",
                (s["date"], s["subject"], f"Code: {s['code']}"),
            ).fetchone()[0]
            checked_in_counts[s["code"]] = cnt
    finally:
        conn.close()

    return render_template(
        "qr_attendance.html",
        active_sessions=active_sessions,
        recent_sessions=recent_sessions,
        classes_list=classes_list,
        checked_in_counts=checked_in_counts,
        base_url=request.url_root.rstrip("/"),
    )


@app.route("/qr/<code>.png")
def qr_code_image(code: str):
    """Serve a live scannable PNG QR code encoding the student check-in URL."""
    import qrcode

    clean_code = re.sub(r"[^A-Za-z0-9]", "", code).upper()[:12]
    target_url = f"{request.url_root.rstrip('/')}/checkin/{clean_code}"

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0A2558", back_color="#FFFFFF")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return Response(buf.getvalue(), mimetype="image/png")


@app.route("/checkin/<code>")
def qr_checkin_scan(code: str):
    """Validate a QR link and show a CSRF-protected confirmation before check-in."""
    clean_code = re.sub(r"[^A-Za-z0-9]", "", code).upper()[:12]
    if session.get("role") != "student":
        session["pending_checkin_code"] = clean_code
        flash(f"Sign in as a student to complete QR check-in for code {clean_code}.", "info")
        return redirect(url_for("student_login"))

    session["pending_checkin_code"] = clean_code
    return render_template("confirm_checkin.html", code=clean_code)


# ---------------------------------------------------------------------------
# Admin: Manage Departments, Classes & Subjects
# ---------------------------------------------------------------------------

@app.route("/admin/departments", methods=["GET", "POST"])
@admin_required
def manage_departments():
    """Add and manage college departments."""
    conn = get_connection()
    try:
        if request.method == "POST":
            code = re.sub(r"[^A-Za-z0-9&_-]", "", request.form.get("code", "")).upper()[:15]
            name = request.form.get("name", "").strip()[:100]
            if not code or not name:
                flash("Both department code and full name are required.", "danger")
            else:
                try:
                    conn.execute("INSERT INTO departments (code, name) VALUES (?, ?)", (code, name))
                    conn.commit()
                    flash(f"Added department {code} — {name}.", "success")
                except sqlite3.IntegrityError:
                    flash(f"Department code {code} already exists.", "warning")
            return redirect(url_for("manage_departments"))

        departments_list = get_departments(conn)
        student_counts = {}
        for d in departments_list:
            aliases = DEPARTMENT_ALIASES.get(d["code"], (d["code"],))
            placeholders = ", ".join("?" for _ in aliases)
            student_counts[d["code"]] = conn.execute(
                f"SELECT COUNT(*) FROM students WHERE department IN ({placeholders})",
                aliases,
            ).fetchone()[0]
    finally:
        conn.close()

    return render_template(
        "departments.html",
        departments_list=departments_list,
        student_counts=student_counts,
    )


@app.route("/admin/departments/<int:dept_id>/delete", methods=["POST"])
@admin_required
def delete_department(dept_id: int):
    """Delete a department only if no students belong to it (prevents accidental data loss)."""
    conn = get_connection()
    try:
        dept = conn.execute("SELECT id, code, name FROM departments WHERE id = ?", (dept_id,)).fetchone()
        if not dept:
            flash("Department not found.", "warning")
            return redirect(url_for("manage_departments"))

        aliases = DEPARTMENT_ALIASES.get(dept["code"], (dept["code"],))
        placeholders = ", ".join("?" for _ in aliases)
        count = conn.execute(
            f"SELECT COUNT(*) FROM students WHERE department IN ({placeholders})",
            aliases,
        ).fetchone()[0]
        if count > 0:
            flash(
                f"Cannot delete {dept['code']} while {count} student(s) are assigned to it.",
                "warning",
            )
            return redirect(url_for("manage_departments"))

        conn.execute("DELETE FROM departments WHERE id = ?", (dept_id,))
        conn.commit()
        flash(f"Removed department {dept['code']}.", "info")
    finally:
        conn.close()
    return redirect(url_for("manage_departments"))


@app.route("/admin/academics", methods=["GET", "POST"])
@admin_required
def manage_academics():
    """Manage Classes (sections) and Subjects."""
    conn = get_connection()
    try:
        if request.method == "POST":
            entity = request.form.get("entity", "")
            if entity == "class":
                dept_code = request.form.get("department_code", "").strip().upper()
                year_of_study = normalize_year(request.form.get("year_of_study", "1st"))
                semester = normalize_semester(request.form.get("semester", "Semester 1"))
                section = request.form.get("section", "A").strip().upper()[:5] or "A"
                name = request.form.get("name", "").strip() or f"{dept_code} - {year_of_study} Year {section}"
                if not dept_code:
                    flash("Please select a department for the class.", "danger")
                else:
                    try:
                        conn.execute(
                            """
                            INSERT INTO classes (name, department_code, year_of_study, semester, section)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (name[:80], dept_code, year_of_study, semester, section),
                        )
                        conn.commit()
                        flash(f"Added class '{name}'.", "success")
                    except sqlite3.IntegrityError:
                        flash(f"Class '{name}' already exists.", "warning")
            elif entity == "subject":
                subj_code = request.form.get("code", "").strip().upper()[:20]
                subj_name = request.form.get("name", "").strip()[:80]
                dept_code = request.form.get("department_code", "").strip().upper()
                semester = request.form.get("semester", "").strip()
                if not subj_name:
                    flash("Subject name is required.", "danger")
                else:
                    try:
                        conn.execute(
                            """
                            INSERT INTO subjects (code, name, department_code, semester)
                            VALUES (?, ?, ?, ?)
                            """,
                            (subj_code, subj_name, dept_code, semester),
                        )
                        conn.commit()
                        flash(f"Added subject '{subj_name}'.", "success")
                    except sqlite3.IntegrityError:
                        flash(f"Subject '{subj_name}' already exists.", "warning")
            return redirect(url_for("manage_academics"))

        classes_list = get_classes(conn)
        subjects_list = get_subjects(conn)
    finally:
        conn.close()

    return render_template(
        "academics.html",
        classes_list=classes_list,
        subjects_list=subjects_list,
    )


@app.route("/admin/classes/<int:class_id>/delete", methods=["POST"])
@admin_required
def delete_class(class_id: int):
    conn = get_connection()
    try:
        conn.execute("DELETE FROM classes WHERE id = ?", (class_id,))
        conn.commit()
    finally:
        conn.close()
    flash("Class removed.", "info")
    return redirect(url_for("manage_academics"))


@app.route("/admin/subjects/<int:subject_id>/delete", methods=["POST"])
@admin_required
def delete_subject(subject_id: int):
    conn = get_connection()
    try:
        subj = conn.execute("SELECT name FROM subjects WHERE id = ?", (subject_id,)).fetchone()
        if subj:
            used = conn.execute("SELECT COUNT(*) FROM attendance WHERE subject = ?", (subj["name"],)).fetchone()[0]
            if used > 0:
                flash(f"Cannot delete '{subj['name']}' because {used} attendance record(s) reference it.", "warning")
                return redirect(url_for("manage_academics"))
            conn.execute("DELETE FROM subjects WHERE id = ?", (subject_id,))
            conn.commit()
            flash(f"Subject '{subj['name']}' removed.", "info")
    finally:
        conn.close()
    return redirect(url_for("manage_academics"))


@app.route("/admin/checkin-code/<int:session_id>/close", methods=["POST"])
@admin_required
def close_checkin_code(session_id: int):
    """Deactivate an active Smart Check-In code."""
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE checkin_sessions SET is_active = 0 WHERE id = ?",
            (session_id,),
        )
        conn.commit()
    finally:
        conn.close()

    flash("Check-in code closed.", "info")
    return redirect(request.referrer or url_for("mark_attendance"))


# ---------------------------------------------------------------------------
# Student Dashboard & Smart Self Check-In
# ---------------------------------------------------------------------------

@app.route("/student/dashboard")
@student_required
def student_dashboard():
    """Modern student dashboard showing personal percentage ring, subjects, and history."""
    student_id = session["user_id"]
    today_str = date.today().isoformat()

    conn = get_connection()
    try:
        student = conn.execute(
            """
            SELECT id, roll_number, full_name, email, college_name, department,
                   year_of_study, semester, phone_number, parent_email, section, created_at
            FROM students WHERE id = ?
            """,
            (student_id,),
        ).fetchone()
        if not student:
            session.clear()
            flash("Account not found. Please log in again.", "danger")
            return redirect(url_for("student_login"))

        summary = get_student_summary(conn, student_id)

        # Subject-wise breakdown
        subject_rows = conn.execute(
            """
            SELECT
                subject,
                SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) AS present_count,
                SUM(CASE WHEN status = 'Late' THEN 1 ELSE 0 END) AS late_count,
                SUM(CASE WHEN status = 'Absent' THEN 1 ELSE 0 END) AS absent_count,
                COUNT(*) AS total_count
            FROM attendance
            WHERE student_id = ?
            GROUP BY subject
            ORDER BY subject ASC
            """,
            (student_id,),
        ).fetchall()

        subject_breakdown = []
        for row in subject_rows:
            pct = calculate_percentage(row["present_count"], row["late_count"], row["absent_count"])
            subject_breakdown.append(
                {
                    "subject": row["subject"],
                    "present": row["present_count"],
                    "late": row["late_count"],
                    "absent": row["absent_count"],
                    "total": row["total_count"],
                    "percentage": pct,
                    "standing": get_standing(pct, row["total_count"]),
                    "classes_needed": attendance_targets(
                        row["present_count"], row["late_count"], row["absent_count"]
                    ),
                }
            )

        # Today's records for this student
        today_records = conn.execute(
            "SELECT subject, status, remarks, marked_by FROM attendance WHERE student_id = ? AND date = ? ORDER BY subject",
            (student_id, today_str),
        ).fetchall()

        # Recent attendance history
        recent_history = conn.execute(
            """
            SELECT date, subject, status, remarks, marked_by
            FROM attendance
            WHERE student_id = ?
            ORDER BY date DESC, id DESC
            LIMIT 8
            """,
            (student_id,),
        ).fetchall()
    finally:
        conn.close()

    # SVG ring circumference math for r = 64 -> 2 * pi * 64 ≈ 402.12
    circumference = 402.12
    ring_offset = round(circumference * (1 - summary["percentage"] / 100), 2)

    return render_template(
        "student_dashboard.html",
        student=student,
        summary=summary,
        subject_breakdown=subject_breakdown,
        today_records=today_records,
        recent_history=recent_history,
        ring_circumference=circumference,
        ring_offset=ring_offset,
    )


@app.route("/student/checkin", methods=["POST"])
@student_required
def student_checkin():
    """Allow a student to mark themselves Present using today's active QR/Smart Code."""
    code = request.form.get("code", "").strip().upper()
    if session.get("pending_checkin_code") == code:
        session.pop("pending_checkin_code", None)
    _ok, cat, msg = perform_student_checkin(session["user_id"], code, marked_by="Self Check-In")
    flash(msg, cat)
    return redirect(url_for("student_dashboard"))


@app.route("/student/profile", methods=["GET", "POST"])
@student_required
def student_profile():
    """View student profile details and update phone number or password."""
    student_id = session["user_id"]
    conn = get_connection()
    try:
        student = conn.execute(
            """
            SELECT id, roll_number, full_name, email, college_name, department,
                   year_of_study, semester, phone_number, parent_email, section, created_at
            FROM students WHERE id = ?
            """,
            (student_id,),
        ).fetchone()
        if not student:
            session.clear()
            flash("Account not found.", "danger")
            return redirect(url_for("student_login"))

        if request.method == "POST":
            phone_number = clean_phone(request.form.get("phone_number", ""))
            parent_email = request.form.get("parent_email", "").strip().lower()
            new_password = request.form.get("new_password", "").strip()
            confirm_password = request.form.get("confirm_password", "").strip()

            if parent_email and not is_valid_email(parent_email):
                flash("Please enter a valid parent/guardian email address.", "danger")
            elif not is_valid_phone(phone_number):
                flash("Please enter a valid phone number (7–15 digits).", "danger")
            elif new_password and len(new_password) < 6:
                flash("New password must be at least 6 characters.", "danger")
            elif new_password and new_password != confirm_password:
                flash("New passwords do not match.", "danger")
            else:
                if new_password:
                    conn.execute(
                        "UPDATE students SET phone_number = ?, parent_email = ?, password_hash = ? WHERE id = ?",
                        (phone_number, parent_email, generate_password_hash(new_password), student_id),
                    )
                else:
                    conn.execute(
                        "UPDATE students SET phone_number = ?, parent_email = ? WHERE id = ?",
                        (phone_number, parent_email, student_id),
                    )
                conn.commit()
                flash("Profile updated successfully.", "success")
                return redirect(url_for("student_profile"))

        summary = get_student_summary(conn, student_id)
    finally:
        conn.close()

    return render_template("student_profile.html", student=student, summary=summary)


@app.route("/timetable")
@login_required
def timetable():
    """Show the weekly timetable, scoped to a student's class where applicable."""
    is_admin = session.get("role") == "admin"
    today_name = date.today().strftime("%A")
    conn = get_connection()
    try:
        if is_admin:
            timetable_entries = conn.execute(
                """
                SELECT * FROM timetable_entries
                ORDER BY CASE day_of_week
                    WHEN 'Monday' THEN 1 WHEN 'Tuesday' THEN 2 WHEN 'Wednesday' THEN 3
                    WHEN 'Thursday' THEN 4 WHEN 'Friday' THEN 5 WHEN 'Saturday' THEN 6
                    ELSE 7 END,
                    department_code, year_of_study, section, period
                """
            ).fetchall()
        else:
            student = conn.execute(
                """
                SELECT department, year_of_study, section
                FROM students WHERE id = ?
                """,
                (session["user_id"],),
            ).fetchone()
            if not student:
                session.clear()
                flash("Account not found. Please sign in again.", "danger")
                return redirect(url_for("student_login"))

            department_code = normalize_department(student["department"])
            aliases = DEPARTMENT_ALIASES.get(department_code, (department_code,))
            placeholders = ", ".join("?" for _ in aliases)
            timetable_entries = conn.execute(
                f"""
                SELECT * FROM timetable_entries
                WHERE department_code IN ({placeholders})
                  AND year_of_study = ? AND section = ?
                ORDER BY CASE day_of_week
                    WHEN 'Monday' THEN 1 WHEN 'Tuesday' THEN 2 WHEN 'Wednesday' THEN 3
                    WHEN 'Thursday' THEN 4 WHEN 'Friday' THEN 5 WHEN 'Saturday' THEN 6
                    ELSE 7 END,
                    period
                """,
                (*aliases, student["year_of_study"] or "1st", student["section"] or "A"),
            ).fetchall()
        today_entries = [item for item in timetable_entries if item["day_of_week"] == today_name]
    finally:
        conn.close()

    return render_template(
        "timetable.html",
        timetable_entries=timetable_entries,
        today_entries=today_entries,
        today_name=today_name,
        is_admin=is_admin,
        weekdays=VALID_WEEKDAYS,
    )


@app.route("/admin/timetable", methods=["POST"])
@admin_required
def create_timetable_entry():
    """Create one validated timetable period, rejecting duplicate class slots."""
    entry = parse_timetable_entry(request.form)
    if not entry:
        return redirect(url_for("timetable"))

    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO timetable_entries (
                department_code, year_of_study, section, subject, staff_name,
                day_of_week, period, start_time, end_time, created_by
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry["department_code"],
                entry["year_of_study"],
                entry["section"],
                entry["subject"],
                entry["staff_name"],
                entry["day_of_week"],
                entry["period"],
                entry["start_time"],
                entry["end_time"],
                session.get("user_name", "Administrator"),
            ),
        )
        conn.commit()
        flash("Timetable period added.", "success")
    except sqlite3.IntegrityError:
        conn.rollback()
        flash("That class already has a timetable entry for this day and period.", "warning")
    finally:
        conn.close()
    return redirect(url_for("timetable"))


@app.route("/admin/timetable/<int:entry_id>/edit", methods=["POST"])
@admin_required
def edit_timetable_entry(entry_id: int):
    """Update an existing period while preserving its unique class/period slot."""
    entry = parse_timetable_entry(request.form)
    if not entry:
        return redirect(url_for("timetable"))

    conn = get_connection()
    try:
        cursor = conn.execute(
            """
            UPDATE timetable_entries
            SET department_code = ?, year_of_study = ?, section = ?, subject = ?,
                staff_name = ?, day_of_week = ?, period = ?, start_time = ?, end_time = ?
            WHERE id = ?
            """,
            (
                entry["department_code"],
                entry["year_of_study"],
                entry["section"],
                entry["subject"],
                entry["staff_name"],
                entry["day_of_week"],
                entry["period"],
                entry["start_time"],
                entry["end_time"],
                entry_id,
            ),
        )
        conn.commit()
        if cursor.rowcount:
            flash("Timetable period updated.", "success")
        else:
            flash("Timetable entry not found.", "warning")
    except sqlite3.IntegrityError:
        conn.rollback()
        flash("That class already has a timetable entry for this day and period.", "warning")
    finally:
        conn.close()
    return redirect(url_for("timetable"))


@app.route("/admin/timetable/<int:entry_id>/delete", methods=["POST"])
@admin_required
def delete_timetable_entry(entry_id: int):
    """Remove one timetable period."""
    conn = get_connection()
    try:
        cursor = conn.execute("DELETE FROM timetable_entries WHERE id = ?", (entry_id,))
        conn.commit()
    finally:
        conn.close()
    flash("Timetable period removed." if cursor.rowcount else "Timetable entry not found.", "info")
    return redirect(url_for("timetable"))


@app.route("/leaves")
@login_required
def leave_requests():
    """Show leave history to students and the college-wide queue to admins."""
    is_admin = session.get("role") == "admin"
    conn = get_connection()
    try:
        if is_admin:
            requests_list = conn.execute(
                """
                SELECT l.*, s.roll_number, s.full_name
                FROM leave_requests l
                JOIN students s ON s.id = l.student_id
                ORDER BY CASE l.status WHEN 'Pending' THEN 0 ELSE 1 END,
                         l.submitted_at DESC, l.id DESC
                """
            ).fetchall()
        else:
            requests_list = conn.execute(
                """
                SELECT l.*, s.roll_number, s.full_name
                FROM leave_requests l
                JOIN students s ON s.id = l.student_id
                WHERE l.student_id = ?
                ORDER BY l.submitted_at DESC, l.id DESC
                """,
                (session["user_id"],),
            ).fetchall()
    finally:
        conn.close()

    return render_template(
        "leave_requests.html",
        requests_list=requests_list,
        is_admin=is_admin,
        leave_types=VALID_LEAVE_TYPES,
    )


@app.route("/student/leaves", methods=["POST"])
@student_required
def submit_leave_request():
    """Validate and save a student's leave request without changing attendance."""
    leave_type = request.form.get("leave_type", "").strip()
    start_raw = request.form.get("start_date", "").strip()
    end_raw = request.form.get("end_date", "").strip()
    reason = request.form.get("reason", "").strip()

    try:
        start_date = date.fromisoformat(start_raw).isoformat()
        end_date = date.fromisoformat(end_raw).isoformat()
    except ValueError:
        flash("Enter valid leave start and end dates.", "danger")
        return redirect(url_for("leave_requests"))

    if leave_type not in VALID_LEAVE_TYPES:
        flash("Select a valid leave type.", "danger")
    elif start_date > end_date:
        flash("The leave end date must be on or after the start date.", "danger")
    elif not reason or len(reason) > 1000:
        flash("Enter a reason of 1–1000 characters.", "danger")
    else:
        conn = get_connection()
        try:
            conn.execute(
                """
                INSERT INTO leave_requests (student_id, leave_type, start_date, end_date, reason)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session["user_id"], leave_type, start_date, end_date, reason),
            )
            conn.commit()
        finally:
            conn.close()
        flash("Your leave request was submitted for review.", "success")

    return redirect(url_for("leave_requests"))


@app.route("/admin/leaves/<int:leave_id>/decision", methods=["POST"])
@admin_required
def decide_leave_request(leave_id: int):
    """Approve or reject one pending leave request; keep its decision history."""
    decision = request.form.get("decision", "").strip()
    review_notes = request.form.get("review_notes", "").strip()[:500]
    if decision not in ("Approved", "Rejected"):
        flash("Choose approve or reject for this leave request.", "danger")
        return redirect(url_for("leave_requests"))

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        leave_request = conn.execute(
            """
            SELECT l.start_date, l.end_date, s.full_name, s.roll_number, s.email
            FROM leave_requests l
            JOIN students s ON s.id = l.student_id
            WHERE l.id = ? AND l.status = 'Pending'
            """,
            (leave_id,),
        ).fetchone()
        cursor = None
        if leave_request:
            cursor = conn.execute(
                """
                UPDATE leave_requests
                SET status = ?, reviewed_by = ?, reviewed_at = datetime('now', 'localtime'),
                    review_notes = ?
                WHERE id = ? AND status = 'Pending'
                """,
                (
                    decision,
                    session.get("user_name", "Administrator"),
                    review_notes,
                    leave_id,
                ),
            )
        conn.commit()
    finally:
        conn.close()

    if cursor and cursor.rowcount:
        subject, text_body, html_body = build_leave_decision_email(dict(leave_request), decision)
        sent, result_message = send_gmail_email(
            leave_request["email"], subject, text_body, html_body
        )
        if sent:
            flash(f"Leave request {decision.lower()}. Notification email sent.", "success")
        else:
            app.logger.warning(
                "Leave decision email failed for request %s (%s): %s",
                leave_id,
                decision,
                result_message,
            )
            flash(
                f"Leave request {decision.lower()}, but the notification email could not be sent: "
                f"{result_message}",
                "warning",
            )
    else:
        flash("That request was not found or has already been reviewed.", "warning")
    return redirect(url_for("leave_requests"))


# ---------------------------------------------------------------------------
# Shared Views: Daily Attendance, Reports (Percentages), History & CSV Export
# ---------------------------------------------------------------------------

@app.route("/daily")
@login_required
def daily_attendance():
    """View daily attendance records with date and subject filters."""
    today_str = date.today().isoformat()
    selected_date = parse_iso_date(request.args.get("date"), today_str)
    selected_subject = request.args.get("subject", "").strip()
    is_admin = session.get("role") == "admin"

    conn = get_connection()
    try:
        query = """
            SELECT
                a.id, a.date, a.subject, a.status, a.remarks, a.marked_by, a.recorded_time,
                s.roll_number, s.full_name, s.department, s.semester
            FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE a.date = ?
        """
        params: list = [selected_date]

        if not is_admin:
            query += " AND a.student_id = ?"
            params.append(session["user_id"])

        if selected_subject:
            query += " AND a.subject = ?"
            params.append(selected_subject)

        query += " ORDER BY a.subject ASC, s.roll_number ASC"
        records = conn.execute(query, params).fetchall()
    finally:
        conn.close()

    present = sum(1 for r in records if r["status"] == "Present")
    late = sum(1 for r in records if r["status"] == "Late")
    absent = sum(1 for r in records if r["status"] == "Absent")
    total = len(records)
    percentage = calculate_percentage(present, late, absent)

    return render_template(
        "daily_attendance.html",
        records=records,
        selected_date=selected_date,
        selected_subject=selected_subject,
        present=present,
        late=late,
        absent=absent,
        total=total,
        percentage=percentage,
        is_admin=is_admin,
    )


@app.route("/reports")
@login_required
def reports():
    """Attendance percentage & summary report (all students for admin, self for student)."""
    is_admin = session.get("role") == "admin"
    department = request.args.get("department", "").strip()
    search = request.args.get("search", "").strip()

    conn = get_connection()
    try:
        if is_admin:
            student_reports = get_all_students_report(conn, department=department, search=search)
            subject_rows = conn.execute(
                """
                SELECT
                    subject,
                    SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) AS present_count,
                    SUM(CASE WHEN status = 'Late' THEN 1 ELSE 0 END) AS late_count,
                    SUM(CASE WHEN status = 'Absent' THEN 1 ELSE 0 END) AS absent_count,
                    COUNT(*) AS total_count
                FROM attendance
                GROUP BY subject
                ORDER BY subject ASC
                """
            ).fetchall()
        else:
            student_id = session["user_id"]
            all_self = conn.execute(
                """
                SELECT
                    s.id, s.roll_number, s.full_name, s.email, s.college_name,
                    s.department, s.year_of_study, s.semester, s.phone_number,
                    COALESCE(SUM(CASE WHEN a.status = 'Present' THEN 1 ELSE 0 END), 0) AS present_count,
                    COALESCE(SUM(CASE WHEN a.status = 'Late' THEN 1 ELSE 0 END), 0) AS late_count,
                    COALESCE(SUM(CASE WHEN a.status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent_count,
                    COUNT(a.id) AS total_count
                FROM students s
                LEFT JOIN attendance a ON a.student_id = s.id
                WHERE s.id = ?
                GROUP BY s.id
                """,
                (student_id,),
            ).fetchall()
            student_reports = []
            for row in all_self:
                pct = calculate_percentage(row["present_count"], row["late_count"], row["absent_count"])
                student_reports.append(
                    {
                        "id": row["id"],
                        "roll_number": row["roll_number"],
                        "full_name": row["full_name"],
                        "email": row["email"],
                        "college_name": row["college_name"],
                        "department": row["department"],
                        "department_code": normalize_department(row["department"]),
                        "year_of_study": row["year_of_study"] or "1st",
                        "semester": row["semester"],
                        "phone_number": row["phone_number"] or "",
                        "present": row["present_count"],
                        "late": row["late_count"],
                        "absent": row["absent_count"],
                        "total": row["total_count"],
                        "percentage": pct,
                        "standing": get_standing(pct, row["total_count"]),
                        "classes_needed": attendance_targets(
                            row["present_count"], row["late_count"], row["absent_count"]
                        ),
                    }
                )
            subject_rows = conn.execute(
                """
                SELECT
                    subject,
                    SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) AS present_count,
                    SUM(CASE WHEN status = 'Late' THEN 1 ELSE 0 END) AS late_count,
                    SUM(CASE WHEN status = 'Absent' THEN 1 ELSE 0 END) AS absent_count,
                    COUNT(*) AS total_count
                FROM attendance
                WHERE student_id = ?
                GROUP BY subject
                ORDER BY subject ASC
                """,
                (student_id,),
            ).fetchall()
        leave_count_rows = conn.execute(
            """
            SELECT student_id, COUNT(*) AS approved_count
            FROM leave_requests
            WHERE status = 'Approved'
            GROUP BY student_id
            """
        ).fetchall()
        approved_leave_counts = {
            row["student_id"]: row["approved_count"] for row in leave_count_rows
        }
    finally:
        conn.close()

    subject_reports = []
    for row in subject_rows:
        pct = calculate_percentage(row["present_count"], row["late_count"], row["absent_count"])
        subject_reports.append(
            {
                "subject": row["subject"],
                "present": row["present_count"],
                "late": row["late_count"],
                "absent": row["absent_count"],
                "total": row["total_count"],
                "percentage": pct,
                "standing": get_standing(pct, row["total_count"]),
                "classes_needed": attendance_targets(
                    row["present_count"], row["late_count"], row["absent_count"]
                ),
            }
        )

    good_count = sum(1 for s in student_reports if s["total"] > 0 and s["percentage"] >= 75.0)
    warn_count = sum(1 for s in student_reports if s["total"] > 0 and 60.0 <= s["percentage"] < 75.0)
    crit_count = sum(1 for s in student_reports if s["total"] > 0 and s["percentage"] < 60.0)
    avg_pct = (
        round(sum(s["percentage"] for s in student_reports if s["total"] > 0) / max(1, sum(1 for s in student_reports if s["total"] > 0)), 1)
        if any(s["total"] > 0 for s in student_reports)
        else 0.0
    )

    return render_template(
        "reports.html",
        student_reports=student_reports,
        subject_reports=subject_reports,
        selected_department=department,
        search=search,
        is_admin=is_admin,
        good_count=good_count,
        warn_count=warn_count,
        crit_count=crit_count,
        avg_pct=avg_pct,
        approved_leave_counts=approved_leave_counts,
    )


@app.route("/history")
@login_required
def history():
    """Full searchable and filterable attendance history."""
    is_admin = session.get("role") == "admin"
    status_filter = request.args.get("status", "").strip()
    subject_filter = request.args.get("subject", "").strip()
    student_filter = request.args.get("student_id", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    conn = get_connection()
    try:
        query = """
            SELECT
                a.id, a.date, a.subject, a.status, a.remarks, a.marked_by, a.recorded_time,
                s.id AS student_id, s.roll_number, s.full_name, s.department
            FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE 1 = 1
        """
        params: list = []

        if not is_admin:
            query += " AND a.student_id = ?"
            params.append(session["user_id"])
        elif student_filter.isdigit():
            query += " AND a.student_id = ?"
            params.append(int(student_filter))

        if status_filter in VALID_STATUSES:
            query += " AND a.status = ?"
            params.append(status_filter)

        if subject_filter:
            query += " AND a.subject = ?"
            params.append(subject_filter)

        if start_date:
            try:
                params.append(date.fromisoformat(start_date).isoformat())
                query += " AND a.date >= ?"
            except ValueError:
                start_date = ""

        if end_date:
            try:
                params.append(date.fromisoformat(end_date).isoformat())
                query += " AND a.date <= ?"
            except ValueError:
                end_date = ""

        query += " ORDER BY a.date DESC, s.roll_number ASC, a.id DESC"
        records = conn.execute(query, params).fetchall()

        all_students = (
            conn.execute("SELECT id, roll_number, full_name FROM students ORDER BY roll_number ASC").fetchall()
            if is_admin
            else []
        )
    finally:
        conn.close()

    present = sum(1 for r in records if r["status"] == "Present")
    late = sum(1 for r in records if r["status"] == "Late")
    absent = sum(1 for r in records if r["status"] == "Absent")
    pct = calculate_percentage(present, late, absent)

    return render_template(
        "history.html",
        records=records,
        all_students=all_students,
        is_admin=is_admin,
        status_filter=status_filter,
        subject_filter=subject_filter,
        student_filter=student_filter,
        start_date=start_date,
        end_date=end_date,
        present=present,
        late=late,
        absent=absent,
        percentage=pct,
    )


@app.route("/admin/attendance-audit")
@admin_required
def attendance_audit():
    """Admin-only, filterable history of attendance additions and edits."""
    student_filter = request.args.get("student_id", "").strip()
    status_filter = request.args.get("status", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    query = "SELECT * FROM attendance_audit WHERE 1 = 1"
    params: list[object] = []
    if student_filter.isdigit():
        query += " AND student_id = ?"
        params.append(int(student_filter))
    if status_filter in VALID_STATUSES:
        query += " AND updated_status = ?"
        params.append(status_filter)
    if start_date:
        try:
            start_date = date.fromisoformat(start_date).isoformat()
            query += " AND attendance_date >= ?"
            params.append(start_date)
        except ValueError:
            start_date = ""
    if end_date:
        try:
            end_date = date.fromisoformat(end_date).isoformat()
            query += " AND attendance_date <= ?"
            params.append(end_date)
        except ValueError:
            end_date = ""
    query += " ORDER BY changed_at DESC, id DESC"

    conn = get_connection()
    try:
        records = conn.execute(query, params).fetchall()
        students_list = conn.execute(
            "SELECT id, roll_number, full_name FROM students ORDER BY roll_number"
        ).fetchall()
    finally:
        conn.close()

    return render_template(
        "attendance_audit.html",
        records=records,
        students_list=students_list,
        student_filter=student_filter,
        status_filter=status_filter,
        start_date=start_date,
        end_date=end_date,
    )


@app.route("/reports/export")
@admin_required
def export_reports_csv():
    """Download the attendance percentage summary report as a CSV file."""
    conn = get_connection()
    try:
        rows = get_all_students_report(conn)
    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Register Number",
            "Student Name",
            "Email ID",
            "Phone Number",
            "College",
            "Department",
            "Year of Study",
            "Semester",
            "Present",
            "Late",
            "Absent",
            "Total",
            "Percentage (%)",
            "Standing",
        ]
    )
    for s in rows:
        writer.writerow(
            [
                safe_csv_cell(s["roll_number"]),
                safe_csv_cell(s["full_name"]),
                safe_csv_cell(s["email"]),
                safe_csv_cell(s["phone_number"]),
                safe_csv_cell(s["college_name"]),
                safe_csv_cell(s["department_code"]),
                safe_csv_cell(s["year_of_study"]),
                safe_csv_cell(s["semester"]),
                s["present"],
                s["late"],
                s["absent"],
                s["total"],
                s["percentage"],
                s["standing"]["label"],
            ]
        )

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=attendance_report_{date.today().isoformat()}.csv"},
    )


@app.route("/admin/reports/email/student/<int:student_id>", methods=["POST"])
@admin_required
def email_student_report(student_id: int):
    """Send one student's attendance percentage report to their existing email field."""
    conn = get_connection()
    try:
        rows = get_all_students_report(conn)
    finally:
        conn.close()

    student = next((row for row in rows if row["id"] == student_id), None)
    if not student:
        flash("Student not found.", "danger")
        return redirect(url_for("reports"))

    if not is_valid_email(student["email"]):
        flash(f"Student {student['full_name']} has an invalid email address.", "danger")
        return redirect(url_for("reports"))

    subject, text_body, html_body = build_student_report_email(student)
    sent, message = send_gmail_email(student["email"], subject, text_body, html_body)
    flash(message if sent else f"Could not send report: {message}", "success" if sent else "danger")
    return redirect(url_for("reports"))


@app.route("/admin/reports/email/warnings", methods=["POST"])
@admin_required
def email_low_attendance_warnings():
    """Automatically send warning emails to every student below 75%."""
    conn = get_connection()
    try:
        rows = get_all_students_report(conn)
    finally:
        conn.close()

    low_attendance = [row for row in rows if row["total"] > 0 and row["percentage"] < 75.0]
    sent_count = 0
    invalid_count = 0
    failed_count = 0

    for student in low_attendance:
        if not is_valid_email(student["email"]):
            invalid_count += 1
            continue

        subject, text_body, html_body = build_warning_email(student)
        sent, _message = send_gmail_email(student["email"], subject, text_body, html_body)
        if sent:
            sent_count += 1
        else:
            failed_count += 1

    if low_attendance:
        flash(
            f"Warning emails sent: {sent_count}. Invalid emails: {invalid_count}. "
            f"Delivery failures: {failed_count}.",
            "success" if sent_count and not failed_count and not invalid_count else "warning",
        )
    else:
        flash("No students currently have attendance below 75%.", "info")
    return redirect(url_for("reports"))


@app.route("/admin/reports/email/staff", methods=["POST"])
@admin_required
def email_staff_report():
    """Send the complete attendance report to the configured Gmail account."""
    username, _app_password, _host, _port = get_smtp_config()
    if not is_valid_email(username):
        flash("SMTP_USERNAME is missing or invalid. Add it to .env.", "danger")
        return redirect(url_for("reports"))

    conn = get_connection()
    try:
        rows = get_all_students_report(conn)
    finally:
        conn.close()

    subject, text_body, html_body = build_staff_report_email(rows)
    sent, message = send_gmail_email(username, subject, text_body, html_body)
    flash(message if sent else f"Could not send staff report: {message}", "success" if sent else "danger")
    return redirect(url_for("reports"))


@app.route("/monthly")
@login_required
def monthly_attendance():
    """Monthly attendance report for Admin (all students) and Student (personal view)."""
    is_admin = session.get("role") == "admin"
    today = date.today()
    month_param = request.args.get("month", today.strftime("%Y-%m")).strip()
    try:
        year_num, month_num = map(int, month_param.split("-"))
        if not (1 <= month_num <= 12 and 2000 <= year_num <= 2100):
            raise ValueError
    except ValueError:
        year_num, month_num = today.year, today.month
        month_param = f"{year_num:04d}-{month_num:02d}"

    last_day = calendar.monthrange(year_num, month_num)[1]
    start_iso = f"{year_num:04d}-{month_num:02d}-01"
    end_iso = f"{year_num:04d}-{month_num:02d}-{last_day:02d}"
    month_label = date(year_num, month_num, 1).strftime("%B %Y")

    selected_subject = request.args.get("subject", "").strip()
    selected_department = request.args.get("department", "").strip()

    conn = get_connection()
    try:
        if is_admin:
            query = """
                SELECT
                    s.id, s.roll_number, s.full_name, s.department, s.year_of_study, s.semester,
                    COALESCE(SUM(CASE WHEN a.status = 'Present' THEN 1 ELSE 0 END), 0) AS present_count,
                    COALESCE(SUM(CASE WHEN a.status = 'Late' THEN 1 ELSE 0 END), 0) AS late_count,
                    COALESCE(SUM(CASE WHEN a.status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent_count,
                    COUNT(a.id) AS total_count
                FROM students s
                LEFT JOIN attendance a
                    ON a.student_id = s.id AND a.date BETWEEN ? AND ?
            """
            params: list = [start_iso, end_iso]
            if selected_subject:
                query += " AND a.subject = ?"
                params.append(selected_subject)
            query += " WHERE 1 = 1"
            if selected_department:
                aliases = DEPARTMENT_ALIASES.get(selected_department.upper())
                if aliases:
                    placeholders = ", ".join("?" for _ in aliases)
                    query += f" AND s.department IN ({placeholders})"
                    params.extend(aliases)
                else:
                    query += " AND s.department = ?"
                    params.append(selected_department)
            query += " GROUP BY s.id ORDER BY s.roll_number ASC"
            rows = conn.execute(query, params).fetchall()

            student_monthly = []
            for r in rows:
                pct = calculate_percentage(r["present_count"], r["late_count"], r["absent_count"])
                student_monthly.append(
                    {
                        "id": r["id"],
                        "roll_number": r["roll_number"],
                        "full_name": r["full_name"],
                        "department_code": normalize_department(r["department"]),
                        "year_of_study": r["year_of_study"] or "1st",
                        "semester": r["semester"],
                        "present": r["present_count"],
                        "late": r["late_count"],
                        "absent": r["absent_count"],
                        "total": r["total_count"],
                        "percentage": pct,
                        "standing": get_standing(pct, r["total_count"]),
                    }
                )
            total_p = sum(s["present"] for s in student_monthly)
            total_l = sum(s["late"] for s in student_monthly)
            total_a = sum(s["absent"] for s in student_monthly)
            monthly_rate = calculate_percentage(total_p, total_l, total_a)
            day_records = []
        else:
            student_monthly = []
            query = """
                SELECT date, subject, status, remarks, marked_by, recorded_time
                FROM attendance
                WHERE student_id = ? AND date BETWEEN ? AND ?
            """
            params = [session["user_id"], start_iso, end_iso]
            if selected_subject:
                query += " AND subject = ?"
                params.append(selected_subject)
            query += " ORDER BY date ASC, subject ASC"
            day_records = conn.execute(query, params).fetchall()
            total_p = sum(1 for r in day_records if r["status"] == "Present")
            total_l = sum(1 for r in day_records if r["status"] == "Late")
            total_a = sum(1 for r in day_records if r["status"] == "Absent")
            monthly_rate = calculate_percentage(total_p, total_l, total_a)
    finally:
        conn.close()

    return render_template(
        "monthly_attendance.html",
        is_admin=is_admin,
        month_param=month_param,
        month_label=month_label,
        selected_subject=selected_subject,
        selected_department=selected_department,
        student_monthly=student_monthly,
        day_records=day_records,
        total_p=total_p,
        total_l=total_l,
        total_a=total_a,
        monthly_rate=monthly_rate,
    )


@app.route("/reports/export/xlsx")
@admin_required
def export_reports_xlsx():
    """Download the overall attendance percentage report as a styled Excel file."""
    conn = get_connection()
    try:
        rows = get_all_students_report(conn)
    finally:
        conn.close()

    headers = [
        "Register Number",
        "Student Name",
        "Email ID",
        "Phone Number",
        "College",
        "Department",
        "Year of Study",
        "Semester",
        "Present",
        "Late",
        "Absent",
        "Total",
        "Percentage (%)",
        "Standing",
    ]
    data = [
        [
            s["roll_number"],
            s["full_name"],
            s["email"],
            s["phone_number"],
            s["college_name"],
            s["department_code"],
            s["year_of_study"],
            s["semester"],
            s["present"],
            s["late"],
            s["absent"],
            s["total"],
            s["percentage"],
            s["standing"]["label"],
        ]
        for s in rows
    ]
    return make_excel_response(
        "Attendance Report",
        headers,
        data,
        f"avs_attendance_report_{date.today().isoformat()}.xlsx",
    )


@app.route("/daily/export/xlsx")
@admin_required
def export_daily_xlsx():
    """Download a single day's attendance log as a styled Excel file."""
    selected_date = parse_iso_date(request.args.get("date"), date.today().isoformat())
    selected_subject = request.args.get("subject", "").strip()
    conn = get_connection()
    try:
        query = """
            SELECT a.date, a.recorded_time, s.roll_number, s.full_name, s.department, a.subject, a.status, a.remarks, a.marked_by
            FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE a.date = ?
        """
        params: list = [selected_date]
        if selected_subject:
            query += " AND a.subject = ?"
            params.append(selected_subject)
        query += " ORDER BY a.subject ASC, s.roll_number ASC"
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()

    headers = ["Date", "Time", "Register Number", "Student Name", "Department", "Subject", "Status", "Remarks", "Marked By"]
    data = [
        [r["date"], r["recorded_time"] or "", r["roll_number"], r["full_name"], r["department"], r["subject"], r["status"], r["remarks"], r["marked_by"]]
        for r in rows
    ]
    return make_excel_response(
        f"Daily {selected_date}",
        headers,
        data,
        f"avs_daily_attendance_{selected_date}.xlsx",
    )


@app.route("/monthly/export/<fmt>")
@admin_required
def export_monthly(fmt: str):
    """Export monthly attendance summary as CSV or Excel (.xlsx)."""
    today = date.today()
    month_param = request.args.get("month", today.strftime("%Y-%m")).strip()
    try:
        year_num, month_num = map(int, month_param.split("-"))
        last_day = calendar.monthrange(year_num, month_num)[1]
    except ValueError:
        year_num, month_num = today.year, today.month
        month_param = f"{year_num:04d}-{month_num:02d}"
        last_day = calendar.monthrange(year_num, month_num)[1]

    start_iso = f"{year_num:04d}-{month_num:02d}-01"
    end_iso = f"{year_num:04d}-{month_num:02d}-{last_day:02d}"
    selected_subject = request.args.get("subject", "").strip()
    selected_department = request.args.get("department", "").strip()

    conn = get_connection()
    try:
        query = """
            SELECT
                s.roll_number, s.full_name, s.department, s.year_of_study, s.semester,
                COALESCE(SUM(CASE WHEN a.status = 'Present' THEN 1 ELSE 0 END), 0) AS p,
                COALESCE(SUM(CASE WHEN a.status = 'Late' THEN 1 ELSE 0 END), 0) AS l,
                COALESCE(SUM(CASE WHEN a.status = 'Absent' THEN 1 ELSE 0 END), 0) AS a_cnt,
                COUNT(a.id) AS total_cnt
            FROM students s
            LEFT JOIN attendance a
                ON a.student_id = s.id AND a.date BETWEEN ? AND ?
        """
        params: list = [start_iso, end_iso]
        if selected_subject:
            query += " AND a.subject = ?"
            params.append(selected_subject)
        query += " WHERE 1 = 1"
        if selected_department:
            aliases = DEPARTMENT_ALIASES.get(selected_department.upper())
            if aliases:
                placeholders = ", ".join("?" for _ in aliases)
                query += f" AND s.department IN ({placeholders})"
                params.extend(aliases)
        query += " GROUP BY s.id ORDER BY s.roll_number ASC"
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()

    headers = ["Month", "Register Number", "Student Name", "Department", "Year", "Semester", "Present", "Late", "Absent", "Total", "Percentage (%)", "Standing"]
    data = []
    for r in rows:
        pct = calculate_percentage(r["p"], r["l"], r["a_cnt"])
        data.append(
            [
                month_param,
                r["roll_number"],
                r["full_name"],
                normalize_department(r["department"]),
                r["year_of_study"] or "1st",
                r["semester"],
                r["p"],
                r["l"],
                r["a_cnt"],
                r["total_cnt"],
                pct,
                get_standing(pct, r["total_cnt"])["label"],
            ]
        )

    if fmt.lower() == "xlsx":
        return make_excel_response(
            f"Monthly {month_param}",
            headers,
            data,
            f"avs_monthly_attendance_{month_param}.xlsx",
        )

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    for row in data:
        writer.writerow([safe_csv_cell(v) for v in row])
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=avs_monthly_attendance_{month_param}.csv"},
    )


@app.route("/daily/export")
@admin_required
def export_daily_csv():
    """Download a single day's attendance log as a CSV file."""
    selected_date = parse_iso_date(request.args.get("date"), date.today().isoformat())
    selected_subject = request.args.get("subject", "").strip()

    conn = get_connection()
    try:
        query = """
            SELECT a.date, a.recorded_time, s.roll_number, s.full_name, s.department, a.subject, a.status, a.remarks, a.marked_by
            FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE a.date = ?
        """
        params: list = [selected_date]
        if selected_subject:
            query += " AND a.subject = ?"
            params.append(selected_subject)
        query += " ORDER BY a.subject ASC, s.roll_number ASC"
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Date", "Time", "Register Number", "Student Name", "Department", "Subject", "Status", "Remarks", "Marked By"])
    for r in rows:
        writer.writerow(
            [
                r["date"],
                safe_csv_cell(r["recorded_time"] or ""),
                safe_csv_cell(r["roll_number"]),
                safe_csv_cell(r["full_name"]),
                safe_csv_cell(r["department"]),
                safe_csv_cell(r["subject"]),
                r["status"],
                safe_csv_cell(r["remarks"]),
                safe_csv_cell(r["marked_by"]),
            ]
        )

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=daily_attendance_{selected_date}.csv"},
    )


# Ensure database tables and sample data exist when imported or run.
init_db(seed_demo=True)


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
