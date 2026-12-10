"""Baseline for the SCC intervention pilot: who got oral argument, and for how long?

Why this exists
---------------
On 19 November 2026 the SCC announced a pilot for hearings after 12 April 2027: interveners
(Attorneys General included) must ask for oral argument and say why it would help; those
allowed get 5 to 10 minutes and may appear in person. Whether this shuts out public-interest
interveners can only be judged against what happened before. This script builds that
baseline from the SCC dockets of the cases in data/clean/cases.csv: for every intervener
filing, whether the Court let it argue orally, for how many minutes, and on what basis.

How to run (PowerShell, from the repo root)
-------------------------------------------
First run: reads the docket page of every Charter case with interveners (224 pages, about
one per second, 5 minutes). If it is interrupted, run it again: it resumes.

    $env:SCC_MONITOR_CONTACT = "you@example.com"
    uv run --python 3.12 --with requests --with beautifulsoup4 --with lxml python scripts/build_oral_argument.py

Include the constitutional and Aboriginal law layer too:

    ... python scripts/build_oral_argument.py --layers charter,constitutional

Re-read the saved docket pages after a change to scc_orders.py (no internet needed):

    ... python scripts/build_oral_argument.py --offline

Outputs (data/clean/)
---------------------
  oral_argument.csv          one row per intervener filing: status (oral / written_only /
                             deferred_no_ruling / not_found), minutes, basis (order / notice)
  oral_argument_rulings.csv  every ruling sentence read from the orders, for checking
  intervention_motions.csv   every applicant for leave to intervene, and whether it became an
                             intervener (granted / not_granted: refused, withdrawn, or a name
                             spelt differently - an upper bound on refusals)
  oral_argument_summary.md   the baseline tables
  counsel_sheets.csv         every counsel sheet the Monitor has saved (time allowed per party and
                             intervener at each hearing since December 2026; scc_counsel_sheets.py)
  oral_argument_monitor.csv  the same reading for the appeals the Monitor follows now (from
                             data/monitor.sqlite, no internet needed); `pilot` = 1 when the
                             hearing is after 12 April 2027, so the pilot rules apply
Saved docket pages: data/oral/cache/dockets.jsonl (not committed). See docs/ORAL_ARGUMENT.md.
"""
import argparse
import csv
import json
import os
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scc_orders import (appearance_notices, final_status, find_named, hearing_date, name_key, name_variants,  # noqa: E402
                        oral_rulings, other_dockets)

CLEAN = ROOT / "data" / "clean"
CASES_CSV = CLEAN / "cases.csv"
INTERVENERS_CSV = CLEAN / "interveners.csv"
CACHE = ROOT / "data" / "oral" / "cache" / "dockets.jsonl"
OUT_FILINGS = CLEAN / "oral_argument.csv"
OUT_RULINGS = CLEAN / "oral_argument_rulings.csv"
OUT_MOTIONS = CLEAN / "intervention_motions.csv"
OUT_SUMMARY = CLEAN / "oral_argument_summary.md"
OUT_MONITOR = CLEAN / "oral_argument_monitor.csv"
OUT_SHEETS = CLEAN / "counsel_sheets.csv"
MONITOR_DB = ROOT / "data" / "monitor.sqlite"
PILOT_START = "2027-04-13"  # pilot applies to hearings after 12 April 2027
DOCKET_URL = "https://www.scc-csc.ca/cases-dossiers/search-recherche/{}/"

# Periods by hearing year. 2020-2021: hearings by video during COVID-19. Nov. 2021: Notice to
# the Profession on interventions (no new issues, no duplication, no position on outcome).
PERIODS = [("2009-2014", 2009, 2014), ("2015-2019", 2015, 2019), ("2020-2021", 2020, 2021),
           ("2022-2025", 2022, 2025)]
