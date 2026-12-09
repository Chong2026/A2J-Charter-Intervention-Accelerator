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

All four are rebuilt from the cleaned dataset with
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
- Publishes a public page of Charter appeals open for intervention, with a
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
- Runs daily on GitHub Actions (`.github/workflows/weekly-monitor.yml`) and emails
  an alert for each new Charter case. Alerts currently go to the maintainer only;
  subscriber sign-up is planned.

## Planned Development (2026–2027)

- Ottawa agent matching layer
- Expansion to Ontario and BC Courts of Appeal
- Intervention application toolkit with LLM-assisted drafting

## Repository Layout

```
notebooks/       original analysis notebook (SCC Charter cases 2011–2025)
visualizations/  network map, heatmap and dashboards
data/            datasets, plus monitor.sqlite (state of the Monitor)
run_monitor.py   Monitor entry point: feed -> docket pages -> SQLite -> email
scc_parse.py     parsing of SCC decision pages, dockets and scheduling letters
alerts.py        alert email formatting and sending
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

**Checking the Charter classifier's accuracy:** `scripts/validate_classifier.py`
samples known Charter cases from the 402-case dataset plus other dockets, fetches
their SCC docket pages, and reports accuracy, recall and precision once the other
dockets have been labelled by hand. See the instructions at the top of the script.

## License

Code: MIT License — open for use, adaptation, and contribution.
Any datasets published by this project will be released under CC-BY or CC0, as
noted in each dataset's documentation.

## Acknowledgements

This project is funded through the Innovation Fellowship of the **Access to
Algorithmic Justice (A2AJ) Project** at Osgoode Hall Law School, York University,
with support from the **Law Foundation of Ontario**. It uses the A2AJ Canadian
case law dataset for case identification.
