import copy
import http.client
import json
import subprocess
import tempfile
import threading
import unittest
import datetime as dt
from pathlib import Path
from unittest import mock

import common
import dashboard

DATA = Path(__file__).parent / "test_data"


def settings():
    return {"toggles": {"greenhouse": True, "lever": False}, "profile": json.loads((DATA / "profile.json").read_text(encoding="utf-8")),
            "resume": json.loads((DATA / "resume.json").read_text(encoding="utf-8"))}


class DashboardTest(unittest.TestCase):
    def test_the_real_settings_are_valid(self):  # also after an edit by hand on GitHub: fails here, before any work
        self.assertEqual(dashboard.problems(dashboard.read()), [])

    def test_problems(self):
        def broken(change):
            s = settings()
            change(s)
            return " ".join(dashboard.problems(s))
        self.assertEqual(broken(lambda s: None), "")
        for change, words in [(lambda s: s["toggles"].update(grenhouse=True), "grenhouse"),
                              (lambda s: s["toggles"].update(lever="yes"), "lever"),
                              (lambda s: s["profile"].update(career_site_locations=[]), "cities"),
                              (lambda s: s["profile"].update(title_include=[" "]), "titles to look for"),
                              (lambda s: s["profile"].update(career_site_days=60), "days"),
                              (lambda s: s["profile"].update(max_years=None), "years"),
                              (lambda s: s["resume"].update(name=""), "name"),
                              (lambda s: s["resume"]["experience"][0].update(dates="2023 to now"), "dates"),
                              (lambda s: s["resume"]["experience"][0].pop("org"), "org"),
                              (lambda s: s["resume"]["projects"][0]["bullets"][0].update(id="e1"), "same id"),
                              (lambda s: s["resume"]["contact"][1].update(url="x}\\input{y"), "link")]:
            self.assertIn(words, broken(change))

    def test_save_sends_to_github_and_never_overwrites_newer_files(self):
        git = lambda where, *args: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=where, check=True,
                                                  capture_output=True, text=True).stdout.strip()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            hub, here, runner = Path(tmp) / "hub", Path(tmp) / "here", Path(tmp) / "runner"
            git(tmp, "init", "-q", "--bare", "-b", "main", str(hub))
            git(tmp, "clone", "-q", str(hub), str(here))
            git(here, "checkout", "-q", "-B", "main")
            git(here, "config", "user.name", "t")
            git(here, "config", "user.email", "t@t")
            files = {"toggles": here / "toggles.json", "profile": here / "profile.json", "resume": here / "resume" / "resume.json"}
            (here / "resume").mkdir()
            (here / "state").mkdir()
            (here / "state" / "companies.json").write_text("{}")
            for name, value in settings().items():
                files[name].write_text(json.dumps(value))
            git(here, "add", ".")
            git(here, "commit", "-q", "-m", "start")
            git(here, "push", "-q", "-u", "origin", "main")
            git(tmp, "clone", "-q", str(hub), str(runner))            # a run on GitHub commits state/ meanwhile
            (runner / "state" / "seen.json").write_text("{}")
            git(runner, "add", ".")
            git(runner, "commit", "-q", "-m", "state")
            git(runner, "push", "-q")

            with mock.patch.object(common, "ROOT", here), mock.patch.object(dashboard, "FILES", files):
                opened = dashboard.read()
                new = copy.deepcopy(opened)
                new["toggles"]["lever"] = True
                new["profile"] |= {"career_site_locations": ["pune"], "locations": ["not editable here"]}
                self.assertEqual(dashboard.save(new, dashboard.version(opened)), "")
                git(runner, "pull", "-q")
                on_hub = json.loads((runner / "profile.json").read_text(encoding="utf-8"))
                self.assertEqual((on_hub["career_site_locations"], on_hub["locations"]), (["pune"], opened["profile"]["locations"]))
                self.assertIs(json.loads((runner / "toggles.json").read_text())["lever"], True)
                self.assertTrue((here / "state" / "seen.json").exists())
                self.assertFalse(dashboard.unsent())

                with self.assertRaisesRegex(dashboard.Refused, "changed since you opened"):
                    dashboard.save(opened, dashboard.version(opened))  # a page opened before the first save
                before = files["profile"].read_text(encoding="utf-8")
                with self.assertRaisesRegex(dashboard.Refused, "cities"):
                    dashboard.save(new | {"profile": new["profile"] | {"career_site_locations": []}}, dashboard.version(dashboard.read()))
                self.assertEqual(files["profile"].read_text(encoding="utf-8"), before)

                (here / "state" / "company_versions.json").write_text("[]")  # new: a finished scan sends it by itself
                popen = mock.Mock(**{"wait.return_value": 0})
                with mock.patch.dict(dashboard.RUN, process=popen), \
                        mock.patch.object(dashboard.find_companies, "VERSIONS", here / "state" / "company_versions.json"):
                    dashboard.send_when_done(popen)
                    self.assertEqual(dashboard.RUN["sent"], "")
                git(runner, "pull", "-q")
                self.assertEqual((runner / "state" / "company_versions.json").read_text(), "[]")
                self.assertIn("company list v0", git(runner, "log", "-1", "--format=%s"))

                git(here, "checkout", "-q", "-b", "other")
                new["toggles"]["lever"] = False
                self.assertIn("branch other", dashboard.save(new, dashboard.version(dashboard.read())))

    def test_start_passes_links_as_text_only(self):
        with mock.patch.object(dashboard, "run", return_value=(True, "")) as run:
            dashboard.start("prepare-application.yml", "https://a.example/1\nhttps://b.example/2")
            self.assertEqual(run.call_args.args[-1], "links=https://a.example/1 https://b.example/2")
            for workflow, links in (("prepare-application.yml", ""), ("prepare-application.yml", "--ref x"), ("other.yml", "")):
                with self.assertRaises(dashboard.Refused):
                    dashboard.start(workflow, links)
            run.assert_called_once()

    def test_jobs_come_from_both_lists_once(self):
        today = dt.date.today()
        day = lambda n: (today - dt.timedelta(days=n)).isoformat()
        job = lambda title, url, posted, **extra: common.new_job("Acme", title, "Pune, , India", posted, url, "Lever", "Java, Spring Boot",
                                                                 **extra) | {"found": day(3)}
        github = [job("Java A", "https://a.example/1", day(5)), job("Java B", "https://a.example/2", "2 days ago", unscored="only the first lines")]
        local = [job("Java A", "https://other.example/1", day(5)), job("Java C", "javascript:alert(1)", "")]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "STATE", Path(tmp)), \
                mock.patch.object(common, "OUT", Path(tmp) / "out"), mock.patch.dict(dashboard.FILES, resume=DATA / "resume.json"):
            self.assertEqual(dashboard.jobs(), [])
            (Path(tmp) / "out").mkdir()
            for path, jobs in ((Path(tmp) / "jobs.json", github), (Path(tmp) / "out" / "jobs.json", local)):
                path.write_text(json.dumps({j["url"]: j for j in jobs}))
            a, b, c = dashboard.jobs()
        self.assertEqual((a["title"], a["in_sheet"], a["posted"], a["location"]), ("Java A", True, day(5), "Pune, India"))
        self.assertEqual((b["score"], b["band"], b["posted"]), (None, "No score", day(5)))  # 2 days before it was found
        self.assertEqual((c["title"], c["in_sheet"], c["posted"], c["url"]), ("Java C", False, None, ""))

    def test_run_here(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "OUT", Path(tmp)), mock.patch.dict(dashboard.RUN, clear=True), \
                mock.patch.object(dashboard.subprocess, "Popen") as popen:
            for workflow, links in (("find-and-prepare.yml", ""), ("prepare-application.yml", "--preview")):
                with self.assertRaises(dashboard.Refused):
                    dashboard.start_here(workflow, links)
            popen.assert_not_called()
            self.assertEqual(dashboard.here(), {})
            popen.return_value.poll.return_value = None
            dashboard.start_here("find-jobs.yml", "")
            self.assertEqual(popen.call_args.args[0][2:], ["radar.py", "find", "--dry-run"])  # never the sheet
            self.assertEqual(dashboard.HERE["find-companies"], ["find_companies.py"])
            with self.assertRaisesRegex(dashboard.Refused, "already"):
                dashboard.start_here("find-jobs.yml", "")
            (Path(tmp) / "run.log").write_text("lever: 3 listings\nsources that failed:\n  ashby: gone")
            self.assertEqual((dashboard.here()["running"], dashboard.here()["log"]), (True, "  ashby: gone"))
            self.assertEqual((dashboard.here()["command"], dashboard.here()["output"].count("\n")), ("python radar.py find --dry-run", 2))
            popen.return_value.poll.return_value = 1
            self.assertEqual((dashboard.here()["worked"], "that failed" in dashboard.here()["log"]), (False, True))
            popen.return_value.poll.return_value = None
            dashboard.stop_here()
            popen.return_value.terminate.assert_called_once()
            self.assertEqual(dashboard.here(), {})

    def test_add_company_from_a_link(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "STATE", Path(tmp)), \
                mock.patch.object(dashboard.sources.BOARDS["lever"], "board", return_value=[]) as board:
            (Path(tmp) / "companies.json").write_text('{"Lever:Acme": {"name": "Acme", "fails": 0}}')
            for link, words in (("https://example.com/jobs/1", "Paste a job link"), ("https://jobs.lever.co/acme/123", "already")):
                with self.assertRaisesRegex(dashboard.Refused, words):
                    dashboard.add_company(link)
            self.assertEqual(dashboard.add_company(" https://jobs.lever.co/new-co/123/apply "), "New Co")
            board.side_effect = OSError("404")
            with self.assertRaisesRegex(dashboard.Refused, "Could not read"):
                dashboard.add_company("https://jobs.lever.co/closed/1")
            saved = json.loads((Path(tmp) / "companies.json").read_text())
        self.assertEqual(list(saved), ["Lever:Acme", "lever:new-co"])
        self.assertEqual(saved["lever:new-co"]["added"], dt.date.today().isoformat())

    def test_other_websites_cannot_use_it(self):
        server = dashboard.Server(("127.0.0.1", 0), dashboard.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def ask(method, path, headers):
            c = http.client.HTTPConnection("127.0.0.1", server.server_port)
            c.request(method, path, "{}", headers)
            r = c.getresponse()
            r.read()
            c.close()
            return r.status
        with mock.patch.object(dashboard, "save") as save, mock.patch.object(dashboard, "start") as start:
            self.assertEqual(ask("GET", "/", {}), 200)
            self.assertEqual(ask("GET", "/api/state", {"Host": "evil.example"}), 403)
            self.assertEqual(ask("POST", "/api/save", {}), 403)
            self.assertEqual(ask("POST", "/api/run", {"Host": "evil.example", "X-Radar": "1"}), 403)
            save.assert_not_called()
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
