"""Job sources: one file each, found by file name. To add one, add a file here; no other file changes.

A source reads one place and returns jobs (common.new_job). It does not filter, score, dedupe or save: radar.py does that
for every source. A file defines:

  DAILY = True           part of the scheduled run; False = only when named (python radar.py find <name>)

and one of these:

  search(profile)        one search that returns jobs. Optional DAYS = oldest job to keep (default: career_site_days)

  board(ref, name, profile, today)   all jobs of one company, called for each "<file name>:<ref>" in state/companies.json
  LINK                   regex for this platform's job links; its groups joined by "|" are the company's ref
  PORTAL                 the company's careers page, with {0}, {1}... for the parts of ref

A board may also define describe(job), for jobs with a "detail" URL, and from_link(link, ref, name), when one job cannot
be picked out of board(). Files starting with "_" are helpers, not sources.
"""
import importlib
import pkgutil

ALL = {m.name: importlib.import_module(f"{__name__}.{m.name}")
       for m in pkgutil.iter_modules(__path__) if not m.name.startswith("_")}
BOARDS = {name: src for name, src in ALL.items() if hasattr(src, "board")}


def company_key(link):
    """The companies.json key of the career site behind a job link, or None."""
    for name, src in BOARDS.items():
        m = src.LINK.search(link or "")
        if m:
            return f"{name}:{'|'.join(m.groups())}"
    return None
