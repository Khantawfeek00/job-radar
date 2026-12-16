"""Google Jobs through SerpApi: every job board except blocked_sources. Costs one search per search term.
Its apply links also add new companies to state/companies.json, which the free sources then read."""
import common
from sources._serpapi import google

DAILY = False
DAYS = 2


def search(profile):
    blocked = lambda o: common.has_any(f"{o.get('title', '')} {o.get('link', '')}", profile["blocked_sources"])
    found = (to_job(r, lambda o: not blocked(o)) for term in profile["search_terms"]
             for r in google(engine="google_jobs", q=term).get("jobs_results", []))
    return [job for job in found if job]


def to_job(r, wanted):
    """One Google Jobs result -> job, with the best of its wanted apply links (Workday first). None if it has none."""
    links = r.get("apply_options") or []
    options = [o for o in links if wanted(o)]
    if not options and (links or not wanted({"title": r.get("via", "")})):
        return None
    best = next((o for o in options if "myworkdayjobs.com" in (o.get("link") or "")), (options or [{}])[0])
    highlights = "\n".join(f"{h.get('title', '')}: " + "; ".join(h.get("items", [])) for h in r.get("job_highlights") or [])
    return common.new_job(r.get("company_name", ""), r.get("title", ""), r.get("location", ""),
                          (r.get("detected_extensions") or {}).get("posted_at", ""),
                          best.get("link") or r.get("share_link", ""),
                          best.get("title") or r.get("via", "").removeprefix("via ").strip(),
                          (r.get("description", "") + "\n\n" + highlights).strip(),
                          links=[o.get("link") for o in links])
