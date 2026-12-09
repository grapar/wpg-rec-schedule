# Winnipeg Rec Schedules

One page that shows the drop-in schedules of the City of Winnipeg's
[fitness and leisure centres](https://www.winnipeg.ca/recreation-leisure/fitness-leisure-centres)
as a calendar, instead of a separate PDF per facility.

- **Day view**: one column per facility. A green band shows when each one is
  open, and the header says "Open now · until 9 pm" or "Closed · opens 6 am".
- **Week view**: seven days, with one coloured lane per facility showing when it
  has activities. Click a block to list what's on. With a single facility
  selected, the individual activities are shown.
- Pick facilities and activity types (swim, fitness, gym & sports, skate,
  track) in the sidebar. Choices are remembered, and the URL can be shared.
- Click any activity for details and a link to the source PDF.
- **Last scraped** is shown in the header (green = OK, amber = not scraped yet
  or a weekly run looks missed, red = the last scrape failed and older data is
  shown). The sidebar's **Data** panel gives the exact time and the next check.
- **Dark mode**: the header button cycles Auto (follows the device) → Light → Dark.
- Keyboard: ← → to move, `t` for today, `d` / `w` to switch views.

The site is plain HTML, CSS and JavaScript with no build step. A weekly GitHub
Action (Mondays, early morning Winnipeg time) downloads the PDFs, reads them,
and commits `site/data/schedules.json` and `site/data/scrape.json`.

```
scraper/            Python: crawl winnipeg.ca, download PDFs, parse, build JSON
  fetch.py          finds facility pages and schedule links (/media/NNNN, "PDF")
  parse.py          PDF -> weekly sessions (three layout strategies)
  build.py          orchestrates; keeps the last good data if a run looks wrong
  config.json       start pages, link filters, facility name aliases
  make_sample.py    fictional sample data for previewing the site
overrides/          hand-entered schedules for PDFs the parser can't read
site/               the website (deployed to GitHub Pages)
  data/schedules.json   the data the page loads
  data/report.json      per-PDF parse status (also under "Data" on the page)
  data/scrape.json      when the last scrape ran and whether it worked
data/raw/           text extracted from each PDF, committed so changes show in diffs
tests/              parser and crawler tests
```

## Status: what's verified and what isn't

The parser was written and tested against **synthetic** PDFs in the layouts
the City commonly uses: ruled grids with days across the top, un-ruled
columns, and "Monday … 6:00–8:00 am Lane swim" lists. The development
environment could not reach winnipeg.ca, so **it has not yet been run on the
real PDFs.** The first real run is the real test. See
[Checking the parser](#checking-the-parser) below. The committed
`schedules.json` is fictional sample data, and the site shows a banner saying
so until the first successful scrape replaces it.

## Run it locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

python -m pytest -q                 # tests
python -m scraper.build             # crawl winnipeg.ca and rebuild site/data/schedules.json
python -m scraper.build --pdf-dir ~/Downloads/schedules   # or parse PDFs you saved yourself
python -m scraper.make_sample       # back to the fictional sample data

cd site && python -m http.server 8000   # open http://localhost:8000
```

## Checking the parser

After the first real run:

1. Open the site, expand **Schedules read** in the sidebar's Data panel (or read
   `site/data/report.json`). Each PDF is listed with the number of times
   found and `ok` / `partial` / `failed`.
2. Spot-check a few facilities against their PDFs.
3. For a PDF that reads badly, look at its extracted text in `data/raw/<facility>/`
   and adjust `scraper/parse.py`. Add the PDF to `tests/` as a fixture so it stays fixed.
4. If a PDF is just too irregular, enter it by hand in `overrides/` (see
   `overrides/README.md`). It takes a few minutes per facility per season.

Things to tune in `scraper/config.json`:

- `facility_aliases`: merge two pages that are the same building, e.g.
  `{"Cindy Klassen Recreation Complex Pool": "Cindy Klassen Recreation Complex"}`.
- `extra_facility_pages`: add pages the crawl doesn't reach, such as indoor pools under
  `/recreation-leisure/pools/indoor-pools/...`.
- `exclude_link_patterns`: skip PDFs that aren't schedules (fees, maps, guides).

Safety nets: if a run finds no sessions, or fewer than half as many as the
last good run, `build.py` exits with an error and keeps the previous data. The
site is still deployed. Run the workflow manually with **force** to accept a
genuinely smaller schedule.

Known limits: holiday closures are picked up only when a PDF line says
"closed" next to a date, and they appear as a ⚠ warning rather than hiding
times. Schedules published as web pages rather than PDFs are not read yet.

---

## Hosting on GitHub and launching the site

### Recommended: GitHub Pages + GitHub Actions (free)

This repo is already set up for it. `.github/workflows/update-and-deploy.yml`
runs every Monday at 11:17 UTC, on manual dispatch, and on every push to
`main`. It re-scrapes, commits the data and scrape status, and deploys `site/`
to GitHub Pages. To change the day or time, edit the `cron` line and the
matching `SCRAPE_*_UTC` constants at the top of `site/app.js` (they drive the
"Next check" label).

1. **Merge this work into `main`.** Push the branch and open a pull request,
   or merge locally. The deploy workflow only runs from `main`.
2. **Turn on Pages.** Go to *Settings → Pages → Build and deployment → Source*
   and choose **GitHub Actions**.
3. **Allow the workflow to push data commits.** Go to *Settings → Actions →
   General → Workflow permissions* and choose **Read and write permissions**.
   If `main` has branch protection that blocks direct pushes, either allow
   `github-actions[bot]` to bypass it, or change the workflow to open a pull
   request instead.
4. **Run it once.** Go to *Actions → Update schedules and deploy → Run
   workflow*. When it finishes, the site is at
   `https://<your-username>.github.io/wpg-rec-schedule/`. Check the step log
   and the **Data** panel (see above).
5. **Public or private repo:** Pages on a *private* repo needs a paid GitHub
   plan (Pro, Team or Enterprise). On the free plan, make the repo public.
   Nothing in it is secret.

Notes:

- Scheduled workflows on a public repo are paused after **60 days without
  repository activity**. Each weekly run commits `scrape.json`, which keeps the
  repo active. If GitHub ever does pause it, it emails you and one click
  re-enables it.
- Cron runs in UTC and can start a few minutes late. That's fine here.

### Custom domain (optional, about $15/year)

1. Buy a domain, e.g. `wpgrec.ca`. CIRA-certified registrars sell `.ca`;
   Cloudflare Registrar and Porkbun sell at cost for `.com`/`.org`.
2. At your DNS provider, add a `CNAME` record from `www` to
   `<your-username>.github.io`. For the bare domain, add `A` records to GitHub's
   Pages IPs (185.199.108.153, .109.153, .110.153, .111.153).
3. Go to *Settings → Pages → Custom domain*, enter it, and once the
   certificate is issued tick **Enforce HTTPS**.
4. Verify the domain under your GitHub account (*Settings → Pages → Verified
   domains*) so no one else can claim it for their Pages site.

### Alternatives

| Option | When to choose it |
|---|---|
| **Cloudflare Pages** | Free with private repos, fast in Canada, built-in analytics. Point it at `site/` (no build command) and keep the GitHub Action for scraping only. |
| **Netlify** | Same idea, also free for this size. Good deploy previews on pull requests. |
| **Vercel** | Works, but its strengths (server rendering) aren't needed here. |

You don't need a server or database: the data changes at most weekly and is a
few hundred KB of JSON.

### Before you share it widely

- **It's unofficial.** Keep the footer disclaimer and link to the source PDFs.
  Don't use the City's logo or styling, so no one mistakes it for a City site.
- **Be a polite scraper.** The crawler identifies itself, waits a second
  between requests, and runs once a week. You could also
  email the City (311 or the recreation department) to say the site exists. They
  may tell you about format changes, or offer a better feed.
- **Accuracy.** Schedules change mid-season, and parsing can be wrong. The
  page tells people to check the PDF or call 311. Watch the workflow's
  warnings, especially at season changes (early January, April, June,
  September), when the City posts new PDFs and layouts may shift.
- **Analytics (optional).** For privacy-friendly visit counts with no cookie
  banner, add Cloudflare Web Analytics, Plausible or GoatCounter with one
  script tag in `site/index.html`.

## Ideas for later

- "Open now near me" sorting by distance (add coordinates per facility in `config.json`).
- Export a facility's week to a calendar (`.ics`).
- Read the City's HTML schedule pages as well as the PDFs.
- Installable app (PWA) with offline caching of the last schedule.