GROUPS = ["Attorney General", "Other government", "Non-government"]


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict], cols: list[str]):
    try:
        f = open(path, "w", encoding="utf-8-sig", newline="")
    except PermissionError:  # the file is open in Excel, which locks it on Windows
        path = path.with_name(path.stem + "_new" + path.suffix)
        print(f"! {path.name.replace('_new', '')} is open in another program (Excel?); wrote {path.name} instead.")
        f = open(path, "w", encoding="utf-8-sig", newline="")
    with f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------------------
# Docket pages
# ---------------------------------------------------------------------------
def load_cache() -> dict:
    out = {}
    if CACHE.exists():
        for line in CACHE.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if not r.get("error"):
                    out[r["docket"]] = r
    return out


def fetch_missing(dockets: list[str], cache: dict):
    missing = [d for d in dockets if d not in cache]
    if not missing:
        return
    contact = os.environ.get("SCC_MONITOR_CONTACT")
    if not contact:
        sys.exit("Set SCC_MONITOR_CONTACT to your e-mail address first (it is sent to the SCC with each request).")
    from run_monitor import Fetcher  # noqa: E402  (needs requests)
    from scc_parse import html_to_lines  # noqa: E402
    from scc_tracker import parse_parties, parse_proceedings  # noqa: E402

    fetcher = Fetcher(contact)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    print(f"Reading {len(missing)} docket page(s) from the SCC (about one per second) ...")
    with open(CACHE, "a", encoding="utf-8") as f:
        for i, d in enumerate(missing, 1):
            rec = {"docket": d, "fetched": datetime.now().isoformat(timespec="seconds")}
            try:
                lines = html_to_lines(fetcher.get(DOCKET_URL.format(d)))
                rec.update(proceedings=parse_proceedings(lines), parties=parse_parties(lines))
                if not rec["proceedings"]:
                    rec["error"] = "no list of proceedings on the page"
            except Exception as exc:  # keep going; the docket is retried on the next run
                rec["error"] = str(exc)[:200]
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            if not rec.get("error"):
                cache[d] = rec
            if i % 25 == 0 or i == len(missing):
                print(f"  {i}/{len(missing)}")


# ---------------------------------------------------------------------------
# Rosters and classification
# ---------------------------------------------------------------------------
def build_rosters(interveners: list[dict]) -> tuple[dict, dict]:
    """{docket: {filing_id: [names]}} and {filing_id: {"filing_name", "type", "government"}}."""
    rosters, info = defaultdict(dict), {}
    members = defaultdict(list)
    for r in interveners:
        fid = r["filing_id"]
        names = rosters[r["docket"]].setdefault(fid, [])
        # Not the canonical name: it can merge a branch into its national body
        # ("John Howard Society of Saskatchewan" -> "... of Canada"), which would match the wrong order.
        for n in (r["filing_name"], r["intervener_raw"]):
            if n and n not in names:
                names.append(n)
        members[fid].append(r)
    for fid, rows in members.items():
        types = Counter(r["intervener_type"] for r in rows)
        info[fid] = {"filing_name": rows[0]["filing_name"], "type": types.most_common(1)[0][0],
                     "government": max(int(r["government"] or 0) for r in rows)}
    return rosters, info


def type_group(t: str, government: int) -> str:
    if t == "AG":
        return "Attorney General"
    return "Other government" if government else "Non-government"


def period_of(year: int) -> str:
    return next((p for p, a, b in PERIODS if a <= year <= b), "")


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}%" if d else "-"


