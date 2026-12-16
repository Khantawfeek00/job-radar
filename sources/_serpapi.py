"""Google results through SerpApi (key SERPAPI_API_KEY; the free plan is 250 searches a month)."""
import os
import urllib.parse

import common


def google(**params):
    key = os.environ.get("SERPAPI_API_KEY")
    if not key:
        raise RuntimeError("SERPAPI_API_KEY is not set")
    data = common.http_json("https://serpapi.com/search?" + urllib.parse.urlencode(
        {"location": "India", "gl": "in", "hl": "en", "api_key": key} | params), timeout=120)  # some searches take over a minute
    if "error" in data and "hasn't returned any results" not in data["error"]:
        raise RuntimeError(f"SerpApi: {data['error']}")  # bad key or quota
    return data
