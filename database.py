"""
database.py — SQLite database helper for the Smart Attendance Management System.

Responsibilities:
- Manage SQLite connections with foreign keys enabled and dict-like rows.
- Create tables (admins, students, attendance, checkin_sessions).
- Seed default admin, sample students, and realistic demo attendance records
  so the dashboard looks populated on first run.
- Provide clean helper functions for attendance statistics and percentage math.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import date, timedelta
from typing import Any

from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("ATTENDANCE_DB_PATH", os.path.join(BASE_DIR, "attendance.db"))

COLLEGE_NAME = "AVS Engineering College, Salem"
COLLEGE_SHORT_NAME = "AVS Engineering College"

SUBJECTS = [
    "General",
    "Data Structures",
    "Database Systems",
    "Web Development",
    "Computer Networks",
]

DEPARTMENTS = [
    "IT",
    "CSE",
    "ECE",
    "EEE",
    "MECH",
    "CIVIL",
]

YEARS_OF_STUDY = ["1st", "2nd", "3rd", "4th"]

SEMESTERS = [f"Semester {i}" for i in range(1, 9)]

# Maps legacy or long-form department names to standard AVS codes
# so existing records remain intact and filter seamlessly.
DEPARTMENT_ALIASES = {
    "IT": ("IT", "Information Technology", "B.Tech IT", "B.TECH IT"),
    "CSE": ("CSE", "Computer Science", "Computer Science and Engineering", "B.E CSE", "CS"),
    "ECE": ("ECE", "Electronics & Comm.", "Electronics and Communication", "B.E ECE"),
    "EEE": ("EEE", "Electrical & Electronics", "Electrical and Electronics", "B.E EEE"),
    "MECH": ("MECH", "Mechanical Engg.", "Mechanical Engineering", "Mechanical", "B.E MECH"),
    "CIVIL": ("CIVIL", "Civil Engg.", "Civil Engineering", "Civil", "B.E CIVIL"),
}


def normalize_department(raw: str) -> str:
    """Normalize a department string to an AVS short code when recognized."""
    value = (raw or "").strip()
    if not value:
        return ""
    upper = value.upper()
    if upper in DEPARTMENTS:
        return upper
    lower = value.lower()
    for code, aliases in DEPARTMENT_ALIASES.items():
        if any(lower == alias.lower() for alias in aliases):
            return code
    return value


def normalize_year(raw: str) -> str:
    """Normalize year of study input (e.g. '1', '1st Year', 'II') to '1st'..'4th'."""
    value = (raw or "").strip().lower().replace("year", "").strip()
    mapping = {
        "1": "1st",
        "1st": "1st",
        "first": "1st",
        "i": "1st",
        "2": "2nd",
        "2nd": "2nd",
        "second": "2nd",
        "ii": "2nd",
        "3": "3rd",
        "3rd": "3rd",
        "third": "3rd",
        "iii": "3rd",
        "4": "4th",
        "4th": "4th",
        "fourth": "4th",
        "iv": "4th",
    }
    return mapping.get(value, "1st")


def normalize_semester(raw: str) -> str:
    """Normalize semester input (e.g. '4', 'Sem 4', 'Semester 4') to 'Semester 4'."""
    value = (raw or "").strip()
    if value in SEMESTERS:
        return value
    digits = "".join(ch for ch in value if ch.isdigit())
    if digits and 1 <= int(digits) <= 8:
        return f"Semester {int(digits)}"
    return "Semester 1"


def get_connection() -> sqlite3.Connection:
    """Open a SQLite connection configured with Row factory and foreign keys."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def calculate_percentage(present: int, late: int, absent: int) -> float:
    """
    Calculate attendance percentage.
    Formula: ((Present + Late) / Total) * 100
    Returns 0.0 when no sessions have been recorded yet.
    """
    total = present + late + absent
    if total == 0:
        return 0.0
    return round(((present + late) / total) * 100, 1)


def get_standing(percentage: float, total: int) -> dict[str, str]:
    """Return status label and CSS badge class based on attendance percentage."""
    if total == 0:
        return {"label": "No Data", "class": "neutral"}
    if percentage >= 75.0:
        return {"label": "Good", "class": "present"}
    if percentage >= 60.0:
        return {"label": "Warning", "class": "late"}
    return {"label": "Critical", "class": "absent"}


def classes_needed_for_target(present: int, late: int, absent: int, target: int) -> int:
    """Return attended future classes needed to reach an integer percentage target."""
    if not 0 < target < 100:
        raise ValueError("Attendance target must be between 1 and 99.")

    total = present + late + absent
    if total == 0:
        return 1

    attended = present + late
    deficit = target * total - 100 * attended
    if deficit <= 0:
        return 0
    divisor = 100 - target
    return (deficit + divisor - 1) // divisor


