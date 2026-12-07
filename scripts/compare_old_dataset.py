"""Compare the old intervener dataset with the new one built from SCC docket pages.

Old: data/A2J_Intervenors_Full_Dataset_FIXED.csv (402 cases, extracted in the 2026 course
     project). Each case lists "[Intervener] Name -> counsel, counsel".
New: data/clean/interveners.csv and data/clean/counsel.csv (scripts/build_dataset.py),
     read from the Registry docket pages.

The comparison is made per case at the level of the filing as the docket lists it (a joint
filing counts once), so the two sources are compared like for like. Names are matched on
their comparison key, then by similarity. The docket page is treated as the reference:

  precision  share of the old dataset's interveners that are on the docket
  recall     share of the docket's interveners that the old dataset found

Counsel are compared for matched interveners only (surname + first initial). The old
dataset lists counsel of record; Ottawa agents are counted separately.

Scope: the Charter-layer cases that were already in the old dataset (244), and for
reference all old cases still in 2011-2025.

Outputs (data/clean/old_vs_new/):
  by_case.csv     one row per case: counts and the unmatched names on each side
  mismatches.csv  one row per unmatched name, with the closest name on the other side

How to run (PowerShell, from the repo root; run build_dataset.py first)
    uv run --python 3.12 python scripts/compare_old_dataset.py
"""
import csv
import importlib.util
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OLD_DATASET = ROOT / "data" / "A2J_Intervenors_Full_Dataset_FIXED.csv"
CLEAN = ROOT / "data" / "clean"
OUT_DIR = CLEAN / "old_vs_new"
MATCH_MIN = 0.85

_spec = importlib.util.spec_from_file_location("build_dataset", Path(__file__).with_name("build_dataset.py"))
bd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bd)


# =============================================================================
# Parsing and matching
# =============================================================================

_HON = re.compile(r"^(?:Q\.?\s?C\.?|K\.?\s?C\.?|Ad\.?\s?E\.?|c\.?r\.?|LSM|C\.M\.|IPC|Ph\.?D\.?)$", re.I)


def split_counsel(s: str) -> list[str]:
    """'A. Smith, Q.C., B. Jones' -> ['A. Smith', 'B. Jones']"""
    out = []
    for p in (x.strip() for x in s.split(",")):
        if not p:
            continue
        if _HON.match(p) and out:
            continue
        out.append(p)
    return out


def parse_old(text: str) -> list[tuple[str, list[str]]]:
    """[(intervener, [counsel])] from the old Intervenors_and_Counsel cell."""
    out = []
    for line in str(text or "").splitlines():
        m = re.match(r"\s*\[Intervener\]\s*(.+?)\s*(?:->\s*(.*))?$", line)
        if m:
            out.append((bd.clean_name(m.group(1)), split_counsel(m.group(2) or "")))
    return out


def match_key(name: str) -> str:
    r = bd.rule_canonical(name)
    return bd.compact_key(r[0]) if r else (bd.compact_key(name) or bd.name_key(name))


def name_score(a: str, b: str) -> float:
    ka, kb = match_key(a), match_key(b)
    if ka == kb or bd.group_key(a) == bd.group_key(b):
        return 1.0
    s = bd.similarity(ka, kb)
    if len(ka) > 12 and len(kb) > 12 and (ka in kb or kb in ka):
        s = max(s, 0.9)
    return s


def match_lists(old: list[str], new: list[str]):
    """Greedy one-to-one matching, best pairs first. Returns (pairs, old_only, new_only)."""
    scores = sorted(((name_score(o, n), i, j) for i, o in enumerate(old) for j, n in enumerate(new)),
                    reverse=True)
    used_o, used_n, pairs = set(), set(), []
    for s, i, j in scores:
        if s < MATCH_MIN:
            break
        if i in used_o or j in used_n:
            continue
        used_o.add(i)
        used_n.add(j)
        pairs.append((old[i], new[j], s))
    return (pairs, [o for i, o in enumerate(old) if i not in used_o],
            [n for j, n in enumerate(new) if j not in used_n])


def person_key(name: str) -> str:
    """'Palbinder K. Shergill' -> 'shergill p'"""
    toks = re.sub(r"[^\w\s-]", " ", bd.fold(name)).split()
    toks = [t for t in toks if t not in ("qc", "kc", "ad", "e", "cr", "me", "mtre")]
    if not toks:
        return ""
    return f"{toks[-1]} {toks[0][0]}" if len(toks) > 1 else toks[0]


def closest(name: str, others: list[str]) -> tuple[str, float]:
    if not others:
        return "", 0.0
    best = max(others, key=lambda o: name_score(name, o))
    return best, round(name_score(name, best), 2)


# =============================================================================
# Run
# =============================================================================

