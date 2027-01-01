from __future__ import annotations

import os
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch

import database
from werkzeug.security import generate_password_hash

TEST_DB_DIR = tempfile.mkdtemp(prefix="smart-attendance-page-tests-")
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "attendance.db")
os.environ.setdefault("ATTENDANCE_DB_PATH", TEST_DB_PATH)
database.DB_PATH = TEST_DB_PATH

import app as attendance_app


class ExistingPageSmokeTests(unittest.TestCase):
    def setUp(self):
        self.db_path_patch = patch.object(database, "DB_PATH", TEST_DB_PATH)
        self.db_path_patch.start()
        attendance_app.app.config.update(TESTING=True)
        database.init_db(seed_demo=False)
        conn = database.get_connection()
        conn.execute("DELETE FROM students WHERE roll_number = 'SMOKE01'")
        conn.execute(
            """
            INSERT INTO students (
                roll_number, full_name, email, department, semester, password_hash
            )
            VALUES ('SMOKE01', 'Smoke Test Student', 'smoke@example.com', 'IT', 'Semester 1', ?)
            """,
            (generate_password_hash("student123"),),
        )
        conn.commit()
        conn.close()
        self.client = attendance_app.app.test_client()

    def tearDown(self):
        self.db_path_patch.stop()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_DB_DIR, ignore_errors=True)

    def csrf_token_from(self, response):
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode("ascii")

    def test_existing_admin_login_and_pages_still_render(self):
        login_page = self.client.get("/admin/login")
        response = self.client.post(
            "/admin/login",
            data={
                "csrf_token": self.csrf_token_from(login_page),
                "username": "admin",
                "password": "admin123",
            },
        )
        self.assertEqual(response.status_code, 302)

        for path in (
            "/admin/dashboard",
            "/admin/mark",
            "/daily",
            "/reports",
            "/history",
            "/admin/students",
            "/leaves",
            "/timetable",
            "/admin/attendance-audit",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_existing_student_login_and_pages_still_render(self):
        login_page = self.client.get("/student/login")
        response = self.client.post(
            "/student/login",
            data={
                "csrf_token": self.csrf_token_from(login_page),
                "identifier": "SMOKE01",
                "password": "student123",
            },
        )
        self.assertEqual(response.status_code, 302)

        for path in (
            "/student/dashboard",
            "/student/profile",
            "/daily",
            "/reports",
            "/history",
            "/leaves",
            "/timetable",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)


if __name__ == "__main__":
    unittest.main()
