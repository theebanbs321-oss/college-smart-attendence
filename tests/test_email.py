"""Mocked Gmail SMTP integration tests; no real network or email is used."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from unittest.mock import patch


TEST_DB_DIR = tempfile.mkdtemp(prefix="smart-attendance-tests-")
os.environ["ATTENDANCE_DB_PATH"] = os.path.join(TEST_DB_DIR, "attendance.db")

import app as attendance_app


def student_row(
    student_id: int,
    email: str,
    percentage: float,
    *,
    roll_number: str = "TEST001",
    full_name: str = "Test Student",
) -> dict:
    return {
        "id": student_id,
        "roll_number": roll_number,
        "full_name": full_name,
        "email": email,
        "college_name": "Test College",
        "department": "IT",
        "department_code": "IT",
        "year_of_study": "1st",
        "semester": "Semester 1",
        "phone_number": "",
        "present": 3,
        "late": 1,
        "absent": 2,
        "total": 6,
        "percentage": percentage,
        "standing": {"label": "Good Standing" if percentage >= 75 else "Warning", "class": "present"},
    }


class FakeSMTP:
    """Minimal SMTP double that records operations without network access."""

    instances = []

    def __init__(self, host: str, port: int, timeout: int):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.calls = []
        self.message = None
        self.__class__.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self):
        self.calls.append("starttls")

    def login(self, username: str, password: str):
        self.calls.append(("login", username, password))

    def send_message(self, message):
        self.message = message
        self.calls.append("send_message")


class GmailSMTPIntegrationTests(unittest.TestCase):
    def setUp(self):
        attendance_app.app.config.update(TESTING=True)
        self.client = attendance_app.app.test_client()
        with self.client.session_transaction() as session:
            session["role"] = "admin"
            session["user_id"] = 1
            session["user_name"] = "Test Admin"
            session["roll_number"] = "ADMIN"
            session["_csrf_token"] = "test-csrf-token"
            session["_fresh"] = True
        FakeSMTP.instances.clear()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_DB_DIR, ignore_errors=True)

    def test_smtp_helper_uses_starttls_login_and_send_message(self):
        with patch.dict(
            os.environ,
            {
                "SMTP_USERNAME": "sender@example.com",
                "SMTP_PASSWORD": "test-app-password",
                "SMTP_PORT": "587",
            },
            clear=True,
        ), patch.object(attendance_app.smtplib, "SMTP", FakeSMTP):
            sent, message = attendance_app.send_gmail_email(
                "student@example.com",
                "Test Subject",
                "Plain text",
                "<p>HTML</p>",
            )

        self.assertTrue(sent)
        self.assertEqual(message, "Email sent successfully.")
        smtp = FakeSMTP.instances[0]
        self.assertEqual(smtp.host, "smtp.gmail.com")
        self.assertEqual(smtp.port, 587)
        self.assertEqual(smtp.calls[0], "ehlo")
        self.assertEqual(smtp.calls[1], "starttls")
        self.assertEqual(smtp.calls[2], "ehlo")
        self.assertEqual(smtp.calls[3], ("login", "sender@example.com", "test-app-password"))
        self.assertEqual(smtp.calls[4], "send_message")
        self.assertEqual(smtp.message["To"], "student@example.com")
        self.assertEqual(smtp.message["Subject"], "Test Subject")

    def test_missing_credentials_do_not_create_smtp_connection(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(attendance_app.smtplib, "SMTP") as smtp:
            sent, message = attendance_app.send_gmail_email(
                "student@example.com",
                "Test",
                "Text",
                "<p>HTML</p>",
            )

        self.assertFalse(sent)
        self.assertIn("not configured", message)
        smtp.assert_not_called()

    def test_invalid_recipient_does_not_create_smtp_connection(self):
        with patch.dict(
            os.environ,
            {
                "SMTP_USERNAME": "sender@example.com",
                "SMTP_PASSWORD": "test-app-password",
            },
            clear=True,
        ), patch.object(attendance_app.smtplib, "SMTP") as smtp:
            sent, message = attendance_app.send_gmail_email(
                "not-an-email",
                "Test",
                "Text",
                "<p>HTML</p>",
            )

        self.assertFalse(sent)
        self.assertIn("invalid", message)
        smtp.assert_not_called()

    def test_individual_student_report_route_sends_to_student_email(self):
        student = student_row(12, "student@example.com", 80.0)
        with patch.object(attendance_app, "get_all_students_report", return_value=[student]), patch.object(
            attendance_app, "send_gmail_email", return_value=(True, "Email sent successfully.")
        ) as send:
            response = self.client.post(
                "/admin/reports/email/student/12",
                data={"csrf_token": "test-csrf-token"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/reports")
        send.assert_called_once()
        to_email, subject, text_body, html_body = send.call_args.args
        self.assertEqual(to_email, "student@example.com")
        self.assertIn("Attendance Report", subject)
        self.assertIn("80.0%", text_body)
        self.assertIn("80.0%", html_body)

    def test_individual_route_rejects_invalid_student_email(self):
        student = student_row(12, "invalid-email", 80.0)
        with patch.object(attendance_app, "get_all_students_report", return_value=[student]), patch.object(
            attendance_app, "send_gmail_email"
        ) as send:
            response = self.client.post(
                "/admin/reports/email/student/12",
                data={"csrf_token": "test-csrf-token"},
            )

        self.assertEqual(response.status_code, 302)
        send.assert_not_called()

    def test_warning_route_sends_only_to_valid_students_below_75(self):
        rows = [
            student_row(1, "low@example.com", 74.0, roll_number="LOW01"),
            student_row(2, "invalid-email", 60.0, roll_number="BAD02"),
            student_row(3, "exact@example.com", 75.0, roll_number="EXACT03"),
            student_row(4, "high@example.com", 90.0, roll_number="HIGH04"),
        ]
        with patch.object(attendance_app, "get_all_students_report", return_value=rows), patch.object(
            attendance_app, "send_gmail_email", return_value=(True, "Email sent successfully.")
        ) as send:
            response = self.client.post(
                "/admin/reports/email/warnings",
                data={"csrf_token": "test-csrf-token"},
            )

        self.assertEqual(response.status_code, 302)
        send.assert_called_once()
        to_email, subject, text_body, html_body = send.call_args.args
        self.assertEqual(to_email, "low@example.com")
        self.assertIn("Below 75%", subject)
        self.assertIn("74.0%", text_body)
        self.assertIn("74.0%", html_body)

    def test_staff_report_route_sends_complete_report_to_staff(self):
        rows = [
            student_row(1, "one@example.com", 80.0, roll_number="ONE01"),
            student_row(2, "two@example.com", 70.0, roll_number="TWO02"),
        ]
        with patch.dict(
            os.environ,
            {"SMTP_USERNAME": "staff@example.com", "SMTP_PASSWORD": "test-app-password", "SMTP_PORT": "587"},
            clear=True,
        ), patch.object(
            attendance_app, "get_all_students_report", return_value=rows
        ), patch.object(
            attendance_app, "send_gmail_email", return_value=(True, "Email sent successfully.")
        ) as send:
            response = self.client.post(
                "/admin/reports/email/staff",
                data={"csrf_token": "test-csrf-token"},
            )

        self.assertEqual(response.status_code, 302)
        send.assert_called_once()
        to_email, subject, text_body, html_body = send.call_args.args
        self.assertEqual(to_email, "staff@example.com")
        self.assertIn("Complete Attendance Report", subject)
        self.assertIn("ONE01", text_body)
        self.assertIn("TWO02", text_body)
        self.assertIn("ONE01", html_body)
        self.assertIn("TWO02", html_body)

    def test_staff_route_rejects_missing_or_invalid_smtp_username(self):
        for smtp_username in ("", "invalid-email"):
            with self.subTest(smtp_username=smtp_username), patch.dict(
                os.environ,
                {"SMTP_USERNAME": smtp_username, "SMTP_PASSWORD": "test-app-password", "SMTP_PORT": "587"},
                clear=True,
            ), patch.object(attendance_app, "send_gmail_email") as send:
                response = self.client.post(
                    "/admin/reports/email/staff",
                    data={"csrf_token": "test-csrf-token"},
                )

            self.assertEqual(response.status_code, 302)
            send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