def read_csv(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def main():
    for p in (OLD_DATASET, bd.CASES_CSV, bd.INTERVENERS_CSV, bd.COUNSEL_CSV):
        if not p.exists():
            sys.exit(f"{bd._rel(p)} not found: run scripts/build_dataset.py first.")
    cases = {r["docket"]: r for r in read_csv(bd.CASES_CSV)}
    alias = {}
    for d, r in cases.items():
        for x in r["all_dockets"].split():
            alias.setdefault(x, d)

    old_by = defaultdict(list)          # primary docket -> [(name, counsel)]
    old_rows = read_csv(OLD_DATASET)
    not_found = []
    for r in old_rows:
        d = str(r["Docket_Number"]).strip()
        p = d if d in cases else alias.get(d)
        if p is None:
            not_found.append(d)
            continue
        old_by[p].extend(parse_old(r["Intervenors_and_Counsel"]))

    filings = defaultdict(dict)          # docket -> {filing_name: filing_id}
    for r in read_csv(bd.INTERVENERS_CSV):
        filings[r["docket"]][r["filing_name"]] = r["filing_id"]
    counsel = defaultdict(lambda: {"Counsel": set(), "Agent": set()})
    for r in read_csv(bd.COUNSEL_CSV):
        if r["filing_id"]:
            counsel[r["filing_id"]][r["role"]].add(person_key(r["lawyer"]))

    by_case, mismatches = [], []
    for d in sorted(old_by, key=lambda x: cases[x]["decision_date"]):
        c = cases[d]
        old = old_by[d]
        old_names = list(dict.fromkeys(n for n, _ in old))
        new_names = list(filings.get(d, {}))
        pairs, old_only, new_only = match_lists(old_names, new_names)
        old_counsel = {n: {person_key(x) for x in cl if person_key(x)} for n, cl in old}
        c_match = c_old = c_new = c_agent = 0
        for o, n, _ in pairs:
            fid = filings[d][n]
            oc, nc, na = old_counsel.get(o, set()), counsel[fid]["Counsel"], counsel[fid]["Agent"]
            c_match += len(oc & nc)
            c_old += len(oc)
            c_new += len(nc)
            c_agent += len((oc - nc) & na)
        by_case.append({
            "docket": d, "citation": c["citation"], "case_name": c["case_name"], "layer": c["layer"],
            "in_scope_244": int(c["layer"] == "charter"),
            "n_old": len(old_names), "n_new": len(new_names), "matched": len(pairs),
            "old_only": " | ".join(old_only), "new_only": " | ".join(new_only),
            "counsel_old": c_old, "counsel_new": c_new, "counsel_matched": c_match,
            "old_counsel_who_are_agents": c_agent,
        })
        for o in old_only:
            b, s = closest(o, new_only or new_names)
            mismatches.append({"docket": d, "citation": c["citation"], "layer": c["layer"],
                               "side": "old only", "name": o, "closest_on_other_side": b, "score": s})
        for n in new_only:
            b, s = closest(n, old_only or old_names)
            mismatches.append({"docket": d, "citation": c["citation"], "layer": c["layer"],
                               "side": "new only", "name": n, "closest_on_other_side": b, "score": s})

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bd.write_csv(OUT_DIR / "by_case.csv", by_case, list(by_case[0]))
    bd.write_csv(OUT_DIR / "mismatches.csv", mismatches,
                 ["docket", "citation", "layer", "side", "name", "closest_on_other_side", "score"])

    def report(rows, label):
        o = sum(r["n_old"] for r in rows)
        n = sum(r["n_new"] for r in rows)
        m = sum(r["matched"] for r in rows)
        co, cn, cm = (sum(r[k] for r in rows) for k in ("counsel_old", "counsel_new", "counsel_matched"))
        ca = sum(r["old_counsel_who_are_agents"] for r in rows)
        exact = sum(1 for r in rows if r["n_old"] == r["n_new"] == r["matched"])
        print(f"{label}: {len(rows)} cases")
        print(f"  interveners  old {o}, docket {n}, matched {m}  ->  precision {m / o:.1%}, recall {m / n:.1%}"
              if o and n else f"  interveners  old {o}, docket {n}")
        print(f"  cases where both lists agree exactly: {exact} ({exact / len(rows):.0%})")
        print(f"  old found none, docket has some: {sum(1 for r in rows if r['n_old'] == 0 and r['n_new'])}; "
              f"old has some, docket none: {sum(1 for r in rows if r['n_new'] == 0 and r['n_old'])}")
        if co and cn:
            print(f"  counsel (matched interveners)  old {co}, docket {cn}, matched {cm}  ->  "
                  f"precision {cm / co:.1%}, recall {cm / cn:.1%}; old counsel who are Ottawa agents: {ca}")

    print(f"Wrote {bd._rel(OUT_DIR / 'by_case.csv')} and {bd._rel(OUT_DIR / 'mismatches.csv')}\n")
    report([r for r in by_case if r["in_scope_244"]], "Charter layer, in the old dataset")
    report(by_case, "All old cases (2011-2025)")
    if not_found:
        print(f"\nOld dockets not in the 2011-2025 case list: {len(not_found)} ({', '.join(not_found[:10])})")


if __name__ == "__main__":
    main()
