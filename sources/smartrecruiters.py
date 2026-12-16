"""Companies on SmartRecruiters: public postings API, no key. The feed filters to India itself."""
import re
import time

import common

DAILY = True
LINK = re.compile(r"jobs\.smartrecruiters\.com/([\w-]+)")
PORTAL = "https://jobs.smartrecruiters.com/{0}"


def board(ref, name, profile, today):
    jobs, offset, total = [], 0, 1
    while offset < total:  # big boards page past 100
        data = common.http_json(f"https://api.smartrecruiters.com/v1/companies/{ref}/postings?country=in&limit=100&offset={offset}")
        total, offset = data["totalFound"], offset + 100
        jobs += [common.new_job(name, j["name"], (j.get("location") or {}).get("fullLocation", ""),
                                (j.get("releasedDate") or "")[:10], f"https://jobs.smartrecruiters.com/{ref}/{j['id']}",
                                "SmartRecruiters", detail=j["ref"]) for j in data["content"]]
        if offset < total:
            time.sleep(common.PAUSE)
    return jobs


def describe(job):
    sections = common.http_json(job.pop("detail"))["jobAd"].get("sections", {})
    job["description"] = "\n".join(common.strip_html(sec.get("text")) for sec in sections.values())
