"""Finds companies that hire in India on Greenhouse, through Google (SerpApi). It returns no openings itself: its links
add the companies to state/companies.json, and sources/greenhouse.py reads their jobs in the same run, with the exact
place and date that Google lacks. Costs one search per run."""
import random
import re

import common
from sources._serpapi import google

# One role and one place per search: with (site:a OR site:b), a list of cities or "past week", Google returned nothing.
ROLES = ["software engineer", "backend engineer", "java engineer"]
PLACES = ["India", "Bengaluru", "Bangalore", "Hyderabad", "Pune", "Mumbai", "Gurugram", "Gurgaon", "Noida", "Chennai"]
COMPANY = re.compile(r"^Job Application for .+ at (.+?)(?<!\.\.)$")  # no match if Google cut the title off with "..."


def search(profile):
    # random: the same search finds the same companies, so each run tries another one
    q = f"site:job-boards.greenhouse.io {random.choice(ROLES)} {random.choice(PLACES)}"
    print(f"greenhouse_search: {q}")
    jobs = []
    for r in google(engine="google", q=q).get("organic_results", []):
        name = COMPANY.search(r.get("title", ""))
        # no title: radar.py never lists it as an opening, it only follows the link to the company
        jobs.append(common.new_job(name[1] if name else "", "", "", "", r.get("link", ""), "Greenhouse", links=[r.get("link", "")]))
    return jobs
