# Job radar

Three times a day, GitHub Actions collects fresh roles that match your resume, scores each one, and adds them to a
Google Sheet with apply links: your list for tracking applications. For the jobs you pick, a second workflow emails you
a tailored resume and pitch per job.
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

Every job gets a **shortlist score** (below), free and without AI. Gemini is used only to prepare an application.
You click apply and submit yourself: no bot ever logs in to a job portal, so there is nothing to ban or re-authenticate.

## Workflows

Small workflows that each do one thing, and parents that chain them:

```mermaid
flowchart TD
    cron([3x a day]) --> find
    parent["Find and prepare<br/>find-and-prepare.yml"] -->|1| find["Find jobs<br/>find-jobs.yml"]
    parent -->|2, best new links| prep["Prepare application<br/>prepare-application.yml"]
    you([You, with links from the sheet]) --> prep
    find --> sheet[(Google Sheet)]
    prep --> mail[/Email: resume PDF + pitch per job/]
```

| Workflow | Starts | Does | Input / output | Secrets |
|---|---|---|---|---|
| **Find jobs** | 3x a day, by hand, or from another workflow | career sites, score, Google Sheet | out: `links`, the best new jobs | `SHEET_*` |
| **Prepare application** | by hand, or from another workflow | Gemini fit and pitch, tailored one-page PDF, email | in: `links`, separated by spaces | `GEMINI_API_KEY`, `GMAIL_*` |
| **Find and prepare** | by hand | Find jobs, then Prepare application for at most `max_prepare` (6) new High and Medium jobs | | all of the above |

**Prepare application** takes any link from the sheet, and any Greenhouse, Lever, Ashby, SmartRecruiters or Workday job link
you found elsewhere. It prepares every link you give it, whatever its score.

**Add a workflow:** copy `find-and-prepare.yml` and chain the steps you need:

```yaml
jobs:
  find:
    uses: ./.github/workflows/find-jobs.yml
    secrets: inherit
  my-step:
    needs: find
    uses: ./.github/workflows/my-step.yml      # your file needs "on: workflow_call"
    with:
      links: ${{ needs.find.outputs.links }}
    secrets: inherit
```

## How it works

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant GA as GitHub Actions<br/>radar.py
    participant Repo as Repo<br/>state/
    participant Sites as Career sites<br/>Greenhouse, Lever, Ashby,<br/>SmartRecruiters, Workday
    participant Sheet as Google Sheet
    participant Gem as Gemini
    participant Mail as Gmail

    rect rgba(130, 170, 255, 0.15)
        Note over GA,Sheet: Find jobs: 09:00, 14:00, 19:00 IST or by hand
        GA->>Repo: read seen, companies
        loop each company, 1 second apart
            GA->>Sites: read public job feed (no key)
            Sites-->>GA: all openings
        end
        Note over GA: keep a job only if: posted in the last 7 days,<br/>title fits, located in India, title asks at most max_years,<br/>not listed in the last 45 days
        GA->>Sites: full description of kept jobs only
        GA->>GA: shortlist score each job
        GA->>Sheet: every opening
        GA->>Repo: commit seen, companies, jobs (only after the sheet got them)
    end
    rect rgba(130, 220, 160, 0.15)
        Note over You,Mail: Prepare application: for links you paste, or from Find and prepare
        You->>GA: job links
        GA->>Repo: read the saved jobs
        loop each link
            GA->>Gem: resume + job description
            Gem-->>GA: fit score, pitch, resume edits
            GA->>GA: guard edits, build a one-page PDF
        end
        GA->>Mail: one email with all PDFs
        Mail-->>You: tailored resumes + apply links
    end
    You->>Sites: apply yourself
    You->>Sheet: set Status and Outcome
