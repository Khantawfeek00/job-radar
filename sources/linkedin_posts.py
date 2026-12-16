"""LinkedIn "we are hiring" posts, as Google shows them (through SerpApi). Never opens LinkedIn, so no account or IP is at
risk. Google gives only the first lines of a post, so posts get no score. Costs one search per search term."""
import datetime as dt
import re

import common
from sources._serpapi import google

DAILY = False
DAYS = 7
SEEKER = re.compile(r"\b(open ?to ?work|actively (applying|looking|seeking)|(looking|searching) for (a |an |my )?(new |next )?"
                    r"(job|role|opportunit|position)|seeking (a |an )?(new )?(job|role|opportunit|position))", re.I)


def search(profile):
    jobs = {}
    for term in profile["search_terms"]:
        results = google(engine="google", q=f"site:linkedin.com/posts hiring {term} India", tbs="qdr:w")  # past week
        for r in results.get("organic_results", []):
            post = re.search(r"linkedin\.com/posts/.*-(\d{19})(?!\d)", r.get("link", ""))
            title, text = r.get("title", ""), r.get("snippet", "")
            if not post or SEEKER.search(f"{title} {text}"):  # not a post, or someone looking for a job
                continue
            if not common.has_any(title, profile["title_include"]):  # "Priya S.'s Post": the role is in the text
                title = text[:120]
            places = [p for p in profile["locations"] if common.has_any(f"{title} {text}", [p])]
            job = common.new_job(r.get("source", "").removeprefix("LinkedIn").strip(" ·") or "LinkedIn post", title,
                                 ", ".join(p.title() for p in places) or "India?", post_date(post[1]),
                                 r["link"].split("?")[0], "LinkedIn post", f"{r.get('title', '')}\n{text}",
                                 unscored="Open the post: only its first lines are known")
            job["id"] = f"linkedin-post|{post[1]}"  # its preview text changes between searches
            jobs[job["id"]] = job
    return list(jobs.values())


def post_date(post_id):
    """LinkedIn post ids start with the publish time (ms since 1970, above the low 22 bits)."""
    return dt.datetime.fromtimestamp((int(post_id) >> 22) / 1000, dt.timezone.utc).date().isoformat()
