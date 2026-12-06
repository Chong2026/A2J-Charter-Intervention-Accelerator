# Re-classifying the SCC Charter case set (2011–2025)

Status: December 2026. Signals collected (October 2026); hand review of the 119 flagged cases completed.

## Why

The original dataset of 402 "SCC Charter cases" (2011–2025) was selected from the A2AJ
SCC data with one regular expression applied to the full text of each judgment:

```
\b(?:Charter of Rights and Freedoms|s\.?\s*15|s\.?\s*7)\b
```

This matches section 7 or 15 of *any* statute and every passing reference to the Charter.
A random sample of 30 of the 402 cases, checked against the SCC Registry's subject
keywords, found that only about half raised a Charter issue. The per-section counts
(`All_Sections`) had the same problem: every "s. X" in a judgment was treated as a
Charter section.

The intervenor and counsel data extracted for each case (the scraping and LLM-parsing
step) is not affected; only the selection of cases and the section labels are.

## Method

`scripts/reclassify_scc.py` reads every SCC decision dated 2011–2025 in the A2AJ dataset
(877 decisions, 873 dockets) and the SCC docket page of every case that mentions the
Charter or was in the original 402. For each docket it records three independent signals:

1. **Registry subject keywords** on the SCC docket page (for older dockets, the same
   subject line at the start of the case summary). This is the source the Monitor uses.
2. **Headnote catchwords** of the judgment ("Constitutional law — Charter of Rights — …").
3. **References in the reasons**: the number of references to the Canadian Charter
   (references to the Quebec Charter, the Vancouver Charter, the Community Charter, the
   UN Charter, royal charters etc. are counted separately), the Charter sections listed
   under "Statutes and Regulations Cited", and short passages around the references.

Each docket gets a suggested tier:

| Tier | Rule |
|---|---|
| **core** | The Charter appears in the Registry keywords or in the headnote catchwords |
| **argued** | Not core, but at least 10 references to the Canadian Charter in the judgment |
| **incidental** | 1–9 references |
| **none** | No reference to the Canadian Charter |

Cases are flagged for hand review when the signals conflict: keywords and catchwords
disagree; a non-core case has 5 or more references; references may be to the Quebec (or
another) Charter; the docket page title does not match the case name; or the old docket
number was not found in the A2AJ data.

The intended Charter dataset is **core + argued**, with the tier kept as a column so that
analyses can be run on core cases only.

## Hand-review rules

Applied to the rows in `data/reclassify/review_todo.xlsx`. Leave `manual_tier` blank to
accept the suggestion.

- **Keywords and catchwords disagree (suggested core).** Keep core if a Charter question
  was before the Court at any stage of the appeal (leave questions or headnote), even if
  the Court decided the case on another ground. Downgrade only if the Charter is plainly
  peripheral to what was appealed.
- **Many references but not in keywords or catchwords (suggested argued or incidental).**
  *argued* if a party advanced a Charter claim, defence or remedy (infringement, s. 1,
  s. 24) and the Court addressed it, or a Charter right decisively shaped the
  interpretation adopted. *incidental* if the Charter is cited in passing, as one of
  several "Charter values" in ordinary statutory interpretation, or by analogy.
- **Possible Quebec (or other) Charter.** If the references are mainly to the Quebec
  Charter or another instrument, *incidental* (or *none* if the Canadian Charter is not
  discussed at all).
- **Docket number checks.** Confirm that the docket page belongs to the same case.

## Preliminary results (before hand review)

Of the original 402 dockets (401 matched in the A2AJ data):

| Suggested tier | Cases | Share |
|---|---|---|
| core | 191 | 48% |
| argued | 36 | 9% |
| incidental | 102 | 25% |
| none (no reference to the Canadian Charter at all) | 72 | 18% |

Ten Charter cases were missing from the original set (7 core, 3 argued), mostly short
oral judgments that mention the Charter only once.

Validation against the 30-case sample: every *core* case was labelled Charter and every
*none* case was labelled non-Charter; disagreement was confined to the *argued* tier,
which is why every argued case is reviewed by hand.

## Results after hand review

All 119 flagged dockets were reviewed by hand; the other 754 keep their suggested tier.
The labels applied in review (finalised 5 December 2026):

- **core**: the SCC decided or substantively analysed a Charter right or remedy
  (infringement, s. 1 justification, s. 24 remedy), even if the Registry keywords and
  catchwords did not mention the Charter. *Doré* stays core as the framework case for
  Charter protections in administrative decisions.
- **argued**: no Charter challenge was decided, but the Court engaged with a Charter
  argument: Charter values shaped the interpretation adopted (*Mabior*), a Charter-values
  argument was rejected with reasons (*Clarke*, *Wilson*: no ambiguity, per *Bell
  ExpressVu*), a Charter claim was raised but not analysed in depth, or the Charter does
  not apply directly.
- **incidental**: Charter values or Charter rights mentioned only in passing or as
  confirmation of a result reached on other grounds (*Hutchinson*), or a link only through
  a precedent relied on below (*Bharwani*).
- Rights under s. 35 of the Constitution Act, 1982 are outside the Charter (ss. 1–34)
  (*Desautel*), as are division-of-powers questions (*Reference re Genetic
  Non-Discrimination Act*). References only to the Quebec Charter, municipal charters
  (the BC Community Charter) or the UN Charter were labelled incidental or none.

| Final tier | All dockets 2011–2025 | Of the original 402 | Not in the original set |
|---|---|---|---|
See "Final numbers" below for the figures after all docket pages were read (December 2026).

## Final numbers (December 2026)

In December 2026 the docket page of every case was read (not only those mentioning the
Charter), with parties and counsel, for the constitutional layer below. This added a few
core cases whose Registry keywords raise a Charter issue although the judgment does not
use the word, and corrected one docket number (R. v. Borowiec, 2016 SCC 11: 36585, not
36565). Cases total 872.

**Short judgments.** 191 judgments are under 6,000 characters (mostly oral or summary
dispositions); 28 of them are in the Charter layer, several with interveners. Their tier
reflects Charter relevance like any other case; analyses that need full reasons exclude
them with the `short_judgment` column.

**Layers.** *charter* = core + argued. *constitutional* = other cases whose Registry
keywords or headnote catchwords place them in constitutional or Aboriginal law (e.g.
division of powers, s. 35 rights, treaty rights).

| Layer | Cases |
|---|---|
| charter (237 core + 21 argued) | 258 |
| constitutional | 55 |
| outside both | 559 |

**Years.** Only complete calendar years are included: 2011–2025. Decisions of 2026 are to
be added once the year is over and the A2AJ data covers it (planned: March 2027); the
script prints a reminder when a complete year is missing.

## Files

- `data/reclassify/scc_charter_review.csv`: all dockets, signals, suggested and manual tiers
- `data/reclassify/review_todo.xlsx`: the flagged rows, formatted for review in Excel
- `data/reclassify/cache/`: A2AJ signals and docket pages (not committed; rebuilt by the script)