```

Details:

- **Filter, no AI:** title include/exclude words; title asks for at most `max_years` years ("10+ yrs" is dropped);
  location words (`career_site_locations`); posted within `career_site_days` (7); not listed in the last 45 days.
  Jobs with no date are kept and listed once.
- **Guard:** `resume/render.py` keeps only safe edits. Bullets and summary may be reworded, but every number must stay the
  same. Skills may be reordered, never added. All text is LaTeX-escaped and pdflatex runs without shell escape.
- **PDF:** one page per job; if a tailored version breaks one page, the base resume is attached instead.
- **State:** `state/seen.json` (jobs already listed), `state/companies.json` (career sites), `state/jobs.json` (listed jobs with
  their description, 45 days, so a link from the sheet can be prepared later).
- **Failures:** Prepare application delivers the links that worked, then fails with the list of those that did not.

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
Find and prepare passes on High and Medium jobs only. Gemini gets the same rubric, starting from the keyword check.

The weights are a starting guess. To tune them: fill in `Status` and `Outcome` (shortlisted / rejected / no reply); both
are already in the Openings tab. After 30-50 applications, compare shortlist rates per band; if Medium does as well as High,
change the weights or cut-offs in `shortlist.py`.

## Google Sheet (needed for Find jobs)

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
Score is the shortlist score; "Why" holds its band, gaps and knock-outs (and the Gemini fit, after Prepare application).
If the sheet is not set up or unreachable, Find jobs fails before saving state, so its jobs come back next run;
GitHub emails you about the failed run. Prepare application delivers by email and treats the sheet as optional.

## Setup (one time)

1. Create a **private** GitHub repo and push this folder to it.
2. Get the keys:
   - SerpApi (optional): sign up at serpapi.com. The free plan (250 searches/month) covers 3 runs x 2 searches x 30 days = 180.
     Skip it to use career sites only; you then lose job-board results and automatic discovery of new companies.
   - Gemini: create an API key in Google AI Studio. `gemini-4-hydrogen` has a free tier; `gemini-4-neon` needs billing (set `GEMINI_MODEL` to switch).
   - Gmail (Prepare application only): turn on 2-Step Verification, then create an App Password (Google Account > Security > App passwords).
3. Repo > Settings > Secrets and variables > Actions > New repository secret:
   `SHEET_WEBHOOK_URL` + `SHEET_TOKEN` (Google Sheet, needed). For Prepare application also `GEMINI_API_KEY`,
   `GMAIL_USER` (your Gmail address), `GMAIL_APP_PASSWORD`. `SERPAPI_API_KEY` only with `use_serpapi`.
   Optional variable `GEMINI_MODEL` to switch models.
4. Actions tab > Find jobs > Run workflow, to test once by hand.

## Run locally

Keys go in `.env` (git-ignored, one `KEY=value` per line): `SHEET_WEBHOOK_URL`, `SHEET_TOKEN`, and for prepare
`GEMINI_API_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`. Real environment variables override `.env`.

```
python -m unittest -v
python radar.py find --dry-run            # no keys needed; prints fresh jobs with their score, sends and saves nothing
python radar.py find                      # writes to the sheet (SHEET_WEBHOOK_URL, SHEET_TOKEN)
python radar.py prepare --preview LINK    # GEMINI_API_KEY and pdflatex; email written to out/digest.html, not sent
python radar.py prepare LINK LINK         # also needs the Gmail keys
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
- Schedule: `.github/workflows/find-jobs.yml` (cron is UTC; 30 3,8,13 = 09:00, 14:00, 19:00 IST). GitHub can start
  scheduled runs hours late or skip them.

## Costs and limits

- GitHub Actions: a private repo gets 2,000 free minutes a month; Find jobs takes about 3 minutes (3 runs a day: about 270 a month).
- SerpApi: free plan is a hard cap. If it runs out, the run fails and GitHub emails you; nothing is lost.
- Gemini: the `gemini-4-hydrogen` free tier allows 20 calls a day. One job is one call. Links over the limit are reported as not prepared.
- Google Jobs dates are relative ("5 hours ago"), so "fresh" means up to 2 days old.
- Career sites: no key and no quota. Each run makes about one request per company, 1 second apart (about 3 minutes
  for 89 sites), the same load as a person opening each careers page once. Only the public job feeds are read; nothing logs in.
- Many Workday sites answer scripts with "429 Too Many Requests" from the first request. The radar does not try to get
  around that: it skips the site and drops it after 3 runs. Greenhouse, Lever, Ashby and SmartRecruiters feeds have no such block.
- Coverage: career sites only find companies on the list. A test run on 89 sites read 11,259 openings and found
  11 fresh matches in India (7 days); with 41 sites it found 3. SerpApi, when on, finds job-board posts and adds companies.
