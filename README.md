# Job radar

Three times a day, GitHub Actions collects fresh roles that match your resume, scores each one, and adds them to a
Google Sheet with apply links: your list for tracking applications. For the jobs you pick, a second workflow emails you
a tailored resume and pitch per job.

Jobs come from these sources, one Python file each in `sources/`:

| Source | Reads | Switch | Cost per run |
|---|---|---|---|
| `greenhouse` | public job feeds of the Greenhouse companies in `state/companies.json` | on | free, no key |
| `lever` | public job feeds of the Lever companies in `state/companies.json` | on | free, no key |
| `ashby` | public job feeds of the Ashby companies in `state/companies.json` | on | free, no key |
| `smartrecruiters` | public job feeds of the SmartRecruiters companies in `state/companies.json` | on | free, no key |
| `workday` | public job feeds of the Workday companies in `state/companies.json` | on | free, no key |
| `google_jobs` | Google Jobs through SerpApi, without LinkedIn and Naukri (`blocked_sources`); also adds new companies to the list | off | 2 searches |
| `linkedin_jobs` | LinkedIn listings, as Google Jobs shows them | off | 2 searches |
| `linkedin_posts` | "We are hiring" posts from the past week, as Google shows them; no score, only the first lines are known | off | 2 searches |

The last three need the `SERPAPI_API_KEY` secret (free plan: 250 searches a month) and use one search per entry in
`search_terms`. Nothing opens LinkedIn itself: it blocks scripts, and automated reading is against its terms.

### Switch sources on and off

`toggles.json` has one switch per source. Open it on GitHub, click the pencil, change `true` or `false`, commit:

```json
{
  "greenhouse": true,
  "lever": false
}
```

- **On:** the source is part of the scheduled run (3x a day) and of Find and prepare. **Off, or not listed:** it is skipped.
- A source's own workflow ("Find: Lever") always runs when you start it, also when its switch is off.
- A wrong name or value stops the run with a message, so a typo cannot silently skip a source.
- `google_jobs`, `linkedin_jobs` and `linkedin_posts` use 2 searches each per run: about 180 a month each when on. The free
  plan's 250 cover one of them.

Career-site jobs count only in Bengaluru, Pune, Hyderabad and Nagpur (`career_site_locations`), remote in India, or when the
place is just "India"; posted in the last 14 days.

**Where the job links are:** the Google Sheet's **Openings** tab, "Apply link" column, one row per job, newest day
first, with Status (To apply / Applied / Skipped), Outcome and Notes for you to fill in. The **Companies** tab lists
every company with its career portal. Set the sheet up once (below).

Every job gets a **shortlist score** (below), free and without AI. Gemini is used only to prepare an application.
You click apply and submit yourself: no bot ever logs in to a job portal, so there is nothing to ban or re-authenticate.

## Workflows

Small workflows that each do one thing, and others that reuse them:

```mermaid
flowchart TD
    subgraph one["One workflow per source"]
        direction LR
        gh["Find: Greenhouse"] ~~~ wd["Find: Workday"] ~~~ li["Find: LinkedIn jobs"] ~~~ more["..."]
    end
    cron([3x a day, sources on in toggles.json]) --> find
    one -->|its source name| find["Find jobs"]
    parent["Find and prepare"] -->|1| find
    parent -->|2, best new links| prep["Prepare application"]
    you([You, with links from the sheet]) --> prep
    find --> sheet[(Google Sheet)]
    prep --> mail[/Email: resume PDF + pitch per job/]
```

| Workflow | Starts | Does | Input / output | Secrets |
|---|---|---|---|---|
| **Find jobs** | 3x a day, by hand, or from another workflow | read sources, score, Google Sheet | in: `sources` (empty = those on in `toggles.json`); out: `links`, the best new jobs | `SHEET_*` |
| **Find: ...** (one per source) | by hand | Find jobs with that source only | | `SHEET_*`, some `SERPAPI_API_KEY` |
| **Prepare application** | by hand, or from another workflow | Gemini fit and pitch, tailored one-page PDF, email | in: `links`, separated by spaces | `GEMINI_API_KEY`, `GMAIL_*` |
| **Find and prepare** | by hand | Find jobs, then Prepare application for at most `max_prepare` (6) new High and Medium jobs | | `SHEET_*`, `GEMINI_API_KEY`, `GMAIL_*` |

