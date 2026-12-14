import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import radar
from resume import render

PROFILE = json.loads((Path(__file__).parent / "profile.json").read_text(encoding="utf-8"))
RESUME = json.loads((Path(__file__).parent / "resume" / "resume.json").read_text(encoding="utf-8"))


def serp(title, company="Acme", location="Bengaluru, Karnataka, India", posted="5 hours ago", links=()):
    """One jobs_results item in SerpApi's Google Jobs shape."""
    return {"title": title, "company_name": company, "location": location, "via": "LinkedIn",
            "description": "Java and Spring Boot.", "share_link": "https://www.google.com/search?ibp=htl;jobs",
            "detected_extensions": {"posted_at": posted},
            "job_highlights": [{"title": "Qualifications", "items": ["3+ years Java"]}],
            "apply_options": [{"title": t, "link": l} for t, l in links]}


class RadarTest(unittest.TestCase):
    def test_fresh(self):
        for s in ("5 hours ago", "an hour ago", "30 minutes ago", "1 day ago", "a day ago", "2 days ago"):
            self.assertTrue(radar.is_fresh(s), s)
        for s in ("3 days ago", "12 days ago", "30+ days ago", ""):
            self.assertFalse(radar.is_fresh(s), s)

    def test_title_filter(self):
        self.assertTrue(radar.title_ok("Senior Software Engineer - Java", PROFILE))
        self.assertFalse(radar.title_ok("Principal Software Engineer", PROFILE))
        self.assertFalse(radar.title_ok("Software Engineering Manager", PROFILE))
        self.assertTrue(radar.title_ok("Backend Developer, Internal Tools", PROFILE))  # "intern" is a whole word only

    def test_title_years_filter(self):  # max_years is 5: judged by the lower bound the title asks for
        for t in ("Java Backend Engineer | 10+ yrs | Spring Boot", "Java Springboot only Bangalore - 10 to 12 yrs exp.",
                  "Java Developer (6-9 Years)", "Software Engineer 7 years"):
            self.assertFalse(radar.title_ok(t, PROFILE), t)
        for t in ("Java Developer 3-6 years", "Software Engineer (5+ Yrs)", "Java Backend Developer",
                  "Software Engineer II - Java 17"):
            self.assertTrue(radar.title_ok(t, PROFILE), t)

    def test_to_job_prefers_workday_link(self):
        job = radar.to_job(serp("Java Developer", links=[("LinkedIn", "https://linkedin.com/jobs/1"),
                                                         ("Acme Careers", "https://acme.wd5.myworkdayjobs.com/x/job/1")]))
        self.assertTrue(job["workday"])
        self.assertEqual(job["url"], "https://acme.wd5.myworkdayjobs.com/x/job/1")
        self.assertIn("3+ years Java", job["description"])
        self.assertFalse(radar.to_job(serp("Java Developer"))["workday"])  # no apply options: share link

    def test_collect_filters_and_dedupes(self):
        results = [serp("Java Backend Developer"),
                   serp("Java Backend Developer"),                                   # duplicate
                   serp("Software Engineer", company="Old", posted="5 days ago"),    # stale
                   serp("Engineering Manager", company="Mgr"),                       # title excluded
                   serp("Software Engineer", company="US", location="Austin, TX"),   # wrong location
                   serp("Software Engineer", company="Seen"),
                   serp("Software Engineer", company="NoDate", posted="")]                # undated: kept
        seen = {radar.job_key("Seen", "Software Engineer", "Bengaluru, Karnataka, India"): "2026-12-13"}
        with mock.patch.object(radar, "search_jobs", return_value=results):
            jobs, done = radar.collect(PROFILE, seen)
        self.assertEqual([j["company"] for j in jobs], ["Acme", "NoDate"])
        self.assertEqual(len(done), 2)  # manager + wrong location: never sent to Gemini again

    def test_state_not_saved_when_email_fails(self):
        evaluation = {"score": 90, "reasons": ["fit"], "missing_keywords": [], "pitch": "p",
                      "edits": {"summary": RESUME["summary"]}}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(radar, "STATE", Path(tmp)), mock.patch.object(radar, "OUT", Path(tmp)), \
                mock.patch.object(radar, "search_jobs", return_value=[serp("Java Developer")]), \
                mock.patch.object(radar, "evaluate", return_value=evaluation), \
                mock.patch.object(radar, "compile_pdf", return_value=1), \
                mock.patch.object(radar, "send_digest", side_effect=OSError("smtp down")):
            with self.assertRaises(OSError):
                radar.run()
            self.assertFalse((Path(tmp) / "seen.json").exists())  # job is retried next run

    def test_preview_writes_file_sends_nothing(self):
        evaluation = {"score": 90, "reasons": ["fit"], "missing_keywords": ["Go"], "pitch": "p <b>",
                      "edits": {"summary": RESUME["summary"]}}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(radar, "STATE", Path(tmp)), mock.patch.object(radar, "OUT", Path(tmp)), \
                mock.patch.object(radar, "search_jobs", return_value=[serp("Java Developer")]), \
                mock.patch.object(radar, "evaluate", return_value=evaluation), \
                mock.patch.object(radar, "compile_pdf", return_value=1), \
                mock.patch.object(radar, "send_digest") as send:
            radar.run(preview=True)
            send.assert_not_called()
            self.assertFalse((Path(tmp) / "seen.json").exists())
            page = (Path(tmp) / "digest.html").read_text(encoding="utf-8")
            self.assertIn("Fit 90/100", page)
            self.assertIn("p &lt;b&gt;", page)  # job/LLM text is HTML-escaped

    def test_skill_terms_drop_versions(self):
        terms = radar.skill_terms(RESUME)
        self.assertIn("Java", terms)
        self.assertIn("Spring Boot", terms)
        self.assertNotIn("Java 17", terms)

    def test_no_ai_ranks_by_skills_and_saves_state(self):
        weak, strong = serp("Java Developer", company="Weak"), serp("Java Developer", company="Strong")
        strong["description"] = "Java, Spring Boot, Kafka, Redis, PostgreSQL, Docker, Kubernetes."
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(radar, "STATE", Path(tmp)), \
                mock.patch.object(radar, "search_jobs", return_value=[weak, strong]), \
                mock.patch.object(radar, "evaluate") as ev, mock.patch.object(radar, "compile_pdf") as pdf, \
                mock.patch.object(radar, "send_digest") as send:
            radar.run(no_ai=True)
            ev.assert_not_called()
            pdf.assert_not_called()
            jobs, attachments = send.call_args.args
            self.assertEqual([j["company"] for j in jobs], ["Strong", "Weak"])
            self.assertEqual(attachments, [])
            self.assertIn("Resume skills found (7)", radar.digest_html(jobs, attachments))
            self.assertEqual(len(json.loads((Path(tmp) / "seen.json").read_text())), 2)

    def test_gemini_timeout_is_retried_then_quota(self):
        with mock.patch.dict(radar.os.environ, {"GEMINI_API_KEY": "k"}), \
                mock.patch.object(radar, "http_json", side_effect=TimeoutError("read timed out")) as call, \
                mock.patch.object(radar.time, "sleep"):
            with self.assertRaises(radar.QuotaSpent):
                radar.gemini("hi", {})
            self.assertEqual(call.call_count, 4)

    def test_gemini_daily_quota_stops_without_retry(self):
        import io, urllib.error
        err = lambda *a, **k: (_ for _ in ()).throw(urllib.error.HTTPError(
            "u", 429, "quota", {}, io.BytesIO(b'{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}')))
        with mock.patch.dict(radar.os.environ, {"GEMINI_API_KEY": "k"}), \
                mock.patch.object(radar, "http_json", side_effect=err) as call, \
                mock.patch.object(radar.time, "sleep"):
            with self.assertRaises(radar.QuotaSpent):
                radar.gemini("hi", {})
            self.assertEqual(call.call_count, 1)

    def test_prune(self):
        self.assertEqual(radar.prune_seen({"a": "2026-12-01", "b": "2026-10-01"}, dt.date(2026, 12, 14)), {"a": "2026-12-01"})

    def test_render_guards(self):
        render._self_check(RESUME)  # fabricated numbers rejected, unknown skills dropped, LaTeX escaped

    def test_gemini_edits_reach_resume(self):
        edits = {"summary": RESUME["summary"], "skills_order": {"Databases": ["Redis"]},
                 "bullets": {"p1": "Built a RESTful backend for 100+ concurrent users with SOLID principles."},
                 "bullet_order": ["p3"]}
        r, rejected = render.apply_edits(RESUME, edits)
        self.assertEqual(rejected, [])
        self.assertEqual(r["skills"][2]["items"][0], "Redis")
        self.assertEqual(r["projects"][0]["bullets"][0]["id"], "p3")
        self.assertIn("Built a RESTful", render.to_latex(r))


if __name__ == "__main__":
    unittest.main()
