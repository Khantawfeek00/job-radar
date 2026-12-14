# Job radar

Three times a day, GitHub Actions collects fresh roles that match your resume, scores each one, and adds them to a
Google Sheet with apply links: your list for tracking applications. Email is only for AI runs, which send tailored resumes.
Jobs come from two sources:

- **Company career sites (free, no key, no quota):** the public job feeds of companies on Greenhouse, Lever, Ashby,
  SmartRecruiters and Workday, listed in `state/companies.json` (89, each checked to have openings in India: Okta,
  Freshworks, Swiggy, Bosch, Tekion, Zeta, Razorpay, Groww, Meesho, Paytm, Smartsheet, Fivetran, Snowflake and more).
- **Google Jobs via SerpApi (off for now):** searches across job boards too. Every Greenhouse, Lever, Ashby, SmartRecruiters or Workday
  apply link it returns adds that company to `state/companies.json`, so the free list grows by itself. LinkedIn and
  Naukri listings are dropped (`blocked_sources`). The code stays; set `"use_serpapi": true` in `profile.json`
  and add the `SERPAPI_API_KEY` secret to turn it on.

Jobs anywhere in India count (`career_site_locations`: India, IND and 40 Indian cities).

**Where the job links are:** the Google Sheet's **Openings** tab, "Apply link" column, one row per job, newest day
first, with Status (To apply / Applied / Skipped), Outcome and Notes for you to fill in. The **Companies** tab lists
every company with its career portal. Set the sheet up once (below).

Every job gets a **shortlist score** (below). The free no-AI workflow writes every job to the sheet with that score;
the AI workflow (run by hand) adds a Gemini fit score and emails you a tailored resume PDF per job.
You click apply and submit yourself: no bot ever logs in to a job portal, so there is nothing to ban or re-authenticate.

## How it works

Read top to bottom: each arrow is one step of a run, numbered in order. The `alt` box shows where the two workflows differ.

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant GA as GitHub Actions<br/>radar.py
    participant Repo as Repo<br/>state/
    participant Sites as Career sites<br/>Greenhouse, Lever, Ashby,<br/>SmartRecruiters, Workday
    participant Serp as SerpApi<br/>Google Jobs
    participant Gem as Gemini
    participant Mail as Gmail
    participant Sheet as Google Sheet

    Note over You,GA: no AI: runs by itself at 09:00, 14:00, 19:00 IST<br/>AI: runs only when you click Run workflow
    You->>GA: Run workflow (optional for no AI)
    GA->>Repo: read seen.json, companies.json, profile.json, resume.json
    opt use_serpapi true (off for now)
        GA->>Serp: 2 searches (search_terms in India)
        Serp-->>GA: job listings, LinkedIn and Naukri dropped
        GA->>GA: add career sites found in apply links to companies.json
    end
    loop each company in companies.json, 1 second apart
        GA->>Sites: read public job feed (no key)
        Sites-->>GA: all openings
    end
    Note over GA: keep a job only if: posted in the last 2 days (career sites: 7),<br/>title fits, located in India, title asks at most max_years,<br/>not listed in the last 45 days
    GA->>Sites: fetch full description of kept jobs only

    alt no-AI workflow (free)
        GA->>GA: shortlist score each job
        GA->>Sheet: every opening, best first (no email)
    else AI workflow
        loop best shortlist scores first, no knock-outs, at most max_evals (6)
            GA->>Gem: resume + job description
            Gem-->>GA: fit score, reasons, pitch, resume edits
        end
        GA->>GA: keep score 70 or more, top 10
        GA->>GA: guard edits, build a one-page PDF per job
    end

        GA->>Mail: email with the tailored PDFs
        Mail-->>You: tailored resumes + apply links
        GA->>Sheet: same openings with AI fit (if the sheet is set up)
    end

    GA->>Repo: commit seen.json and companies.json (only after the sheet or email got the jobs)
    You->>Sheet: open an apply link, apply, set Status and Outcome
