"""Adds Greenhouse companies that hire for your roles in your places to state/companies.json. No key, no AI, no tokens.

  python find_companies.py        check the whole public list (about 8,300 names, 30 minutes)
  python find_companies.py 100    check only the first 100, as a quick try

Run it on your computer about once a month; the workflows then read the companies it added."""
import re
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor

import common
import radar

LIST = "https://raw.githubusercontent.com/Riley-Dorrington/job-board-aggregator/main/data/greenhouse_companies.json"


def check(slug, profile):
    """"closed" (no such board), "no match", or the company's name if it has a fitting role in your places."""
    time.sleep(0.5)  # 4 at a time, so about 5 requests a second
    try:
        jobs = common.http_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")["jobs"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return "closed", None
        raise
    fits = any(radar.title_ok(j["title"], profile) and
               radar.place_ok((j.get("location") or {}).get("name"), profile["career_site_locations"]) for j in jobs)
    if not fits:
        return "no match", None
    name = "".join(c for c in jobs[0].get("company_name") or "" if c.isprintable()).strip()  # some hold invisible characters
    return "match", name or slug


def main(limit=None):
    profile = common.load(common.ROOT / "profile.json", None)
    companies = common.load(common.STATE / "companies.json", {})
    slugs = sorted({s.lower() for s in common.http_json(LIST) if re.fullmatch(r"[\w-]+", str(s))})[:limit]
    count = {"closed": 0, "no match": 0, "match": 0, "failed": 0}
    pool = ThreadPoolExecutor(4)
    try:
        for i, (slug, result) in enumerate([(s, pool.submit(check, s, profile)) for s in slugs], 1):
            try:
                status, name = result.result()
            except radar.READ_ERRORS as e:
                if getattr(e, "code", None) in (403, 429):
                    sys.exit(f"Greenhouse asks to slow down ({e}); try again later")
                status, name = "failed", None
                print(f"{slug}: {e}")
            count[status] += 1
            if name and f"greenhouse:{slug}" not in companies:
                companies[f"greenhouse:{slug}"] = {"name": name, "fails": 0}
                common.save(common.STATE / "companies.json", companies)  # at once: stopping early loses nothing
                print(f"added {name}")
            if i % 500 == 0:
                print(f"{i} of {len(slugs)}")
    finally:
        pool.shutdown(cancel_futures=True)  # Ctrl+C or an error: do not read the rest
    print(f"checked {len(slugs)}: {count}; {len(companies)} companies on your list")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
