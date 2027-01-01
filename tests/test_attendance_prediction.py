from __future__ import annotations

import unittest

from database import attendance_targets, classes_needed_for_target


class AttendancePredictionTests(unittest.TestCase):
    def test_exact_target_needs_no_additional_classes(self):
        self.assertEqual(classes_needed_for_target(3, 0, 1, 75), 0)

    def test_calculates_required_classes_using_present_and_late(self):
        self.assertEqual(classes_needed_for_target(4, 1, 3, 75), 4)

    def test_no_history_needs_one_attended_class_for_each_target(self):
        self.assertEqual(attendance_targets(0, 0, 0), {75: 1, 80: 1, 85: 1})

    def test_rejects_targets_outside_percentage_range(self):
        with self.assertRaises(ValueError):
            classes_needed_for_target(1, 0, 0, 100)


if __name__ == "__main__":
    unittest.main()
