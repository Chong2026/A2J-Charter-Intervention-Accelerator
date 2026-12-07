# The cleaned SCC dataset (2011–2025): cases, interveners, counsel

Built by `scripts/build_dataset.py` from the re-classified case list
(`data/reclassify/scc_charter_review.csv`, see [CHARTER_RECLASSIFICATION.md](CHARTER_RECLASSIFICATION.md))
and the parties and counsel read from each case's SCC Registry docket page.

```powershell
uv run --python 3.12 --with openpyxl python scripts/build_dataset.py
uv run --python 3.12 python scripts/compare_old_dataset.py     # optional: old vs new
```

No internet is needed: the docket pages saved by `reclassify_scc.py` are reused.

## Tables (`data/clean/`)

| File | One row per | Main columns |
|---|---|---|
| `cases.csv` | case (primary docket) | `docket`, `citation`, `decision_date`, `year`, `layer` (charter / constitutional / outside), `tier`, `charter_sections_docket`, `charter_sections_cited`, `short_judgment`, `in_old_402`, `n_filings`, `n_interveners`, `n_interveners_excl_ag`, `n_interveners_nongov` |
| `interveners.csv` | intervener per case | `filing_id`, `filing_name` (as on the docket), `joint`, `intervener_raw` (the member's name as written), `intervener` (canonical name), `intervener_type`, `government` (1/0) |
| `counsel.csv` | lawyer per party per case | `party`, `party_role` (Appellant / Respondent / Intervener / Applicant / unknown), `filing_id` (interveners only), `role` (Counsel / Agent), `lawyer`, `honorifics`, `firm`, `city` |

`year` and `layer` are repeated in the intervener and counsel tables so they can be
filtered without a join. Join interveners to their counsel on `filing_id`.

**Joint filings.** Several organisations often file one joint factum
("Canadian Association of Crown Counsel and Ontario Crown Attorneys' Association").
Such a filing has one `filing_id` and one row per member in `interveners.csv`
(`joint = 1`); its counsel are attached to the filing. Count filings to measure
interventions, members to measure participation by organisation.

**Ottawa agents.** `role = Agent` rows are the Ottawa agents (cities: Ottawa or Gatineau);
counsel and agents of every party are included, which is the starting point for the agent
matching layer (Stage 2).

## Names and types

The same organisation is spelled many ways across 15 years of dockets. Names are merged
in three steps:

1. **Rules** for attorneys general and prosecution services
   ("Attorney General for the Province of British Columbia" → "Attorney General of British Columbia";
   French and English names of the Quebec DPCP → "Director of Criminal and Penal Prosecutions (Quebec)").
2. **Same words** apart from accents, punctuation, word order, small words and "Inc.":
   "Criminal Lawyers' Association (Ontario)" = "Criminal Lawyers' Association of Ontario".
3. **Near-identical spellings** (similarity ≥ 0.93, typos such as "Associaton"), unless the
   names mention different places ("Alberta …" vs "Ontario Human Rights Commission") or one
   is a regional branch ("West Coast LEAF"). Weaker matches are only suggested.

`intervener_type` is assigned by rules on the canonical name:

| Type | Includes | `government` |
|---|---|---|
| AG | attorneys general; a government appearing through its Minister of Justice | 1 |
| government | prosecution services; human rights commissions, privacy and information commissioners, ombudsmen, official languages commissioners; regulators (law societies, colleges); tribunals; municipalities; school boards; health authorities | 1 |
| Indigenous government | First Nations, bands, tribal councils, Métis and Inuit governments (Métis Nation of Ontario, Cree Nation Government, Nunatsiavut Government) | 1 |
| NGO | associations, clinics, advocacy, professional and business organisations, religious bodies, and Indigenous representative organisations (Assembly of First Nations, Chiefs of Ontario, Métis National Council, Inuit Tapiriit Kanatami) | 0 |
| union | trade unions and bargaining agents (including police associations and Crown attorneys' associations) | 0 |
| company | businesses, including media companies and Crown-owned companies run as businesses | 0 |
| individual | people intervening in their own name | 0 |
| other | universities, and anything that fits nowhere else | 0 |

Two per-case counts leave out government participants:

- `n_interveners_excl_ag`: all interveners except attorneys general, most of whom intervene
  as of right on a constitutional question;
- `n_interveners_nongov`: only non-government interveners (`government = 0`): this is the
  count to use for civil-society participation. In the Charter layer: 1,834 interveners,
  1,434 excluding AGs, 1,273 non-government.

Independent officers of a legislature (human rights commissions, privacy commissioners,
ombudsmen) are counted as government: they are public bodies, even though they often take
positions against the government. Indigenous representative organisations are counted as
NGOs; the nations and governments they represent are not. Statutory self-regulating bodies
(law societies, professional colleges, the national farm-products marketing agencies such as
Chicken Farmers of Canada) are counted as government.

**One organisation, one name.** Beyond spelling, these are counted under one name (set by
hand in `review_names.xlsx`, `names` sheet):

- branches, sections, chapters, divisions and union locals of the same organisation
  (Amnesty International's Canadian sections, CUPE locals, Council of Canadians chapters,
  CMHA divisions, SABA Toronto), always under the parent organisation's name;
- subsidiaries and divisions of the same company (Bell Mobilité and CTV → Bell Canada;
  Vidéotron → Quebecor Media; Citytv → Rogers Communications);
- organisations that changed their name (Pro Bono Law Ontario → Pro Bono Ontario;
  Canadian Association for Community Living → Inclusion Canada; CAIR-CAN → National
  Council of Canadian Muslims; Canadian HIV/AIDS Legal Network → HIV Legal Network;
  AUCC → Universities Canada; CSST → CNESST; CLP → Administrative Labour Tribunal;
  Association des avocats de la défense de Montréal → … de Montréal-Laval-Longueuil);
- a party named together with its representative ("Gitxaala Nation, represented by Chief …").

Independent organisations that only share a generic name stay apart: the BC and Canadian
Civil Liberties Associations, the provincial trial lawyers' and criminal defence lawyers'
associations, provincial mining associations, human rights commissions, Women's LEAF and
West Coast LEAF.

**Left out.** Interveners granted anonymity (named only "A", "B", "X", "K.B." …) and any name
marked `delete` are left out of every table, with their counsel.

## Checking by hand: `data/clean/review_names.xlsx`

Three sheets; fill in the yellow column only where you disagree (blank = accept), save,
and run the script again. Entries are kept on every run.

| Sheet | Yellow column | What to type |
|---|---|---|
| `joint_filings` | `split` | `no` to keep the filing as one intervener, or the members separated by ` \| ` |
| `names` | `canonical` | the name to count this spelling under; `yes` accepts the `suggestion`, `no` rejects it, `delete` leaves it out |
| `types` | `type` | AG, government, Indigenous government, NGO, union, company, individual or other; `delete` leaves it out |

The `notes` column is for people only; the script does not read it.

The `joint_filings` sheet lists each filing exactly as the docket writes it, so two
spellings of the same filing appear on two rows there; they are merged on the `names`
sheet. Members cut out of a joint filing lose a leading article ("la Fédération …" →
"Fédération …").

Rows are sorted so the ones most worth checking come first: split filings, then merged and
suggested names, then types marked `check = 1` (guesses: individuals, Indigenous nations,
regulators, unrecognised names) by number of Charter cases.

## Comparison with the old dataset

`scripts/compare_old_dataset.py` compares the old `data/A2J_Intervenors_Full_Dataset_FIXED.csv`
with the new tables, case by case, at the level of the filing as the docket lists it. The
docket page is the reference.

Results (December 2026), Charter-layer cases that were in the old dataset (244):

| | Old | Docket | Matched | Precision | Recall |
|---|---|---|---|---|---|
| Interveners | 1,569 | 1,569 | 1,551 | 98.9% | 98.9% |
| Counsel of matched interveners | 3,078 | 3,069 | 3,060 | 99.4% | 99.7% |

In 230 of the 244 cases (94%) the two lists agree exactly. The differences:

- **The old dataset has 18 names that are not interveners on the docket.** Of these, 8 are the
  main parties of one case (*Quebec (AG) v. Alliance du personnel professionnel*, 2018 SCC 17),
  4 are amici curiae, 2 are an appellant or respondent, 3 are spellings that differ too much
  to match automatically, and 1 is not on the docket at all.
- **The old dataset misses 18 interveners in 4 cases**, mostly in *Saskatchewan Federation of
  Labour*, 2015 SCC 4 (10), and *Bedford*, 2013 SCC 72 (4).

So the old intervener lists were accurate. The rebuild matters mainly because it changes
*which cases* are counted (see CHARTER_RECLASSIFICATION.md), adds the 14 Charter cases the
old selection missed, and adds Ottawa agents, cities, firms and parties' counsel, which the
old dataset did not have.

Per-case details: `data/clean/old_vs_new/by_case.csv` and `mismatches.csv`.

## Known limits

- **Joined appeals.** 48 judgments cover several dockets; parties and counsel are read from
  the primary docket only. Interveners are usually listed on every joined docket.
- **`party_role = unknown`** (193 counsel entries, about 1%): amici curiae, and main parties
  the docket-page parser did not pick up. No intervener is affected: 3,138 of 3,144 intervener
  filings have counsel attached.
- **Lawyer names** are cleaned of honorifics (Q.C., K.C., Ad. E.) but not otherwise merged;
  "Jill D. Makepeace" and "Jill D, Makepeace" are still two spellings.
- **Firms.** Where the docket gives no firm name, the first address line appeared in its place;
  those are blanked.
- **Types are rule-based** until checked by hand in `review_names.xlsx`.
