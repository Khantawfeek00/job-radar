import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import radar
from resume import render

# the search path is tested with Google Jobs on, whatever profile.json says today
PROFILE = json.loads((Path(__file__).parent / "profile.json").read_text(encoding="utf-8")) | {"use_serpapi": True}
RESUME = json.loads((Path(__file__).parent / "resume" / "resume.json").read_text(encoding="utf-8"))


def serp(title, company="Acme", location="Bengaluru, Karnataka, India", posted="5 hours ago", links=()):
    """One jobs_results item in SerpApi's Google Jobs shape."""
    return {"title": title, "company_name": company, "location": location, "via": "via Acme Careers",
            "description": "Java and Spring Boot.", "share_link": "https://www.google.com/search?ibp=htl;jobs",
            "detected_extensions": {"posted_at": posted},
            "job_highlights": [{"title": "Qualifications", "items": ["3+ years Java"]}],
            "apply_options": [{"title": t, "link": l} for t, l in links]}


SERP_KEY = {"SERPAPI_API_KEY": "k", "SHEET_WEBHOOK_URL": ""}  # tests never reach a real sheet


class RadarTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(radar.os.environ, SERP_KEY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sleep = mock.patch.object(radar.time, "sleep").start()
        real_load = radar.load  # run() reads profile.json: give it the test profile (Google Jobs on)
        mock.patch.object(radar, "load", side_effect=lambda path, default:
                          PROFILE if path.name == "profile.json" else real_load(path, default)).start()
        self.addCleanup(mock.patch.stopall)

    def test_fresh(self):
        for s in ("5 hours ago", "an hour ago", "30 minutes ago", "1 day ago", "a day ago", "2 days ago"):
            self.assertTrue(radar.is_fresh(s), s)
        for s in ("3 days ago", "12 days ago", "30+ days ago", ""):
            self.assertFalse(radar.is_fresh(s), s)
        today = dt.date(2026, 12, 14)
        self.assertTrue(radar.is_fresh("2026-12-12", today))
        self.assertFalse(radar.is_fresh("2026-12-11", today))
        self.assertTrue(radar.is_fresh("2026-12-07", today, days=7))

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
        job = radar.to_job(serp("Java Developer", links=[("Indeed", "https://in.indeed.com/jobs/1"),
                                                         ("Acme Careers", "https://acme.wd5.myworkdayjobs.com/x/job/1")]),
                           PROFILE["blocked_sources"])
        self.assertTrue(job["workday"])
        self.assertEqual(job["url"], "https://acme.wd5.myworkdayjobs.com/x/job/1")
        self.assertIn("3+ years Java", job["description"])
        self.assertFalse(radar.to_job(serp("Java Developer"), [])["workday"])  # no apply options: share link

    def test_linkedin_and_naukri_listings_dropped(self):
        blocked = PROFILE["blocked_sources"]
        only_blocked = serp("Java Developer", links=[("LinkedIn", "https://in.linkedin.com/jobs/view/1"),
                                                     ("Naukri.com", "https://www.naukri.com/job-listings-1")])
        self.assertIsNone(radar.to_job(only_blocked, blocked))
        no_links = serp("Java Developer") | {"via": "via LinkedIn"}
        self.assertIsNone(radar.to_job(no_links, blocked))
        mixed = radar.to_job(serp("Java Developer", links=[("LinkedIn", "https://in.linkedin.com/jobs/view/1"),
                                                           ("Shine", "https://www.shine.com/jobs/1")]), blocked)
        self.assertEqual(mixed["url"], "https://www.shine.com/jobs/1")

    def test_india_places_and_serpapi_switch(self):
        places = PROFILE["career_site_locations"]
        for loc in ("Hyderabad", "Pune, Maharashtra", "Bangalore, IND", "Gurugram, Haryana", "Remote - India"):
            self.assertTrue(radar.has_any(loc, places), loc)
        for loc in ("Indianapolis, IN", "Remote - US", "Singapore"):
            self.assertFalse(radar.has_any(loc, places), loc)
        with mock.patch.object(radar, "search_jobs") as search:
            radar.collect(PROFILE | {"use_serpapi": False}, {}, {})
        search.assert_not_called()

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
            jobs, done = radar.collect(PROFILE, seen, {})
        self.assertEqual([j["company"] for j in jobs], ["Acme", "NoDate"])
        self.assertEqual(len(done), 2)  # manager + wrong location: never sent to Gemini again

    def test_site_key_from_apply_links(self):
        self.assertEqual(radar.site_key("https://job-boards.greenhouse.io/stripe/jobs/123"), "greenhouse:stripe")
        self.assertEqual(radar.site_key("https://boards.greenhouse.io/embed/job_app?for=okta&token=1"), "greenhouse:okta")
        self.assertEqual(radar.site_key("https://jobs.lever.co/meesho/abc-123"), "lever:meesho")
        self.assertEqual(radar.site_key("https://jobs.ashbyhq.com/openai/xyz"), "ashby:openai")
        self.assertEqual(radar.site_key("https://jobs.smartrecruiters.com/Freshworks/7440-sde"), "smartrecruiters:Freshworks")
        self.assertEqual(radar.site_key("https://hp.wd5.myworkdayjobs.com/en-US/ExternalCareerSite/job/Bengaluru/X_1"),
                         "workday:hp|wd5|ExternalCareerSite")
        self.assertEqual(radar.site_key("https://motorolasolutions.wd5.myworkdayjobs.com/Careers/job/X"),
                         "workday:motorolasolutions|wd5|Careers")
        self.assertIsNone(radar.site_key("https://www.shine.com/jobs/1"))

    def test_http_json_names_html_page(self):
        page = io.BytesIO(b"<html><head><style>p{}</style><title>Error</title></head><body><p>Script function not found: doPost</p></body></html>")
        with mock.patch.object(radar.urllib.request, "urlopen", return_value=page):
            with self.assertRaisesRegex(json.JSONDecodeError, "got: Error Script function not found: doPost"):
                radar.http_json("https://script.google.com/x", {"a": 1})

    def test_workday_date(self):
        today = dt.date(2026, 12, 14)
        self.assertEqual(radar.workday_date("Posted Today", today), "2026-12-14")
        self.assertEqual(radar.workday_date("Posted Yesterday", today), "2026-12-13")
        self.assertEqual(radar.workday_date("Posted 3 Days Ago", today), "2026-12-11")
        self.assertEqual(radar.workday_date("Posted 30+ Days Ago", today), "2026-11-14")
        self.assertEqual(radar.workday_date("", today), "")

    def test_career_sites_filter_describe_and_drop(self):
        today = dt.date(2026, 12, 14)
        feeds = {
            "https://boards-api.greenhouse.io/v1/boards/acme/jobs": {"jobs": [
                {"id": 1, "title": "Java Backend Engineer", "location": {"name": "Bengaluru, India"},
                 "first_published": "2026-12-13T10:00:00-05:00", "absolute_url": "https://acme.com/jobs?gh_jid=1"},
                {"id": 2, "title": "Java Backend Engineer", "location": {"name": "Remote - US"},       # wrong place
                 "first_published": "2026-12-13T10:00:00-05:00", "absolute_url": "https://acme.com/jobs?gh_jid=2"},
                {"id": 3, "title": "Software Engineer", "location": {"name": "Bangalore"},          # stale
                 "first_published": "2026-11-01T10:00:00-05:00", "absolute_url": "https://acme.com/jobs?gh_jid=3"}]},
            "https://boards-api.greenhouse.io/v1/boards/acme/jobs/1": {"content": "&lt;p&gt;Java &amp;amp; Kafka&lt;/p&gt;"},
            "https://wd.wd5.myworkdayjobs.com/wday/cxs/wd/Ext/jobs": {"jobPostings": [
                {"title": "Software Engineer", "locationsText": "2 Locations", "postedOn": "Posted Today",
                 "externalPath": "/job/x/SE_1"}]},
            "https://wd.wd5.myworkdayjobs.com/wday/cxs/wd/Ext/job/x/SE_1": {"jobPostingInfo": {
                "location": "Hyderabad, India", "additionalLocations": ["Bengaluru, India"], "jobDescription": "<b>Spring</b>"}},
            **{f"https://api.smartrecruiters.com/v1/companies/sr/postings?country=in&limit=100&offset={o}": {
                "totalFound": 101, "content": [{"id": str(o), "name": f"Backend Engineer {o} - Java", "releasedDate": "2026-12-12T06:00:00Z",
                                                "location": {"fullLocation": "Pune, , India"}, "ref": f"https://sr/{o}"}]}
               for o in (0, 100)},                                    # two pages
            "https://sr/0": {"jobAd": {"sections": {"a": {"text": "<p>Java</p>"}, "b": {"text": "<li>Spring</li>"}}}},
            "https://sr/100": {"jobAd": {"sections": {}}},
        }
        def fake(url, body=None, *a, **k):
            if "dead" in url:
                raise radar.urllib.error.HTTPError(url, 429, "blocked", {}, None)
            return feeds[url]
        companies = {"greenhouse:acme": {"name": "Acme", "fails": 0}, "workday:wd|wd5|Ext": {"name": "WD", "fails": 0},
                     "lever:dead": {"name": "Dead", "fails": 2}, "smartrecruiters:sr": {"name": "SR", "fails": 0}}
        with mock.patch.dict(radar.os.environ, {"SERPAPI_API_KEY": ""}), \
                mock.patch.object(radar, "search_jobs") as search, mock.patch.object(radar, "http_json", side_effect=fake):
            jobs, done = radar.collect(PROFILE, {}, companies, today)
        search.assert_not_called()                                   # no SerpApi key: career sites only
        self.assertEqual(sorted(j["company"] for j in jobs), ["Acme", "SR", "SR", "WD"])
        sr = next(j for j in jobs if j["url"] == "https://jobs.smartrecruiters.com/sr/0")
        self.assertEqual(sr["description"], "Java\nSpring")
        acme = next(j for j in jobs if j["company"] == "Acme")
        self.assertEqual(acme["description"], "Java & Kafka")
        self.assertNotIn("detail", acme)
        wd = next(j for j in jobs if j["company"] == "WD")
        self.assertEqual(wd["location"], "Hyderabad, India; Bengaluru, India")
        self.assertTrue(wd["workday"])
        self.assertEqual(done, set())                                # career-site rejects are not stored
        self.assertNotIn("lever:dead", companies)                    # third failed run: dropped

    def test_search_links_add_career_sites(self):
        r = serp("Java Developer", links=[("Acme", "https://jobs.lever.co/acme/1"), ("Shine", "https://shine.com/1")])
        companies = {}
        with mock.patch.object(radar, "search_jobs", return_value=[r]), \
                mock.patch.object(radar, "http_json", return_value=[]) as feed:  # new site is polled in the same run
            radar.collect(PROFILE, {}, companies)
        feed.assert_called_once_with("https://api.lever.co/v0/postings/acme?mode=json")
        self.assertEqual(companies, {"lever:acme": {"name": "Acme", "fails": 0}})

    EVAL = {"score": 90, "reasons": ["fit"], "missing_keywords": ["Go"], "pitch": "p <b>", "edits": {}}
    LINK = "https://acme.example/jobs?gh_jid=1"  # a company's own domain: only state/jobs.json can resolve it

    def _prepare(self, tmp, links, evaluate, **kw):
        """Run prepare with one job saved by find. Returns (send_digest mock, error text or None)."""
        job = radar.site_job("Acme", "Java Developer", "Pune", "2026-12-15", self.LINK, "Greenhouse", "Requirements\nJava")
        (Path(tmp) / "jobs.json").write_text(json.dumps({self.LINK: job | {"found": "2026-12-15"}}))
        keys = {"GEMINI_API_KEY": "k", "GMAIL_USER": "u", "GMAIL_APP_PASSWORD": "p"}
        with mock.patch.dict(radar.os.environ, keys), mock.patch.object(radar, "STATE", Path(tmp)), \
                mock.patch.object(radar, "OUT", Path(tmp)), mock.patch.object(radar, "evaluate", **evaluate), \
                mock.patch.object(radar, "compile_pdf", return_value=1), mock.patch.object(radar, "send_digest") as send:
            try:
                radar.prepare(links, **kw)
            except SystemExit as e:
                return send, str(e)
        return send, None

    def test_prepare_works_for_a_job_already_in_the_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "seen.json").write_text(json.dumps({"acme|java developer|pune": "2026-12-15"}))
            send, error = self._prepare(tmp, [self.LINK, self.LINK], {"return_value": self.EVAL})
        self.assertIsNone(error)
        self.assertEqual([j["company"] for j in send.call_args.args[0]], ["Acme"])  # same link twice: prepared once

    def test_prepare_delivers_good_links_and_reports_bad_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            send, error = self._prepare(tmp, ["https://www.linkedin.com/jobs/1", self.LINK], {"return_value": self.EVAL})
            self.assertEqual(len(send.call_args.args[0]), 1)
            self.assertIn("linkedin.com/jobs/1: not a job find has listed", error)
            send, error = self._prepare(tmp, [self.LINK, "https://b"], {"side_effect": radar.QuotaSpent("daily quota")})
            send.assert_not_called()
            self.assertEqual(error.count("daily quota"), 2)  # the rest are reported, not silently skipped

    def test_prepare_names_missing_keys_before_any_work(self):
        with mock.patch.dict(radar.os.environ, {"GEMINI_API_KEY": "", "GMAIL_USER": "", "GMAIL_APP_PASSWORD": ""}), \
                mock.patch.object(radar, "job_from_link") as job, self.assertRaisesRegex(SystemExit, "GEMINI_API_KEY, GMAIL_USER"):
            radar.prepare([self.LINK])
        job.assert_not_called()

    def test_prepare_preview_writes_file_sends_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            send, _ = self._prepare(tmp, [self.LINK], {"return_value": self.EVAL}, preview=True)
            send.assert_not_called()
            page = (Path(tmp) / "digest.html").read_text(encoding="utf-8")
            self.assertIn("Fit 90/100", page)
            self.assertIn("p &lt;b&gt;", page)  # job/LLM text is HTML-escaped

    def test_job_from_link_reads_the_career_site(self):
        today = dt.date(2026, 12, 16)
        gh = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
        feeds = {gh: {"jobs": [{"id": i, "title": f"SE {i}", "location": {"name": "Pune"}, "first_published": "2026-12-15",
                                "absolute_url": f"https://acme.example/{i}"} for i in (12, 123)]},
                 gh + "/12": {"content": "<p>twelve</p>"}, gh + "/123": {"content": "<p>Java</p>"},
                 "https://wd.wd5.myworkdayjobs.com/wday/cxs/wd/Ext/job/Pune/SE_1": {"jobPostingInfo": {
                     "title": "SE", "location": "Pune, India", "jobDescription": "Spring"}}}
        with mock.patch.object(radar, "http_json", side_effect=lambda url, *a, **k: feeds[url]):
            get = lambda link: radar.job_from_link(link, {}, {"greenhouse:acme": {"name": "Acme"}}, PROFILE, today)
            job = get("https://job-boards.greenhouse.io/Acme/jobs/123?gh_src=x")
            self.assertEqual((job["company"], job["title"], job["description"]), ("Acme", "SE 123", "Java"))  # not job 12
            job = get("https://wd.wd5.myworkdayjobs.com/en-US/Ext/job/Pune/SE_1/apply")
            self.assertEqual((job["id"], job["description"]), ("wd|se|pune, india", "Spring"))
            with self.assertRaisesRegex(ValueError, "no longer open"):
                get("https://job-boards.greenhouse.io/acme/jobs/999")

    def _find(self, tmp, results, sheet):
        with mock.patch.dict(radar.os.environ, {"SHEET_WEBHOOK_URL": "https://script.google.com/x", "SHEET_TOKEN": "t"}), \
                mock.patch.object(radar, "STATE", Path(tmp)), \
                mock.patch.object(radar, "search_jobs", return_value=results), \
                mock.patch.object(radar, "evaluate") as ev, mock.patch.object(radar, "compile_pdf") as pdf, \
                mock.patch.object(radar, "send_digest") as send, \
                mock.patch.object(radar, "http_json", **sheet) as post:
            radar.find()
        ev.assert_not_called()
        pdf.assert_not_called()
        send.assert_not_called()  # find never emails: the sheet is the list
        return post

    def test_find_sends_every_opening_to_sheet_best_first(self):
        good, fair, out = (serp("Java Developer", company=c) for c in ("Good", "Fair", "Out"))
        good["description"] = "Requirements\n3+ years of experience in Java\nSpring Boot, Kafka, Redis\nDocker, Kubernetes"
        fair["description"] = "Requirements\n4+ years of experience in Java\nSpring Boot, Terraform\nAzure"
        out["description"] = "Requirements\n9+ years of experience in Java\nSpring Boot"            # knock-out
        with tempfile.TemporaryDirectory() as tmp:
            post = self._find(tmp, [fair, out, good], {"return_value": {"ok": True}})
            openings = post.call_args.args[1]["openings"]
            self.assertEqual([o["company"] for o in openings], ["Good", "Fair", "Out"])  # all bands, for tracking
            self.assertTrue(openings[0]["why"].startswith("High"))
            self.assertIn("missing: Azure, Terraform", openings[1]["why"])
            self.assertIn("knock-out", openings[2]["why"])
            self.assertEqual(len(json.loads((Path(tmp) / "seen.json").read_text())), 3)

    def test_find_sheet_failure_keeps_jobs_for_next_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            for sheet in ({"side_effect": radar.urllib.error.URLError("down")},
                          {"return_value": {"ok": False, "error": "bad token"}}):
                with self.assertRaises(RuntimeError):
                    self._find(tmp, [serp("Java Developer")], sheet)
                self.assertFalse((Path(tmp) / "seen.json").exists())

    def test_find_without_sheet_url_stops(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(radar, "STATE", Path(tmp)), \
                mock.patch.object(radar, "search_jobs", return_value=[serp("Java Developer")]):
            with self.assertRaises(SystemExit):
                radar.find()
            self.assertFalse((Path(tmp) / "seen.json").exists())

    def test_find_hands_best_links_to_the_next_step(self):
        jobs = [serp("Java Developer", company=c, links=[("Site", f"https://x.example/{c}")]) for c in ("Good", "Out")]
        jobs[0]["description"] = "Requirements\n3+ years of experience in Java, Spring Boot, Kafka"
        jobs[1]["description"] = "Requirements\n9+ years of experience in Java"                     # knock-out
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            (Path(tmp) / "jobs.json").write_text(json.dumps({"old": {"found": "2020-01-01"}}))
            with mock.patch.dict(radar.os.environ, {"GITHUB_OUTPUT": str(out)}):
                self._find(tmp, jobs, {"return_value": {"ok": True}})
            self.assertEqual(out.read_text(), "links=https://x.example/Good\n")
            saved = json.loads((Path(tmp) / "jobs.json").read_text())
        self.assertEqual(sorted(saved), ["https://x.example/Good", "https://x.example/Out"])  # all new ones; old pruned
        self.assertIn("3+ years", saved["https://x.example/Good"]["description"])

    def test_sheet_gets_companies_and_scored_openings(self):
        strong = serp("Java Developer", company="Strong")
        strong["description"] = "Requirements\n3+ years of experience in Java, Spring Boot, Kafka"
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(radar.os.environ, {"SHEET_WEBHOOK_URL": "https://script.google.com/x", "SHEET_TOKEN": "t"}), \
                mock.patch.object(radar, "STATE", Path(tmp)), \
                mock.patch.object(radar, "search_jobs", return_value=[strong]), \
                mock.patch.object(radar, "send_digest"), \
                mock.patch.object(radar, "http_json", return_value={"ok": True}) as post:
            (Path(tmp) / "companies.json").write_text(json.dumps({"workday:hp|wd5|Ext": {"name": "HP", "fails": 1}}))
            with mock.patch.object(radar, "career_site_jobs", return_value=[]):
                radar.find()
        url, body = post.call_args.args
        self.assertEqual((url, body["token"]), ("https://script.google.com/x", "t"))
        self.assertEqual(body["companies"], [{"name": "HP", "platform": "Workday", "key": "workday:hp|wd5|Ext", "fails": 1,
                                              "portal": "https://hp.wd5.myworkdayjobs.com/Ext"}])
        [o] = body["openings"]
        self.assertEqual(o["company"], "Strong")
        self.assertGreaterEqual(o["score"], 75)
        self.assertTrue(o["why"].startswith("High | required skills 3/3"), o["why"])

    def test_sheet_failure_is_not_fatal_for_prepare(self):
        with mock.patch.dict(radar.os.environ, {"SHEET_WEBHOOK_URL": "https://script.google.com/x"}), \
                mock.patch.object(radar, "http_json", side_effect=radar.urllib.error.URLError("down")):
            radar.sync_sheet({}, [], dt.date(2026, 12, 15), required=False)  # prints, does not raise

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
