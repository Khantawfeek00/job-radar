"""Shared by every step and source: paths, .env, JSON over HTTP, and the job record."""
import html
import json
import os
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
STATE = ROOT / "state"
OUT = ROOT / "out"
PAUSE = 1.0  # seconds between career-site requests: polite, and keeps the runner's IP unremarkable
# local runs: keys from the git-ignored .env (KEY=value lines); real environment variables win, so Actions secrets are untouched
for _line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines() if (ROOT / ".env").exists() else []:
    _k, _sep, _v = _line.partition("=")
    if _sep and not _k.strip().startswith("#") and not _v.strip().startswith("PASTE_"):
        os.environ.setdefault(_k.strip(), _v.strip().strip('"'))


def load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(path, data):
    path.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")


def http_json(url, body=None, headers=None, timeout=60):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 method="GET" if body is None else "POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": "Mozilla/5.0 (compatible; job-radar/1.0)", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:  # an HTML page (sign-in, error, block): say what it says
        page = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
        raise json.JSONDecodeError(f"not JSON, got: {' '.join(strip_html(page).split())[:300]}", e.doc, e.pos) from None


def has_any(text, words):
    t = (text or "").lower()
    return any(re.search(rf"\b{re.escape(w.lower())}\b", t) for w in words)


def job_key(company, title, location):
    # company+title+location, not Google's job_id: the same posting re-listed by another board stays one job
    return re.sub(r"\s+", " ", f"{company}|{title}|{location}".lower()).strip()


def strip_html(s):
    """HTML -> text, one line per paragraph or list item (the shortlist score reads "Requirements" headings by line)."""
    s = re.sub(r"(?i)<\s*(?:br|/p|/li|li|/h\d|/div|/ul|/tr)\b[^>]*>", "\n", html.unescape(html.unescape(s or "")))
    lines = (re.sub(r"[ \t\xa0]+", " ", line).strip() for line in re.sub(r"<[^>]+>", " ", s).splitlines())
    return "\n".join(line for line in lines if line)


def new_job(company, title, location, posted, url, via, description="", **extra):
    """The record every source returns. posted: "2026-12-14", "5 hours ago" or "" if unknown.
    extra: detail = URL the source's describe() reads later, only if the job passes the filters;
           links = other apply links (they can add companies);
           unscored = why its text is too thin for a score; the sheet shows this instead."""
    return {"id": job_key(company, title, location), "title": title, "company": company, "location": location,
            "posted": posted, "via": via, "url": url, "description": description, **extra}
