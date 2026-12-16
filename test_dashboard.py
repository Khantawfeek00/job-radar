import copy
import http.client
import json
import subprocess
import tempfile
import threading
import unittest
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
