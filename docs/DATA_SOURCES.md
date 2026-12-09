# Data sources and licensing log

Fellowship contract s. 3(b): every source must be used in compliance with law,
third-party Terms of Service and upstream licences, and I must have the right to
re-publish anything included in the final deliverables. Record each check here.

| Source | Used for | Terms checked? | Can re-publish? | Notes |
|--------|----------|----------------|-----------------|-------|
| A2AJ case law (HuggingFace: SCC, ONCA, BCCA) | Finding SCC decisions 2011–2025; counting Charter references and reading catchwords for the reclassification | Yes, 2026-12-09 | Not re-published: only citations, case names and counts derived from the text are | A2AJ's own work is MIT-licensed; each row also carries an upstream licence (may limit commercial use). Cite as: Sean Rehaag, Simon Wallace & Clifford McCarten, "A2AJ Canadian Case Law" (2025), Hugging Face Datasets. To confirm at the January review: the SCC rows' `upstream_license` text |
| SCC RSS/JSON feeds (decisions.scc-csc.ca) | Leave-grant alerts | Yes, 2026-12-09 (same terms as scc-csc.ca) | Yes, non-commercial | Feed confirmed to list leave grants; the Monitor polls once a day with a contact address in its User-Agent |
| SCC case dockets (scc-csc.ca) | Counsel/intervener data; deadlines; Monitor tracker | Yes, 2026-12-09 | Yes, non-commercial, with conditions | [SCC Terms and conditions](https://scc-csc.ca/resources-ressources/terms-avis/): non-commercial reproduction allowed without permission if the copy is accurate, names the SCC as source, says it is a copy of the version at the original URL, and is not presented as official or endorsed by the Court. Commercial redistribution needs written permission. The terms say nothing about automated access; the scripts read about one page per second. Every case in `data/clean/` and on the site links to its SCC docket |
| Ontario CA dockets | Stage 3 | TODO | TODO | |
| BC CA dockets | Stage 3 | TODO | TODO | |

## Open questions
- Publishing named individual counsel in an open dataset: any privacy or
  professional-conduct considerations? Decide before release. (Counsel names
  are on the public SCC docket; the SCC's court records policy addresses
  privacy in court records and should be read before the final release.)
- Licence of `data/clean/`: CC BY 4.0 covers this project's own work
  (classification, cleaning, merging, types). The docket information it
  reproduces remains subject to the SCC's terms, which allow non-commercial
  reproduction only. Confirm this split with A2AJ before the final release.
- Which SCC Rules provisions drive the deadline calculator? Verify each
  deadline against the current Rules; do not hard-code from memory.