```

## Two workflows

| Workflow | When | Uses | You get |
|---|---|---|---|
| `job-radar (no AI)` (`radar-basic.yml`) | 3x a day + Run workflow | career sites, Google Sheet (+ SerpApi if on) | every opening in the sheet, with shortlist score; no email |
| `job-radar (AI)` (`radar.yml`) | Run workflow only | career sites, Gemini, Gmail, LaTeX, sheet optional (+ SerpApi if on) | email: Gemini fit, pitch, tailored PDF per job |

Both share `state/seen.json` and one concurrency group, so a job is listed once whichever mode finds it.
Titles that ask for more than `max_years` ("10+ yrs") are dropped before scoring; years asked in the job text are a
shortlist-score knock-out.

## Flow (AI workflow)

1. Collect: every career site in `state/companies.json`, plus 2 Google Jobs searches if `SERPAPI_API_KEY` is set
   (`profile.json` > `search_terms`, `search_location`).
2. Filter, no LLM: posted within 2 days, or `career_site_days` (7) for career sites, whose jobs are not reposted daily
   (jobs with no date are kept and scored once); title include/exclude words; title asks for at most `max_years` years
   ("10+ yrs", "6-9 Years"); location words (`career_site_locations` for career sites, which list jobs worldwide);
   not seen in the last 45 days.
3. Score and tailor: Gemini (`gemini-4-hydrogen`) returns a 0-100 fit score, reasons, missing keywords, a short pitch and resume edits.
   At most `max_evals` jobs per run; the rest wait for the next run.
4. Guard: `resume/render.py` keeps only safe edits. Bullets and summary may be reworded, but every number must stay the same.
   Skills may be reordered, never added. All text is LaTeX-escaped and pdflatex runs without shell escape.
5. Render: one-page PDF per job; if a tailored version breaks one page, the base resume is attached instead.
6. Email: the top `top_n` jobs with score >= `min_score`, sent to your own Gmail.
7. State: `state/seen.json` is committed back to the repo, only after the email is sent.

## Shortlist score

`shortlist.py` estimates how likely a recruiter or ATS screen shortlists you for a job. Free, no AI, same rules every run.
The keyword table and the required/preferred detection come from the `tailor-resume-to-jd` skill
(`jd_keywords.py` in the Resume repo), so it measures the coverage your tailored resume is checked against.

| Part | Weight | How it is measured |
|---|---|---|
| Required skills | 55% | Job keywords under "Requirements / Must have" (or named 2+ times) that `resume.json` proves. Few required keywords are blended with overall coverage, so "1/1" is not 100%. |
| All skills | 15% | Every known keyword in the job, preferred ones included |
| Experience | 15% | Years asked vs yours (computed from `resume.json`, internships left out): within yours 100, +1 year 70, +2 years 40 |
| Title | 10% | "Senior", "Sr", "III", "3" in the title: 60, otherwise 100 |
| Freshness | 5% | Posted 0-2 days ago 100, 3-7 days 50, older 0 |

**Knock-outs** cap the score at 30: the job asks more than your years + 2, or it is built on a language you lack
(Go, Python, C++, C#, Node.js, ...) and never mentions Java.
**Bands:** High 75+, Medium 55-74, Low below 55. All bands go to the sheet (the score cell is green, yellow or grey),
so you can filter, and so Low rows still count when you tune the score.
The AI workflow skips Gemini for knocked-out jobs and gives Gemini the same rubric, starting from the keyword check.

The weights are a starting guess. To tune them: fill in `Status` and `Outcome` (shortlisted / rejected / no reply); both
are already in the Openings tab. After 30-50 applications, compare shortlist rates per band; if Medium does as well as High,
change the weights or cut-offs in `shortlist.py`.

## Google Sheet (needed for the no-AI workflow)

`sheets/Code.gs` turns a Google Sheet into a small endpoint the radar posts to after each run. No Google Cloud project,
no service account: the script runs as you, inside your sheet.

1. Create a Google Sheet (any name). Extensions > Apps Script. Replace `Code.gs` with this repo's `sheets/Code.gs`. Save.
2. Project Settings (gear) > Script properties > Add: `RADAR_TOKEN` = a long random string (a password only the radar knows).
3. Deploy > New deployment > type **Web app**. Execute as: **Me**. Who has access: **Anyone**. Deploy, allow access,
   copy the web app URL (`https://script.google.com/macros/s/.../exec`).
   "Anyone" only means the URL needs no Google sign-in; every request without the right token is refused.
4. Repo secrets: `SHEET_WEBHOOK_URL` = that URL, `SHEET_TOKEN` = the same random string.

Each run then rewrites the **Companies** tab (company, platform, career portal link, feed key, failed runs) and adds
the run's scored openings to the **Openings** tab: date found, company, title, location, posted, source, score, why,
apply link, job ID. Rows are sorted newest day first, then company, then score. Each day starts with a header row
("2026-12-15 · 11 openings") and its rows form a group: click the -/+ next to the header to fold or unfold that day.
Headers and groups are rebuilt every run, so folded days open again. A job found again updates its row and keeps its first date.
After changing `sheets/Code.gs`, paste it into Apps Script again and deploy a new version (Deploy > Manage deployments >
edit > Version: New version); the URL stays the same.
Status (new rows start as "To apply"), Outcome and Notes are yours: dropdowns, never overwritten, kept with their row.
Score is the shortlist score; "Why" holds its band, gaps and knock-outs (and the Gemini fit, after an AI run).
If the sheet is not set up or unreachable, the no-AI run fails before saving state, so its jobs come back next run;
GitHub emails you about the failed run. AI runs deliver by email and treat the sheet as optional.

