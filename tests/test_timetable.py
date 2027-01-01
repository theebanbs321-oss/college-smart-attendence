from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

import database

TEST_DB_DIR = tempfile.mkdtemp(prefix="smart-attendance-timetable-tests-")
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "attendance.db")
os.environ.setdefault("ATTENDANCE_DB_PATH", TEST_DB_PATH)
database.DB_PATH = TEST_DB_PATH

import app as attendance_app


class TimetableTests(unittest.TestCase):
    def setUp(self):
        self.db_path_patch = patch.object(database, "DB_PATH", TEST_DB_PATH)
        self.db_path_patch.start()
        attendance_app.app.config.update(TESTING=True)
        database.init_db(seed_demo=False)
        conn = database.get_connection()
        conn.execute("DELETE FROM timetable_entries")
        conn.execute("DELETE FROM students WHERE roll_number = 'SCHEDULE01'")
        conn.execute(
            """
            INSERT INTO students (roll_number, full_name, email, department, semester, password_hash)
            VALUES ('SCHEDULE01', 'Schedule Student', 'schedule@example.com', 'IT', 'Semester 1', 'unused')
            """
        )
        conn.commit()
        self.student_id = conn.execute(
            "SELECT id FROM students WHERE roll_number = 'SCHEDULE01'"
        ).fetchone()["id"]
        conn.close()
        self.client = attendance_app.app.test_client()
        self.csrf = "timetable-test-csrf"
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

    def timetable_form(self):
        return {
            "csrf_token": self.csrf,
            "department_code": "IT",
            "year_of_study": "1st",
            "section": "A",
            "subject": "General",
            "staff_name": "Test Faculty",
            "day_of_week": date.today().strftime("%A"),
            "period": "1",
            "start_time": "00:00",
            "end_time": "23:59",
        }

    def test_create_rejects_duplicate_class_period_and_marks_subject_suggestion(self):
        data = self.timetable_form()
        self.assertEqual(self.client.post("/admin/timetable", data=data).status_code, 302)
        self.assertEqual(self.client.post("/admin/timetable", data=data).status_code, 302)

        conn = database.get_connection()
        try:
            count = conn.execute("SELECT COUNT(*) FROM timetable_entries").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)

        response = self.client.get(
            f"/admin/mark?date={date.today().isoformat()}&department=IT&year=1st&section=A"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Suggested from today's timetable", response.data)
        self.assertIn(b"General", response.data)

    def test_student_sees_only_their_class_schedule(self):
        data = self.timetable_form()
        self.client.post("/admin/timetable", data=data)
        with self.client.session_transaction() as session:
            session["role"] = "student"
            session["user_id"] = self.student_id
            session["user_name"] = "Schedule Student"
            session["roll_number"] = "SCHEDULE01"

        response = self.client.get("/timetable")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Test Faculty", response.data)
        self.assertIn(b"General", response.data)

    def test_student_cannot_create_timetable_entries(self):
        with self.client.session_transaction() as session:
            session["role"] = "student"
            session["user_id"] = self.student_id
        response = self.client.post("/admin/timetable", data=self.timetable_form())
        self.assertEqual(response.status_code, 302)


if __name__ == "__main__":
    unittest.main()
