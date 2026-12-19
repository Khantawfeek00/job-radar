import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import common
import find_companies
import radar
import sheet
import sources
import tailor
from resume import render
from sources import google_jobs, linkedin_jobs, linkedin_posts, workday

# fixed copies: the real files are yours to change, and every run on GitHub starts with these tests
PROFILE = json.loads((Path(__file__).parent / "test_data" / "profile.json").read_text(encoding="utf-8"))
RESUME = json.loads((Path(__file__).parent / "test_data" / "resume.json").read_text(encoding="utf-8"))


def serp(title, company="Acme", location="Bengaluru, Karnataka, India", posted="5 hours ago", links=()):
    """One jobs_results item in SerpApi's Google Jobs shape."""
    return {"title": title, "company_name": company, "location": location, "via": "via Acme Careers",
            "description": "Java and Spring Boot.", "share_link": "https://www.google.com/search?ibp=htl;jobs",
            "detected_extensions": {"posted_at": posted},
            "job_highlights": [{"title": "Qualifications", "items": ["3+ years Java"]}],
            "apply_options": [{"title": t, "link": l} for t, l in links]}


def google(results):
    """Google Jobs answers every search with these results."""
    return mock.patch.object(google_jobs, "google", return_value={"jobs_results": results})


SERP_KEY = {"SERPAPI_API_KEY": "k", "SHEET_WEBHOOK_URL": ""}  # tests never reach a real sheet


class RadarTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(radar.os.environ, SERP_KEY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sleep = mock.patch.object(radar.time, "sleep").start()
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

    def _google_jobs(self, *results):
        with google(list(results)):
            return google_jobs.search(PROFILE | {"search_terms": ["java"]})

    def test_google_jobs_prefers_workday_link(self):
        [job] = self._google_jobs(serp("Java Developer", links=[("Indeed", "https://in.indeed.com/jobs/1"),
                                                                ("Acme Careers", "https://acme.wd5.myworkdayjobs.com/x/job/1")]))
        self.assertEqual(job["url"], "https://acme.wd5.myworkdayjobs.com/x/job/1")
        self.assertIn("3+ years Java", job["description"])

    def test_google_jobs_drops_linkedin_and_naukri(self):
        linkedin = ("LinkedIn", "https://in.linkedin.com/jobs/view/1?utm=x")
        only_blocked = serp("Java Developer", links=[linkedin, ("Naukri.com", "https://www.naukri.com/job-listings-1")])
        no_links = serp("Java Developer") | {"via": "via LinkedIn"}
        mixed = serp("Java Developer", links=[linkedin, ("Shine", "https://www.shine.com/jobs/1")])
        [job] = self._google_jobs(only_blocked, no_links, mixed)
        self.assertEqual(job["url"], "https://www.shine.com/jobs/1")

    def test_linkedin_jobs_keeps_only_linkedin(self):
        links = [("Shine", "https://www.shine.com/1"), ("LinkedIn", "https://in.linkedin.com/jobs/view/1?utm=x")]
        results = [serp("Java Developer", links=links), serp("Java Developer", links=links[:1]), serp("Java Developer")]
        with mock.patch.object(linkedin_jobs, "google", return_value={"jobs_results": results}):
            [job] = linkedin_jobs.search(PROFILE | {"search_terms": ["java"]})
        self.assertEqual((job["url"], job["via"]), ("https://in.linkedin.com/jobs/view/1", "LinkedIn"))

    def test_find_companies_keeps_the_list_to_those_hiring_in_your_places(self):
        gh = lambda title, place: {"title": title, "location": {"name": place}, "company_name": "\u200bFit Ltd ",
                                   "absolute_url": "https://x/1", "id": 1}
        lever = lambda place: {"text": "Accountant", "categories": {"location": place}, "createdAt": 0, "hostedUrl": "https://x/2"}
        lists = {"greenhouse": ["fit", "Fit", "known", "abroad", "gone", "busy", "bad/../slug"], "lever": ["acme-labs", "far", "quiet"],
                 "ashby": [], "workday": ["bad"]}
        boards = {"fit": [gh("Accountant", "Paris"), gh("Accountant", "Pune, India")], "known": [gh("Java Developer", "Pune")],
                  "abroad": [gh("Java Developer", "Remote - US")], "acme-labs": [lever("India")], "far": [lever("Berlin")],
                  "quiet": [lever("Berlin")]}

        def fake(url):
            platform = next((p for p in lists if url == find_companies.LIST.format(p)), None)
            if platform:
                return lists[platform]
            slug = url.split("/")[-2] if "greenhouse" in url else url.split("/")[-1].split("?")[0]
            if slug == "busy":
                raise OSError("timed out")                       # failed: checked again next run
            if slug not in boards:
                raise radar.urllib.error.HTTPError(url, 404, "gone", {}, None)
            return {"jobs": boards[slug]} if "greenhouse" in url else boards[slug]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "STATE", Path(tmp)), \
                mock.patch.object(find_companies, "SCAN", Path(tmp) / "scan.json"), mock.patch.object(common, "OUT", Path(tmp)), \
                mock.patch.object(find_companies, "VERSIONS", Path(tmp) / "versions.json"), \
                mock.patch.object(find_companies.time, "sleep"), mock.patch.object(common, "http_json", side_effect=fake) as http:
            (Path(tmp) / "companies.json").write_text(json.dumps({"greenhouse:known": {"name": "Mine", "fails": 1},
                                                                  "lever:Quiet": {"name": "Quiet", "fails": 0},   # stopped hiring here
                                                                  "greenhouse:gone": {"name": "Gone", "fails": 0},
                                                                  "smartrecruiters:x": {"name": "X", "fails": 0}}))  # on no list
            find_companies.main()
            saved = json.loads((Path(tmp) / "companies.json").read_text())
            checked = json.loads((Path(tmp) / "scan.json").read_text())
            http.reset_mock()
            find_companies.main()                               # the same week: only what failed, no new version
            asked = [c.args[0] for c in http.call_args_list if "githubusercontent" not in c.args[0]]
            versions = json.loads((Path(tmp) / "versions.json").read_text())
        today = dt.date.today().isoformat()
        self.assertEqual(versions, [{"version": 1, "date": today, "companies": 4, "added": 2, "removed": 2}])
        self.assertEqual(checked["lever:quiet"], {"day": today, "status": "not hiring"})
        self.assertEqual(saved, {"greenhouse:known": {"name": "Mine", "fails": 1}, "smartrecruiters:x": {"name": "X", "fails": 0},
                                 "greenhouse:fit": {"name": "Fit Ltd", "fails": 0, "added": today},
                                 "lever:acme-labs": {"name": "Acme Labs", "fails": 0, "added": today}})
        self.assertEqual(sorted(checked), ["greenhouse:abroad", "greenhouse:fit", "greenhouse:gone", "greenhouse:known",
                                           "lever:acme-labs", "lever:far", "lever:quiet"])  # not the bad names, nor busy
        self.assertEqual(asked, ["https://boards-api.greenhouse.io/v1/boards/busy/jobs"])

    def test_linkedin_posts(self):
        link = "https://www.linkedin.com/posts/x_hiring-java-activity-7538105458906189824-oNvb"
        results = [{"title": "Priya S.'s Post", "link": link + "?trk=1", "source": "LinkedIn · Priya S.",
                    "snippet": "We're hiring a Java Developer in Pune."},
                   {"title": "Java jobs", "link": "https://www.linkedin.com/pulse/java"},           # an article, no post id
                   {"title": "Java Developer", "link": link.replace("618", "619"), "snippet": "I am actively looking for a role"}]
        with mock.patch.object(linkedin_posts, "google", return_value={"organic_results": results}):
            [job] = linkedin_posts.search(PROFILE)                                                 # 2 searches, same post
        self.assertEqual((job["company"], job["title"], job["location"], job["posted"], job["url"]),
                         ("Priya S.", "We're hiring a Java Developer in Pune.", "Pune", "2026-12-14", link))
        job["shortlist"] = radar.shortlist.shortlist(job, {"Java"}, 3.2, dt.date(2026, 12, 16))
        _, [row] = sheet.rows({}, [job], dt.date(2026, 12, 16))
        self.assertEqual((row["score"], row["why"]), ("", "Open the post: only its first lines are known"))

    def test_every_source_file_follows_the_contract(self):
        for name, src in sources.ALL.items():
            with self.subTest(source=name):
                self.assertNotEqual(hasattr(src, "board"), hasattr(src, "search"), "exactly one of board() and search()")
                if hasattr(src, "board"):
                    self.assertTrue(src.LINK.groups and src.PORTAL.format(*["x"] * src.LINK.groups))

    def test_a_new_source_needs_no_other_change(self):
        new = mock.Mock(spec=["search"], search=lambda profile: [common.new_job("New", "Java Developer", "Pune", "1 day ago", "https://n/1", "N")])
        broken = mock.Mock(spec=["search"], search=mock.Mock(side_effect=IndexError("site changed")))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(radar, "STATE", Path(tmp)), \
                mock.patch.dict(sources.ALL, {"broken": broken, "new": new}, clear=True), \
                mock.patch.object(radar, "TOGGLES", Path(tmp) / "toggles.json"), mock.patch.object(sheet, "sync") as sync:
            (Path(tmp) / "toggles.json").write_text('{"broken": true, "new": true}')
            with self.assertRaisesRegex(SystemExit, "broken: IndexError: site changed"):  # reported, after the rest is done
                radar.find()
            self.assertEqual([j["company"] for j in sync.call_args.args[1]], ["New"])
            self.assertEqual(len(json.loads((Path(tmp) / "seen.json").read_text())), 1)

    def test_toggles(self):
        radar.enabled()  # the real toggles.json is valid: a typo made on GitHub fails here, before any work
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(radar, "TOGGLES", Path(tmp) / "toggles.json"):
            radar.TOGGLES.write_text('{"greenhouse": true, "lever": false}')
            self.assertEqual(radar.enabled(), ["greenhouse"])  # off, and not listed, are both off
            for mistake in ('{"grenhouse": true}', '{"greenhouse": "true"}'):
                radar.TOGGLES.write_text(mistake)
                with self.assertRaisesRegex(SystemExit, "toggles.json: check gre"):
                    radar.enabled()

    def test_unknown_source_name_stops(self):
        with self.assertRaisesRegex(SystemExit, "no source named nope; there are: ashby"):
            radar.find(["nope"])

    def test_india_places(self):
        places = PROFILE["career_site_locations"]
        for loc in ("Hyderabad", "Pune, Maharashtra", "Bangalore, IND", "Bengaluru, India", "Nagpur",
                    "India", "Remote - India", "India (Remote)"):
            self.assertTrue(radar.place_ok(loc, places), loc)
        for loc in ("Indianapolis, IN", "Remote - US", "Gurugram, Haryana", "Chennai, India", "Remote", ""):
            self.assertFalse(radar.place_ok(loc, places), loc)

    def test_collect_filters_and_dedupes(self):
        results = [serp("Java Backend Developer"),
                   serp("Java Backend Developer"),                                   # duplicate
                   serp("Software Engineer", company="Old", posted="5 days ago"),    # stale
                   serp("Engineering Manager", company="Mgr"),                       # title excluded
                   serp("Software Engineer", company="US", location="Austin, TX"),   # wrong location
                   serp("Software Engineer", company="Seen"),
                   serp("Software Engineer", company="NoDate", posted="")]                # undated: kept
        seen = {common.job_key("Seen", "Software Engineer", "Bengaluru, Karnataka, India"): "2026-12-13"}
        with google(results):
            jobs, done, _ = radar.collect(["google_jobs"], PROFILE, seen, {}, dt.date(2026, 12, 14))
        self.assertEqual([j["company"] for j in jobs], ["Acme", "NoDate"])
        self.assertEqual(len(done), 2)  # manager + wrong location: never sent to Gemini again

    def test_company_key_from_apply_links(self):
        self.assertEqual(sources.company_key("https://job-boards.greenhouse.io/stripe/jobs/123"), "greenhouse:stripe")
        self.assertEqual(sources.company_key("https://boards.greenhouse.io/embed/job_app?for=okta&token=1"), "greenhouse:okta")
        self.assertEqual(sources.company_key("https://boards.greenhouse.io/embed/job_board?for=okta"), "greenhouse:okta")
        self.assertIsNone(sources.company_key("https://job-boards.greenhouse.io/embed/job_app?token=1"))  # names no company
        self.assertEqual(sources.company_key("https://jobs.lever.co/meesho/abc-123"), "lever:meesho")
        self.assertEqual(sources.company_key("https://jobs.ashbyhq.com/openai/xyz"), "ashby:openai")
        self.assertEqual(sources.company_key("https://jobs.smartrecruiters.com/Freshworks/7440-sde"), "smartrecruiters:Freshworks")
        self.assertEqual(sources.company_key("https://hp.wd5.myworkdayjobs.com/en-US/ExternalCareerSite/job/Bengaluru/X_1"),
                         "workday:hp|wd5|ExternalCareerSite")
        self.assertEqual(sources.company_key("https://motorolasolutions.wd5.myworkdayjobs.com/Careers/job/X"),
                         "workday:motorolasolutions|wd5|Careers")
        self.assertIsNone(sources.company_key("https://www.shine.com/jobs/1"))

    def test_http_json_names_html_page(self):
        page = io.BytesIO(b"<html><head><style>p{}</style><title>Error</title></head><body><p>Script function not found: doPost</p></body></html>")
        with mock.patch.object(common.urllib.request, "urlopen", return_value=page):
            with self.assertRaisesRegex(json.JSONDecodeError, "got: Error Script function not found: doPost"):
                common.http_json("https://script.google.com/x", {"a": 1})

    def test_workday_date(self):
        today = dt.date(2026, 12, 14)
        self.assertEqual(workday.posted_date("Posted Today", today), "2026-12-14")
        self.assertEqual(workday.posted_date("Posted Yesterday", today), "2026-12-13")
        self.assertEqual(workday.posted_date("Posted 3 Days Ago", today), "2026-12-11")
        self.assertEqual(workday.posted_date("Posted 30+ Days Ago", today), "2026-11-14")
        self.assertEqual(workday.posted_date("", today), "")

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
        with mock.patch.object(common, "http_json", side_effect=fake):
            jobs, done, failed = radar.collect(list(sources.BOARDS), PROFILE, {}, companies, today)
        self.assertEqual(failed, [])                                 # one blocked company is not a failed source
        self.assertEqual(sorted(j["company"] for j in jobs), ["Acme", "SR", "SR", "WD"])
        sr = next(j for j in jobs if j["url"] == "https://jobs.smartrecruiters.com/sr/0")
        self.assertEqual(sr["description"], "Java\nSpring")
        acme = next(j for j in jobs if j["company"] == "Acme")
        self.assertEqual(acme["description"], "Java & Kafka")
        self.assertNotIn("detail", acme)
        wd = next(j for j in jobs if j["company"] == "WD")
        self.assertEqual(wd["location"], "Hyderabad, India; Bengaluru, India")
        self.assertEqual(done, set())                                # career-site rejects are not stored
        self.assertNotIn("lever:dead", companies)                    # third failed run: dropped

    def test_search_links_add_career_sites(self):
        r = serp("Java Developer", links=[("Acme", "https://jobs.lever.co/acme/1"), ("Shine", "https://shine.com/1")])
        companies = {}
        with google([r]), mock.patch.object(common, "http_json", return_value=[]) as feed:
            radar.collect(["lever", "google_jobs"], PROFILE, {}, companies, dt.date.today())  # read in the same run
        feed.assert_called_once_with("https://api.lever.co/v0/postings/acme?mode=json")
        self.assertEqual(companies, {"lever:acme": {"name": "Acme", "fails": 0}})

    EVAL = {"score": 90, "reasons": ["fit"], "missing_keywords": ["Go"], "pitch": "p <b>", "edits": {}}
    LINK = "https://acme.example/jobs?gh_jid=1"  # a company's own domain: only state/jobs.json can resolve it

    def _prepare(self, tmp, links, evaluate, **kw):
        """Run prepare with one job saved by find. Returns (send_digest mock, error text or None)."""
        job = common.new_job("Acme", "Java Developer", "Pune", "2026-12-15", self.LINK, "Greenhouse", "Requirements\nJava")
        (Path(tmp) / "jobs.json").write_text(json.dumps({self.LINK: job | {"found": "2026-12-15"}}))
        keys = {"GEMINI_API_KEY": "k", "GMAIL_USER": "u", "GMAIL_APP_PASSWORD": "p"}
        with mock.patch.dict(radar.os.environ, keys), mock.patch.object(radar, "STATE", Path(tmp)), \
                mock.patch.object(tailor, "OUT", Path(tmp)), mock.patch.object(tailor, "evaluate", **evaluate), \
                mock.patch.object(tailor, "compile_pdf", return_value=1), mock.patch.object(tailor, "send_digest") as send:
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
            send, error = self._prepare(tmp, [self.LINK, "https://b"], {"side_effect": tailor.QuotaSpent("daily quota")})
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
        with mock.patch.object(common, "http_json", side_effect=lambda url, *a, **k: feeds[url]):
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
                google(results), \
                mock.patch.object(tailor, "evaluate") as ev, mock.patch.object(tailor, "compile_pdf") as pdf, \
                mock.patch.object(tailor, "send_digest") as send, \
                mock.patch.object(common, "http_json", **sheet) as post:
            radar.find(["google_jobs"])
        ev.assert_not_called()
        pdf.assert_not_called()
        send.assert_not_called()  # find never emails: the sheet is the list
        return post

    def test_dry_run_keeps_jobs_for_the_dashboard_only(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(radar, "STATE", Path(tmp) / "state"), \
                mock.patch.object(radar, "OUT", Path(tmp) / "out"), google([serp("Java Developer", company="Acme")]), \
                mock.patch.object(common, "http_json") as post:
            kept = Path(tmp) / "out" / "jobs.json"
            radar.find(["google_jobs"], dry_run=True)
            jobs = json.loads(kept.read_text())
            self.assertEqual([j["company"] for j in jobs.values()], ["Acme"])
            for j in jobs.values():
                j["found"] = first = (dt.date.today() - dt.timedelta(days=3)).isoformat()
            kept.write_text(json.dumps(jobs | {"old": {"found": "2020-01-01"}}))
            radar.find(["google_jobs"], dry_run=True)  # found again: keeps its first day; too old: gone
            self.assertEqual([j["found"] for j in json.loads(kept.read_text()).values()], [first])
            post.assert_not_called()
            self.assertFalse((Path(tmp) / "state").exists())  # so the next real run still puts it in the sheet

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
                google([serp("Java Developer")]):
            with self.assertRaises(SystemExit):
                radar.find(["google_jobs"])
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
                google([strong]), \
                mock.patch.object(common, "http_json", return_value={"ok": True}) as post:
            (Path(tmp) / "companies.json").write_text(json.dumps({"workday:hp|wd5|Ext": {"name": "HP", "fails": 1}}))
            radar.find(["google_jobs"])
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
                mock.patch.object(common, "http_json", side_effect=radar.urllib.error.URLError("down")):
            sheet.sync({}, [], dt.date(2026, 12, 15), required=False)  # prints, does not raise

    def test_gemini_timeout_is_retried_then_quota(self):
        with mock.patch.dict(radar.os.environ, {"GEMINI_API_KEY": "k"}), \
                mock.patch.object(common, "http_json", side_effect=TimeoutError("read timed out")) as call, \
                mock.patch.object(radar.time, "sleep"):
            with self.assertRaises(tailor.QuotaSpent):
                tailor.gemini("hi", {})
            self.assertEqual(call.call_count, 4)

    def test_gemini_daily_quota_stops_without_retry(self):
        import io, urllib.error
        err = lambda *a, **k: (_ for _ in ()).throw(urllib.error.HTTPError(
            "u", 429, "quota", {}, io.BytesIO(b'{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}')))
        with mock.patch.dict(radar.os.environ, {"GEMINI_API_KEY": "k"}), \
                mock.patch.object(common, "http_json", side_effect=err) as call, \
                mock.patch.object(radar.time, "sleep"):
            with self.assertRaises(tailor.QuotaSpent):
                tailor.gemini("hi", {})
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
