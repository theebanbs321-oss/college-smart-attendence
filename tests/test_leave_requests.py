from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

import database

TEST_DB_DIR = tempfile.mkdtemp(prefix="smart-attendance-leave-tests-")
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "attendance.db")
os.environ.setdefault("ATTENDANCE_DB_PATH", TEST_DB_PATH)
database.DB_PATH = TEST_DB_PATH

import app as attendance_app


class LeaveRequestTests(unittest.TestCase):
    def setUp(self):
        self.db_path_patch = patch.object(database, "DB_PATH", TEST_DB_PATH)
        self.db_path_patch.start()
        attendance_app.app.config.update(TESTING=True)
        database.init_db(seed_demo=False)
        self.conn = database.get_connection()
        self.conn.execute("DELETE FROM students WHERE roll_number = 'LEAVE01'")
        self.conn.execute(
            """
            INSERT INTO students (roll_number, full_name, email, department, semester, password_hash)
            VALUES ('LEAVE01', 'Leave Test Student', 'leave@example.com', 'IT', 'Semester 1', 'unused')
            """
        )
        self.conn.commit()
        self.student_id = self.conn.execute(
            "SELECT id FROM students WHERE roll_number = 'LEAVE01'"
        ).fetchone()["id"]
        self.conn.close()
        self.client = attendance_app.app.test_client()
        self.csrf = "leave-test-csrf"
        with self.client.session_transaction() as session:
            session["role"] = "student"
            session["user_id"] = self.student_id
            session["user_name"] = "Leave Test Student"
            session["roll_number"] = "LEAVE01"
            session["_csrf_token"] = self.csrf

    def tearDown(self):
        self.db_path_patch.stop()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_DB_DIR, ignore_errors=True)

    def test_student_can_submit_and_view_pending_leave(self):
        response = self.client.post(
            "/student/leaves",
            data={
                "csrf_token": self.csrf,
                "leave_type": "Medical",
                "start_date": "2026-12-30",
                "end_date": "2026-12-31",
                "reason": "Medical appointment",
            },
        )
        self.assertEqual(response.status_code, 302)

        page = self.client.get("/leaves")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Medical appointment", page.data)
        self.assertIn(b"Pending", page.data)

    def test_invalid_date_range_is_not_saved(self):
        response = self.client.post(
            "/student/leaves",
            data={
                "csrf_token": self.csrf,
                "leave_type": "Personal",
                "start_date": "2026-12-31",
                "end_date": "2026-12-30",
                "reason": "Personal matter",
            },
        )
        self.assertEqual(response.status_code, 302)
        conn = database.get_connection()
        try:
            count = conn.execute("SELECT COUNT(*) FROM leave_requests").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 0)

    def test_admin_can_decide_pending_request_and_report_counts_it(self):
        conn = database.get_connection()
        try:
            conn.execute(
                """
                INSERT INTO leave_requests (student_id, leave_type, start_date, end_date, reason)
                VALUES (?, 'Medical', '2026-12-30', '2026-12-30', 'Appointment')
                """,
                (self.student_id,),
            )
            conn.commit()
            leave_id = conn.execute("SELECT id FROM leave_requests").fetchone()["id"]
        finally:
            conn.close()

        with self.client.session_transaction() as session:
            session["role"] = "admin"
            session["user_id"] = 1
            session["user_name"] = "Test Admin"
        with patch.object(
            attendance_app,
            "send_gmail_email",
            return_value=(True, "Email sent successfully."),
        ) as send:
            response = self.client.post(
                f"/admin/leaves/{leave_id}/decision",
                data={"csrf_token": self.csrf, "decision": "Approved"},
            )
            self.assertEqual(response.status_code, 302)
            send.assert_called_once()
            to_email, subject, text_body, html_body = send.call_args.args
            self.assertEqual(to_email, "leave@example.com")
            self.assertIn("Approved", subject)
            for content in (text_body, html_body):
                self.assertIn("Leave Test Student", content)
                self.assertIn("LEAVE01", content)
                self.assertIn("2026-12-30", content)
                self.assertIn("Approved", content)

            repeated_response = self.client.post(
                f"/admin/leaves/{leave_id}/decision",
                data={"csrf_token": self.csrf, "decision": "Approved"},
            )
            self.assertEqual(repeated_response.status_code, 302)
            send.assert_called_once()

        page = self.client.get("/reports")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Approved Leave", page.data)
        self.assertIn(b"does not change the existing attendance percentage formula", page.data)
        conn = database.get_connection()
        try:
            row = conn.execute(
                "SELECT status, reviewed_by, reviewed_at FROM leave_requests WHERE id = ?",
                (leave_id,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["status"], "Approved")
        self.assertEqual(row["reviewed_by"], "Test Admin")
        self.assertTrue(row["reviewed_at"])

    def test_rejection_sends_email_with_student_and_leave_details(self):
        conn = database.get_connection()
        try:
            conn.execute(
                """
                INSERT INTO leave_requests (student_id, leave_type, start_date, end_date, reason)
                VALUES (?, 'Personal', '2026-12-30', '2027-01-02', 'Family event')
                """,
                (self.student_id,),
            )
            conn.commit()
            leave_id = conn.execute("SELECT id FROM leave_requests").fetchone()["id"]
        finally:
            conn.close()

        with self.client.session_transaction() as session:
            session["role"] = "admin"
            session["user_id"] = 1
            session["user_name"] = "Test Admin"
        with patch.object(
            attendance_app,
            "send_gmail_email",
            return_value=(True, "Email sent successfully."),
        ) as send:
            response = self.client.post(
                f"/admin/leaves/{leave_id}/decision",
                data={"csrf_token": self.csrf, "decision": "Rejected"},
            )

        self.assertEqual(response.status_code, 302)
        send.assert_called_once()
        to_email, subject, text_body, html_body = send.call_args.args
        self.assertEqual(to_email, "leave@example.com")
        self.assertIn("Rejected", subject)
        for content in (text_body, html_body):
            self.assertIn("Leave Test Student", content)
            self.assertIn("LEAVE01", content)
            self.assertIn("2026-12-30", content)
            self.assertIn("2027-01-02", content)
            self.assertIn("Rejected", content)

        conn = database.get_connection()
        try:
            status = conn.execute(
                "SELECT status FROM leave_requests WHERE id = ?", (leave_id,)
            ).fetchone()["status"]
        finally:
            conn.close()
        self.assertEqual(status, "Rejected")

    def test_leave_decision_remains_saved_and_email_failure_is_reported(self):
        conn = database.get_connection()
        try:
            conn.execute(
                """
                INSERT INTO leave_requests (student_id, leave_type, start_date, end_date, reason)
                VALUES (?, 'Medical', '2026-12-30', '2026-12-30', 'Appointment')
                """,
                (self.student_id,),
            )
            conn.commit()
            leave_id = conn.execute("SELECT id FROM leave_requests").fetchone()["id"]
        finally:
            conn.close()

        with self.client.session_transaction() as session:
            session["role"] = "admin"
            session["user_id"] = 1
            session["user_name"] = "Test Admin"
        with patch.object(
            attendance_app,
            "send_gmail_email",
            return_value=(False, "Gmail SMTP is not configured."),
        ):
            response = self.client.post(
                f"/admin/leaves/{leave_id}/decision",
                data={"csrf_token": self.csrf, "decision": "Approved"},
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"notification email could not be sent", response.data)
        conn = database.get_connection()
        try:
            status = conn.execute(
                "SELECT status FROM leave_requests WHERE id = ?", (leave_id,)
            ).fetchone()["status"]
        finally:
            conn.close()
        self.assertEqual(status, "Approved")

    def test_admin_decision_is_rejected_without_csrf_token(self):
        response = self.client.post(
            "/admin/leaves/1/decision",
            data={"decision": "Approved"},
        )
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
