"""Companies on Workday: each career site's own search, no key. Many sites answer scripts with 429; that is not worked
around, the company is skipped and dropped after a few runs."""
import datetime as dt
import re
import time

import common

DAILY = True
LINK = re.compile(r"([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)")
PORTAL = "https://{0}.{1}.myworkdayjobs.com/{2}"
API = "https://{0}.{1}.myworkdayjobs.com/wday/cxs/{0}/{2}"


def board(ref, name, profile, today):
    portal, api, jobs = PORTAL.format(*ref.split("|")), API.format(*ref.split("|")), {}
    for term in profile["search_terms"]:  # big companies list thousands of jobs: ask for the matching ones
        data = common.http_json(f"{api}/jobs", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": term})
        for j in data.get("jobPostings", []):
            path = j["externalPath"]
            jobs[path] = common.new_job(name, j["title"], j.get("locationsText", ""), posted_date(j.get("postedOn"), today),
                                        portal + path, "Workday", detail=api + path)
        time.sleep(common.PAUSE)
    return list(jobs.values())


def describe(job):
    info = common.http_json(job.pop("detail"))["jobPostingInfo"]
    job["title"] = info.get("title") or job["title"]
    job["location"] = "; ".join([info.get("location") or ""] + (info.get("additionalLocations") or []))
    job["description"] = common.strip_html(info.get("jobDescription"))


def from_link(link, ref, name):
    path = re.search(r"/job/[^?#]+", link)
    if not path:
        raise ValueError("not a Workday job page (no /job/ in the link)")
    path = path.group().rstrip("/").removesuffix("/apply")
    return common.new_job(name, "", "", "", link, "Workday", detail=API.format(*ref.split("|")) + path)


def posted_date(posted_on, today):
    """"Posted Today" / "Posted Yesterday" / "Posted 3 Days Ago" / "Posted 30+ Days Ago" -> ISO date."""
    m = re.search(r"(\d+)\+? Days? Ago", posted_on or "")
    days = 0 if "Today" in (posted_on or "") else 1 if "Yesterday" in (posted_on or "") else int(m.group(1)) if m else None
    return "" if days is None else (today - dt.timedelta(days=days)).isoformat()
