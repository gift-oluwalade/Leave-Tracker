from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from apps.leave.dates import add_working_days, count_working_days


class CountWorkingDaysTests(SimpleTestCase):
    def test_single_weekday(self):
        self.assertEqual(count_working_days(date(2026, 12, 3), date(2026, 12, 3)), Decimal(1))

    def test_weekend_only_is_zero(self):
        self.assertEqual(count_working_days(date(2026, 12, 5), date(2026, 12, 6)), Decimal(0))

    def test_full_week_excludes_weekend(self):
        self.assertEqual(count_working_days(date(2026, 11, 30), date(2026, 12, 6)), Decimal(5))

    def test_spanning_weekend(self):  # Thu -> Tue
        self.assertEqual(count_working_days(date(2026, 12, 3), date(2026, 12, 8)), Decimal(4))

    def test_end_before_start_is_zero(self):
        self.assertEqual(count_working_days(date(2026, 12, 8), date(2026, 12, 3)), Decimal(0))

    def test_matches_naive_count_over_many_ranges(self):
        start = date(2026, 1, 1)
        for length in range(0, 60):
            end = date.fromordinal(start.toordinal() + length)
            naive = sum(1 for i in range(length + 1) if date.fromordinal(start.toordinal() + i).weekday() < 5)
            self.assertEqual(count_working_days(start, end), naive, (start, end))


class AddWorkingDaysTests(SimpleTestCase):
    def test_skips_weekend(self):  # Fri + 1 working day = Mon
        self.assertEqual(add_working_days(date(2026, 12, 4), 1), date(2026, 12, 7))

    def test_zero_rolls_weekend_forward(self):
        self.assertEqual(add_working_days(date(2026, 12, 5), 0), date(2026, 12, 7))
