"""Companies on Greenhouse: public job board API, no key."""
import re

import common

LINK = re.compile(r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_(?:app|board)\?for=)?(?!embed/)([\w-]+)")
PORTAL = "https://job-boards.greenhouse.io/{0}"


def board(ref, name, profile, today):
    feed = f"https://boards-api.greenhouse.io/v1/boards/{ref}/jobs"
    return [common.new_job(name, j["title"], (j.get("location") or {}).get("name", ""),
                           (j.get("first_published") or j.get("updated_at") or "")[:10], j["absolute_url"], "Greenhouse",
                           detail=f"{feed}/{j['id']}")
            for j in common.http_json(feed)["jobs"]]


def describe(job):
    job["description"] = common.strip_html(common.http_json(job.pop("detail")).get("content"))