def summary_md(rows: list[dict], motions: list[dict], n_cases: int) -> str:
    out = [f"# Intervener oral argument at the SCC: baseline before the 2027 pilot",
           "",
           f"Generated by `scripts/build_oral_argument.py` on {datetime.now():%Y-%m-%d}. "
           f"{n_cases} cases with interveners, {len(rows)} intervener filings. Periods are by hearing year.",
           "",
           "## Share of intervener filings allowed to argue orally",
           "",
           "| Period | Group | Filings | Oral | Written only | No ruling found | Of oral: 5 min | 10 min | Other / unstated |",
           "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    by = defaultdict(list)
    for r in rows:
        by[(r["period"], r["type_group"])].append(r)
    for p, _, _ in PERIODS + [("All", 0, 0)]:
        for g in GROUPS:
            rs = [r for r in rows if (p == "All" or r["period"] == p) and r["type_group"] == g]
            if not rs:
                continue
            oral = [r for r in rs if r["status"] == "oral"]
            mins = Counter(r["minutes"] for r in oral)
            other = len(oral) - mins.get(5, 0) - mins.get(10, 0)
            out.append(f"| {p} | {g} | {len(rs)} | {pct(len(oral), len(rs))} | "
                       f"{pct(sum(r['status'] == 'written_only' for r in rs), len(rs))} | "
                       f"{pct(sum(r['status'] in ('not_found', 'deferred_no_ruling') for r in rs), len(rs))} | "
                       f"{pct(mins.get(5, 0), len(oral))} | {pct(mins.get(10, 0), len(oral))} | {pct(other, len(oral))} |")
    out += ["", "## Minutes allowed (filings with a stated time)", "",
            "| Period | Group | Filings with minutes | Median | Mean |", "|---|---|---:|---:|---:|"]
    for p, _, _ in PERIODS:
        for g in GROUPS:
            m = [r["minutes"] for r in rows if r["period"] == p and r["type_group"] == g
                 and r["status"] == "oral" and isinstance(r["minutes"], int)]
            if m:
                out.append(f"| {p} | {g} | {len(m)} | {statistics.median(m):g} | {statistics.mean(m):.1f} |")
    out += ["", "## Motions for leave to intervene", "",
            "Applicants counted from the docket's motion entries; `not granted` also catches withdrawn motions "
            "and names spelt differently, so it is an upper bound on refusals.", "",
            "| Period | Applicants | Granted | Not granted |", "|---|---:|---:|---:|"]
    for p, _, _ in PERIODS:
        ms = [m for m in motions if m["period"] == p]
        if ms:
            bad = sum(m["outcome"] == "not_granted" for m in ms)
            out.append(f"| {p} | {len(ms)} | {len(ms) - bad} | {bad} ({pct(bad, len(ms))}) |")
    basis = Counter((r["status"], r["basis"]) for r in rows)
    out += ["", "## How each status was found", "",
            "| Status | From an order | From the notice of appearance only | - |", "|---|---:|---:|---:|"]
    for s in ("oral", "written_only", "deferred_no_ruling", "not_found"):
        out.append(f"| {s} | {basis[(s, 'order')]} | {basis[(s, 'notice')]} | {basis[(s, '')]} |")
    out += ["", "Attorneys General who intervene as of right on a constitutional question often have no order "
            "setting their time (it followed from the Rules and the 2017 Notice to the Profession), so many of "
            "their rows rely on the notice of appearance or stay `not_found`.",
            "", "Rows with `not_found` usually mean an intervener's name on the order is spelt differently "
            "from the dataset, or the ruling was made in correspondence that is not on the docket. "
            "Check them in `oral_argument_rulings.csv` before quoting a figure."]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Appeals followed by the Monitor
# ---------------------------------------------------------------------------
def monitor_rows() -> list[dict]:
    """Oral-argument rulings for the Charter appeals in data/monitor.sqlite (no internet)."""
    import sqlite3
    if not MONITOR_DB.exists():
        return []
    db = sqlite3.connect(MONITOR_DB)
    out = []
    cases = db.execute("SELECT case_no, title, hearing_date FROM pending_cases WHERE is_charter=1 "
                       "ORDER BY granted_on").fetchall()
    for case_no, title, stored_hearing in cases:
        procs = [{"date": d, "text": t} for d, t in
                 db.execute("SELECT date, text FROM case_events WHERE case_no=? ORDER BY seq", (case_no,))]
        parties = db.execute("SELECT name, status FROM case_parties WHERE case_no=? AND role='Intervener' "
                             "ORDER BY name", (case_no,)).fetchall()
        roster = {name: [name] for name, _ in parties}
        state, audit = oral_rulings(procs, roster)
        notices = appearance_notices(procs, roster)
        heard = hearing_date(procs) or (stored_hearing or "")
        modes = [a["sentence"] for a in audit if a["kind"] == "mode"]
        for name, status in parties:
            st = final_status(state.get(name), notices.get(name))
            if st["status"] == "not_found" and status == "Pending":
                st["status"] = "motion_pending"
            ru, no = state.get(name) or {}, notices.get(name) or {}
            out.append({"case_no": case_no, "title": title, "hearing_date": heard,
                        "pilot": int(bool(heard) and heard >= PILOT_START), "intervener": name,
                        "docket_status": status, "oral_status": st["status"], "minutes": st["minutes"],
                        "basis": st["basis"], "ruling_date": ru.get("date", ""),
                        "notice": no.get("notice", ""), "appearance_mode": no.get("mode", ""),
                        "mode_wording": " / ".join(modes)[:600], "ruling_text": ru.get("sentence", ""),
                        "docket_url": DOCKET_URL.format(case_no)})
    # time on the counsel sheet, where the Monitor has saved one (scc_counsel_sheets.py)
    from scc_counsel_sheets import load_rows
    sheets = [r for r in load_rows(db) if r["role"] == "Intervener"]
    for r in out:
        keys = {r["intervener"]: name_variants(r["intervener"])}
        hit = next((s for s in sheets if s["case_no"] == r["case_no"] and find_named(s["parties"], keys)), None)
        r["sheet_minutes"] = hit["minutes"] if hit else ""
        r["sheet_arguing"] = hit["arguing"] if hit else ""
    db.close()
    return out


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--layers", default="charter", help="comma-separated: charter, constitutional, outside")
    ap.add_argument("--offline", action="store_true", help="use saved docket pages only")
    args = ap.parse_args()
    layers = {x.strip() for x in args.layers.split(",") if x.strip()}

    cases = [c for c in read_csv(CASES_CSV) if c["layer"] in layers and int(c["n_filings"] or 0) > 0]
    rosters, info = build_rosters(read_csv(INTERVENERS_CSV))
    cache = load_cache()
    if not args.offline:
        fetch_missing([c["docket"] for c in cases], cache)

    filings, rulings, motions, missing = [], [], [], []
    for c in cases:
        d = c["docket"]
        rec = cache.get(d)
        if not rec:
            missing.append(d)
            continue
        procs, roster = rec["proceedings"], rosters.get(d, {})
        heard = hearing_date(procs)
        year = int(heard[:4]) if heard else int(c["year"])
        state, audit = oral_rulings(procs, roster)
        notices = appearance_notices(procs, roster)
        for fid in sorted(roster):
            fi = info[fid]
            st = final_status(state.get(fid), notices.get(fid))
            ru, no = state.get(fid) or {}, notices.get(fid) or {}
            filings.append({
                "docket": d, "citation": c["citation"], "decision_year": c["year"], "hearing_date": heard,
                "period": period_of(year), "layer": c["layer"], "filing_id": fid,
                "filing_name": fi["filing_name"], "intervener_type": fi["type"], "government": fi["government"],
                "type_group": type_group(fi["type"], fi["government"]), "status": st["status"],
                "minutes": st["minutes"], "basis": st["basis"], "ruling_date": ru.get("date", ""),
                "ruling_source": ru.get("source", ""), "ruling_scope": ru.get("scope", ""),
                "notice": no.get("notice", ""), "appearance_mode": no.get("mode", ""),
                "ruling_text": ru.get("sentence", ""), "docket_url": DOCKET_URL.format(d)})
        names = {fid: info[fid]["filing_name"] for fid in roster}
        for a in audit:
            n, stated = len(a["filings"]), a["stated"]
            joined = other_dockets(a["entry_text"], d)
            if stated is None:
                check = ""
            elif stated == n:
                check = "matches"
            elif joined:
                check = (f"order covers joined appeal(s) {', '.join(joined)}: its count includes their interveners, "
                         f"which are not interveners in {d}")
            else:
                check = "DIFFERS: check the order"
            rulings.append({"docket": d, "date": a["date"], "source": a["source"], "kind": a["kind"],
                            "scope": a["scope"], "minutes": a["minutes"], "n_filings": n,
                            "stated_in_order": "" if stated is None else stated, "count_check": check,
                            "filing_ids": " | ".join(a["filings"]),
                            "filings": " | ".join(names[f] for f in a["filings"]), "sentence": a["sentence"]})
        # Refused applicants drop off the docket's party list once the case is decided, so the
        # motions are counted from the "Motion for leave to intervene" entries (filer after ' | ').
        keys = {fid: sorted({v for n in names for v in name_variants(n)}) for fid, names in roster.items()}
        seen = {}
        for e in procs:
            if e["text"].startswith("Motion for leave to intervene") and " | " in e["text"]:
                filer = e["text"].rpartition(" | ")[2].strip()
                k = name_key(filer)
                if k and k not in seen:
                    seen[k] = filer
                    matched = find_named(filer, keys)
                    motions.append({"docket": d, "decision_year": c["year"], "period": period_of(year),
                                    "applicant": filer, "outcome": "granted" if matched else "not_granted",
                                    "filing_id": "; ".join(sorted(matched))})

    write_csv(OUT_FILINGS, filings, list(filings[0]) if filings else ["docket"])
    write_csv(OUT_RULINGS, rulings, ["docket", "date", "source", "kind", "scope", "minutes", "n_filings",
                                     "stated_in_order", "count_check", "filing_ids", "filings", "sentence"])
    write_csv(OUT_MOTIONS, motions, ["docket", "decision_year", "period", "applicant", "outcome", "filing_id"])
    mon = monitor_rows()
    write_csv(OUT_MONITOR, mon, ["case_no", "title", "hearing_date", "pilot", "intervener", "docket_status",
                                 "oral_status", "minutes", "sheet_minutes", "sheet_arguing", "basis", "ruling_date",
                                 "notice", "appearance_mode", "mode_wording", "ruling_text", "docket_url"])
    if MONITOR_DB.exists():
        import sqlite3
        from scc_counsel_sheets import load_rows
        sheets = load_rows(sqlite3.connect(MONITOR_DB))
        write_csv(OUT_SHEETS, sheets, ["case_no", "hearing_date", "case_name", "row_no", "role", "parties", "counsel",
                                       "arguing", "minutes", "reply_minutes", "page_modified", "last_fetched"])
    n_cases = len({f["docket"] for f in filings})
    OUT_SUMMARY.write_text(summary_md(filings, motions, n_cases), encoding="utf-8")

    st = Counter(f["status"] for f in filings)
    print(f"\n{n_cases} cases, {len(filings)} intervener filings: " +
          ", ".join(f"{k} {v}" for k, v in st.most_common()))
    if missing:
        print(f"{len(missing)} docket(s) could not be read; run again to retry: {', '.join(missing[:10])}")
    print(f"Monitor: {len({m['case_no'] for m in mon})} followed Charter appeal(s), {len(mon)} intervener(s), "
          f"{sum(m['pilot'] for m in mon)} under the pilot rules")
    print(f"Wrote {OUT_FILINGS.relative_to(ROOT)}, {OUT_RULINGS.relative_to(ROOT)}, "
          f"{OUT_MOTIONS.relative_to(ROOT)}, {OUT_MONITOR.relative_to(ROOT)} and {OUT_SUMMARY.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
