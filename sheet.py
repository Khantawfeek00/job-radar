"""Google Sheet delivery: posts to sheets/Code.gs, deployed as a web app."""
import os
import sys
import urllib.error

import common
import shortlist
import sources


def rows(companies, jobs, today):
    """Rows for the sheet: every career site, and this run's openings (shortlist score, plus AI fit after prepare)."""
    why = lambda j: (" | ".join([j["unscored"]] + [f"knock-out: {k}" for k in j["shortlist"]["knockouts"]]) if "unscored" in j
                     else shortlist.summary(j["shortlist"]))
    company_rows = []
    for key, c in sorted(companies.items(), key=lambda kv: kv[1]["name"].lower()):
        ats, _, ref = key.partition(":")
        company_rows.append({"name": c["name"], "platform": ats.title(), "key": key, "fails": c.get("fails", 0),
                             "portal": sources.BOARDS[ats].PORTAL.format(*ref.split("|")) if ats in sources.BOARDS else ""})
    openings = [{"date_found": today.isoformat(), "company": j["company"], "title": j["title"], "location": j["location"],
                 "posted": j["posted"], "source": j["via"], "url": j["url"], "id": j["id"],
                 "score": "" if "unscored" in j else j["shortlist"]["score"],
                 "why": why(j) +
                        (f" | AI fit {j['eval']['score']}: " + "; ".join(j["eval"]["reasons"]) if "eval" in j else "")}
                for j in jobs]
    return company_rows, openings


def sync(companies, jobs, today, required):
    """Push companies and openings to the Google Sheet.
    required (find, the sheet is the delivery): a missing URL or any failure stops the run before state is saved,
    so the openings are retried next run. Otherwise (prepare, email is the delivery): skipped or printed, never fatal."""
    url = os.environ.get("SHEET_WEBHOOK_URL")
    if not url:
        if required:
            sys.exit("SHEET_WEBHOOK_URL is not set: find delivers openings to the Google Sheet (README, Google Sheet)")
        return
    company_rows, openings = rows(companies, jobs, today)
    try:
        resp = common.http_json(url, {"token": os.environ.get("SHEET_TOKEN", ""), "companies": company_rows, "openings": openings},
                         timeout=300)  # the script rebuilds the day groups each run; Apps Script allows up to 6 minutes
        if not (isinstance(resp, dict) and resp.get("ok")):
            raise ValueError(f"sheet refused the update: {resp}")
        print(f"sheet: {resp}")
    except (urllib.error.URLError, TimeoutError, ValueError) as e:  # ValueError: a sign-in page instead of JSON, or ok=false
        if required:
            raise RuntimeError(f"sheet: update failed, state not saved: {e}") from e
        print(f"sheet: update failed: {e}")
