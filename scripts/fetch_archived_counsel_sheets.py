"""Recover SCC counsel sheets that are no longer online, from the Internet Archive.

The SCC's counsel sheets (time allowed to each party and intervener at a hearing) are removed
some time after the hearing. They exist only on the website introduced in 2025: the earlier
site had no counsel sheets, so nothing before 2025 can be recovered. This script asks the
Internet Archive's Wayback Machine which counsel-sheet pages it saved, reads each saved copy
with the same parser the Monitor uses (scc_counsel_sheets.parse_counsel_sheet), and compares
the time on the sheet with the time read from the Court's orders (data/clean/oral_argument.csv).

How to run (PowerShell, from the repo root; a few seconds per page):

    $env:SCC_MONITOR_CONTACT = "you@example.com"
    uv run --python 3.12 --with requests --with beautifulsoup4 --with lxml python scripts/fetch_archived_counsel_sheets.py

Outputs (data/clean/):
  counsel_sheets_archive.csv     every row of every archived counsel sheet, with the snapshot it came from
  counsel_sheets_crosscheck.csv  for cases in the dataset: minutes on the order vs. on the counsel sheet

Archived copies are cited by their Wayback Machine address (snapshot_url). Coverage is whatever the
Archive happened to save, so this is a spot check, not a complete record.
"""
import csv
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scc_counsel_sheets import parse_counsel_sheet  # noqa: E402
from scc_orders import find_named, name_variants  # noqa: E402

# No server-side status filter: with one the Archive's index times out (HTTP 504). Filtered below instead.
CDX = ("https://web.archive.org/cdx/search/cdx?url=scc-csc.ca/cases-dossiers/hearings-audiences/scheduled-prevues/"
       "&matchType=prefix&fl=timestamp,original,statuscode&collapse=urlkey&limit=5000")
SNAPSHOT = "https://web.archive.org/web/{ts}id_/{url}"
CLEAN = ROOT / "data" / "clean"
OUT_ROWS = CLEAN / "counsel_sheets_archive.csv"
OUT_CHECK = CLEAN / "counsel_sheets_crosscheck.csv"
PAUSE = 2.0  # be polite to the Archive


def write_csv(path: Path, rows: list[dict], cols: list[str]):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def snapshots(session, tries: int = 4) -> list[dict]:
    """Archived counsel-sheet pages. Raises RuntimeError if the Archive's index does not answer."""
    for attempt in range(1, tries + 1):
        try:
            r = session.get(CDX, timeout=180)
            if r.status_code == 200:
                break
            problem = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            problem = str(e)
        print(f"  The Archive's index did not answer ({problem}); trying again ({attempt}/{tries}) ...")
        time.sleep(15 * attempt)
    else:
        raise RuntimeError("the Wayback Machine's index (CDX) did not answer; try again later")
    out = []
    for line in r.text.splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] != "200":
            continue
        m = re.search(r"/scheduled-prevues/(\d{4,6}(?:-\d{4,6})*)/?$", parts[1])
        if m:
            out.append({"ts": parts[0], "url": parts[1], "case_no": m.group(1)})
    return out


def main():
    contact = os.environ.get("SCC_MONITOR_CONTACT")
    if not contact:
        sys.exit("Set SCC_MONITOR_CONTACT to your e-mail address first.")
    session = requests.Session()
    session.headers["User-Agent"] = f"a2aj-charter-accelerator/0.1 (research; contact: {contact})"
    try:
        snaps = snapshots(session)
    except RuntimeError as e:
        sys.exit(f"Stopped: {e}. Nothing was written.")
    print(f"{len(snaps)} archived counsel sheet(s) found.")
    if not snaps:
        sys.exit("The Archive answered but listed no counsel sheets; nothing was written.")

    rows = []
    for i, s in enumerate(snaps, 1):
        snap_url = SNAPSHOT.format(**s)
        try:
            r = session.get(snap_url, timeout=60)
            r.raise_for_status()
            sheet = parse_counsel_sheet(r.content.decode("utf-8", errors="replace"))
        except Exception as e:
            print(f"  {s['case_no']}: could not read ({e})")
            continue
        for n, row in enumerate(sheet["rows"], 1):
            rows.append({"case_no": s["case_no"], "hearing_date": sheet["hearing_date"], "sitting": row["sitting"],
                         "row_no": n, "role": row["role"], "parties": row["parties"],
                         "counsel": "; ".join(row["counsel"]), "arguing": "; ".join(row["arguing"]),
                         "minutes": row["minutes"], "snapshot": s["ts"], "snapshot_url": snap_url})
        print(f"  {i}/{len(snaps)} {s['case_no']}: {len(sheet['rows'])} row(s)")
        time.sleep(PAUSE)
    write_csv(OUT_ROWS, rows, ["case_no", "hearing_date", "sitting", "row_no", "role", "parties", "counsel",
                               "arguing", "minutes", "snapshot", "snapshot_url"])

    # cross-check with the orders, for cases in the cleaned dataset
    checks = []
    oral = CLEAN / "oral_argument.csv"
    if oral.exists():
        with open(oral, encoding="utf-8-sig", newline="") as f:
            filings = list(csv.DictReader(f))
        for fl in filings:
            sheet_rows = [r for r in rows if fl["docket"] in r["case_no"].split("-") and r["role"] == "Intervener"]
            if not sheet_rows:
                continue
            keys = {fl["filing_id"]: name_variants(fl["filing_name"])}
            hit = next((r for r in sheet_rows if find_named(r["parties"], keys)), None)
            order_min = fl["minutes"] if fl["status"] == "oral" else ("0" if fl["status"] == "written_only" else "")
            sheet_min = "" if hit is None else str(hit["minutes"])
            checks.append({"docket": fl["docket"], "filing_name": fl["filing_name"], "order_status": fl["status"],
                           "order_minutes": order_min, "sheet_minutes": sheet_min if hit else "not on sheet",
                           "agree": ("yes" if hit and order_min == sheet_min else
                                     "no" if hit or fl["status"] == "oral" else "n/a"),
                           "snapshot_url": hit["snapshot_url"] if hit else sheet_rows[0]["snapshot_url"]})
    write_csv(OUT_CHECK, checks, ["docket", "filing_name", "order_status", "order_minutes", "sheet_minutes", "agree",
                                  "snapshot_url"])
    agree = sum(c["agree"] == "yes" for c in checks)
    print(f"\n{len(rows)} counsel-sheet row(s) from {len({r['case_no'] for r in rows})} hearing(s) -> "
          f"{OUT_ROWS.relative_to(ROOT)}")
    print(f"Cross-check: {agree} of {len(checks)} intervener(s) in the dataset agree with the orders -> "
          f"{OUT_CHECK.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
