"""Unit tests for the spoken-date resolver — the edge cases the design review called out."""
from datetime import datetime
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from crm.services.datetime_resolver import resolve_datetime

TZ = "America/New_York"


def _at(y, m, d, hh=10):
    return datetime(y, m, d, hh, 0, tzinfo=ZoneInfo(TZ))


class DateResolverTests(SimpleTestCase):
    def r(self, expr, now):
        return resolve_datetime(expr, tz=TZ, now=now)

    def test_today_tomorrow_day_after(self):
        now = _at(2026, 7, 13)  # Monday
        self.assertEqual(self.r("today", now)["date"], "2026-07-13")
        self.assertEqual(self.r("tomorrow", now)["date"], "2026-07-14")
        self.assertEqual(self.r("day after tomorrow at 2 pm", now)["date"], "2026-07-15")

    def test_next_weekday_when_today_is_that_weekday(self):
        # today is Monday — "next Monday" must be the FOLLOWING week, never today.
        now = _at(2026, 7, 13)  # Monday
        self.assertEqual(self.r("next monday", now)["date"], "2026-07-20")
        # "this Monday" / bare "Monday" on a Monday = today.
        self.assertEqual(self.r("this monday", now)["date"], "2026-07-13")
        self.assertEqual(self.r("monday", now)["date"], "2026-07-13")

    def test_this_vs_next_midweek(self):
        now = _at(2026, 7, 15)  # Wednesday
        self.assertEqual(self.r("friday", now)["date"], "2026-07-17")        # upcoming
        self.assertEqual(self.r("next friday", now)["date"], "2026-07-24")   # following week

    def test_year_boundary(self):
        now = _at(2026, 12, 30)  # Wednesday
        self.assertEqual(self.r("next monday", now)["date"], "2027-01-04")

    def test_in_n_days_weeks(self):
        now = _at(2026, 7, 13)
        self.assertEqual(self.r("in 3 days", now)["date"], "2026-07-16")
        self.assertEqual(self.r("in 2 weeks", now)["date"], "2026-07-27")
        self.assertEqual(self.r("week after next", now)["date"], "2026-07-27")

    def test_dst_spring_forward_week(self):
        # US DST starts Sun 2026-03-08; resolving across it must still give correct dates.
        now = _at(2026, 3, 6)  # Friday before
        self.assertEqual(self.r("monday", now)["date"], "2026-03-09")       # the day after DST change
        self.assertEqual(self.r("next friday", now)["date"], "2026-03-13")  # today is Friday → +7
        self.assertEqual(self.r("in 5 days", now)["date"], "2026-03-11")    # crosses the DST boundary

    def test_time_basis(self):
        now = _at(2026, 7, 13)
        self.assertEqual(self.r("tomorrow at 2 pm", now)["time"], "14:00")
        self.assertEqual(self.r("tomorrow at 2 pm", now)["time_basis"], "explicit")
        # bare "at 2" is ambiguous — must NOT silently pick 2 AM
        self.assertEqual(self.r("tomorrow at 2", now)["time_basis"], "ambiguous")
        self.assertIsNone(self.r("tomorrow at 2", now)["time"])
        # a period word is ambiguous; no time at all is absent
        self.assertEqual(self.r("tomorrow morning", now)["time_basis"], "ambiguous")
        self.assertEqual(self.r("tomorrow", now)["time_basis"], "absent")

    def test_unresolvable_date(self):
        now = _at(2026, 7, 13)
        r = self.r("sometime soonish", now)
        self.assertIsNone(r["date"])
        self.assertIn("ask", r["note"].lower())