**Prepare application** takes any link from the sheet, and any Greenhouse, Lever, Ashby, SmartRecruiters or Workday job link
you found elsewhere. It prepares every link you give it, whatever its score.

### Add a source

Two new files and a switch; no existing code changes. Filtering, scoring, duplicates, the sheet and saving are done for every source.

1. `sources/mysite.py`:

   ```python
   import common


   def search(profile):
       data = common.http_json("https://example.com/jobs.json")
       return [common.new_job(j["company"], j["title"], j["city"], j["date"], j["url"], "My site", j["text"]) for j in data]
   ```

2. `.github/workflows/find-mysite.yml`: copy `find-greenhouse.yml`, change its name and use `sources: mysite`.
3. `toggles.json`: add `"mysite": true` to include it in the scheduled run.

Try it with `python radar.py find --dry-run mysite`. `sources/__init__.py` describes the rest, such as platforms read company
by company. If a source breaks, the others still deliver, and the run then fails with that source's error.

To chain steps in another way, copy `find-and-prepare.yml`.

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
        Note over GA,Sheet: Find jobs: 09:17, 14:17, 19:17 IST or by hand
        GA->>Repo: read seen, companies
        loop each company, 1 second apart
            GA->>Sites: read public job feed (no key)
            Sites-->>GA: all openings
        end
        Note over GA: keep a job only if: posted in the last 14 days,<br/>title fits, in one of your 4 cities or remote in India, title asks at most max_years,<br/>not listed in the last 45 days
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
  location words (`career_site_locations`); posted within `career_site_days` (14); not listed in the last 45 days.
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
   - SerpApi (only for `google_jobs` and the LinkedIn sources): sign up at serpapi.com. Free plan: 250 searches a month.
   - Gemini: create an API key in Google AI Studio. `gemini-4-hydrogen` has a free tier; `gemini-4-neon` needs billing (set `GEMINI_MODEL` to switch).
   - Gmail (Prepare application only): turn on 2-Step Verification, then create an App Password (Google Account > Security > App passwords).
3. Repo > Settings > Secrets and variables > Actions > New repository secret:
   `SHEET_WEBHOOK_URL` + `SHEET_TOKEN` (Google Sheet, needed). For Prepare application also `GEMINI_API_KEY`,
   `GMAIL_USER` (your Gmail address), `GMAIL_APP_PASSWORD`. `SERPAPI_API_KEY` for `google_jobs` and the LinkedIn sources.
   Optional variable `GEMINI_MODEL` to switch models.
4. Actions tab > Find jobs > Run workflow, to test once by hand.

## Run locally

Keys go in `.env` (git-ignored, one `KEY=value` per line): `SHEET_WEBHOOK_URL`, `SHEET_TOKEN`, and for prepare
`GEMINI_API_KEY`, `GMAIL_USER`, `GMAIL_APP_PASSWORD`. Real environment variables override `.env`.

```
python -m unittest -v
python radar.py find --dry-run            # no keys needed; prints fresh jobs with their score, sends nothing (keeps them in out/jobs.json)
python radar.py find --dry-run lever      # the same, from one source
python radar.py find                      # writes to the sheet (SHEET_WEBHOOK_URL, SHEET_TOKEN)
python radar.py prepare --preview LINK    # GEMINI_API_KEY and pdflatex; email written to out/digest.html, not sent
python radar.py prepare LINK LINK         # also needs the Gmail keys
python resume/render.py resume/resume.json out/Tawfeek_Khan_Resume   # base resume PDF
```

## Dashboard

```
python dashboard.py
```

Opens http://localhost:8790, on this computer only:

- **Jobs:** every job found in the last 45 days. Search, filter (match, location, company, source, date) and sort by any column.
  "Get newest from GitHub" fetches what the scheduled runs found since.
- **Workflows:** switch sources on or off, run on GitHub or on this computer, see the last runs.
- **Job search** and **Resume:** roles, cities, days, every part of the resume, PDF preview.

**Run here** needs no keys for Find jobs: it is `python radar.py find --dry-run`. The jobs show on the Jobs page ("Not in sheet
yet"), nothing is sent, and the next run on GitHub still adds them to the sheet. Prepare application needs its keys in `.env`.

**Save** writes the files below and pushes them to `main`,
because the scheduled runs read them from GitHub. Running on GitHub needs the GitHub CLI (`gh auth login`).

## Change what it looks for

The dashboard edits these files; you can also edit them by hand.

- Resume content: `resume/resume.json` (the only source of facts Gemini may use).
- Roles, locations, thresholds, `max_years`, `career_site_days`, `career_site_locations`, `blocked_sources`:
  `profile.json`. Each extra search term costs 1 more SerpApi search per run of a source that uses it.
- Companies: `state/companies.json`. **Find companies** in the dashboard (or `python find_companies.py`) checks a public list
  of about 22,600 career sites on Greenhouse, Lever, Ashby and Workday. It adds those with any job in your places and removes
  those that no longer have one, so the daily runs read only companies hiring in your places. It runs on your computer, not
  GitHub: free, no key, about 3 hours the first time. Each run that changes the list makes a new version (v1, v2, ... in
  `state/company_versions.json`) and the dashboard sends it to GitHub by itself. You can stop it any time; `out/scan.json`
  keeps when each site was checked, so the next run goes on from there. Sites hiring in your places are checked again after
  7 days, others after 30, closed ones after 90. Run it about once a week. Most Workday sites block scripts and are skipped.
  Companies on no public list (SmartRecruiters, added by hand) are never removed.
  To add one company, paste a job link under **Add a company** in the dashboard, or add it by hand with the key from its apply link: `greenhouse:<slug>`
  (boards.greenhouse.io/<slug>), `lever:<slug>` (jobs.lever.co/<slug>), `ashby:<slug>` (jobs.ashbyhq.com/<slug>),
  `smartrecruiters:<company>` (jobs.smartrecruiters.com/<company>),
  `workday:<tenant>|<wdN>|<site>` (<tenant>.<wdN>.myworkdayjobs.com/<site>), as `{"name": "Acme", "fails": 0}`.
  A site that fails 3 runs in a row is dropped.
- Schedule: `.github/workflows/find-jobs.yml` (cron is UTC; 47 3,8,13 = 09:17, 14:17, 19:17 IST, away from the busy :00 and :30). GitHub can start
  scheduled runs hours late or skip them.

## Costs and limits

- GitHub Actions: a private repo gets 2,000 free minutes a month; Find jobs takes about 8 minutes (3 runs a day: about 720 a month).
- SerpApi: free plan is a hard cap. If it runs out, the sources that use it fail and GitHub emails you; the free ones go on.
- Gemini: the `gemini-4-hydrogen` free tier allows 20 calls a day. One job is one call. Links over the limit are reported as not prepared.
- Google Jobs dates are relative ("5 hours ago"), so "fresh" means up to 2 days old. Many LinkedIn listings have no date;
  they are kept and listed once, so some are old. Post dates are exact: they come from the post's link.
- Career sites: no key and no quota. Each run makes about one request per company, 1 second apart (about 8 minutes
  for 217 sites), the same load as a person opening each careers page once. Only the public job feeds are read; nothing logs in.
- Many Workday sites answer scripts with "429 Too Many Requests" from the first request. The radar does not try to get
  around that: it skips the site and drops it after 3 runs. Greenhouse, Lever, Ashby and SmartRecruiters feeds have no such block.
- Coverage: career sites only find companies on the list. A test run on 89 sites read 11,259 openings and found
  11 fresh matches in India (7 days); with 41 sites it found 3.
