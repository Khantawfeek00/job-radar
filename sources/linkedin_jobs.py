"""LinkedIn job listings, as Google Jobs shows them (through SerpApi). Never opens LinkedIn, so no account or IP is at risk.
Costs one search per search term."""
from sources._serpapi import google
from sources.google_jobs import to_job

DAILY = False
DAYS = 2


def search(profile):
    on_linkedin = lambda o: "linkedin.com/jobs" in (o.get("link") or "")
    found = [to_job(r, on_linkedin) for term in profile["search_terms"]
             for r in google(engine="google_jobs", q=f"{term} linkedin").get("jobs_results", [])]
    jobs = [job for job in found if job and "linkedin.com/jobs" in job["url"]]
    for job in jobs:
        job["url"] = job["url"].split("?")[0]  # the rest is tracking
    return jobs
