"""Ottawa agent matching (Stage 2).

Every party appearing before the Supreme Court of Canada needs an Ottawa agent. This module
reads the cleaned SCC dataset (data/clean/, built by scripts/build_dataset.py) and answers:
which Ottawa agents have acted for non-government interveners in past Charter cases that
raised the same Charter sections as a new case?

Used by build_site.py (a list under each open case, and agents.html) and run_monitor.py
(a list in each alert email).

What the data can and cannot say. The SCC docket names each party's counsel and Ottawa
agent, with firm and city. It does not say whether they acted pro bono, so "acted for a
non-government intervener" is used as the closest available signal. The lists are a
starting point for outreach, not an endorsement; contact details are on the SCC docket.

Charter sections of a past case come from the Registry keywords and summary and from the
"Statutes and Regulations Cited" list of the judgment; they are grouped (s. 10(a)-(c) ->
s. 10, s. 11(a)-(i) -> s. 11, ss. 16-23 -> language rights; s. 2 and s. 24 keep their
subsections). Section 1 is ignored when matching: it is the limits clause, raised whenever
a right is infringed.
"""
import csv
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

CLEAN_DIR = Path(__file__).resolve().parent / "data" / "clean"
ACTIVE_SINCE = 2016      # agents whose last agent appearance is older are left out of suggestions
SUGGESTIONS = 5          # agents listed per case, at most one per firm

# =============================================================================
# Charter sections
# =============================================================================

SECTION_ORDER = ["s. 1", "s. 2(a)", "s. 2(b)", "s. 2(c)", "s. 2(d)", "s. 2", "s. 3", "s. 6", "s. 7", "s. 8",
                 "s. 9", "s. 10", "s. 11", "s. 12", "s. 13", "s. 14", "s. 15", "s. 16–23", "s. 24(1)",
                 "s. 24(2)", "s. 24", "s. 25", "s. 27", "s. 28", "s. 32", "s. 33"]
SECTION_NAMES = {
    "s. 1": "reasonable limits", "s. 2(a)": "religion", "s. 2(b)": "expression", "s. 2(c)": "assembly",
    "s. 2(d)": "association", "s. 2": "fundamental freedoms", "s. 3": "voting", "s. 6": "mobility",
    "s. 7": "life, liberty, security", "s. 8": "search and seizure", "s. 9": "arbitrary detention",
    "s. 10": "arrest or detention", "s. 11": "persons charged", "s. 12": "cruel and unusual",
    "s. 13": "self-incrimination", "s. 14": "interpreter", "s. 15": "equality", "s. 16–23": "language rights",
    "s. 24(1)": "remedies", "s. 24(2)": "exclusion of evidence", "s. 24": "remedies", "s. 25": "Aboriginal rights",
    "s. 27": "multicultural heritage", "s. 28": "gender equality", "s. 32": "application", "s. 33": "notwithstanding",
}
_TAG = re.compile(r"s\.\s*(\d+)(\([a-z0-9]+\))?(?:\s*[–-]\s*(\d+))?")


def section_group(tag: str):
    """'s. 7 – overbreadth' -> 's. 7'; 's. 11(b)' -> 's. 11'; 's. 16–22' -> 's. 16–23'; else None."""
    t = re.split(r"\s+[–-]\s+", tag.strip())[0]
    m = _TAG.match(t)
    if not m:
        return None
    num, sub, upto = int(m.group(1)), m.group(2) or "", m.group(3)
    if upto or 16 <= num <= 23:
        return "s. 16–23"
    if num == 2:
        return f"s. 2{sub}" if sub in ("(a)", "(b)", "(c)", "(d)") else "s. 2"
    if num == 24:
        return f"s. 24{sub}" if sub in ("(1)", "(2)") else "s. 24"
    g = f"s. {num}"
    return g if g in SECTION_ORDER else None


def case_sections(*tag_lists: str) -> list[str]:
    """Grouped sections from comma-separated tag lists, in Charter order; a bare 's. 2' or
    's. 24' is dropped when a subsection of it is present."""
    groups = {g for tags in tag_lists for t in (tags or "").split(",") if t.strip()
              for g in [section_group(t)] if g}
    if any(g.startswith("s. 2(") for g in groups):
        groups.discard("s. 2")
    if any(g.startswith("s. 24(") for g in groups):
        groups.discard("s. 24")
    return sorted(groups, key=SECTION_ORDER.index)


def related_sections(sections: list[str]) -> set[str]:
    """Sections that count as a match: a bare 's. 2' matches any s. 2(x) and the reverse."""
    out = set(sections)
    for s in sections:
        if s == "s. 2":
            out |= {"s. 2(a)", "s. 2(b)", "s. 2(c)", "s. 2(d)"}
        elif s.startswith("s. 2("):
            out.add("s. 2")
        elif s == "s. 24":
            out |= {"s. 24(1)", "s. 24(2)"}
        elif s.startswith("s. 24("):
            out.add("s. 24")
    return out


def lawyer_key(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^\w\s-]", " ", s).split())


# =============================================================================
# Agents
# =============================================================================

