"""Keeps state/companies.json to the companies that hire in your places, whatever the role. No key, no AI.
Checks a public list of about 22,600 career sites on Greenhouse, Lever, Ashby and Workday: adds those hiring in your
places, removes those that no longer are. Companies on no public list (SmartRecruiters, added by hand) are never removed.

  python find_companies.py        check every site that is due (AGAIN); stop it any time,
                                  the next run goes on where this one stopped
  python find_companies.py 100    check only 100 of them, as a quick try

out/scan.json keeps when each site was checked and what it showed. Each run that changes the list adds a version to
state/company_versions.json (v1, v2, ...). The dashboard runs it in the background (Workflows, Find companies), on this
computer, so no GitHub minutes, and sends each new version to GitHub, where the daily runs read it."""
import datetime as dt
import itertools
import re
import sys
import time
import urllib.error
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import common
import radar
import sources

LIST = "https://raw.githubusercontent.com/Riley-Dorrington/job-board-aggregator/main/data/{}_companies.json"
REF = {"greenhouse": r"[\w-]+", "lever": r"[\w.-]+", "ashby": r"[\w.-]+", "workday": r"[\w.-]+\|wd\d+\|[\w.-]+"}
SCAN = common.OUT / "scan.json"
VERSIONS = common.STATE / "company_versions.json"
# days until a site is checked again: hiring ones soon, to notice when they stop; dead boards hardly ever
AGAIN = {"hiring": 7, "not hiring": 30, "blocked": 30, "closed": 90}


def sites():
    """Every site in the public lists, platforms taken in turn so that no platform gets all the requests."""
    lists = []
    for name, ref in REF.items():
        refs = [str(r).lower() if name == "greenhouse" else str(r) for r in common.http_json(LIST.format(name))]
        lists.append([f"{name}:{r}" for r in dict.fromkeys(refs) if re.fullmatch(ref, r)])
    return [key for keys in itertools.zip_longest(*lists) for key in keys if key]


def hiring(key, profile, today):
    """Whether the site has a job in your places. Raises if it cannot be read."""
    time.sleep(0.5)  # 4 at a time, so about 5 requests a second, spread over 4 platforms
    name, _, ref = key.partition(":")
    jobs = sources.BOARDS[name].board(ref, ref, profile, today)
    return any(radar.place_ok(j["location"], profile["career_site_locations"]) for j in jobs)


def name_of(key):
    name, _, ref = key.partition(":")
    if name == "greenhouse":  # only Greenhouse's feed says the company's own name
        jobs = common.http_json(f"https://boards-api.greenhouse.io/v1/boards/{ref}/jobs")["jobs"]
        own = "".join(c for c in (jobs[0].get("company_name") if jobs else "") or "" if c.isprintable()).strip()
        if own:  # some hold invisible characters
            return own
    return re.sub(r"[-_.]+", " ", ref.split("|")[0]).title()


def main(limit=None):
    profile = common.load(common.ROOT / "profile.json", None)
    companies = common.load(common.STATE / "companies.json", {})
    checked, today = common.load(SCAN, {}), dt.date.today()
    known = {key.lower(): key for key in companies}
    due = lambda k: k not in checked or checked[k]["day"] < (today - dt.timedelta(days=AGAIN[checked[k]["status"]])).isoformat()
    todo = sorted(filter(due, sites()), key=lambda k: checked.get(k, {}).get("day", ""))[:limit]  # never checked first
    print(f"{len(todo)} career sites to check; the others are not due yet")
    count, change, pool = Counter(), Counter(), ThreadPoolExecutor(4)
    common.OUT.mkdir(exist_ok=True)
    try:
        for i, (key, result) in enumerate([(k, pool.submit(hiring, k, profile, today)) for k in todo], 1):
            try:
                status = "hiring" if result.result() else "not hiring"
                if status == "hiring" and key.lower() not in known:
                    companies[key] = {"name": name_of(key), "fails": 0, "added": today.isoformat()}
                    known[key.lower()] = key
                    change["added"] += 1
                    common.save(common.STATE / "companies.json", companies)  # at once: stopping early loses nothing
                    print(f"added {companies[key]['name']} ({key})")
            except urllib.error.HTTPError as e:
                if e.code in (403, 429) and not key.startswith("workday:"):  # the whole platform: stop, go on later
                    sys.exit(f"{key.split(':')[0]} asks to slow down ({e}). Run it again later: it goes on from here")
                status = "closed" if e.code in (404, 410) else "blocked" if e.code in (403, 429) else "failed"
            except (OSError, ValueError, KeyError) as e:  # gone wrong this time: checked again next run
                status = "failed"
                print(f"{key}: {e}")
            count[status] += 1
            if status in ("not hiring", "closed") and key.lower() in known:
                print(f"removed {companies.pop(known.pop(key.lower()))['name']} ({key}): {status} in your places")
                change["removed"] += 1
                common.save(common.STATE / "companies.json", companies)
            if status != "failed":
                checked[key] = {"day": today.isoformat(), "status": status}
            if i % 100 == 0 or i == len(todo):
                common.save(SCAN, checked)
                print(f"{i} of {len(todo)} checked: {dict(count)}")
    finally:
        common.save(SCAN, checked)
        pool.shutdown(cancel_futures=True)  # Ctrl+C or an error: do not read the rest
    versions = common.load(VERSIONS, [])
    if change:
        versions.append({"version": len(versions) + 1, "date": today.isoformat(), "companies": len(companies),
                         "added": change["added"], "removed": change["removed"]})
        common.save(VERSIONS, versions)
    print(f"done: {count['hiring']} hiring in your places, {change['added']} added, {change['removed']} removed. "
          f"Company list v{len(versions)}: {len(companies)} companies")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
