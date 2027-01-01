# A2J-Charter-Intervention-Accelerator
### A2AJ Project 2026-2027 (a2aj.ca)

An open-source toolkit mapping intervenor coalitions in Supreme Court of Canada
Charter litigation to advance access to justice.

Developed as part of the A2AJ Innovation Fellowship (2026–2027),
Osgoode Hall Law School, York University.

## What This Project Does

Third-party intervention shapes Canadian constitutional law — yet the ecosystem
of who intervenes, and who represents them, has never been systematically mapped.
This project reads the SCC Registry docket of every SCC decision from 2011 to 2025,
identifies the 258 Charter cases among them (plus 55 other constitutional and
Aboriginal law cases), and maps who intervened and who acted for them, helping
under-resourced legal clinics find pro bono constitutional lawyers and vice versa.

## Current Tools

The public site, [SCC Charter Intervention Accelerator](https://chong2026.github.io/A2J-Charter-Intervention-Accelerator/),
opens on a home page listing the Charter appeals open for intervention now and the tools below, with one
navigation bar across all pages: Monitor, Appeal tracker, Ottawa agents, Rules & news, Network map and Charts.

**Rules & news** (`updates.html`) summarises the SCC's notices on interventions, starting with the
pilot on intervener oral argument (hearings from April 12, 2027), alongside news and research. The
entries are kept by hand in `data/intervention_updates.json` (summaries in our own words, linking the
original). The Monitor also reads the SCC's list of Notices to the Profession on every run
(`scc_notices.py`) and emails the maintainer when a new notice appears. It also saves the counsel
sheet of every scheduled hearing (time allowed per party and intervener) before the SCC removes it
(`scc_counsel_sheets.py`; see [docs/ORAL_ARGUMENT.md](docs/ORAL_ARGUMENT.md)).

**Analysis of past cases (v2.0, December 2026)**

- **Interactive Network Map** — interveners and the counsel who acted for them
  across 15 years of SCC Charter litigation (`visualizations/A2J_Counsel_NGO_Map.html`).
  Switch between Charter cases and all constitutional cases, show or hide
  government interveners and Ottawa agents, search a name, and click any node for
  the list of cases behind it.
- **Heatmap** — the 40 most active non-government interveners by Charter section
  (`visualizations/A2J_NGO_All_Sections_Heatmap.png`)
- **Dashboards** — top non-government interveners and their counsel in the ten
  most litigated Charter sections (`visualizations/A2J_Dashboard_NGOs.png`,
  `visualizations/A2J_Dashboard_Counsel.png`)

- **Intervener oral argument baseline** — for every intervener in the Charter cases, whether
  the Court allowed oral argument and for how many minutes, read from the orders on the
  dockets (`scripts/build_oral_argument.py`, `scc_orders.py`). It is the baseline for the
  SCC's intervention pilot for hearings after 12 April 2027, and the same reading runs on
  the appeals the Monitor follows now. See [docs/ORAL_ARGUMENT.md](docs/ORAL_ARGUMENT.md).

The network map, heatmap and dashboards are rebuilt from the cleaned dataset with
`scripts/build_visualizations.py`, and published with the Monitor's site
(`analysis.html` and `network.html`; `build_site.py` copies them in on every run).

**Charter Intervention Monitor (in development)**

- Reads the SCC's public "Applications for Leave" JSON feed and finds newly
  granted leave applications.
- Flags likely Charter cases using the keywords on the SCC docket page. This is a
  heuristic and can miss constitutional cases that do not use Charter keywords.
- Tags each Charter case with the sections and doctrines it raises (for example
  `s. 2(a)`, `s. 11(b)`, `s. 7 – arbitrariness`), from explicit citations and the
  Registry's keyword phrases (`charter_tags.py`, a lawyer-editable table).
- Extracts the intervention deadlines from the Registrar's scheduling letter on
  the docket (motion for leave to intervene, responses, replies, factums).
- Publishes a public page of Charter appeals open for intervention (`monitor.html`), with a
  subscribable deadline calendar (`calendar.ics`) and open data (`cases.json`),
  built by `build_site.py` and hosted on GitHub Pages.
- Checks its own health each run: if the SCC feed or pages change in a way that
  could make it miss cases, it emails a warning and the run shows as failed.
- Follows every Charter appeal after leave is granted: about once a week it re-reads
  the docket and records the full list of proceedings, the interveners and their status,
  the hearing date and the judgment, and the counsel and Ottawa agents for each party
  and intervener (`scc_tracker.py`; names, firms and cities only, not contact details).
  Each case also shows which factums have been filed and whether the SCC has posted
  them, and links the court of appeal decision on CanLII. The public site shows each
  appeal's next step and stage, and `tracker.html` lists every appeal followed so far.
- **Ottawa agent matching (Stage 2).** Every party before the SCC needs an Ottawa agent.
  For each Charter appeal open for intervention, the site and the alert email list up to
  five Ottawa agents (one per firm) who acted for non-government interveners in past
  Charter cases raising the same sections, with how many such cases, how recently, and
  for whom. `agents.html` lists all of them and ranks them by section; the network map
  shows them as a layer (`agent_matching.py`). Whether an agent acted pro bono is not
  recorded on the docket, so this is a starting point for outreach, not an endorsement.
- Runs daily on GitHub Actions (`.github/workflows/weekly-monitor.yml`) and emails
  an alert for each new Charter case to the maintainer and to subscribers. Each
  subscriber can choose Charter sections (e.g. only s. 7 and s. 15), once section lists are
  set up in Brevo, and receives their own email, with the Ottawa agents for each case.
  Subscribers sign up on a [Brevo](https://www.brevo.com) form and are kept by Brevo, not in this repository: each
  Charter section they can tick is a Brevo list, plus one list for every Charter case.
  Brevo sends the alert, adds the unsubscribe link and handles unsubscribes (`brevo.py`).
  `python run_monitor.py --preview-alerts` prints what each list would receive without
  sending anything. The site's "Get email alerts" button links to the sign-up form set in
  the `SUBSCRIBE_URL` repository variable. See "Subscriber alerts through Brevo" below.
- Emails a factum update (`factum_alerts.py`) when the appellant's or respondent's
  factum is filed on a Charter appeal, and when the SCC posts the factums on the docket.
  It goes to the maintainer and to each subscriber whose sections match, with the next
  intervener deadlines. Dockets are re-read daily while a party's factum is due soon or
  overdue, and in the five weeks before the hearing, so the email arrives within about a
  day; other open appeals are re-read weekly. Each update is sent once.

## Planned Development (2026–2027)

- Expansion to Ontario and BC Courts of Appeal
- Following the SCC intervention pilot (hearings after 12 April 2027) against the
  oral-argument baseline
- Intervention application toolkit with LLM-assisted drafting

## Repository Layout

```
notebooks/       original analysis notebook (SCC Charter cases 2011–2025)
visualizations/  network map, heatmap and dashboards
data/            datasets, plus monitor.sqlite (state of the Monitor)
run_monitor.py   Monitor entry point: feed -> docket pages -> SQLite -> email
agent_matching.py  Ottawa agents with experience in a case's Charter sections (Stage 2)
build_site.py    public site: home, Monitor (open cases), tracker, Ottawa agents, charts and network map
scc_parse.py     parsing of SCC decision pages, dockets and scheduling letters
scc_orders.py    reading intervener oral-argument rulings from docket orders
alerts.py        alert email formatting and sending
factum_alerts.py emails when a party factum is filed or the factums are made public
brevo.py         sends subscriber alerts as Brevo campaigns (Brevo keeps the subscriber list)
run_weekly.ps1   optional local runner for Windows
scripts/         dataset rebuild (reclassify_scc, build_dataset), charts (build_visualizations), feed probes
sql/             draft schema for the planned database migration
docs/            data-source and licensing log, scheduling notes
```

## Data

The cleaned dataset (`data/clean/`) has one table of cases, one of interveners and
one of counsel and Ottawa agents, for all 872 SCC decisions of 2011–2025 read from
the Registry dockets. The Charter cases were re-selected and hand-reviewed
([docs/CHARTER_RECLASSIFICATION.md](docs/CHARTER_RECLASSIFICATION.md)); intervener
names were merged and classified by type, including government and non-government
([docs/CLEAN_DATASET.md](docs/CLEAN_DATASET.md)). The first version of the dataset
(402 cases selected by keyword, 2026 course project) remains in `data/` for reference. See
[docs/DATA_SOURCES.md](docs/DATA_SOURCES.md) for each source and its terms of use.

## How to Run

**Analysis notebook:** open `notebooks/Final_Code_Chong_Tan.ipynb` in Jupyter
Notebook. Required libraries: `pandas`, `networkx`, `pyvis`, `seaborn`,
`matplotlib`, `beautifulsoup4`.

```
pip install pandas networkx pyvis seaborn matplotlib beautifulsoup4
```

**Monitor (locally):** set a contact address for the User-Agent header, then run:

```
# PowerShell
$env:SCC_MONITOR_CONTACT = "you@example.com"
uv run --with requests --with beautifulsoup4 --with lxml python run_monitor.py
```

To send email alerts, also set `ALERT_SMTP_HOST`, `ALERT_SMTP_PORT`,
`ALERT_SMTP_USER`, `ALERT_SMTP_PASS` and `ALERT_TO` (see `secrets.example.ps1`).
Without them the Monitor still runs and simply skips the email.

### Subscriber alerts through Brevo

The maintainer's alerts and health warnings go out by SMTP as above. Subscriber alerts go
through Brevo, so the project never stores subscribers' addresses. One-time setup:

1. In Brevo (the free plan sends up to 300 emails a day), verify the sender address you
   want alerts to come from.
2. Create one contact list for "every Charter case" and one for each section (or group of
   sections) people can choose. Note each list's ID. One list is enough to start: Brevo's
   default list ("Your first list", ID 2) with `BREVO_LISTS` set to `all=2` sends every
   Charter case to everyone on it; add section lists later.
3. Create a sign-up form with double opt-in and set its link as the `SUBSCRIBE_URL`
   repository variable. To let people choose sections, add a "Multi-list subscription" block
   with those lists. In the form's Lists step, choose a separate list that is *not* in
   `BREVO_LISTS`: everyone who signs up is added to the list chosen there, so choosing the
   "every Charter case" list would send everyone everything.
   Add the same block to Brevo's default profile update form (Forms > Profile update). Once
   `BREVO_LISTS` has a section, every alert links to that form so people can change their choice.
4. Create an API key and save it as the `BREVO_API_KEY` repository secret.
5. Set the repository variables `BREVO_LISTS` (for example
   `all=2, s. 2=3, s. 7=4, s. 8-14=5, s. 15=6`; `s. 7` also covers s. 7 doctrines, `s. 2` covers
   s. 2(a) to (d), and `s. 8-14` covers every section from 8 to 14. A case that raises none of
   the listed sections, or whose section could not be identified, goes only to `all`) and
   `BREVO_SENDER` (the verified sender address).
6. Delete the old `ALERT_SUBSCRIBERS` secret. While `BREVO_API_KEY` is set, it is ignored.
7. Optional: set `ALERT_SENDER_ADDRESS` to the address the alerts arrive from. Brevo replaces a
   free sender address such as Gmail with one ending in `brevosend.com`; copy it from the From
   line of the first alert. The site then shows it under "Get email alerts" with a Copy button,
   so subscribers can add it to their contacts and keep the alerts out of spam.

To test without waiting for a new case, make a Brevo list with only your own address, then in
the Actions tab choose "Run workflow" and enter that list's ID as "Brevo test list". The most
recent Charter case goes to that list only, marked [TEST] (locally:
`python run_monitor.py --brevo-test LIST_ID`). A normal run emails only new cases and factum
updates, so a manual run with nothing new sends nothing.

Each run groups the new cases (and factum updates) by the lists that should hear about them
and sends each group as one Brevo campaign; someone on several of those lists gets one copy.
If Brevo refuses a send, or a setting is missing, the run reports it as a health problem.

To flag particular sections or doctrines, set `ALERT_SECTIONS`, e.g. `s. 7, s. 15`
(on GitHub: Settings > Secrets and variables > Actions > Variables). `s. 7` also
matches its doctrines such as `s. 7 – arbitrariness`; `s. 2` matches `s. 2(a)` to
`s. 2(d)`. By default (`ALERT_SECTIONS_MODE=extra`) matching cases get an extra
priority email and every Charter case still arrives in the usual alert; with
`ALERT_SECTIONS_MODE=only`, only matching cases are emailed.

**Tests:**

```
uv run --with pytest --with requests --with beautifulsoup4 --with lxml pytest
```

**Checking the Charter classifier's accuracy:** `python scripts/validate_classifier.py reclassified`
runs the Monitor's classifier over the cached docket pages of the 872 SCC cases
(2011–2025) hand-reviewed in the Charter reclassification, with no internet needed.
Current result: precision 97.6% (204 of 209 flags are Charter cases), recall 79.1%
(204 of 258 Charter cases flagged), accuracy 93.2%. Every case and its result is
written to `data/classifier_validation_reclassified.csv`. The recall figure is on the
generous side: the "core" tier of the answer key was itself partly drawn from the
Registry keywords. For the 21 "argued" cases (Charter argued in the judgment but not
in the keywords or catchwords) the classifier catches only 5. The older `sample` / `score`
steps (a hand-labelled sample of fresh dockets) are described at the top of the script.

## License

Code: MIT License — open for use, adaptation, and contribution.

Data: the tables in `data/clean/` are released under the
[Creative Commons Attribution 4.0 International licence (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/).
The licence covers this project's own work: the Charter classification, the
cleaned and merged intervener names, intervener types and counts. The docket
information in the tables (parties, interveners, counsel, dates) is reproduced
from the [Supreme Court of Canada website](https://www.scc-csc.ca/) and remains
subject to the Court's [terms and conditions](https://scc-csc.ca/resources-ressources/terms-avis/),
which allow non-commercial reproduction. The tables are not an official version
of the Court's records and are not made in affiliation with, or with the
endorsement of, the Supreme Court of Canada. Each case links to its docket at
`docket_url`. See `docs/DATA_SOURCES.md` for every source and its terms.

## Acknowledgements

This project is funded through the Innovation Fellowship of the **Access to
Algorithmic Justice (A2AJ) Project** at Osgoode Hall Law School, York University,
with support from the **Law Foundation of Ontario**. It uses the A2AJ Canadian
case law dataset for case identification.