def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def load_agents(clean_dir: Path | None = None) -> dict | None:
    """{lawyer_key: agent} for every lawyer who acted as Ottawa agent for a non-government
    intervener in a Charter-layer case. None if the cleaned dataset is missing."""
    d = Path(clean_dir or CLEAN_DIR)
    if not all((d / f).exists() for f in ("cases.csv", "interveners.csv", "counsel.csv")):
        return None
    cases = {r["docket"]: r for r in _read(d / "cases.csv") if r["layer"] == "charter"}
    for c in cases.values():
        c["sections"] = case_sections(c["charter_sections_docket"], c["charter_sections_cited"])
    nongov = defaultdict(list)                 # filing_id -> non-government member names
    for r in _read(d / "interveners.csv"):
        if r["docket"] in cases and r["government"] == "0":
            nongov[r["filing_id"]].append(r["intervener"])
    agents = {}
    spellings = defaultdict(Counter)
    for r in _read(d / "counsel.csv"):
        if r["role"] != "Agent" or r["filing_id"] not in nongov:
            continue
        k = lawyer_key(r["lawyer"])
        spellings[k][r["lawyer"]] += 1
        a = agents.setdefault(k, {"key": k, "cases": {}, "firm_years": defaultdict(Counter),
                                  "cities": Counter()})
        c = cases[r["docket"]]
        e = a["cases"].setdefault(r["docket"], {"docket": r["docket"], "citation": c["citation"],
                                                "case_name": c["case_name"], "year": int(c["year"]),
                                                "sections": c["sections"], "interveners": set()})
        e["interveners"].update(nongov[r["filing_id"]])
        if r["firm"]:
            a["firm_years"][int(c["year"])][r["firm"]] += 1
        if r["city"]:
            a["cities"][r["city"]] += 1
    for k, a in agents.items():
        a["name"] = _top(spellings[k], 1)[0]
        a["last_year"] = max(e["year"] for e in a["cases"].values())
        recent = a["firm_years"][max(a["firm_years"])] if a["firm_years"] else Counter()
        a["firm"] = _top(recent, 1)[0] if recent else ""
        a["city"] = _top(a["cities"], 1)[0] if a["cities"] else ""
        a["section_counts"] = Counter(s for e in a["cases"].values() for s in e["sections"])
        a["intervener_counts"] = Counter(n for e in a["cases"].values() for n in e["interveners"])
    return agents


def _top(counter: Counter, n: int) -> list[str]:
    """Most common first, ties alphabetical (Counter.most_common keeps insertion order, which
    comes from set iteration here and so changes between runs)."""
    return [k for k, _ in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def suggest_agents(agents: dict | None, charter_tags: list[str], k: int = SUGGESTIONS,
                   active_since: int = ACTIVE_SINCE) -> list[dict]:
    """Agents with the most past Charter cases (for non-government interveners) raising the
    sections in charter_tags (the Monitor's tags, e.g. ['s. 2(a)', 's. 7 – arbitrariness']).
    Ties: more recent first, then more cases overall. [] if no section can be matched."""
    if not agents:
        return []
    wanted = [s for s in case_sections(", ".join(charter_tags)) if s != "s. 1"]
    if not wanted:
        return []
    match = related_sections(wanted)
    out = []
    for a in agents.values():
        if a["last_year"] < active_since:
            continue
        hits = [e for e in a["cases"].values() if match & set(e["sections"])]
        if not hits:
            continue
        hits.sort(key=lambda e: (-e["year"], e["citation"]))
        secs = [s for s in SECTION_ORDER if s in match and any(s in e["sections"] for e in hits)]
        secs = [s for s in secs if not (s in ("s. 2", "s. 24") and any(x.startswith(s + "(") for x in secs))]
        out.append({
            "name": a["name"], "firm": a["firm"], "city": a["city"],
            "matching_cases": len(hits), "total_cases": len(a["cases"]), "last_year": a["last_year"],
            "sections": secs,
            "interveners": _top(Counter(n for e in hits for n in e["interveners"]), 3),
            "examples": [e["citation"] for e in hits[:3]],
        })
    out.sort(key=lambda x: (-x["matching_cases"], -x["last_year"], -x["total_cases"], x["name"]))
    picked, firms = [], set()
    for x in out:                       # one agent per firm, so a conflict at one firm leaves options
        f = x["firm"].casefold()
        if f and f in firms:
            continue
        firms.add(f)
        picked.append(x)
        if len(picked) == k:
            break
    return picked


def directory(agents: dict | None) -> list[dict]:
    """Every agent, most cases first: for agents.html."""
    rows = []
    for a in (agents or {}).values():
        rows.append({
            "name": a["name"], "firm": a["firm"], "city": a["city"], "cases": len(a["cases"]),
            "last_year": a["last_year"],
            "sections": [s for s, _ in sorted(a["section_counts"].items(),
                                              key=lambda kv: (-kv[1], SECTION_ORDER.index(kv[0])))
                         if s != "s. 1"],
            "section_counts": {s: n for s, n in a["section_counts"].items() if s != "s. 1"},
            "interveners": _top(a["intervener_counts"], 3),
        })
    rows.sort(key=lambda r: (-r["cases"], -r["last_year"], r["name"]))
    return rows


def format_suggestions_text(suggestions: list[dict], indent: str = "    ") -> list[str]:
    """Plain-text lines for the alert email."""
    if not suggestions:
        return []
    lines = [indent[:-2] + "Ottawa agents who have acted for non-government interveners in past Charter cases "
             "on these sections (SCC dockets 2011-2025; pro bono status not recorded):"]
    for s in suggestions:
        where = ", ".join(x for x in (s["firm"], s["city"]) if x)
        lines.append(f"{indent}{s['name']}" + (f" ({where})" if where else "") +
                     f" - {s['matching_cases']} case{'s' if s['matching_cases'] != 1 else ''}"
                     f" on {', '.join(s['sections'])}, last {s['last_year']}" +
                     (f"; acted for {', '.join(s['interveners'])}" if s["interveners"] else ""))
    return lines