def attendance_targets(present: int, late: int, absent: int) -> dict[int, int]:
    """Return future-attendance counts required for the 75%, 80%, and 85% targets."""
    return {
        target: classes_needed_for_target(present, late, absent, target)
        for target in (75, 80, 85)
    }


def init_db(seed_demo: bool = True) -> None:
    """Create tables if they do not exist and optionally seed sample data."""
    conn = get_connection()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                roll_number TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                college_name TEXT NOT NULL DEFAULT 'AVS Engineering College, Salem',
                department TEXT NOT NULL,
                year_of_study TEXT NOT NULL DEFAULT '1st',
                semester TEXT NOT NULL,
                phone_number TEXT NOT NULL DEFAULT '',
                parent_email TEXT NOT NULL DEFAULT '',
                section TEXT NOT NULL DEFAULT 'A',
                password_hash TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                subject TEXT NOT NULL DEFAULT 'General',
                status TEXT NOT NULL CHECK(status IN ('Present', 'Absent', 'Late')),
                remarks TEXT DEFAULT '',
                marked_by TEXT DEFAULT 'Admin',
                recorded_time TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                updated_at TEXT DEFAULT (datetime('now', 'localtime')),
                UNIQUE(student_id, date, subject),
                FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS checkin_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                subject TEXT NOT NULL,
                date TEXT NOT NULL,
                department_code TEXT DEFAULT '',
                class_name TEXT DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_by TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS departments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS classes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                department_code TEXT NOT NULL,
                year_of_study TEXT NOT NULL DEFAULT '1st',
                semester TEXT NOT NULL DEFAULT 'Semester 1',
                section TEXT DEFAULT 'A',
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS subjects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT DEFAULT '',
                name TEXT UNIQUE NOT NULL,
                department_code TEXT DEFAULT '',
                semester TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS leave_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                leave_type TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending'
                    CHECK(status IN ('Pending', 'Approved', 'Rejected')),
                submitted_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                reviewed_by TEXT DEFAULT '',
                reviewed_at TEXT DEFAULT '',
                review_notes TEXT DEFAULT '',
                FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS parent_notification_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_key TEXT NOT NULL,
                attendance_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                notification_type TEXT NOT NULL
                    CHECK(notification_type IN ('Absent', 'Low Attendance')),
                recipient_email TEXT NOT NULL,
                delivery_status TEXT NOT NULL DEFAULT 'Pending'
                    CHECK(delivery_status IN ('Pending', 'Sent', 'Failed')),
                result_message TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                sent_at TEXT DEFAULT '',
                UNIQUE(event_key, notification_type),
                FOREIGN KEY (attendance_id) REFERENCES attendance(id) ON DELETE CASCADE,
                FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS timetable_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                department_code TEXT NOT NULL,
                year_of_study TEXT NOT NULL,
                section TEXT NOT NULL,
                subject TEXT NOT NULL,
                staff_name TEXT NOT NULL,
                day_of_week TEXT NOT NULL
                    CHECK(day_of_week IN ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')),
                period INTEGER NOT NULL CHECK(period BETWEEN 1 AND 20),
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                UNIQUE(department_code, year_of_study, section, day_of_week, period)
            );

            CREATE TABLE IF NOT EXISTS attendance_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                attendance_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                student_roll_number TEXT NOT NULL,
                student_name TEXT NOT NULL,
                attendance_date TEXT NOT NULL,
                subject TEXT NOT NULL,
                previous_status TEXT
                    CHECK(previous_status IS NULL OR previous_status IN ('Present', 'Absent', 'Late')),
                updated_status TEXT NOT NULL
                    CHECK(updated_status IN ('Present', 'Absent', 'Late')),
                previous_remarks TEXT NOT NULL DEFAULT '',
                updated_remarks TEXT NOT NULL DEFAULT '',
                actor_id INTEGER,
                actor_name TEXT NOT NULL,
                actor_role TEXT NOT NULL CHECK(actor_role IN ('admin', 'student')),
                changed_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
            );

            CREATE INDEX IF NOT EXISTS idx_attendance_date ON attendance(date);
            CREATE INDEX IF NOT EXISTS idx_attendance_student ON attendance(student_id);
            CREATE INDEX IF NOT EXISTS idx_attendance_subject ON attendance(subject);
            CREATE INDEX IF NOT EXISTS idx_leave_student_dates
                ON leave_requests(student_id, start_date, end_date);
            CREATE INDEX IF NOT EXISTS idx_leave_status
                ON leave_requests(status, submitted_at);
            CREATE INDEX IF NOT EXISTS idx_attendance_audit_student_date
                ON attendance_audit(student_id, attendance_date);
            CREATE INDEX IF NOT EXISTS idx_attendance_audit_changed_at
                ON attendance_audit(changed_at);
            """
        )
        conn.commit()

        # Non-destructive migrations: add new columns to existing databases
        # without deleting or modifying any existing student or attendance records.
        student_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(students)").fetchall()
        }
        migrations = [
            (
                "college_name",
                "ALTER TABLE students ADD COLUMN college_name TEXT NOT NULL DEFAULT 'AVS Engineering College, Salem'",
            ),
            (
                "year_of_study",
                "ALTER TABLE students ADD COLUMN year_of_study TEXT NOT NULL DEFAULT '1st'",
            ),
            (
                "phone_number",
                "ALTER TABLE students ADD COLUMN phone_number TEXT NOT NULL DEFAULT ''",
            ),
            (
                "parent_email",
                "ALTER TABLE students ADD COLUMN parent_email TEXT NOT NULL DEFAULT ''",
            ),
            ("section", "ALTER TABLE students ADD COLUMN section TEXT NOT NULL DEFAULT 'A'"),
        ]
        migrated = False
        for col_name, ddl in migrations:
            if col_name not in student_columns:
                conn.execute(ddl)
                migrated = True
        if migrated:
            conn.commit()

        # Non-destructive migrations for attendance timestamps & QR session metadata.
        attendance_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(attendance)").fetchall()
        }
        if "recorded_time" not in attendance_columns:
            conn.execute("ALTER TABLE attendance ADD COLUMN recorded_time TEXT DEFAULT ''")
            conn.commit()

        session_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(checkin_sessions)").fetchall()
        }
        session_migrated = False
        for col_name, ddl in (
            ("department_code", "ALTER TABLE checkin_sessions ADD COLUMN department_code TEXT DEFAULT ''"),
            ("class_name", "ALTER TABLE checkin_sessions ADD COLUMN class_name TEXT DEFAULT ''"),
        ):
            if col_name not in session_columns:
                conn.execute(ddl)
                session_migrated = True
        if session_migrated:
            conn.commit()

        # Seed default AVS Engineering College departments only when table is empty.
        if conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0] == 0:
            default_departments = [
                ("IT", "Information Technology"),
                ("CSE", "Computer Science and Engineering"),
                ("ECE", "Electronics and Communication Engineering"),
                ("EEE", "Electrical and Electronics Engineering"),
                ("MECH", "Mechanical Engineering"),
                ("CIVIL", "Civil Engineering"),
            ]
            conn.executemany(
                "INSERT OR IGNORE INTO departments (code, name) VALUES (?, ?)",
                default_departments,
            )
            conn.commit()

        # Seed starter subjects only when table is empty.
        if conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0] == 0:
            default_subjects = [
                ("GEN101", "General", "", ""),
                ("CS3301", "Data Structures", "CSE", "Semester 3"),
                ("CS3492", "Database Systems", "IT", "Semester 4"),
                ("IT3501", "Web Development", "IT", "Semester 5"),
                ("CS3591", "Computer Networks", "CSE", "Semester 5"),
            ]
            conn.executemany(
                "INSERT OR IGNORE INTO subjects (code, name, department_code, semester) VALUES (?, ?, ?, ?)",
                default_subjects,
            )
            conn.commit()

        # Seed starter classes only when table is empty.
        if conn.execute("SELECT COUNT(*) FROM classes").fetchone()[0] == 0:
            default_classes = [
                ("IT - 2nd Year A", "IT", "2nd", "Semester 3", "A"),
                ("CSE - 2nd Year A", "CSE", "2nd", "Semester 3", "A"),
                ("ECE - 3rd Year A", "ECE", "3rd", "Semester 5", "A"),
            ]
            conn.executemany(
                "INSERT OR IGNORE INTO classes (name, department_code, year_of_study, semester, section) VALUES (?, ?, ?, ?, ?)",
                default_classes,
            )
            conn.commit()

        # Always ensure a default admin account exists so users can log in immediately.
        admin_count = conn.execute("SELECT COUNT(*) FROM admins").fetchone()[0]
        if admin_count == 0:
            conn.execute(
                """
                INSERT INTO admins (username, full_name, email, password_hash)
                VALUES (?, ?, ?, ?)
                """,
                (
                    "admin",
                    "System Administrator",
                    "admin@smartattendance.edu",
                    generate_password_hash("admin123"),
                ),
            )
            conn.commit()

        if seed_demo:
            student_count = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
            if student_count == 0:
                _seed_demo_data(conn)
    finally:
        conn.close()


def _seed_demo_data(conn: sqlite3.Connection) -> None:
    """Insert beginner-friendly sample students, attendance logs, and an active session."""
    sample_students = [
        ("CS2026001", "Aarav Sharma", "aarav.sharma@college.edu", "Computer Science", "Semester 4"),
        ("CS2026002", "Priya Patel", "priya.patel@college.edu", "Computer Science", "Semester 4"),
        ("CS2026003", "Rohan Verma", "rohan.verma@college.edu", "Computer Science", "Semester 4"),
        ("IT2026001", "Ananya Nair", "ananya.nair@college.edu", "Information Technology", "Semester 2"),
        ("IT2026002", "Karthik Reddy", "karthik.reddy@college.edu", "Information Technology", "Semester 2"),
        ("EC2026001", "Meera Iyer", "meera.iyer@college.edu", "Electronics & Comm.", "Semester 6"),
        ("EC2026002", "Vikram Singh", "vikram.singh@college.edu", "Electronics & Comm.", "Semester 6"),
        ("ME2026001", "Sneha Das", "sneha.das@college.edu", "Mechanical Engg.", "Semester 4"),
    ]

    default_password_hash = generate_password_hash("student123")
    student_ids: list[tuple[int, str]] = []

    for roll, name, email, dept, sem in sample_students:
        cur = conn.execute(
            """
            INSERT INTO students (roll_number, full_name, email, department, semester, password_hash)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (roll, name, email, dept, sem, default_password_hash),
        )
        student_ids.append((cur.lastrowid, roll))

    # Build the last 10 dates (including today) for rich dashboard charts and history.
    today = date.today()
    days: list[str] = [(today - timedelta(days=offset)).isoformat() for offset in range(9, -1, -1)]
    daily_subjects = [
        "Data Structures",
        "Database Systems",
        "Web Development",
        "Computer Networks",
        "Data Structures",
        "Database Systems",
        "Web Development",
        "Computer Networks",
        "General",
        "Web Development",
    ]

    # Deterministic attendance patterns per student so charts & standing badges look realistic.
    # Index aligns with sample_students above.
    patterns = [
        ["P", "P", "P", "P", "P", "P", "P", "P", "P", "P"],  # Aarav: 100%
        ["P", "P", "L", "P", "P", "P", "P", "P", "A", "P"],  # Priya: 90%
        ["P", "A", "P", "A", "P", "A", "L", "A", "P", "A"],  # Rohan: 50% (Critical)
        ["P", "P", "P", "L", "P", "P", "A", "P", "P", "P"],  # Ananya: 90%
        ["P", "A", "P", "P", "A", "L", "P", "A", "P", "P"],  # Karthik: 70% (Warning)
        ["P", "P", "P", "P", "L", "P", "P", "P", "P", "P"],  # Meera: 100%
        ["A", "P", "A", "P", "A", "P", "A", "P", "P", "L"],  # Vikram: 60% (Warning)
        ["P", "P", "P", "A", "P", "P", "P", "L", "P", "P"],  # Sneha: 90%
    ]

    status_map = {"P": "Present", "A": "Absent", "L": "Late"}
    remarks_map = {
        "Present": "",
        "Absent": "Unexcused absence",
        "Late": "Arrived 15 mins late",
    }

    rows_to_insert: list[tuple[Any, ...]] = []
    for idx, (student_id, _roll) in enumerate(student_ids):
        pattern = patterns[idx]
        for day_idx, day_str in enumerate(days):
            status = status_map[pattern[day_idx]]
            subject = daily_subjects[day_idx]
            rows_to_insert.append(
                (student_id, day_str, subject, status, remarks_map[status], "System Administrator")
            )

    conn.executemany(
        """
        INSERT INTO attendance (student_id, date, subject, status, remarks, marked_by)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        rows_to_insert,
    )

    # Seed one active Smart Check-In code for today so students can test self check-in right away.
    conn.execute(
        """
        INSERT OR IGNORE INTO checkin_sessions (code, subject, date, is_active, created_by)
        VALUES (?, ?, ?, 1, ?)
        """,
        ("SMART1", "General", today.isoformat(), "System Administrator"),
    )

    conn.commit()


def get_student_summary(conn: sqlite3.Connection, student_id: int) -> dict[str, Any]:
    """Compute overall attendance summary (Present, Late, Absent, Total, %) for one student."""
    row = conn.execute(
        """
        SELECT
            SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) AS present_count,
            SUM(CASE WHEN status = 'Late' THEN 1 ELSE 0 END) AS late_count,
            SUM(CASE WHEN status = 'Absent' THEN 1 ELSE 0 END) AS absent_count,
            COUNT(*) AS total_count
        FROM attendance
        WHERE student_id = ?
        """,
        (student_id,),
    ).fetchone()

    present = row["present_count"] or 0
    late = row["late_count"] or 0
    absent = row["absent_count"] or 0
    total = row["total_count"] or 0
    pct = calculate_percentage(present, late, absent)
    standing = get_standing(pct, total)

    return {
        "present": present,
        "late": late,
        "absent": absent,
        "total": total,
        "percentage": pct,
        "standing": standing,
        "classes_needed": attendance_targets(present, late, absent),
    }


def get_all_students_report(
    conn: sqlite3.Connection,
    department: str = "",
    search: str = "",
    year_of_study: str = "",
) -> list[dict[str, Any]]:
    """Return attendance summary rows for all students with optional filters."""
    query = """
        SELECT
            s.id,
            s.roll_number,
            s.full_name,
            s.email,
            s.college_name,
            s.department,
            s.year_of_study,
            s.semester,
            s.phone_number,
            s.parent_email,
            s.section,
            COALESCE(SUM(CASE WHEN a.status = 'Present' THEN 1 ELSE 0 END), 0) AS present_count,
            COALESCE(SUM(CASE WHEN a.status = 'Late' THEN 1 ELSE 0 END), 0) AS late_count,
            COALESCE(SUM(CASE WHEN a.status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent_count,
            COUNT(a.id) AS total_count
        FROM students s
        LEFT JOIN attendance a ON a.student_id = s.id
        WHERE 1 = 1
    """
    params: list[Any] = []

    if department:
        aliases = DEPARTMENT_ALIASES.get(department.upper())
        if aliases:
            placeholders = ", ".join("?" for _ in aliases)
            query += f" AND s.department IN ({placeholders})"
            params.extend(aliases)
        else:
            query += " AND s.department = ?"
            params.append(department)

    if year_of_study:
        query += " AND s.year_of_study = ?"
        params.append(year_of_study)

    if search:
        like = f"%{search}%"
        query += " AND (s.full_name LIKE ? OR s.roll_number LIKE ? OR s.email LIKE ? OR s.phone_number LIKE ?)"
        params.extend([like, like, like, like])

    query += " GROUP BY s.id ORDER BY s.roll_number ASC"

    rows = conn.execute(query, params).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        present = row["present_count"]
        late = row["late_count"]
        absent = row["absent_count"]
        total = row["total_count"]
        pct = calculate_percentage(present, late, absent)
        standing = get_standing(pct, total)
        dept_display = normalize_department(row["department"])
        results.append(
            {
                "id": row["id"],
                "roll_number": row["roll_number"],
                "full_name": row["full_name"],
                "email": row["email"],
                "college_name": row["college_name"],
                "parent_email": row["parent_email"] or "",
                "section": row["section"] or "A",
                "department": row["department"],
                "department_code": dept_display,
                "year_of_study": row["year_of_study"] or "1st",
                "semester": row["semester"],
                "phone_number": row["phone_number"] or "",
                "present": present,
                "late": late,
                "absent": absent,
                "total": total,
                "percentage": pct,
                "standing": standing,
                "classes_needed": attendance_targets(present, late, absent),
            }
        )
    return results


def get_departments(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return all configured departments ordered by code."""
    return conn.execute("SELECT id, code, name, created_at FROM departments ORDER BY code ASC").fetchall()


def get_department_codes(conn: sqlite3.Connection) -> list[str]:
    """Return department short codes from DB (falling back to defaults if empty)."""
    rows = conn.execute("SELECT code FROM departments ORDER BY code ASC").fetchall()
    return [r["code"] for r in rows] if rows else list(DEPARTMENTS)


def get_classes(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return all configured classes ordered by department and name."""
    return conn.execute(
        "SELECT id, name, department_code, year_of_study, semester, section, created_at FROM classes ORDER BY department_code ASC, name ASC"
    ).fetchall()


def get_subjects(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return all configured subjects ordered by name."""
    return conn.execute(
        "SELECT id, code, name, department_code, semester, created_at FROM subjects ORDER BY name ASC"
    ).fetchall()


def get_subject_names(conn: sqlite3.Connection) -> list[str]:
    """Return subject names from DB (falling back to defaults if empty)."""
    rows = conn.execute("SELECT name FROM subjects ORDER BY name ASC").fetchall()
    return [r["name"] for r in rows] if rows else list(SUBJECTS)
