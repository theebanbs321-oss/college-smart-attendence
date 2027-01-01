from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import database

TEST_DB_DIR = tempfile.mkdtemp(prefix="smart-attendance-migration-tests-")
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "attendance.db")


class NonDestructiveMigrationTests(unittest.TestCase):
    def setUp(self):
        self.db_path_patch = patch.object(database, "DB_PATH", TEST_DB_PATH)
        self.db_path_patch.start()
        if os.path.exists(TEST_DB_PATH):
            os.remove(TEST_DB_PATH)
        conn = sqlite3.connect(TEST_DB_PATH)
        conn.executescript(
            """
            CREATE TABLE students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                roll_number TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                college_name TEXT NOT NULL DEFAULT 'Legacy College',
                department TEXT NOT NULL,
                year_of_study TEXT NOT NULL DEFAULT '1st',
                semester TEXT NOT NULL,
                phone_number TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );
            CREATE TABLE attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                subject TEXT NOT NULL DEFAULT 'General',
                status TEXT NOT NULL CHECK(status IN ('Present', 'Absent', 'Late')),
                remarks TEXT DEFAULT '',
                marked_by TEXT DEFAULT 'Admin',
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                updated_at TEXT DEFAULT (datetime('now', 'localtime')),
                UNIQUE(student_id, date, subject),
                FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
            );
            INSERT INTO students (roll_number, full_name, email, department, semester, password_hash)
            VALUES ('LEGACY01', 'Legacy Student', 'legacy@example.com', 'IT', 'Semester 1', 'hashed');
            INSERT INTO attendance (student_id, date, subject, status, remarks)
            VALUES (1, '2026-12-29', 'General', 'Present', 'Original record');
            """
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.db_path_patch.stop()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEST_DB_DIR, ignore_errors=True)

    def test_existing_rows_survive_additive_schema_migration_and_reopen(self):
        database.init_db(seed_demo=False)
        database.init_db(seed_demo=False)
        conn = database.get_connection()
        try:
            student = conn.execute(
                "SELECT roll_number, full_name, parent_email, section FROM students WHERE id = 1"
            ).fetchone()
            attendance = conn.execute(
                "SELECT student_id, date, subject, status, remarks FROM attendance WHERE id = 1"
            ).fetchone()
            new_tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
        finally:
            conn.close()

        self.assertEqual(student["roll_number"], "LEGACY01")
        self.assertEqual(student["full_name"], "Legacy Student")
        self.assertEqual(student["parent_email"], "")
        self.assertEqual(student["section"], "A")
        self.assertEqual(attendance["status"], "Present")
        self.assertEqual(attendance["remarks"], "Original record")
        self.assertTrue(
            {"leave_requests", "parent_notification_log", "timetable_entries", "attendance_audit"}
            .issubset(new_tables)
        )


if __name__ == "__main__":
    unittest.main()
