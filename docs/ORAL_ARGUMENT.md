# Intervener oral argument: baseline for the SCC's 2027 pilot

## Why

On 19 November 2026 the Supreme Court of Canada announced a pilot project on interventions
for hearings after 12 April 2027. Under the pilot:

- oral argument is no longer given by default (neither the usual 5 minutes for interveners nor
  the 10 minutes for an Attorney General intervening under rule 33(4)): an intervener must ask
  for it, in the motion for leave to intervene or, for an intervention as of right, in its
  factum, and explain how oral submissions would be useful to the Court;
- interveners allowed to argue usually get 5 to 10 minutes (rule 59(2));
- counsel may appear in person or by videoconference; only one counsel may argue in person, and
  must file with the notice of appearance (rule 71(4)) an attestation that the client was told
  appearing in person is optional and that all forms of submission receive equal consideration;
- judgments list at most four counsel per intervener.

The Notice does not say how the Court will choose which interveners argue orally, when it will
decide, or how long the pilot will run. Whether the pilot narrows access for public-interest interveners can only be
judged against what happened before it. This part of the project records that baseline and
then follows the pilot as it runs.

## What is measured

For every intervener filing in the cleaned SCC dataset (`data/clean/interveners.csv`;
Charter layer by default), from the SCC docket:

| Field | Meaning |
|---|---|
| `status` | `oral`, `written_only`, `deferred_no_ruling` (oral argument deferred, no later ruling on the docket), `not_found` |
| `minutes` | time allowed, when the order states it |
| `basis` | `order` (the Court's order) or `notice` (only the intervener's notice of appearance) |
| `ruling_scope` | how the order named the intervener: `named`, `all_other` ("All other interveners..."), `implicit` ("The said interveners..."), `implicit_all`, `motion_granted` (a Rule 71(3) request granted without a stated time) |
| `notice`, `appearance_mode` | from the intervener's notice of appearance: `oral` / `written_only`; `in_person` / `virtual` when stated |

Also written: every ruling sentence read (`oral_argument_rulings.csv`, for checking), the
status of every intervener on each docket including refused applicants
(`intervention_motions.csv`), the summary tables (`oral_argument_summary.md`), and the same
reading for the appeals the Monitor follows now (`oral_argument_monitor.csv`, with
`pilot = 1` when the hearing is after 12 April 2027).

## How the orders are read

The Court's orders are copied in full into the docket's list of proceedings
(`scc_orders.py`):

