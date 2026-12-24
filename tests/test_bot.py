import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_deadlines as b

NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
FAC = {"id": "x", "name": "X", "url": "u", "deadline": r"due:?\s*{DATE}",
       "timezone": "America/New_York", "estimate": ["01-28"]}


class Tests(unittest.TestCase):
    def test_date_styles(self):
        for s, want in {"January 28, 2027": "2027-01-28", "January 28 (Thursday), 2027": "2027-01-28",
                        "17 March 2027": "2027-03-17", "December 16th, 2026": "2026-12-16",
                        "September, 04, 2026": "2026-09-04", "2027-05-14": "2027-05-14"}.items():
            self.assertRegex(s, rf"^{b.DATE}$")
            self.assertEqual(b.parse_date(s).isoformat(), want)

    def test_times(self):
        for s, want in {" - 4:30pm (EST)": "2027-01-28T21:30:00+00:00",
                        " (12:00 UT)": "2027-01-28T12:00:00+00:00",
                        " (12:00 noon, Central European Time)": "2027-01-28T11:00:00+00:00",
                        " at 11:59 pm Mountain Standard Time": "2027-01-29T06:59:00+00:00"}.items():
            self.assertEqual(b.find_deadlines("due: January 28, 2027" + s, FAC, NOW), [want])

    def test_comments_ignored(self):
        self.assertNotIn("due", b.page_text("<p>a</p><!-- due: January 1, 2027 -->"))

    def test_moved_deadline_replaces_old(self):
        st, prob = b.update(FAC, "due: February 4, 2027", {"deadlines": ["2027-01-28"]}, NOW)
        self.assertEqual((st["deadlines"], prob), (["2027-02-04"], []))

    def test_unreadable_page_keeps_known_date(self):
        old = {"deadlines": ["2027-01-28"]}
        st, prob = b.update(FAC, "redesigned", old, NOW)
        self.assertEqual(st, old)
        self.assertTrue(prob)

    def test_vanished_deadline_kept_and_reported(self):
        st, prob = b.update(FAC, "due: January 20, 2026", {"deadlines": ["2027-01-28"]}, NOW)
        self.assertIn("2027-01-28", st["deadlines"])
        self.assertTrue(prob)

    def test_estimate_hidden_near_real_date(self):
        self.assertEqual(b.estimates(FAC, ["2027-01-21"], NOW), [b.date(2028, 1, 28)])
        self.assertEqual(b.estimates(FAC, ["2026-01-28"], NOW), [b.date(2027, 1, 28)])

    def test_ics_lines_are_short(self):
        cfg = {"settings": {"reminder_days": [7]}, "facilities": [dict(FAC, name="é" * 90)]}
        ics = b.make_ics(b.build_events(cfg, {"x": {"deadlines": ["2027-01-28"]}}, NOW), NOW)
        self.assertTrue(all(len(l.encode()) <= 75 for l in ics.split("\r\n")))

    def test_page(self):
        cfg = {"settings": {"reminder_days": [7], "display_timezone": "Europe/Berlin"},
               "facilities": [dict(FAC, name="A<b> & C", url="https://x.org")]}
        st = {"x": {"deadlines": ["2026-01-28", "2027-01-28T21:30:00+00:00"]}}
        page = b.make_page(b.build_events(cfg, st, NOW), NOW, "Europe/Berlin")
        self.assertIn("A&lt;b&gt; &amp; C", page)
        self.assertEqual(page.count("data-due="), 1)      # past date and reminder left out
        self.assertIn("22:30 CET", page)


if __name__ == "__main__":
    unittest.main()
