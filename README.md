# Smart Attendance Management System (SmartAttend)

A complete, beginner-friendly **Smart Attendance Management System** built with **Python Flask, HTML, CSS, and SQLite**.

It features a clean, modern, mobile-responsive dashboard, automatic SQLite database creation with realistic sample data, Smart Check-In codes for student self-attendance, percentage calculations, daily sheets, history filters, and CSV exports.

---

## Features

1. **Admin Login** — Secure session-based login with hashed passwords (`werkzeug.security`).
2. **Student Registration** — Self-registration form with validation (roll number, email, department, semester, password confirmation).
3. **Student Login** — Sign in using either your **Roll Number** or **Email**.
4. **Mark Attendance** — Mark `Present`, `Late`, or `Absent` per subject and date with one-click **Mark All** buttons, live status counters, and optional **Smart Self Check-In Codes**.
5. **View Daily Attendance** — Filter any day's sheet by date or subject, print it cleanly, or export it to CSV (Admin).
6. **Calculate Attendance Percentage** — Automatic calculation `((Present + Late) / Total) × 100` with color-coded progress bars (`Good ≥ 75%`, `Warning 60–74%`, `Critical < 60%`) and subject-wise breakdown.
7. **Attendance History** — Searchable, filterable attendance logs by student, subject, status, and date range.
8. **Modern & Responsive Dashboard** — Separate dashboards for Admins (KPI cards, 7-day trend bar chart, low-attendance watchlist, active code banner) and Students (circular SVG progress ring, self check-in card, subject breakdown).
9. **Gmail Attendance Emails** — Send an individual report, email students below 75%, or email the complete report to staff.
10. **Leave Approval** — Students submit dated leave requests; administrators approve or reject them, and students can review request history. A decision automatically emails the student's registered address with their name, register number, leave dates, and status. Approved leave counts appear in percentage reports without changing the existing attendance formula.
11. **Attendance Prediction** — Overall and subject-wise progress show the number of future classes to attend to reach 75%, 80%, and 85%, with low-attendance warnings.
12. **Parent Notifications** — Optional parent/guardian email addresses receive absent and below-75% attendance alerts after an attendance change. Delivery attempts are logged and deduplicated per audited attendance event.
13. **Timetable Management** — Administrators manage department/year/section schedules, staff, subjects, weekdays, periods, and times. Students see their class schedule; the marking sheet suggests the current subject when its class filters are selected.
14. **Attendance Audit** — New attendance entries and saves from deployment onward record previous/new status, remarks, actor, and timestamp. Administrators have a filterable audit page; snapshots remain after student deletion. Past changes cannot be reconstructed retroactively.
15. **CSRF Protection** — State-changing forms require a session-bound token. QR check-in links display a confirmation form before recording attendance.

---

## Project Structure

```text
smart attendence/
├── app.py                   # Flask routes, auth decorators, and business logic
├── database.py              # SQLite schema, connection helper, and demo seed data
├── requirements.txt         # Python dependency (Flask)
├── attendance.db            # Auto-generated SQLite database (created on first run)
├── static/
│   ├── css/
│   │   └── style.css        # Modern responsive CSS3 design system
│   └── js/
│       └── main.js          # Mobile sidebar, live counters, copy code, table filter
└── templates/
    ├── auth_base.html       # Shared layout for landing, login & registration
    ├── base.html            # Shared dashboard layout (sidebar + topbar)
    ├── index.html           # Landing page
    ├── admin_login.html     # Admin login page
    ├── student_login.html   # Student login page
    ├── student_register.html# Student registration page
    ├── admin_dashboard.html # Admin dashboard
    ├── student_dashboard.html# Student dashboard
    ├── students.html        # Admin student directory (add/search/delete)
    ├── mark_attendance.html # Mark attendance & Smart Check-In code manager
    ├── daily_attendance.html# Daily attendance viewer + CSV export
    ├── reports.html         # Attendance percentage report + CSV export
    ├── history.html         # Full filterable attendance history
    ├── leave_requests.html  # Student requests and administrator decisions
    ├── timetable.html       # Timetable administration and student schedule
    ├── attendance_audit.html# Administrator-only attendance edit history
    ├── student_profile.html # Student contact details and parent email
    └── confirm_checkin.html# CSRF-protected QR check-in confirmation
```

---

## Demo Accounts (Auto-Seeded on First Run)

| Role | Login ID | Password |
| :--- | :--- | :--- |
| **Admin** | `admin` | `admin123` |
| **Student** | `CS2026001` (or `aarav.sharma@college.edu`) | `student123` |
| **Student** | `CS2026003` (low attendance demo) | `student123` |

> **Demo Smart Check-In Code (valid on first seed date):** `SMART1`
> Admins can generate new 6-character codes anytime from the Dashboard or **Mark Attendance** page.

---

## How to Run Locally

### 1. Open a terminal inside the project folder
```powershell
cd "c:\Users\THEEPAN RAJ\Desktop\smart attendence"
```

### 2. Create and activate a virtual environment (recommended)

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```
*(If `python` points to the Microsoft Store alias on Windows, use `py -m venv venv` or your installed Python path instead.)*

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Start the Flask server
```bash
python app.py
```

The SQLite database (`attendance.db`) will be created and seeded automatically on first launch. On an existing database, startup applies additive migrations only: existing student and attendance rows are retained; legacy students receive an empty parent email and section `A`. Back up the database before deploying an application update.

### Gmail SMTP setup

1. Copy `.env.example` to `.env`.
2. Set `SMTP_USERNAME` to your Gmail address.
3. Create a Google App Password for that account and set `SMTP_PASSWORD`.
4. Set `SMTP_PORT` to `587`.
5. Keep `.env` private; never commit real credentials.

The application uses `smtp.gmail.com` directly and enables STARTTLS. Parent notifications are sent after an attendance record is created or its status changes, and leave decisions are emailed to the student's registered address. Configure SMTP to enable delivery; failed leave email attempts are logged and reported to the administrator while the decision remains saved. No SMTP password is sent to or rendered in the browser.

### 5. Open in your browser
Visit: **http://127.0.0.1:5000**

---

## Resetting Demo Data

Stop the server, delete `attendance.db`, and run `python app.py` again. A fresh database with the default admin and sample students will be recreated automatically.

---

## Security Notes (Production)

Before deploying beyond your local machine:
- Set a strong random `SECRET_KEY` environment variable (do not keep the local default).
- Change the default `admin` / `admin123` password.
- Run behind a production WSGI server (e.g., Gunicorn or Waitress) with `debug=False`.
