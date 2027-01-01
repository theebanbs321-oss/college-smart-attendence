from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

import database

TEST_DB_DIR = tempfile.mkdtemp(prefix="smart-attendance-audit-tests-")
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "attendance.db")
os.environ.setdefault("ATTENDANCE_DB_PATH", TEST_DB_PATH)
database.DB_PATH = TEST_DB_PATH

import app as attendance_app


class AttendanceAuditTests(unittest.TestCase):
    def setUp(self):
        self.db_path_patch = patch.object(database, "DB_PATH", TEST_DB_PATH)
        self.db_path_patch.start()
        attendance_app.app.config.update(TESTING=True)
        database.init_db(seed_demo=False)
        conn = database.get_connection()
        conn.execute("DELETE FROM attendance_audit")
        conn.execute("DELETE FROM parent_notification_log")
        conn.execute("DELETE FROM leave_requests")
        conn.execute("DELETE FROM attendance")
        conn.execute("DELETE FROM timetable_entries")
        conn.execute("DELETE FROM checkin_sessions")
        conn.execute("DELETE FROM students")
        conn.execute(
            """
            INSERT INTO students (roll_number, full_name, email, department, semester, password_hash)
            VALUES ('AUDIT01', 'Audit Test Student', 'audit@example.com', 'IT', 'Semester 1', 'unused')
            """
        )
        conn.commit()
        self.student_id = conn.execute(
            "SELECT id FROM students WHERE roll_number = 'AUDIT01'"
        ).fetchone()["id"]
        conn.close()
        self.client = attendance_app.app.test_client()
        self.csrf = "audit-test-csrf"
        with self.client.session_transaction() as session:
            session["role"] = "admin"
            session["user_id"] = 4
            session["user_name"] = "Audit Admin"
            session["_csrf_token"] = self.csrf

    def tearDown(self):
        self.db_path_patch.stop()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_DB_DIR, ignore_errors=True)

    def mark(self, status: str, remarks: str):
        return self.client.post(
            "/admin/mark",
            data={
                "csrf_token": self.csrf,
                "date": "2026-12-29",
                "subject": "General",
                "student_id": str(self.student_id),
                f"status_{self.student_id}": status,
                f"remarks_{self.student_id}": remarks,
            },
        )

    def test_creation_and_edits_record_old_new_values_and_actor(self):
        self.assertEqual(self.mark("Present", "Initial entry").status_code, 302)
        self.assertEqual(self.mark("Absent", "Updated reason").status_code, 302)

        conn = database.get_connection()
        try:
            records = conn.execute(
                "SELECT * FROM attendance_audit ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(records), 2)
        self.assertIsNone(records[0]["previous_status"])
        self.assertEqual(records[0]["updated_status"], "Present")
        self.assertEqual(records[1]["previous_status"], "Present")
        self.assertEqual(records[1]["updated_status"], "Absent")
        self.assertEqual(records[1]["previous_remarks"], "Initial entry")
        self.assertEqual(records[1]["updated_remarks"], "Updated reason")
        self.assertEqual(records[1]["actor_name"], "Audit Admin")
        self.assertEqual(records[1]["actor_role"], "admin")

    def test_admin_only_audit_page_and_student_cannot_mark_admin_sheet(self):
        self.assertEqual(self.mark("Present", "").status_code, 302)
        page = self.client.get("/admin/attendance-audit")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Audit Test Student", page.data)

        with self.client.session_transaction() as session:
            session["role"] = "student"
            session["user_id"] = self.student_id
            session["user_name"] = "Audit Test Student"
        self.assertEqual(self.client.get("/admin/attendance-audit").status_code, 302)
        self.assertEqual(self.mark("Absent", "forbidden").status_code, 302)

        conn = database.get_connection()
        try:
            record_count = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
            audit_count = conn.execute("SELECT COUNT(*) FROM attendance_audit").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(record_count, 1)
        self.assertEqual(audit_count, 1)

    def test_student_checkin_is_audited_and_snapshot_survives_account_deletion(self):
        today = date.today().isoformat()
        conn = database.get_connection()
        conn.execute(
            """
            INSERT INTO checkin_sessions (code, subject, date, is_active, created_by)
            VALUES ('AUDITC', 'General', ?, 1, 'Test Admin')
            """,
            (today,),
        )
        conn.commit()
        conn.close()

        with self.client.session_transaction() as session:
            session["role"] = "student"
            session["user_id"] = self.student_id
            session["user_name"] = "Audit Test Student"
            session["roll_number"] = "AUDIT01"
        response = self.client.post(
            "/student/checkin",
            data={"csrf_token": self.csrf, "code": "AUDITC"},
        )
        self.assertEqual(response.status_code, 302)

        conn = database.get_connection()
        try:
            conn.execute("DELETE FROM students WHERE id = ?", (self.student_id,))
            conn.commit()
            record = conn.execute("SELECT * FROM attendance_audit").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(record)
        self.assertIsNone(record["previous_status"])
        self.assertEqual(record["updated_status"], "Present")
        self.assertEqual(record["actor_role"], "student")
        self.assertEqual(record["student_roll_number"], "AUDIT01")

    def test_qr_get_requires_csrf_protected_confirmation_before_marking(self):
        today = date.today().isoformat()
        conn = database.get_connection()
        conn.execute(
            """
            INSERT INTO checkin_sessions (code, subject, date, is_active, created_by)
            VALUES ('AUDITC', 'General', ?, 1, 'Test Admin')
            """,
            (today,),
        )
        conn.commit()
        conn.close()
        with self.client.session_transaction() as session:
            session["role"] = "student"
            session["user_id"] = self.student_id
            session["user_name"] = "Audit Test Student"

        page = self.client.get("/checkin/AUDITC")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Confirm Check-In", page.data)
        conn = database.get_connection()
        try:
            count = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 0)

        response = self.client.post(
            "/student/checkin",
            data={"csrf_token": self.csrf, "code": "AUDITC"},
        )
        self.assertEqual(response.status_code, 302)
        conn = database.get_connection()
        try:
            count = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
            audit_count = conn.execute("SELECT COUNT(*) FROM attendance_audit").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)
        self.assertEqual(audit_count, 1)


if __name__ == "__main__":
    unittest.main()
