from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

import database

TEST_DB_DIR = tempfile.mkdtemp(prefix="smart-attendance-parent-tests-")
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "attendance.db")
os.environ.setdefault("ATTENDANCE_DB_PATH", TEST_DB_PATH)
database.DB_PATH = TEST_DB_PATH

import app as attendance_app


class ParentNotificationTests(unittest.TestCase):
    def setUp(self):
        self.db_path_patch = patch.object(database, "DB_PATH", TEST_DB_PATH)
        self.db_path_patch.start()
        attendance_app.app.config.update(TESTING=True)
        database.init_db(seed_demo=False)
        conn = database.get_connection()
        conn.execute("DELETE FROM students WHERE roll_number = 'PARENT03'")
        conn.execute("DELETE FROM students WHERE roll_number = 'PARENT02'")
        conn.execute("DELETE FROM students WHERE roll_number = 'PARENT01'")
        conn.execute(
            """
            INSERT INTO students (
                roll_number, full_name, email, department, semester, password_hash, parent_email
            )
            VALUES ('PARENT01', 'Parent Test Student', 'student@example.com', 'IT', 'Semester 1',
                    'unused', 'guardian@example.com')
            """
        )
        conn.commit()
        self.student_id = conn.execute(
            "SELECT id FROM students WHERE roll_number = 'PARENT01'"
        ).fetchone()["id"]
        conn.close()
        self.client = attendance_app.app.test_client()
        self.csrf = "parent-test-csrf"
        with self.client.session_transaction() as session:
            session["role"] = "admin"
            session["user_id"] = 1
            session["user_name"] = "Test Admin"
            session["_csrf_token"] = self.csrf

    def tearDown(self):
        self.db_path_patch.stop()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_DB_DIR, ignore_errors=True)

    def test_absence_and_low_attendance_alerts_send_once_per_saved_change(self):
        sender = patch.object(
            attendance_app,
            "send_gmail_email",
            return_value=(True, "Email sent successfully."),
        )
        with sender as send:
            data = {
                "csrf_token": self.csrf,
                "date": "2026-12-30",
                "subject": "General",
                "student_id": str(self.student_id),
                f"status_{self.student_id}": "Absent",
                f"remarks_{self.student_id}": "",
            }
            response = self.client.post("/admin/mark", data=data)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(send.call_count, 2)

            response = self.client.post("/admin/mark", data=data)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(send.call_count, 2)

        conn = database.get_connection()
        try:
            notifications = conn.execute(
                """
                SELECT notification_type, delivery_status, recipient_email
                FROM parent_notification_log ORDER BY notification_type
                """
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(notifications), 2)
        self.assertEqual({row["notification_type"] for row in notifications}, {"Absent", "Low Attendance"})
        self.assertTrue(all(row["delivery_status"] == "Sent" for row in notifications))
        self.assertTrue(all(row["recipient_email"] == "guardian@example.com" for row in notifications))

    def test_invalid_parent_address_is_not_saved_by_admin(self):
        response = self.client.post(
            "/admin/students",
            data={
                "csrf_token": self.csrf,
                "roll_number": "PARENT02",
                "full_name": "Invalid Parent",
                "email": "student2@example.com",
                "parent_email": "bad-address",
                "department": "IT",
                "year_of_study": "1st",
                "semester": "Semester 1",
                "phone_number": "",
                "college_name": "Test College",
                "password": "student123",
            },
        )
        self.assertEqual(response.status_code, 302)
        conn = database.get_connection()
        try:
            student = conn.execute(
                "SELECT id FROM students WHERE roll_number = 'PARENT02'"
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNone(student)

    def test_admin_can_save_parent_email_and_edit_student_section(self):
        response = self.client.post(
            "/admin/students",
            data={
                "csrf_token": self.csrf,
                "roll_number": "PARENT02",
                "full_name": "Parent Contact Student",
                "email": "student2@example.com",
                "parent_email": "guardian@example.com",
                "department": "IT",
                "year_of_study": "1st",
                "semester": "Semester 1",
                "section": "A",
                "phone_number": "",
                "college_name": "Test College",
                "password": "student123",
            },
        )
        self.assertEqual(response.status_code, 302)
        conn = database.get_connection()
        try:
            student_id = conn.execute(
                "SELECT id FROM students WHERE roll_number = 'PARENT02'"
            ).fetchone()["id"]
        finally:
            conn.close()

        page = self.client.get(f"/admin/students/{student_id}/edit")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"guardian@example.com", page.data)
        response = self.client.post(
            f"/admin/students/{student_id}/edit",
            data={
                "csrf_token": self.csrf,
                "roll_number": "PARENT02",
                "full_name": "Parent Contact Student",
                "email": "student2@example.com",
                "parent_email": "guardian2@example.com",
                "department": "IT",
                "year_of_study": "1st",
                "semester": "Semester 1",
                "section": "B",
                "phone_number": "",
                "college_name": "Test College",
                "password": "",
            },
        )
        self.assertEqual(response.status_code, 302)

        conn = database.get_connection()
        try:
            student = conn.execute(
                "SELECT parent_email, section FROM students WHERE id = ?",
                (student_id,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(student["parent_email"], "guardian2@example.com")
        self.assertEqual(student["section"], "B")

    def test_registration_accepts_optional_parent_email_and_section(self):
        response = self.client.post(
            "/student/register",
            data={
                "csrf_token": self.csrf,
                "roll_number": "PARENT03",
                "full_name": "Registered Student",
                "email": "student3@example.com",
                "parent_email": "guardian3@example.com",
                "phone_number": "",
                "college_name": "Test College",
                "department": "IT",
                "year_of_study": "1st",
                "semester": "Semester 1",
                "section": "C",
                "password": "student123",
                "confirm_password": "student123",
            },
        )
        self.assertEqual(response.status_code, 302)
        conn = database.get_connection()
        try:
            student = conn.execute(
                "SELECT parent_email, section FROM students WHERE roll_number = 'PARENT03'"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(student["parent_email"], "guardian3@example.com")
        self.assertEqual(student["section"], "C")


if __name__ == "__main__":
    unittest.main()
