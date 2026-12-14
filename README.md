# Job radar

Three times a day, GitHub Actions collects fresh roles that match your resume and emails you the best ones with apply links.
Jobs come from two sources:

- **Company career sites (free, no key, no quota):** the public job feeds of companies on Greenhouse, Lever, Ashby
  and Workday, listed in `state/companies.json` (41 to start, each checked to have openings in India).
- **Google Jobs via SerpApi (optional):** searches across job boards too. Every Greenhouse, Lever, Ashby or Workday apply
  link it returns adds that company to `state/companies.json`, so the free list grows by itself.
  Without `SERPAPI_API_KEY` the radar uses career sites only.

The free no-AI workflow ranks jobs by your resume skills; the AI workflow (run by hand) adds a Gemini fit score
and a tailored resume PDF per job.
You click apply and submit yourself: no bot ever logs in to a job portal, so there is nothing to ban or re-authenticate.

## How it works

Read top to bottom: each arrow is one step of a run, numbered in order. The `alt` box shows where the two workflows differ.

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant GA as GitHub Actions<br/>radar.py
    participant Repo as Repo<br/>state/
    participant Sites as Career sites<br/>Greenhouse, Lever,<br/>Ashby, Workday
    participant Serp as SerpApi<br/>Google Jobs
    participant Gem as Gemini
    participant Mail as Gmail

    Note over You,GA: no AI: runs by itself at 09:00, 14:00, 19:00 IST<br/>AI: runs only when you click Run workflow
    You->>GA: Run workflow (optional for no AI)
    GA->>Repo: read seen.json, companies.json, profile.json, resume.json
    opt SERPAPI_API_KEY set
        GA->>Serp: 2 searches (search_terms in Bengaluru)
        Serp-->>GA: job listings
        GA->>GA: add career sites found in apply links to companies.json
    end
    loop each company in companies.json, 1 second apart
        GA->>Sites: read public job feed (no key)
        Sites-->>GA: all openings
    end
    Note over GA: keep a job only if: posted in the last 2 days (career sites: 7),<br/>title fits, India location, title asks at most max_years,<br/>not emailed in the last 45 days
    GA->>Sites: fetch full description of kept jobs only

    alt no-AI workflow (free)
        GA->>GA: count resume skills in each job text, keep top 10
    else AI workflow
        loop each job, at most max_evals (6)
            GA->>Gem: resume + job description
            Gem-->>GA: fit score, reasons, pitch, resume edits
        end
        GA->>GA: keep score 70 or more, top 10
        GA->>GA: guard edits, build a one-page PDF per job
    end

    GA->>Mail: send digest (AI: with tailored PDFs)
    Mail-->>You: email with apply links
    GA->>Repo: commit seen.json and companies.json (only after the email is sent)
    You->>You: open a link and apply on the company site
```

## Two workflows

| Workflow | When | Uses | Email |
|---|---|---|---|
| `job-radar (no AI)` (`radar-basic.yml`) | 3x a day + Run workflow | career sites, Gmail (+ SerpApi if set) | jobs ranked by how many of your resume skills the job text mentions |
| `job-radar (AI)` (`radar.yml`) | Run workflow only | career sites, Gemini, Gmail, LaTeX (+ SerpApi if set) | Gemini fit score, pitch, tailored PDF per job |

Both share `state/seen.json` and one concurrency group, so a job is emailed once whichever mode finds it.
No-AI ranking cannot judge seniority from the job text; it only drops titles that ask for more than `max_years`
(for example "10+ yrs" when `max_years` is 5).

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

## Setup (one time)

1. Create a **private** GitHub repo and push this folder to it.
2. Get the keys:
   - SerpApi (optional): sign up at serpapi.com. The free plan (250 searches/month) covers 3 runs x 2 searches x 30 days = 180.
     Skip it to use career sites only; you then lose job-board results and automatic discovery of new companies.
   - Gemini: create an API key in Google AI Studio. `gemini-4-hydrogen` has a free tier; `gemini-4-neon` needs billing (set `GEMINI_MODEL` to switch).
   - Gmail: turn on 2-Step Verification, then create an App Password (Google Account > Security > App passwords).
3. Repo > Settings > Secrets and variables > Actions > New repository secret:
   `GMAIL_USER` (your Gmail address), `GMAIL_APP_PASSWORD`, and optionally `SERPAPI_API_KEY`, `GEMINI_API_KEY`.
   Optional variable `GEMINI_MODEL` to switch models.
4. Actions tab > job-radar (no AI) > Run workflow, to test once by hand. `GEMINI_API_KEY` is needed only for the AI workflow.

## Run locally

Keys go in `.env` (git-ignored, one `KEY=value` per line): `GMAIL_USER`, `GMAIL_APP_PASSWORD`, and optionally
`SERPAPI_API_KEY` and `GEMINI_API_KEY`. Real environment variables override `.env`.

```
python -m unittest -v
python radar.py --dry-run      # no keys needed; prints fresh matching jobs, sends nothing, saves nothing
python radar.py --preview      # full run, email written to out/digest.html, nothing sent or saved
python radar.py --no-ai        # no Gemini, no PDFs; needs GMAIL_USER, GMAIL_APP_PASSWORD
python radar.py                # full run; needs GEMINI_API_KEY, Gmail keys and pdflatex
python resume/render.py resume/resume.json out/Tawfeek_Khan_Resume   # base resume PDF
```

## Change what it looks for

- Resume content: `resume/resume.json` (the only source of facts Gemini may use).
- Roles, locations, thresholds, `max_years`, `career_site_days`, `career_site_locations`: `profile.json`.
  Each extra search term costs 90 SerpApi searches a month (and 1 more request per Workday site per run).
- Companies: `state/companies.json`. Add one by hand with the key from its apply link: `greenhouse:<slug>`
  (boards.greenhouse.io/<slug>), `lever:<slug>` (jobs.lever.co/<slug>), `ashby:<slug>` (jobs.ashbyhq.com/<slug>),
  `workday:<tenant>|<wdN>|<site>` (<tenant>.<wdN>.myworkdayjobs.com/<site>), as `{"name": "Acme", "fails": 0}`.
  A site that fails 3 runs in a row is dropped.
- Schedule: `.github/workflows/radar-basic.yml` (cron is UTC; 30 3,8,13 = 09:00, 14:00, 19:00 IST).
  Schedule only one workflow: two schedules would use 360 SerpApi searches a month, over the free 250.

## Costs and limits

- GitHub Actions: a private repo gets 2,000 free minutes a month; one run takes a few minutes, mostly installing LaTeX.
- SerpApi: free plan is a hard cap. If it runs out, the run fails and GitHub emails you; nothing is lost.
- Gemini: the `gemini-4-hydrogen` free tier allows 20 calls a day. `max_evals` is 6, so 3 runs use 18. Unscored jobs wait for the next run.
- Google Jobs dates are relative ("5 hours ago"), so "fresh" means up to 2 days old.
- Career sites: no key and no quota. Each run makes about one request per company, 1 second apart (about 1.5 minutes
  for 41 sites), the same load as a person opening each careers page once. Only the public job feeds are read; nothing logs in.
- Many Workday sites answer scripts with "429 Too Many Requests" from the first request. The radar does not try to get
  around that: it skips the site and drops it after 3 runs. Greenhouse, Lever and Ashby feeds have no such block.
- Coverage: career sites only find companies on the list. A test run on 41 sites read 7,612 openings and found
  1 fresh match, so keep SerpApi on if you can: it finds job-board posts and keeps adding companies.
