"""Job radar, in two steps that run on their own or one after the other (.github/workflows):

  python radar.py find               find fresh jobs that fit the resume, score them (shortlist.py), list them in the
                                     Google Sheet. No AI, no email. Needs SHEET_WEBHOOK_URL, SHEET_TOKEN.
  python radar.py find NAME ...      the same, from these sources only (a file name in sources/, e.g. greenhouse)
                                     Without names: every source switched on in toggles.json.
  python radar.py find --dry-run     print the fresh jobs with their score and keep them in out/jobs.json for the dashboard;
                                     nothing is sent, and the next real run still lists them
  python radar.py prepare LINK ...   for each job link: Gemini fit and pitch, tailored one-page resume PDF, all in one
                                     email. Needs GEMINI_API_KEY, GMAIL_USER, GMAIL_APP_PASSWORD. Never applies.
  python radar.py prepare --preview LINK ...   same, but the email goes to out/digest.html

Where jobs come from: sources/, one file per place. sheet.py and tailor.py deliver.
"""
import datetime as dt
import os
import re
import sys
import time
import urllib.error

import common
import sheet
import shortlist
import sources
import tailor
from common import OUT, ROOT, STATE, has_any, load, save

TOGGLES = ROOT / "toggles.json"
SEEN_DAYS = 45
# "10+ yrs", "10 to 12 years", "5-8 Yrs": group 1 is the lower bound the job asks for
YEARS_RE = re.compile(r"\b(\d{1,2})\s*(?:\+|-|–|to)?\s*(?:\d{1,2})?\s*\+?\s*(?:years?|yrs?)\b", re.I)
FRESH_RE = re.compile(r"^\s*(\d+\s+(minute|hour)s?|an?\s+(minute|hour)|[12]\s+days?|a\s+day)\s+ago", re.I)
MAX_FAILS = 3  # a company whose feed fails this many runs in a row (gone, or blocks scripts) is dropped from the list
MULTI_LOC = re.compile(r"^\d+ Locations$")  # Workday list text; the real places come with the job's details
# "India", "Remote - India", "India (Remote)"; not "Chennai, India" or "Remote - US"
ANYWHERE_IN_INDIA = re.compile(r"^\W*india\W*$|^(?=.*\bremote\b).*\b(?:india|ind)\b", re.I)
READ_ERRORS = (urllib.error.URLError, TimeoutError, ValueError, KeyError)