## Setup (one time)

1. Create a **private** GitHub repo and push this folder to it.
2. Get the keys:
   - SerpApi (optional): sign up at serpapi.com. The free plan (250 searches/month) covers 3 runs x 2 searches x 30 days = 180.
     Skip it to use career sites only; you then lose job-board results and automatic discovery of new companies.
   - Gemini: create an API key in Google AI Studio. `gemini-4-hydrogen` has a free tier; `gemini-4-neon` needs billing (set `GEMINI_MODEL` to switch).
   - Gmail (AI workflow only): turn on 2-Step Verification, then create an App Password (Google Account > Security > App passwords).
3. Repo > Settings > Secrets and variables > Actions > New repository secret:
   `SHEET_WEBHOOK_URL` + `SHEET_TOKEN` (Google Sheet, needed). For the AI workflow also `GEMINI_API_KEY`,
   `GMAIL_USER` (your Gmail address), `GMAIL_APP_PASSWORD`. `SERPAPI_API_KEY` only with `use_serpapi`.
   Optional variable `GEMINI_MODEL` to switch models.
4. Actions tab > job-radar (no AI) > Run workflow, to test once by hand. `GEMINI_API_KEY` is needed only for the AI workflow.

## Run locally

Keys go in `.env` (git-ignored, one `KEY=value` per line): `SHEET_WEBHOOK_URL`, `SHEET_TOKEN`, and for AI runs
`GEMINI_API_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`. Real environment variables override `.env`.

```
python -m unittest -v
python radar.py --dry-run      # no keys needed; prints fresh matching jobs, sends nothing, saves nothing
python radar.py --preview      # full run, result written to out/digest.html, nothing sent or saved
python radar.py --no-ai        # no Gemini, no PDFs, no email; writes to the sheet (SHEET_WEBHOOK_URL, SHEET_TOKEN)
python radar.py                # full run; needs GEMINI_API_KEY, Gmail keys and pdflatex
python resume/render.py resume/resume.json out/Tawfeek_Khan_Resume   # base resume PDF
```

## Change what it looks for

- Resume content: `resume/resume.json` (the only source of facts Gemini may use).
- Roles, locations, thresholds, `max_years`, `career_site_days`, `career_site_locations`, `use_serpapi`,
  `blocked_sources`: `profile.json`.
  Each extra search term costs 90 SerpApi searches a month (and 1 more request per Workday site per run).
- Companies: `state/companies.json`. Add one by hand with the key from its apply link: `greenhouse:<slug>`
  (boards.greenhouse.io/<slug>), `lever:<slug>` (jobs.lever.co/<slug>), `ashby:<slug>` (jobs.ashbyhq.com/<slug>),
  `smartrecruiters:<company>` (jobs.smartrecruiters.com/<company>),
  `workday:<tenant>|<wdN>|<site>` (<tenant>.<wdN>.myworkdayjobs.com/<site>), as `{"name": "Acme", "fails": 0}`.
  A site that fails 3 runs in a row is dropped.
- Schedule: `.github/workflows/radar-basic.yml` (cron is UTC; 30 3,8,13 = 09:00, 14:00, 19:00 IST).
  Schedule only one workflow: two schedules would use 360 SerpApi searches a month, over the free 250.

## Costs and limits

- GitHub Actions: a private repo gets 2,000 free minutes a month; one run takes a few minutes, mostly installing LaTeX.
- SerpApi: free plan is a hard cap. If it runs out, the run fails and GitHub emails you; nothing is lost.
- Gemini: the `gemini-4-hydrogen` free tier allows 20 calls a day. `max_evals` is 6, so 3 runs use 18. Unscored jobs wait for the next run.
- Google Jobs dates are relative ("5 hours ago"), so "fresh" means up to 2 days old.
- Career sites: no key and no quota. Each run makes about one request per company, 1 second apart (about 3 minutes
  for 89 sites), the same load as a person opening each careers page once. Only the public job feeds are read; nothing logs in.
- Many Workday sites answer scripts with "429 Too Many Requests" from the first request. The radar does not try to get
  around that: it skips the site and drops it after 3 runs. Greenhouse, Lever, Ashby and SmartRecruiters feeds have no such block.
- Coverage: career sites only find companies on the list. A test run on 89 sites read 11,259 openings and found
  11 fresh matches in India (7 days); with 41 sites it found 3. SerpApi, when on, finds job-board posts and adds companies.
