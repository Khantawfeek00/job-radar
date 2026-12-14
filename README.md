# Job radar

Three times a day, GitHub Actions searches Google Jobs (via SerpApi) for fresh roles that match your resume
and emails you the best ones with apply links (Workday links are preferred and marked).
The free no-AI workflow ranks jobs by your resume skills; the AI workflow (run by hand) adds a Gemini fit score
and a tailored resume PDF per job.
You click apply and submit yourself: no bot ever logs in to a job portal, so there is nothing to ban or re-authenticate.

## Who does what (use cases)

Round shapes are what the system does; circles are who starts it; boxes on the right are outside services.
A dotted "include" arrow means the left use case always does the right one.

```mermaid
flowchart LR
    you(("👤<br/>You"))
    cron(("⏰<br/>GitHub Actions<br/>schedule"))
    apply(["Apply on the company site<br/>using links from the email"])

    subgraph sys["Job radar (GitHub repo)"]
        direction TB
        edit(["Edit resume and profile"])
        basic(["Run no-AI workflow<br/>3x a day, free"])
        ai(["Run AI workflow<br/>on demand"])
        search(["Search fresh jobs"])
        filter(["Filter: date, title,<br/>location, years, seen"])
        rank(["Rank by resume skills"])
        tailor(["Score fit and<br/>tailor resume PDF"])
        mail(["Email digest"])
        state(["Remember emailed jobs"])
    end

    serp[["SerpApi<br/>Google Jobs"]]
    gemini[["Gemini"]]
    gmail[["Gmail"]]

    you --- edit
    you --- apply
    you --- ai
    you --- basic
    cron --- basic

    basic -. include .-> search
    basic -. include .-> rank
    basic -. include .-> mail
    ai -. include .-> search
    ai -. include .-> tailor
    ai -. include .-> mail
    search -. include .-> filter
    mail -. include .-> state

    search --- serp
    tailor --- gemini
    mail --- gmail
```

## One run, step by step

```mermaid
flowchart TD
    A["GitHub Actions<br/>no AI: 09:00, 14:00, 19:00 IST<br/>AI: when you click Run workflow"] --> B["Search Google Jobs via SerpApi<br/>2 searches: search_terms in Bengaluru"]
    B --> C{"Keep the job?<br/>posted within 2 days<br/>title words and location fit<br/>title asks at most max_years<br/>not emailed in last 45 days"}
    C -- no --> X["Skip"]
    C -- yes --> D{"Which workflow?"}
    D -- "no AI (free)" --> E["Count resume skills<br/>found in the job text"]
    E --> F["Top 10 by skill count"]
    D -- AI --> G["Gemini: fit score 0-100,<br/>reasons, pitch, resume edits"]
    G --> H["Keep score >= 70, top 10"]
    H --> I["Guard edits: numbers unchanged,<br/>no new skills"]
    I --> J["One-page tailored PDF per job"]
    F --> K["Email digest to your Gmail"]
    J --> K
    K --> L["Save state/seen.json to the repo"]
    K --> M["You open the link and apply"]
```

## Two workflows

| Workflow | When | Uses | Email |
|---|---|---|---|
| `job-radar (no AI)` (`radar-basic.yml`) | 3x a day + Run workflow | SerpApi, Gmail | jobs ranked by how many of your resume skills the job text mentions |
| `job-radar (AI)` (`radar.yml`) | Run workflow only | SerpApi, Gemini, Gmail, LaTeX | Gemini fit score, pitch, tailored PDF per job |

Both share `state/seen.json` and one concurrency group, so a job is emailed once whichever mode finds it.
No-AI ranking cannot judge seniority from the job text; it only drops titles that ask for more than `max_years`
(for example "10+ yrs" when `max_years` is 5).

## Flow (AI workflow)

1. Search: 2 Google Jobs searches per run (`profile.json` > `search_terms`, `search_location`).
2. Filter, no LLM: posted within 2 days (jobs with no date are kept and scored once), title include/exclude words,
   title asks for at most `max_years` years ("10+ yrs", "6-9 Years"), location words, not seen in the last 45 days.
3. Score and tailor: Gemini (`gemini-4-hydrogen`) returns a 0-100 fit score, reasons, missing keywords, a short pitch and resume edits.
   At most `max_evals` jobs per run; the rest wait for the next run.
4. Guard: `resume/render.py` keeps only safe edits. Bullets and summary may be reworded, but every number must stay the same.
   Skills may be reordered, never added. All text is LaTeX-escaped and pdflatex runs without shell escape.
5. Render: one-page PDF per job; if a tailored version breaks one page, the base resume is attached instead.
6. Email: the top `top_n` jobs with score >= `min_score`, sent to your own Gmail.
7. State: `state/seen.json` is committed back to the repo, only after the email is sent.

## Setup (one time)

1. Create a **private** GitHub repo and push this folder to it.
2. Get the keys:
   - SerpApi: sign up at serpapi.com. The free plan (250 searches/month) covers 3 runs x 2 searches x 30 days = 180.
   - Gemini: create an API key in Google AI Studio. `gemini-4-hydrogen` has a free tier; `gemini-4-neon` needs billing (set `GEMINI_MODEL` to switch).
   - Gmail: turn on 2-Step Verification, then create an App Password (Google Account > Security > App passwords).
3. Repo > Settings > Secrets and variables > Actions > New repository secret:
   `SERPAPI_API_KEY`, `GEMINI_API_KEY`, `GMAIL_USER` (your Gmail address), `GMAIL_APP_PASSWORD`.
   Optional variable `GEMINI_MODEL` to switch models.
4. Actions tab > job-radar (no AI) > Run workflow, to test once by hand. `GEMINI_API_KEY` is needed only for the AI workflow.

## Run locally

Keys go in `.env` (git-ignored, one `KEY=value` per line): `SERPAPI_API_KEY`, and for a full run
`GEMINI_API_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`. Real environment variables override `.env`.

```
python -m unittest -v
python radar.py --dry-run      # needs SERPAPI_API_KEY only; prints fresh matching jobs, sends nothing, saves nothing
python radar.py --preview      # full run, email written to out/digest.html, nothing sent or saved
python radar.py --no-ai        # no Gemini, no PDFs; needs SERPAPI_API_KEY, GMAIL_USER, GMAIL_APP_PASSWORD
python radar.py                # full run; needs all four keys and pdflatex
python resume/render.py resume/resume.json out/Tawfeek_Khan_Resume   # base resume PDF
```

## Change what it looks for

- Resume content: `resume/resume.json` (the only source of facts Gemini may use).
- Roles, locations, thresholds, `max_years`: `profile.json`. Each extra search term costs 90 SerpApi searches a month.
- Schedule: `.github/workflows/radar-basic.yml` (cron is UTC; 30 3,8,13 = 09:00, 14:00, 19:00 IST).
  Schedule only one workflow: two schedules would use 360 SerpApi searches a month, over the free 250.

## Costs and limits

- GitHub Actions: a private repo gets 2,000 free minutes a month; one run takes a few minutes, mostly installing LaTeX.
- SerpApi: free plan is a hard cap. If it runs out, the run fails and GitHub emails you; nothing is lost.
- Gemini: the `gemini-4-hydrogen` free tier allows 20 calls a day. `max_evals` is 6, so 3 runs use 18. Unscored jobs wait for the next run.
- Google Jobs dates are relative ("5 hours ago"), so "fresh" means up to 2 days old.