- **Decision on the motion for leave to intervene** usually settles oral argument since about
  2019 ("The said interveners ... are each granted permission to present oral argument not
  exceeding five (5) minutes").
- Before that, the question was usually **deferred** at the leave stage and decided in a later
  **Order by** ("... are each granted permission ... ten (10) minutes"; "The factums of ... will
  be considered without the need for oral argument").
- **Decision on motion to extend time** can grant a late request under Rule 71(3).
- A later order replaces an earlier one (time varied, or a deferral decided).

Interveners are matched to the order by name (accents, punctuation, "the", "(jointly)" and
"Attorney General for/of" ignored). "All other interveners" applies to every intervener not
given time earlier in the same order; "the said interveners" applies to the interveners named
elsewhere in that order, leaving out applicants whose motion was dismissed. When no order
decides the question, the intervener's notice of appearance ("... will present oral argument" /
"... rely on written submissions only") is used and `basis` says so.

## First results (10 December 2026, Charter layer; matching revised the same day)

224 Charter cases with interveners, 1,604 intervener filings; full tables in
`data/clean/oral_argument_summary.md`. Periods are by hearing year.

- **Oral argument has been close to universal.** Since 2015 about nine in ten intervener
  filings were allowed to argue; in 2022-2025, 97% of non-government filings argued orally and
  none was limited to written submissions by order.
- **The time was halved around 2015.** In 2009-2014, 84% of non-government interveners who
  argued had 10 minutes; from 2015 on, most had 5 minutes (78% in 2015-2019, 97% in 2020-2021,
  88% in 2022-2025).
- **The Attorney General distinction is what the pilot removes.** In 2022-2025, 51% of
  Attorneys General who argued had 10 minutes, against none of the non-government interveners
  (88% had 5 minutes).
- **"Written submissions only" orders were a pre-2015 tool** (12% of non-government filings in
  2009-2014), and disappeared after 2021.
- **Few motions fail.** At most 6-11% of applicants per period did not become interveners
  (an upper bound: it includes withdrawn motions and spelling mismatches).

What to watch under the pilot: the share of non-government interveners who argue orally
(97% in 2022-2025), whether those who argue get more than 5 minutes, and whether the gap
with Attorneys General reappears.

## Counsel sheets: the time actually allotted at each hearing

For every scheduled hearing the SCC posts a counsel sheet listing each party and intervener,
its counsel (those who will argue in bold) and the time allowed
(e.g. <https://www.scc-csc.ca/cases-dossiers/hearings-audiences/scheduled-prevues/42141/>).
The page is taken down some time after the hearing. Counsel sheets exist only on the SCC website
introduced in 2025 (the earlier site had none), so they cannot check the baseline before 2025.
For 2025-2026, `scripts/fetch_archived_counsel_sheets.py` recovers the copies saved by the
Internet Archive's Wayback Machine (about 20 hearings as of December 2026) into
`data/clean/counsel_sheets_archive.csv`, each row citing its snapshot, and compares them with the
orders in `data/clean/counsel_sheets_crosscheck.csv`. Of the Charter cases in the dataset, two
have an archived sheet (*Dorsey*, 41132, and *Carignan*, 41186); all 18 of their interveners
have the same time on the sheet as in the orders. From December 2026 the Monitor saves every counsel sheet on each run
(`scc_counsel_sheets.py`, tables `counsel_sheet_pages` and `counsel_sheet_rows` in
`data/monitor.sqlite`), re-reading it until the hearing so that the last version is kept.
`build_oral_argument.py` exports them to `data/clean/counsel_sheets.csv` and, for the appeals
the Monitor follows, puts the counsel-sheet time (`sheet_minutes`) next to the time read from
the orders in `oral_argument_monitor.csv`. Under the pilot this is the record of who was allowed
to argue and for how long.

## Limits

- Attorneys General intervening as of right on a constitutional question often have no order
  setting their time, so their status often comes from the notice of appearance, or is
  `not_found`.
- A name spelt differently in the order and in the dataset is not matched. `not_found` rows
  should be checked against `oral_argument_rulings.csv` and the docket before a figure is
  quoted.
- *Imperial Oil v. Jacques* (35226, 2014) has 44 filings in `interveners.csv` that are
  impleaded parties in a Quebec class action, not interveners; they account for most
  non-government `not_found` rows (25 of 1,021 remain without it). To be fixed in the clean
  dataset.
- Each ruling sentence is checked against the number the order itself states ("the said ten
  (10) interveners"): `count_check` in `oral_argument_rulings.csv` says `matches`, notes an
  order that covers appeals heard together (its count includes their interveners), or says
  `DIFFERS`. Remaining differences mostly come from joint filings that the dataset splits or
  merges differently from the order, or from names spelt differently on the docket; check
  those rows by hand.
- Directions given by letter (not copied to the docket) are not seen.
- The time actually used at the hearing is not recorded on the docket; this is the time
  allowed.

## How to run

From the repo root in PowerShell (the SCC site is read from your own computer, as for
`scripts/reclassify_scc.py`; about 5 minutes the first time):

```powershell
$env:SCC_MONITOR_CONTACT = "you@example.com"
uv run --python 3.12 --with requests --with beautifulsoup4 --with lxml python scripts/build_oral_argument.py
```

`--offline` re-reads the saved pages (`data/oral/cache/`, not committed) after a change to
`scc_orders.py`; `--layers charter,constitutional` adds the constitutional and Aboriginal law
layer. Tests: `tests/test_scc_orders.py`.

## Sources

Supreme Court of Canada, Notice to the Profession, "Motions for leave to intervene and oral argument
at the hearing of the appeal" (November 2026):
<https://www.scc-csc.ca/parties/arf-lrf/notices-avis/26-11/>. Docket information is reproduced under
the SCC's terms (see `DATA_SOURCES.md`). Later notices, news and research are listed on the site's
Rules & news page (`data/intervention_updates.json`).
