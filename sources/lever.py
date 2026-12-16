"""Companies on Lever: public postings API, no key."""
import datetime as dt
import re

import common

DAILY = True
LINK = re.compile(r"jobs\.lever\.co/([\w.-]+)")
PORTAL = "https://jobs.lever.co/{0}"


def board(ref, name, profile, today):
    return [common.new_job(name, j["text"], (j.get("categories") or {}).get("location") or "",
                           dt.datetime.fromtimestamp(j["createdAt"] / 1000, dt.timezone.utc).date().isoformat(),
                           j["hostedUrl"], "Lever",
                           " ".join([j.get("descriptionPlain", "")] +
                                    [f"{li.get('text', '')}: {common.strip_html(li.get('content'))}" for li in j.get("lists", [])]))
            for j in common.http_json(f"https://api.lever.co/v0/postings/{ref}?mode=json")]
