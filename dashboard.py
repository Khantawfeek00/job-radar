"""Dashboard to manage the job radar, on this computer only:  python dashboard.py

Edits toggles.json, profile.json and resume/resume.json. Save also commits and pushes them, because the scheduled runs on
GitHub read them from there. Starting workflows on GitHub and showing their runs needs the GitHub CLI (gh), signed in.
Runs can also start here: python radar.py or find_companies.py in the background, log in out/run.log.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import common
import find_companies
import radar
import shortlist
import sources
from resume import render

PORT = 8790
FILES = {"toggles": common.ROOT / "toggles.json", "profile": common.ROOT / "profile.json",
         "resume": common.ROOT / "resume" / "resume.json"}
# companies.json too: find_companies.py adds to it on this computer
COMPANIES = ["state/companies.json", "state/company_versions.json"]
SENT = ["toggles.json", "profile.json", "resume/resume.json", *COMPANIES]
LISTS = {"title_include": "titles to look for", "title_exclude": "titles to skip", "career_site_locations": "cities"}
NUMBERS = {"max_years": (0, 40), "career_site_days": (1, 45)}  # 45: radar.SEEN_DAYS, older jobs would be listed again
WORKFLOWS = {"find-jobs.yml": ["SHEET_WEBHOOK_URL", "SHEET_TOKEN"],
             "prepare-application.yml": ["GEMINI_API_KEY", "GMAIL_USER", "GMAIL_APP_PASSWORD"]}
WORKFLOWS["find-and-prepare.yml"] = [s for needs in WORKFLOWS.values() for s in needs]
# the same on this computer; Find companies runs only here, to spare GitHub minutes
HERE = {"find-jobs.yml": ["radar.py", "find", "--dry-run"], "prepare-application.yml": ["radar.py", "prepare"],
        "find-companies": ["find_companies.py"]}
LOCK = threading.Lock()
RUN = {}  # the last run on this computer: process, workflow, started


class Refused(Exception):
    """Shown to the user as it is."""


# ---------- settings ----------
def read():
    return {name: common.load(path, {}) for name, path in FILES.items()}


def version(settings):
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def problems(settings):
    """What would break a run, in plain words. Also checked by the tests for the real files, before every run."""
    out = []
    for name, on in settings["toggles"].items():
        if name not in sources.ALL or not isinstance(on, bool):
            out.append(f"Workflows: {name} must be a known source, on or off")
    profile = settings["profile"]
    for key, label in LISTS.items():
        words = profile.get(key)
        if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
            out.append(f"Job search: {label} must be a list of words")
        elif not words and key != "title_exclude":
            out.append(f"Job search: add at least one entry to {label}")
    for key, (low, high) in NUMBERS.items():
        n = profile.get(key)
        if type(n) is not int or not low <= n <= high:
            out.append(f"Job search: {'years' if key == 'max_years' else 'days'} must be a whole number from {low} to {high}")
    if not isinstance(profile.get("candidate_note"), str):
        out.append("Resume: the note for the AI must be text")
    return out + resume_problems(settings["resume"])


def resume_problems(resume):
    try:
        render.to_latex(resume)  # reads every field the PDF needs
        shortlist.years_of_experience(resume, dt.date.today())
        ids = [b["id"] for part in resume["experience"] + resume["projects"] for b in part["bullets"]]
        links = [c["url"] for c in resume["contact"] if c.get("url")]
    except ValueError:
        return ["Resume: write work dates like \"Sep 2023 -- Present\" or \"Jan 2023 -- Jul 2023\""]
    except (KeyError, TypeError, AttributeError) as e:
        return [f"Resume: a part is missing or has the wrong form ({e})"]
    out = []
    if len(ids) != len(set(ids)):
        out.append("Resume: two bullet points have the same id")
    if not resume["name"].strip():
        out.append("Resume: add your name")
    # render.py puts links into the LaTeX file as they are
    out += [f"Resume: this link does not work: {u}" for u in links if not re.fullmatch(r"(https?://|mailto:)[^\s{}\\%#]+", u)]
    return out


def save(new, seen_version):
    """Write the changed files, then send them to GitHub. Returns "" or why they are only on this computer."""
    with LOCK:
        now = read()
        if seen_version != version(now):
            raise Refused("The settings files changed since you opened this page. Reload it, then make your change again.")
        merged = {"toggles": new["toggles"], "resume": new["resume"],
                  "profile": now["profile"] | {k: new["profile"].get(k) for k in [*LISTS, *NUMBERS, "candidate_note"]}}
        wrong = problems(merged)
        if wrong:
            raise Refused("\n".join(wrong))
        for name, path in FILES.items():
            if merged[name] != now[name]:
                path.write_text(json.dumps(merged[name], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return send()


# ---------- git and GitHub ----------
def run(*args):
    """(worked, output). Never through a shell, so links and names are only ever text."""
    try:
        r = subprocess.run(args, cwd=common.ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    except FileNotFoundError:
        return False, f"{args[0]} is not installed"
    except subprocess.TimeoutExpired:
        return False, f"{args[0]} took too long"
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr or r.stdout).strip()


def send(files=SENT, message="dashboard: update settings"):
    _, branch = run("git", "branch", "--show-current")
    if branch != "main":
        return f"This folder is on the branch {branch or '(none)'}, and the scheduled runs use main."
    files = [f for f in files if (common.ROOT / f).exists()]
    run("git", "add", "--", *files)  # company_versions.json is new after the first scan
    if not run("git", "diff", "--quiet", "HEAD", "--", *files)[0]:
        ok, out = run("git", "commit", "-m", message, "--", *files)
        if not ok:
            return out
    ok, out = run("git", "pull", "--rebase")  # the runs commit state/ to main, so it has often moved
    if not ok:
        run("git", "rebase", "--abort")
        return out
    ok, out = run("git", "push")
    return "" if ok else out


def unsent():
    ahead, count = run("git", "rev-list", "--count", "@{upstream}..HEAD")
    return (ahead and count != "0") or not run("git", "diff", "--quiet", "HEAD", "--", *SENT)[0]


def state():
    settings = read()
    companies = [key.split(":")[0] for key in common.load(common.STATE / "companies.json", {})]
    missing = {w: [k for k in WORKFLOWS.get(w, []) if "prepare" in args and not os.environ.get(k)] for w, args in HERE.items()}
    return settings | {"version": version(settings), "unsent": unsent(), "missing_here": missing,
                       "company_list": (common.load(find_companies.VERSIONS, []) or [None])[-1], "sources": [
        {"name": name, "companies": companies.count(name) if name in sources.BOARDS else None} for name in
        sorted(sources.ALL, key=lambda n: (n not in sources.BOARDS, -companies.count(n)))]}


def github():
    ok, out = run("gh", "run", "list", "--limit", "8", "--json", "name,status,conclusion,createdAt,url,event")
    if not ok:
        raise Refused(f"Cannot read the runs from GitHub: {out}")
    known, names = run("gh", "secret", "list", "--json", "name")
    have = {s["name"] for s in json.loads(names)} if known else None
    return {"runs": json.loads(out), "serpapi": have is None or "SERPAPI_API_KEY" in have,
            "missing": {w: [s for s in needs if have is not None and s not in have] for w, needs in WORKFLOWS.items()}}


def job_links(workflow, links):
    links = links.split() if workflow == "prepare-application.yml" else []
    if workflow == "prepare-application.yml" and not (links and all(re.match(r"https?://", link) for link in links)):
        raise Refused("Paste at least one job link. Each must start with https://")
    return links


def start(workflow, links):
    if workflow not in WORKFLOWS:
        raise Refused("There is no such workflow.")
    links = job_links(workflow, links)
    ok, out = run("gh", "workflow", "run", workflow, "--ref", "main", *(["-f", f"links={' '.join(links)}"] if links else []))
    if not ok:
        raise Refused(f"GitHub did not start it: {out}")


# ---------- runs on this computer ----------
def running():
    return bool(RUN) and RUN["process"].poll() is None


def start_here(workflow, links):
    if workflow not in HERE:
        raise Refused("This workflow runs only on GitHub.")
    args = HERE[workflow] + job_links(workflow, links)
    with LOCK:
        if running():
            raise Refused("A run is already going on this computer. Wait for it or stop it.")
        common.OUT.mkdir(exist_ok=True)
        with open(common.OUT / "run.log", "w", encoding="utf-8") as log:
            RUN.update(workflow=workflow, started=time.time(), command=" ".join(["python", *args]), process=subprocess.Popen(
                [sys.executable, "-u", *args], cwd=common.ROOT, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, env=os.environ | {"PYTHONIOENCODING": "utf-8"}))
        if workflow == "find-companies":
            threading.Thread(target=send_when_done, args=(RUN["process"],), daemon=True).start()


def send_when_done(process):
    """A finished company scan goes to GitHub by itself, so the daily runs read the newest company list."""
    if process.wait() == 0:  # not when stopped or failed: then Send to GitHub sends what it added so far
        with LOCK:
            if RUN.get("process") is process:
                number = len(common.load(find_companies.VERSIONS, []))
                RUN["sent"] = send(COMPANIES, f"find companies: company list v{number}")


def here():
    """How the last run on this computer is going."""
    last = dict(RUN)
    if not last:
        return {}
    code = last["process"].poll()
    lines = (common.OUT / "run.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()
    return {"workflow": last["workflow"], "running": code is None, "worked": code == 0, "minutes": int((time.time() - last["started"]) // 60), "sent": last.get("sent"),
            "log": "\n".join(lines[-1:] if code in (None, 0) else lines[-5:]), "command": last["command"],
            "output": "\n".join(lines[-300:])}  # the live terminal on the page


def stop_here():
    if running():
        RUN["process"].terminate()  # find writes only at its very end, so nothing is left half done
        RUN["process"].wait(10)
        RUN.clear()


# ---------- found jobs ----------
def jobs():
    """Every job found in the last 45 days, scored against the resume as it is now.
    Two lists: state/jobs.json from the runs on GitHub (these are in the sheet), out/jobs.json from runs here."""
    resume, today = common.load(FILES["resume"], {}), dt.date.today()
    years, have = shortlist.years_of_experience(resume, today), shortlist.resume_keywords(resume)
    listed = common.load(common.STATE / "jobs.json", {}).values()
    ids = {j["id"] for j in listed}
    out = []
    for j, in_sheet in [(j, True) for j in listed] + [(j, False) for j in common.load(common.OUT / "jobs.json", {}).values() if j["id"] not in ids]:
        score, found = shortlist.shortlist(j, have, years, today), dt.date.fromisoformat(j["found"])
        age = shortlist.age_days(j["posted"], found)  # searches say "5 hours ago", counted from the day it was found
        out.append({k: j[k] for k in ("title", "company", "via", "found")} | {
            "location": ", ".join(part.strip() for part in j["location"].split(",") if part.strip()),
            "in_sheet": in_sheet, "url": j["url"] if re.match(r"https?://", j["url"]) else "",
            "posted": None if age is None else (found - dt.timedelta(days=age)).isoformat(),
            "score": None if "unscored" in j else score["score"], "band": "No score" if "unscored" in j else score["band"],
            "why": j["unscored"] if "unscored" in j else "; ".join(score["knockouts"]) or (
                "Missing: " + ", ".join(score["missing"]) if score["missing"] else "")})
    return out


def add_company(link):
    """The career site behind a job or careers link, added to the list once its jobs can be read."""
    key = sources.company_key(link.strip())
    if not key:
        raise Refused("Paste a job link or careers page from Greenhouse, Lever, Ashby, SmartRecruiters or Workday.")
    with LOCK:
        companies = common.load(common.STATE / "companies.json", {})
        if key.lower() in (k.lower() for k in companies):
            raise Refused("This company is already on your list.")
        name, _, ref = key.partition(":")
        try:
            sources.BOARDS[name].board(ref, ref, common.load(FILES["profile"], {}), dt.date.today())
            title = find_companies.name_of(key)
        except (OSError, ValueError, KeyError) as e:
            raise Refused(f"Could not read this company's jobs ({e}). Check the link.")
        companies[key] = {"name": title, "fails": 0, "added": dt.date.today().isoformat()}
        common.save(common.STATE / "companies.json", companies)
    return title


def newest():
    """Fetch what the runs on GitHub found since."""
    with LOCK:
        ok, out = run("git", "pull", "--ff-only")
    if not ok:
        raise Refused(f"Could not get the newest jobs from GitHub: {out}")


def preview(resume):
    """Pages of the PDF this resume gives, also before it is saved."""
    wrong = resume_problems(resume)
    if wrong:
        raise Refused("\n".join(wrong))
    try:
        with LOCK:
            return render.compile_pdf(render.to_latex(resume), common.OUT / "preview")
    except FileNotFoundError:
        raise Refused("The preview needs LaTeX (pdflatex) on this computer. GitHub has its own, so your emails are not affected.")
    except RuntimeError as e:
        raise Refused(f"The PDF could not be made.\n{e}")


# ---------- server ----------
class Server(ThreadingHTTPServer):
    allow_reuse_address = sys.platform != "win32"  # on Windows it would let two dashboards share the port


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, kind="application/json", code=200):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in {"Content-Type": kind, "Content-Length": len(body), "Cache-Control": "no-store", "X-Frame-Options": "DENY"}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def handle_safely(self, answer):
        # other websites open in this browser must not reach the dashboard: the Host check stops a faked address,
        # and they cannot send the X-Radar header
        here = {f"{h}:{self.server.server_port}" for h in ("localhost", "127.0.0.1")}
        if self.headers.get("Host") not in here or (self.command == "POST" and self.headers.get("X-Radar") != "1"):
            return self.reply({"error": "Not allowed"}, code=403)
        try:
            answer()
        except Refused as e:
            self.reply({"error": str(e)}, code=400)
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
            self.reply({"error": f"{type(e).__name__}: {e}"}, code=500)

    def do_GET(self):
        pages = {"/": lambda: self.reply((common.ROOT / "dashboard.html").read_bytes(), "text/html; charset=utf-8"),
                 "/api/state": lambda: self.reply(state()),
                 "/api/github": lambda: self.reply(github()),
                 "/api/here": lambda: self.reply(here()),
                 "/api/jobs": lambda: self.reply(jobs()),
                 "/preview.pdf": lambda: self.reply((common.OUT / "preview.pdf").read_bytes(), "application/pdf")}
        self.handle_safely(pages.get(self.path.split("?")[0], lambda: self.reply({"error": "Not found"}, code=404)))

    def do_POST(self):
        def answer():
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if self.path == "/api/save":
                not_sent = save(body, body["version"])
                self.reply({"not_sent": not_sent, "state": state()})
            elif self.path == "/api/run":
                start(body["workflow"], body.get("links", ""))
                self.reply({})
            elif self.path == "/api/here":
                start_here(body["workflow"], body.get("links", ""))
                self.reply(here())
            elif self.path == "/api/stop":
                stop_here()
                self.reply({})
            elif self.path == "/api/company":
                name = add_company(body.get("link", ""))
                self.reply({"name": name, "state": state()})
            elif self.path == "/api/newest":
                newest()
                self.reply(jobs())
            elif self.path == "/api/preview":
                self.reply({"pages": preview(body)})
            else:
                self.reply({"error": "Not found"}, code=404)
        self.handle_safely(answer)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(f"Port {PORT} is in use. If the dashboard is already open, it is at http://localhost:{PORT}")
    print(run("git", "pull", "--ff-only")[1] or "up to date with GitHub")  # start from the newest settings
    print(f"Dashboard: http://localhost:{PORT}   (Ctrl+C stops it)")
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://localhost:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        stop_here()