# ---------- filters ----------
def is_fresh(posted_at, today=None, days=2):
    """Google Jobs gives "5 hours ago" (fresh = up to 2 days); career sites give a date ("2026-12-14")."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", posted_at or ""):
        return dt.date.fromisoformat(posted_at) >= (today or dt.date.today()) - dt.timedelta(days=days)
    return bool(FRESH_RE.search(posted_at or ""))


def title_ok(title, profile):
    asked = [int(m) for m in YEARS_RE.findall(title or "")]
    return (has_any(title, profile["title_include"]) and not has_any(title, profile["title_exclude"])
            and not (asked and min(asked) > profile["max_years"]))


def place_ok(location, places):
    return has_any(location, places) or bool(ANYWHERE_IN_INDIA.search(location or ""))


def prune_seen(seen, today):
    cutoff = (today - dt.timedelta(days=SEEN_DAYS)).isoformat()
    return {k: v for k, v in seen.items() if v >= cutoff}


# ---------- gather ----------
def read_companies(name, profile, companies, today):
    """Every job of every listed company on this platform. One bad company never stops the run."""
    keys = [key for key in sorted(companies) if key.startswith(name + ":")]
    print(f"{name}: reading {len(keys)} companies")
    jobs = []
    for i, key in enumerate(keys, 1):
        c, ref = companies[key], key.partition(":")[2]
        if i % 20 == 0:  # shows the run is alive, in the dashboard and in the Actions log
            print(f"{name}: {i} of {len(keys)} companies read, {len(jobs)} listings so far")
        try:
            jobs += sources.BOARDS[name].board(ref, c["name"], profile, today)
            c["fails"] = 0
        except READ_ERRORS as e:
            c["fails"] = c.get("fails", 0) + 1
            print(f"company {key}: {e} (failed {c['fails']}/{MAX_FAILS} runs)")
            if c["fails"] >= MAX_FAILS:
                print(f"company {key}: dropped")
                del companies[key]
        time.sleep(common.PAUSE)
    return jobs


def collect(names, profile, seen, companies, today):
    """Read the named sources. Returns (fresh matching jobs, ids of rejected search results to mark seen,
    sources that failed). Apply links found by searches add their companies to the list."""
    found, failed = [], []
    for name in sorted(names, key=lambda n: n in sources.BOARDS):  # searches first: they can add companies to read
        src = sources.ALL[name]
        try:
            jobs = read_companies(name, profile, companies, today) if name in sources.BOARDS else src.search(profile)
        except Exception as e:  # whatever breaks in one source, the others still deliver; find() reports it
            print(f"{name}: FAILED: {e}")
            failed.append(f"{name}: {type(e).__name__}: {e}")
            continue
        print(f"{name}: {len(jobs)} listings")
        for job in jobs:
            for key in filter(None, map(sources.company_key, job.pop("links", []))):
                if key not in companies:
                    companies[key] = {"name": job["company"] or key.split(":")[1], "fails": 0}
                    print(f"company {key}: discovered")
            found.append((name, src, job))

    jobs, done = {}, set()
    for name, src, job in found:
        is_board = name in sources.BOARDS
        days = getattr(src, "DAYS", profile["career_site_days"])
        # no posted date: keep it; seen.json makes sure it is listed only once
        if job["id"] in seen or job["id"] in jobs or (job["posted"] and not is_fresh(job["posted"], today, days)):
            continue
        # searches already ask for India; career sites list the whole world
        places = profile["career_site_locations"] if is_board else profile["locations"]
        ok = title_ok(job["title"], profile) and (place_ok(job["location"], places) or
                                                   ("detail" in job and MULTI_LOC.match(job["location"])))
        if ok and "detail" in job:
            try:
                src.describe(job)
            except READ_ERRORS as e:
                print(f"describe {job['id']}: {e}; retried next run")
                continue
            finally:
                time.sleep(common.PAUSE)
            ok = place_ok(job["location"], places)
        if ok:
            jobs[job["id"]] = job
        elif not is_board:
            done.add(job["id"])  # never look at it again; career-site rejects are free to re-check, so not stored
    print(f"collect: {len(found)} listings, {len(jobs)} fresh matching jobs, {len(companies)} companies")
    return list(jobs.values()), done, failed


def job_from_link(link, saved, companies, profile, today):
    """The job behind an apply link: as find saved it, else read now from its career site."""
    if link in saved:
        return dict(saved[link])
    key = sources.company_key(link)
    if not key:
        raise ValueError(f"not a job find has listed, nor a job link on {', '.join(sources.BOARDS)}")
    key = next((k for k in companies if k.lower() == key.lower()), key)  # links vary in case: BoschGroup, boschgroup
    ats, _, ref = key.partition(":")
    src, name = sources.BOARDS[ats], companies.get(key, {}).get("name") or ref.split("|")[0]
    if hasattr(src, "from_link"):
        job = src.from_link(link, ref, name)
    else:
        posting = lambda j: (j.get("detail") or j["url"]).rstrip("/").split("/")[-1]  # the feed's own posting id
        job = next((j for j in src.board(ref, name, profile, today)
                    if re.search(rf"(?<!\w){re.escape(posting(j))}(?!\w)", link)), None)
        if not job:
            raise ValueError(f"no longer open on {name}'s career site")
    if "detail" in job:
        src.describe(job)
        job["id"] = common.job_key(job["company"], job["title"], job["location"])
    return job


# ---------- steps ----------
def remember(path, jobs, today):
    """Add these jobs to a file of found jobs, by link. Drops the old ones; "found" stays the day a job was first found."""
    saved = load(path, {})
    keep = prune_seen({url: j["found"] for url, j in saved.items()}, today)
    path.parent.mkdir(exist_ok=True)
    save(path, {url: saved[url] for url in keep} | {j["url"]: j | {"found": keep.get(j["url"], today.isoformat())} for j in jobs})


def enabled():
    """The sources switched on in toggles.json. Edited by hand, so a mistake stops the run instead of skipping a source."""
    toggles = load(TOGGLES, {})
    wrong = [n for n, on in toggles.items() if n not in sources.ALL or not isinstance(on, bool)]
    if wrong:
        sys.exit(f"toggles.json: check {', '.join(wrong)}. Names: {', '.join(sources.ALL)}. Values: true or false")
    off = [n for n in sources.ALL if not toggles.get(n)]
    if off:
        print(f"off in toggles.json: {', '.join(off)}")
    return [n for n, on in toggles.items() if on]


def find(names=(), dry_run=False):
    """Fresh jobs from the named sources (default: those switched on) -> Google Sheet.
    Saves each job to state/jobs.json, so prepare can work from its link alone.
    In GitHub Actions, outputs links: the best new jobs (High and Medium, at most max_prepare), for prepare."""
    unknown = [n for n in names if n not in sources.ALL]
    if unknown:
        sys.exit(f"no source named {', '.join(unknown)}; there are: {', '.join(sources.ALL)}")
    names = names or enabled()
    profile = load(ROOT / "profile.json", None)
    resume = load(ROOT / "resume" / "resume.json", None)
    today = dt.date.today()
    seen = prune_seen(load(STATE / "seen.json", {}), today)
    companies = load(STATE / "companies.json", {})

    jobs, done, failed = collect(names, profile, seen, companies, today)
    years, have = shortlist.years_of_experience(resume, today), shortlist.resume_keywords(resume)
    scores = {j["id"]: shortlist.shortlist(j, have, years, today) for j in jobs}
    jobs.sort(key=lambda j: ("unscored" in j, -scores[j["id"]]["score"]))
    if dry_run:
        for j in jobs:
            print(f"  {'-' if 'unscored' in j else scores[j['id']]['score']} | {j['title']} | {j['company']} | {j['location']} | {j['posted']} | {j['url']}")
        remember(OUT / "jobs.json", jobs, today)
        print(f"done: {len(jobs)} openings, nothing sent")
        return stop_if(failed)

    # deliver first, state after: a failed delivery leaves these jobs unseen, so the next run retries them
    sheet.sync(companies, [j | {"shortlist": scores[j["id"]]} for j in jobs], today, required=True)
    print(f"done: {len(jobs)} openings in the sheet")
    STATE.mkdir(exist_ok=True)
    save(STATE / "seen.json", seen | {jid: today.isoformat() for jid in done | set(scores)})
    save(STATE / "companies.json", companies)
    remember(STATE / "jobs.json", jobs, today)
    if os.environ.get("GITHUB_OUTPUT"):
        best = [j["url"] for j in jobs if scores[j["id"]]["band"] != "Low" and "unscored" not in j and not re.search(r"\s", j["url"])]
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"links={' '.join(best[:profile['max_prepare']])}\n")
    stop_if(failed)


def stop_if(failed):  # the other sources are delivered and saved; fail the run so GitHub tells you
    if failed:
        sys.exit("sources that failed:\n  " + "\n  ".join(failed))


def prepare(links, preview=False):
    """Job links -> one email with a tailored resume PDF and pitch per job. You asked for these jobs: no score cut-off.
    Links that fail are listed and fail the run at the end; the others are still delivered."""
    if not links:
        sys.exit("prepare needs at least one job link")
    missing = [k for k in ["GEMINI_API_KEY"] + ["GMAIL_USER", "GMAIL_APP_PASSWORD"] * (not preview) if not os.environ.get(k)]
    if missing:
        sys.exit(f"prepare needs {', '.join(missing)} (README, Setup)")
    profile = load(ROOT / "profile.json", None)
    resume = load(ROOT / "resume" / "resume.json", None)
    today = dt.date.today()
    companies, saved = load(STATE / "companies.json", {}), load(OUT / "jobs.json", {}) | load(STATE / "jobs.json", {})
    years, have = shortlist.years_of_experience(resume, today), shortlist.resume_keywords(resume)

    jobs, failed, links = [], [], list(dict.fromkeys(links))
    for i, link in enumerate(links):
        try:
            job = job_from_link(link, saved, companies, profile, today)
            job["shortlist"] = shortlist.shortlist(job, have, years, today)
            job["eval"] = tailor.evaluate(job, resume, profile, years)
            jobs.append(job)
        except tailor.QuotaSpent as e:
            failed += [f"{rest}: {e}" for rest in links[i:]]
            break
        except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError, KeyError) as e:
            failed.append(f"{link}: {e}")

    if jobs:
        tailor.OUT.mkdir(exist_ok=True)
        base_pdf = tailor.OUT / tailor.safe_name(resume["name"])
        tailor.compile_pdf(tailor.to_latex(resume), base_pdf)
        attachments = [tailor.tailored_pdf(resume, j, base_pdf.with_suffix(".pdf"), i) for i, j in enumerate(jobs, 1)]
        if preview:
            (tailor.OUT / "digest.html").write_text(tailor.digest_html(jobs, attachments), encoding="utf-8")
            print(f"preview: {len(jobs)} jobs, written to {tailor.OUT / 'digest.html'}; nothing sent")
        else:
            tailor.send_digest(jobs, attachments)
            print(f"done: emailed {len(jobs)} tailored resumes")
            sheet.sync(companies, jobs, today, required=False)
    if failed:
        sys.exit("not prepared:\n  " + "\n  ".join(failed))


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # job titles hold characters a Windows console cannot print
    step, args = (sys.argv[1:2] or [""])[0], sys.argv[2:]
    words = " ".join(a for a in args if not a.startswith("--")).split()
    if step == "find":
        find(words, dry_run="--dry-run" in args)
    elif step == "prepare":
        prepare(words, preview="--preview" in args)
    else:
        sys.exit(__doc__)
