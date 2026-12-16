import datetime as dt
import json
import unittest
from pathlib import Path

import shortlist as sl

RESUME = json.loads((Path(__file__).parent / "test_data" / "resume.json").read_text(encoding="utf-8"))
HAVE = sl.resume_keywords(RESUME)
TODAY = dt.date(2026, 12, 15)
YEARS = 3.2


def job(description, title="Software Engineer II, Backend", posted="2026-12-14"):
    return {"title": title, "description": description, "posted": posted}


FIT = """About the role
Build payment services at scale.
Requirements
3+ years of experience building backend services in Java
Spring Boot and Microservices
Apache Kafka or other event streaming
MySQL or PostgreSQL, Docker, Kubernetes
Nice to have
Go
"""


class ShortlistTest(unittest.TestCase):
    def test_strong_fit_is_high(self):
        s = sl.shortlist(job(FIT), HAVE, YEARS, TODAY)
        self.assertEqual(s["band"], "High")
        self.assertEqual(s["missing"], [])
        self.assertEqual(s["knockouts"], [])
        self.assertEqual(s["years_asked"], 3)
        self.assertGreaterEqual(s["score"], 90)

    def test_too_many_years_is_knockout(self):
        s = sl.shortlist(job(FIT.replace("3+ years", "8+ years")), HAVE, YEARS, TODAY)
        self.assertEqual(s["band"], "Low")
        self.assertLessEqual(s["score"], 30)
        self.assertIn("asks 8+ years", s["knockouts"][0])

    def test_other_language_without_java_is_knockout(self):
        s = sl.shortlist(job("Requirements\n4+ years of experience writing services in Golang\nKubernetes, gRPC\n"),
                         HAVE, YEARS, TODAY)
        self.assertEqual(s["band"], "Low")
        self.assertIn("built on Go, not Java", s["knockouts"])
        self.assertIn("gRPC", s["missing"])

    def test_preferred_gaps_do_not_count_as_missing(self):
        s = sl.shortlist(job(FIT + "Terraform\nGCP\n"), HAVE, YEARS, TODAY)
        self.assertEqual(s["missing"], [])            # "Nice to have" section
        self.assertLess(s["coverage"], 100)           # but overall coverage drops

    def test_required_gap_lowers_score(self):
        gap = sl.shortlist(job(FIT.replace("Docker, Kubernetes", "Terraform, GCP, Azure")), HAVE, YEARS, TODAY)
        self.assertEqual(gap["missing"], ["Azure", "GCP", "Terraform"])
        self.assertLess(gap["score"], sl.shortlist(job(FIT), HAVE, YEARS, TODAY)["score"])

    def test_title_and_freshness(self):
        senior = sl.shortlist(job(FIT, title="Senior Software Engineer"), HAVE, YEARS, TODAY)
        old = sl.shortlist(job(FIT, posted="2026-11-01"), HAVE, YEARS, TODAY)
        fresh = sl.shortlist(job(FIT), HAVE, YEARS, TODAY)
        self.assertEqual(fresh["score"] - senior["score"], 4)  # 10% x (100 - 60)
        self.assertEqual(fresh["score"] - old["score"], 5)     # 5% x 100

    def test_years_asked_patterns(self):
        self.assertEqual(sl.years_asked("5+ years of hands-on experience in Java"), 5)
        self.assertEqual(sl.years_asked("3-5 yrs experience"), 3)
        self.assertEqual(sl.years_asked("Experience: 4+ years"), 4)
        self.assertEqual(sl.years_asked("2+ years of Kafka experience and 6+ years of experience overall"), 6)
        self.assertIsNone(sl.years_asked("We are 25 years old as a company."))

    def test_age_days(self):
        self.assertEqual(sl.age_days("2026-12-12", TODAY), 3)
        self.assertEqual(sl.age_days("5 hours ago", TODAY), 0)
        self.assertEqual(sl.age_days("a day ago", TODAY), 1)
        self.assertEqual(sl.age_days("3 days ago", TODAY), 3)
        self.assertIsNone(sl.age_days("", TODAY))

    def test_resume_years_skip_internship(self):
        self.assertEqual(sl.years_of_experience(RESUME, TODAY), 3.2)  # Sep 2023 to Dec 2026; the internship is left out

    def test_summary(self):
        line = sl.summary(sl.shortlist(job(FIT.replace("3+ years", "8+ years")), HAVE, YEARS, TODAY))
        self.assertTrue(line.startswith("Low | required skills"))
        self.assertIn("knock-out: asks 8+ years", line)


if __name__ == "__main__":
    unittest.main()
