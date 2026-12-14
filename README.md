# Job radar

Three times a day, GitHub Actions searches Google Jobs (via SerpApi) for fresh roles that match your resume.
Gemini scores each role and tailors your LaTeX resume to it, and you get one email with the top matches,
a tailored PDF for each, and apply links (Workday links are preferred and marked).
You click apply and submit yourself: no bot ever logs in to a job portal, so there is nothing to ban or re-authenticate.

## Two workflows

| Workflow | When | Uses | Email |
|---|---|---|---|
| `job-radar (no AI)` (`radar-basic.yml`) | 3x a day + Run workflow | SerpApi, Gmail | jobs ranked by how many of your resume skills the job text mentions |
| `job-radar (AI)` (`radar.yml`) | Run workflow only | SerpApi, Gemini, Gmail, LaTeX | Gemini fit score, pitch, tailored PDF per job |

Both share `state/seen.json` and one concurrency group, so a job is emailed once whichever mode finds it.
No-AI ranking cannot judge seniority: a "10+ yrs" role that names your skills still ranks high.

## Flow (AI workflow)

1. Search: 2 Google Jobs searches per run (`profile.json` > `search_terms`, `search_location`).
2. Filter, no LLM: posted within 2 days (jobs with no date are kept and scored once), title include/exclude words, location words, not seen in the last 45 days.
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
- Roles, locations, thresholds: `profile.json`. Each extra search term costs 90 SerpApi searches a month.
- Schedule: `.github/workflows/radar-basic.yml` (cron is UTC; 30 3,8,13 = 09:00, 14:00, 19:00 IST).
  Schedule only one workflow: two schedules would use 360 SerpApi searches a month, over the free 250.

## Costs and limits

- GitHub Actions: a private repo gets 2,000 free minutes a month; one run takes a few minutes, mostly installing LaTeX.
- SerpApi: free plan is a hard cap. If it runs out, the run fails and GitHub emails you; nothing is lost.
- Gemini: the `gemini-4-hydrogen` free tier allows 20 calls a day. `max_evals` is 6, so 3 runs use 18. Unscored jobs wait for the next run.
- Google Jobs dates are relative ("5 hours ago"), so "fresh" means up to 2 days old.
