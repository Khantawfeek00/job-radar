"""Companies on Ashby: public job board API, no key."""
import re

import common

DAILY = True
LINK = re.compile(r"jobs\.ashbyhq\.com/([\w.-]+)")
PORTAL = "https://jobs.ashbyhq.com/{0}"


def board(ref, name, profile, today):
    return [common.new_job(name, j["title"],
                           "; ".join([j.get("location") or ""] + [x.get("location", "") for x in j.get("secondaryLocations") or []]),
                           (j.get("publishedAt") or "")[:10], j["jobUrl"], "Ashby", j.get("descriptionPlain", ""))
            for j in common.http_json(f"https://api.ashbyhq.com/posting-api/job-board/{ref}")["jobs"]]
