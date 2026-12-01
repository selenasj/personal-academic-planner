import unittest
from planner.intent import _deadline
from planner.core import Problem

class CalendarDates(unittest.TestCase):
    def test_november_and_year_end_deadlines(self):
        for value in ['2026-11-24T17:00', '2026-12-31T23:59']:
            self.assertEqual(_deadline('', {'deadline': value}), value.replace('T', ' '))
    def test_explicit_november_text(self):
        self.assertEqual(_deadline('Due 2026-11-24 17:00', {}), '2026-11-24 17:00')
    def test_past_and_next_year_rejected(self):
        for value in ['2026-01-01T17:00', '2027-01-01T00:00', '2026-11-31T17:00']:
            with self.assertRaises(Problem):
                _deadline('', {'deadline': value})
