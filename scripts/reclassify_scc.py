"""Re-classify SCC decisions (2011-2025): which ones are really Charter cases?

Why this exists
---------------
The original 402-case dataset was selected with a regex that matched
"Charter of Rights and Freedoms", "s. 7" or "s. 15" anywhere in a judgment. That
catches s. 7 of any statute and every passing reference to the Charter, so a large
share of the 402 cases are not Charter cases. This script rebuilds the selection
from three independent signals per case:

  1. SCC Registry docket keywords (the same source the Monitor uses);
  2. the headnote catchwords of the judgment ("Constitutional law -- Charter of
     Rights -- Freedom of expression -- ...");
  3. how often the reasons refer to the Canadian Charter (references to the Quebec
     Charter, the Vancouver Charter etc. are counted separately), plus the Charter
     sections listed under "Statutes and Regulations Cited".

Each docket gets a suggested tier:

  core        the Charter is an issue in the appeal (docket keywords or catchwords)
  argued      not in keywords or catchwords, but the reasons discuss the Charter at length
  incidental  a few passing references only
  none        no reference to the Canadian Charter at all

Rows with review = 1 have conflicting or weak signals. They are also written to
data/reclassify/review_todo.xlsx, formatted for checking in Excel: choose a tier in
manual_tier only where you disagree with suggested_tier (blank = accept), add a note
if useful, and save the file (keep the .xlsx format). Your manual_tier and notes are
kept when the script is run again. See docs/CHARTER_RECLASSIFICATION.md.

How to run (PowerShell, from the repo root)
-------------------------------------------
First run: downloads the A2AJ SCC data and reads the docket page of every case that
mentions the Charter (about one page per second, roughly 15-25 minutes). If it is
interrupted, run it again: it resumes where it stopped.

    $env:SCC_MONITOR_CONTACT = "you@example.com"
    uv run --python 3.12 --with datasets --with pandas --with requests --with beautifulsoup4 --with lxml --with openpyxl python scripts/reclassify_scc.py

After changing the thresholds below, relabel from the saved data (no internet needed):

    uv run --python 3.12 --with pandas --with beautifulsoup4 --with lxml --with openpyxl python scripts/reclassify_scc.py --relabel

After a script update that changes what is read from the judgments, re-read the A2AJ
data (saved docket pages are reused; pages saved before parties and counsel were
collected are read again):

    uv run --python 3.12 --with datasets --with pandas --with requests --with beautifulsoup4 --with lxml --with openpyxl python scripts/reclassify_scc.py --reindex

Output: data/reclassify/scc_charter_review.csv (one row per docket).
Working files (A2AJ signals, docket pages) are kept in data/reclassify/cache/.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from charter_tags import explicit_sections, tag_charter_case  # noqa: E402

OLD_DATASET = ROOT / "data" / "A2J_Intervenors_Full_Dataset_FIXED.csv"
OUT_DIR = ROOT / "data" / "reclassify"
CACHE_DIR = OUT_DIR / "cache"
INDEX_CSV = CACHE_DIR / "a2aj_scc_signals.csv"
DOCKET_CACHE = CACHE_DIR / "docket_pages.jsonl"
REVIEW_CSV = OUT_DIR / "scc_charter_review.csv"
REVIEW_XLSX = OUT_DIR / "review_todo.xlsx"      # the rows to check, formatted for Excel
DOCKET_URL = "https://www.scc-csc.ca/cases-dossiers/search-recherche/{}/"
# First and last decision year. Only complete calendar years are included: 2026 is to be
# added once the year is over and the A2AJ data covers all of it (planned: March 2027).
YEARS = (2011, 2025)

# --- Thresholds (edit, then run with --relabel) ------------------------------
ARGUED_MIN = 10   # Canadian Charter references needed for "argued" when not core
REVIEW_MIN = 5    # non-core cases with at least this many references go to review
OTHER_CHARTER_MIN = 3  # references to the Quebec (or another) Charter that trigger a check
SHORT_JUDGMENT_MAX = 6000  # characters: shorter judgments are flagged as short (mostly oral or summary)

# Docket numbers read from the A2AJ text that are wrong, checked by hand: citation -> docket
DOCKET_CORRECTIONS = {
    "2016 SCC 11": "36585",   # R. v. Borowiec: text gives 36565, which is Peavine Metis Settlement v. Isbister
}

REVIEW_COLUMNS = [
    "review", "review_reasons", "suggested_tier", "manual_tier", "notes",
    "docket", "case_name", "citation", "decision_date", "in_old_402",
    "docket_keywords_charter", "catchwords_charter", "catchwords_found",
    "canadian_mentions", "canadian_named", "other_charter_mentions",
    "statutes_cite_charter", "sections_docket", "sections_statutes",
    "layer", "short_judgment", "constitutional_keywords", "catchwords_constitutional", "n_interveners",
    "docket_title", "name_match", "docket_guessed", "keywords", "charter_snippets", "summary",
    "url", "docket_url", "all_dockets", "n_decisions", "fetch_error",
]
KEEP_FROM_PREVIOUS = ("manual_tier", "notes")


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return str(p)


# =============================================================================
# Pure text functions (unit-tested in tests/test_reclassify_scc.py)
# =============================================================================
_CHARTER_WORD = re.compile(r"\bCharter\b")  # capital C only: skips "charter flight" etc.
_OTHER_BEFORE = re.compile(
    r"(?:Quebec|Québec|Vancouver|Winnipeg|Montréal|Montreal|City|Ville|Saint John|Halifax|Community|Royal|"
    r"United Nations|UN|European|Social|Olympic|Municipal)\W{0,3}$", re.I)
_OTHER_AFTER = re.compile(
    r"^\s+of\s+(?:human\s+rights|the\s+French\s+language|Ville|the\s+City|the\s+United\s+Nations|"
    r"Fundamental\s+Rights)", re.I)
_CANADIAN_NAMED = re.compile(r"Canadian\s+Charter|Charter\s+of\s+Rights\s+and\s+Freedoms")


def count_mentions(text: str) -> dict:
    """Count references to the Canadian Charter vs other charters.

    canadian        every 'Charter' that is not clearly another charter (includes 'the Charter')
    canadian_named  'Canadian Charter' / 'Charter of Rights and Freedoms' (not '... of human rights ...')
    other           Quebec Charter, Charter of human rights and freedoms, Vancouver Charter, ...
    """
    text = text or ""
    canadian = other = 0
    for m in _CHARTER_WORD.finditer(text):
        before = text[max(0, m.start() - 15):m.start()]
        after = text[m.end():m.end() + 40]
        if _OTHER_BEFORE.search(before) or _OTHER_AFTER.match(after):
            other += 1
        else:
            canadian += 1
    return {"canadian": canadian, "canadian_named": len(_CANADIAN_NAMED.findall(text)), "other": other}


_HEAD_END = re.compile(r"Cases Cited|Statutes and Regulations Cited|Authors Cited|"
                       r"The judgment of the Court was delivered by|delivered the judgment")
_DASH = r"(?:[—–]|--|\s-\s)"
_CATCHWORDS = re.compile(rf"\w\s*{_DASH}\s*[A-Z][^.\n]{{0,200}}?{_DASH}\s*[A-Z]")
_CATCHWORD_CHARTER = re.compile(
    rf"(?:Canadian\s+)?Charter\s+of\s+Rights(?:\s+and\s+Freedoms)?\s*{_DASH}"
    rf"|{_DASH}\s*(?:Canadian\s+)?Charter\s+of\s+Rights\b", re.I)


_CONSTITUTIONAL = r"(?:Constitutional\s+law|Aboriginal\s+law|Aboriginal\s+peoples|Indigenous\s+peoples)"
_CATCHWORD_CONSTITUTIONAL = re.compile(rf"{_CONSTITUTIONAL}\s*{_DASH}", re.I)
_KEYWORDS_CONSTITUTIONAL = re.compile(
    r"\b(?:Constitutional law|Aboriginal law|Aboriginal peoples|Indigenous peoples|Aboriginal rights|"
    r"Treaty rights|Division of powers)\b", re.I)


def constitutional_keywords(keywords: str) -> bool:
    """Registry subject line places the case in constitutional or Aboriginal law."""
    return bool(_KEYWORDS_CONSTITUTIONAL.search(keywords or ""))


def assign_layer(final_tier: str, keywords: str, catchwords_constitutional) -> str:
    """'charter' (core + argued), 'constitutional' (other constitutional / Aboriginal law
    cases, by Registry keywords or headnote catchwords), or '' (outside both layers)."""
    if final_tier in ("core", "argued"):
        return "charter"
    if constitutional_keywords(keywords) or str(catchwords_constitutional) == "True":
        return "constitutional"
    return ""


def head_region(text: str) -> str:
    """The part of the judgment before 'Cases Cited' etc.: title, catchwords, headnote."""
    text = text or ""
    m = _HEAD_END.search(text, 0, 40000)
    return text[:m.start()] if m else text[:20000]


def catchword_signals(text: str) -> tuple[bool, bool]:
    """(catchwords_found, charter_in_catchwords)."""
    head = head_region(text)
    # "Charter of human rights" (Quebec) does not match: the pattern needs "Charter of Rights"
    return bool(_CATCHWORDS.search(head)), bool(_CATCHWORD_CHARTER.search(head))


_STATUTES_END = re.compile(r"Authors Cited|Treaties and Other|Rules Cited|APPEALS? from|"
                           r"REFERENCE by|History and Disposition|Treaties")


def statutes_block(text: str) -> str:
    text = text or ""
    m = re.search(r"Statutes and Regulations Cited", text)
    if not m:
        return ""
    rest = text[m.end():m.end() + 8000]
    e = _STATUTES_END.search(rest)
    return rest[:e.start()] if e else rest[:3000]


_DOCKET_RX = re.compile(
    r"(?:Docket|File\s+Nos?\.?|No\s+du\s+greffe|Dossiers?)\s*[:.]?\s*(\d{5}(?:\s*(?:,|and|et|&)\s*\d{5})*)", re.I)


def docket_numbers(text: str) -> tuple[list[str], bool]:
    """(dockets, guessed). guessed=True when no 'Docket:'/'File No.:' label was found and
    the first 5-digit number near the top was used instead (the old pipeline's fallback)."""
    text = text or ""
    m = _DOCKET_RX.search(text[:30000])
    if m:
        return re.findall(r"\d{5}", m.group(1)), False
    fb = re.search(r"\b(\d{5})\b", text[:1000])
    return ([fb.group(1)], True) if fb else ([], False)


_STOP = set("""v vs the and for her his majesty king queen attorney general canada canadian quebec
québec ontario british columbia alberta saskatchewan manitoba nova scotia new brunswick newfoundland
labrador prince edward island yukon northwest territories nunavut province minister ministry
director public prosecutions crown right inc ltd limited corporation city town municipality
procureur général reine roi des les une sous canada's association society reference
""".split())


def _name_tokens(name: str) -> set[str]:
    return {w for w in re.findall(r"[a-zà-ÿ]{3,}", (name or "").lower()) if w not in _STOP}


def names_match(case_name: str, docket_title: str):
    """True/False when both names have distinctive words; None when it cannot be judged."""
    a, b = _name_tokens(case_name), _name_tokens(docket_title)
    if not a or not b:
        return None
    return bool(a & b)


def parse_docket_title(lines: list[str], docket: str) -> str:
    """On SCC docket pages the case title is the line right after the bare docket number."""
    for i, ln in enumerate(lines[:-1]):
        if ln.strip() == str(docket):
            return lines[i + 1]
    return ""


def charter_snippets(text: str, k: int = 4, width: int = 180) -> str:
    """Up to k short passages around Canadian Charter references in the reasons
    (skipping the headnote and the lists of cases and statutes cited), so that a
    reviewer can judge the role of the Charter without opening the judgment."""
    text = text or ""
    start = len(head_region(text))
    block = statutes_block(text)
    if block:
        start = max(start, text.find(block) + len(block))
    out, last_end = [], -1
    for m in _CHARTER_WORD.finditer(text, start):
        before = text[max(0, m.start() - 15):m.start()]
        if _OTHER_BEFORE.search(before) or _OTHER_AFTER.match(text[m.end():m.end() + 40]):
            continue
        if m.start() < last_end:          # already inside the previous passage
            continue
        a, b = max(0, m.start() - width), min(len(text), m.end() + width)
        out.append("…" + re.sub(r"\s+", " ", text[a:b]).strip() + "…")
        last_end = b
        if len(out) == k:
            break
    return " ||| ".join(out)


_DISCLAIMER = re.compile(r"^.*?for information purposes only\.\s*", re.S)
_SUBJECT_SPLIT = re.compile(r"\s[-—–]\s?|\s?[-—–]\s")


def docket_subjects(keywords: str, summary: str) -> str:
    """The Registry's subject line for a docket.

    Newer dockets have it under 'Keywords'. Older ones (roughly before 2017) show
    'Keywords: None.' and put the same dash-separated subject line at the start of
    the summary, after the Registrar's disclaimer. In that case the dash-separated
    segments at the start of the summary are used, stopping where the narrative begins.
    """
    kw = (keywords or "").strip()
    if kw and kw.rstrip(".").lower() != "none":
        return kw
    text = _DISCLAIMER.sub("", summary or "", count=1).strip()
    parts = _SUBJECT_SPLIT.split(text)
    if len(parts) < 2:
        return ""
    out = []
    for part in parts:
        if len(part) > 250 or (out and re.search(r"[.?]\s+[A-Z]", part)):
            m = re.search(r"^.*?[.?](?=\s+[A-Z]|$)", part, re.S)   # keep up to the end of the sentence
            out.append(m.group(0) if m else part[:250])
            break
        out.append(part)
    return " - ".join(p.strip() for p in out)


def suggest_tier(s: dict) -> tuple[str, list[str]]:
    """s: one docket's signals. Returns (tier, review reasons)."""
    n = int(s.get("canadian_mentions") or 0)
    kw = bool(s.get("docket_keywords_charter"))
    cw = bool(s.get("catchwords_charter"))
    if kw or cw:
        tier = "core"
    elif n >= ARGUED_MIN:
        tier = "argued"
    elif n > 0:
        tier = "incidental"
    else:
        tier = "none"

    reasons = []
    if tier == "core" and s.get("catchwords_found") and s.get("keywords") and kw != cw:
        reasons.append("docket keywords and headnote catchwords disagree")
    if tier in ("argued", "incidental") and n >= REVIEW_MIN:
        reasons.append(f"{n} Charter references but none in keywords or catchwords")
    other = int(s.get("other_charter_mentions") or 0)
    if other >= OTHER_CHARTER_MIN and other >= int(s.get("canadian_named") or 0) and tier != "none":
        reasons.append("references may be to the Quebec (or another) Charter")
    if s.get("name_match") is False or s.get("name_match") == "False":
        reasons.append("docket page title does not match the case name: docket number may be wrong")
    if s.get("fetch_error") and n > 0:
        reasons.append("docket page could not be read")
    elif n > 0 and not s.get("keywords") and not s.get("catchwords_found") and tier != "none":
        reasons.append("no docket keywords and no catchwords found")
    if s.get("docket_guessed") in (True, "True") and tier != "none":
        reasons.append("docket number guessed from the text")
    return tier, reasons


def merge_previous(rows: list[dict], previous: list[dict]) -> list[dict]:
    """Carry manual_tier and notes over from an earlier review file (matched by docket)."""
    old = {str(r.get("docket")): r for r in previous}
    for r in rows:
        p = old.get(str(r["docket"]))
        if p:
            for k in KEEP_FROM_PREVIOUS:
                v = p.get(k)
                if v is not None and str(v).strip() and str(v) != "nan":
                    r[k] = v
    return rows


# =============================================================================
# Step 1: signals from the A2AJ SCC dataset
# =============================================================================
def build_index():
    import pandas as pd
    from datasets import load_dataset

    print("Loading the A2AJ SCC dataset (first time: download, may take a few minutes)...")
    df = load_dataset("a2aj/canadian-case-law", data_dir="SCC", split="train").to_pandas()
    df["year"] = pd.to_datetime(df["document_date_en"], errors="coerce", utc=True).dt.year
    df = df[(df["year"] >= YEARS[0]) & (df["year"] <= YEARS[1])]
    print(f"{len(df)} SCC decisions dated {YEARS[0]}-{YEARS[1]}; by year: "
          f"{df['year'].astype(int).value_counts().sort_index().to_dict()}")
    all_dates = pd.to_datetime(df["document_date_en"], errors="coerce", utc=True)
    print(f"Latest decision included: {all_dates.max():%Y-%m-%d}")

    out = []
    for _, row in df.iterrows():
        text = str(row.get("unofficial_text_en") or "")
        dockets, guessed = docket_numbers(text)
        c = count_mentions(text)
        found, cw = catchword_signals(text)
        head = head_region(text)
        block = statutes_block(text)
        out.append({
            "docket": dockets[0] if dockets else "",
            "all_dockets": " ".join(dockets),
            "docket_guessed": guessed,
            "case_name": row.get("name_en") or "",
            "citation": row.get("citation_en") or row.get("citation") or "",
            "decision_date": str(row.get("document_date_en") or "")[:10],
            "url": row.get("url_en") or "",
            "canadian_mentions": c["canadian"],
            "canadian_named": c["canadian_named"],
            "other_charter_mentions": c["other"],
            "catchwords_found": found,
            "catchwords_charter": cw,
            "catchwords_constitutional": bool(_CATCHWORD_CONSTITUTIONAL.search(head)),
            "statutes_cite_charter": count_mentions(block)["canadian_named"] > 0,
            "sections_statutes": ", ".join(sorted(explicit_sections(block))),
            "charter_snippets": charter_snippets(text) if c["canadian"] else "",
            "text_chars": len(text),
        })
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(out).to_csv(INDEX_CSV, index=False, encoding="utf-8-sig")
    print(f"Saved signals for {len(out)} decisions to {_rel(INDEX_CSV)}")


def aggregate_by_docket(decisions: list[dict]) -> dict[str, dict]:
    """Several decisions can share a docket (motions, rehearings): keep the strongest signals."""
    by = {}
    for d in decisions:
        fix = DOCKET_CORRECTIONS.get(str(d.get("citation") or "").strip())
        if fix:
            d = dict(d, docket=fix, all_dockets=fix)
        key = str(d.get("docket") or "").strip()
        if not key:
            continue
        cur = by.get(key)
        if cur is None:
            by[key] = dict(d, n_decisions=1)
            continue
        cur["n_decisions"] += 1
        for k in ("canadian_mentions", "canadian_named", "other_charter_mentions"):
            cur[k] = max(int(cur[k] or 0), int(d[k] or 0))
        for k in ("catchwords_found", "catchwords_charter", "statutes_cite_charter", "catchwords_constitutional"):
            cur[k] = str(cur.get(k)) == "True" or str(d.get(k)) == "True"
        if int(d.get("text_chars") or 0) > int(cur.get("text_chars") or 0):  # main judgment = longest
            for k in ("case_name", "citation", "decision_date", "url", "sections_statutes", "charter_snippets"):
                cur[k] = d.get(k, "")
            cur["text_chars"] = d["text_chars"]
    return by


def map_old_dockets(old: set[str], by_docket: dict[str, dict]) -> set[str]:
    """A judgment can cover several dockets; map each old docket to the primary one used here."""
    alias = {}
    for primary, s in by_docket.items():
        for x in str(s.get("all_dockets") or "").split():
            alias.setdefault(x, primary)
    return {d if d in by_docket else alias.get(d, d) for d in old}


# =============================================================================
# Step 2: SCC docket pages
# =============================================================================
def load_docket_cache() -> dict[str, dict]:
    cache = {}
    if DOCKET_CACHE.exists():
        for line in DOCKET_CACHE.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                cache[str(d["docket"])] = d
    return cache


def fetch_dockets(dockets: list[str]):
    import requests

    from scc_parse import html_to_lines, parse_keywords_summary
    from scc_tracker import parse_counsel, parse_parties

    cache = load_docket_cache()
    # records saved before parties/counsel were collected are fetched again
    todo = [d for d in dockets if d not in cache or cache[d].get("error") or "counsel" not in cache[d]]
    print(f"Docket pages: {len(dockets) - len(todo)} already saved, {len(todo)} to fetch "
          f"(about {len(todo) * 1.3 / 60:.0f} minutes).")
    if not todo:
        return
    contact = os.environ.get("SCC_MONITOR_CONTACT")
    if not contact:
        sys.exit('Set your contact email first, e.g. PowerShell:  $env:SCC_MONITOR_CONTACT = "you@example.com"')
    session = requests.Session()
    session.headers["User-Agent"] = f"a2aj-charter-accelerator/0.1 (research; contact: {contact})"
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with DOCKET_CACHE.open("a", encoding="utf-8") as fh:
        for i, docket in enumerate(todo, 1):
            rec = {"docket": docket, "title": "", "keywords": "", "summary": "", "error": "",
                   "parties": [], "counsel": []}
            try:
                time.sleep(1.0)  # be polite to the SCC servers
                r = session.get(DOCKET_URL.format(docket), timeout=30)
                r.raise_for_status()
                lines = html_to_lines(r.content.decode("utf-8", errors="replace"))
                kw, summ = parse_keywords_summary(lines)
                rec.update(title=parse_docket_title(lines, docket), keywords=kw, summary=summ[:1500],
                           parties=parse_parties(lines), counsel=parse_counsel(lines))
            except Exception as e:  # keep going; record the problem and retry next run
                rec["error"] = str(e)[:200]
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            if i % 25 == 0 or i == len(todo) or rec["error"]:
                print(f"  [{i}/{len(todo)}] {docket} {rec['error'] or rec['title'][:70]}")


# =============================================================================
# Step 3: labels and the review file
# =============================================================================
XLSX_COLUMNS = [("docket", 9), ("case_name", 30), ("decision_date", 11), ("suggested_tier", 11),
                ("manual_tier", 12), ("notes", 28), ("review_reasons", 30), ("canadian_mentions", 9),
                ("keywords", 50), ("charter_snippets", 80), ("url", 14), ("docket_url", 14)]
TIERS = ("core", "argued", "incidental", "none")


def read_xlsx_labels() -> list[dict]:
    """manual_tier / notes typed into review_todo.xlsx (empty list if there is no file yet)."""
    if not REVIEW_XLSX.exists():
        return []
    from openpyxl import load_workbook
    ws = load_workbook(REVIEW_XLSX, read_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h) for h in rows[0]]
    out = []
    for r in rows[1:]:
        d = dict(zip(head, r))
        if d.get("docket") is None:
            continue
        out.append({"docket": str(d["docket"]).strip(),
                    "manual_tier": str(d.get("manual_tier") or "").strip().lower(),
                    "notes": str(d.get("notes") or "").strip()})
    return out


def write_review_xlsx(rows: list[dict]):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "to review"
    ws.append([c for c, _ in XLSX_COLUMNS])
    for r in rows:
        ws.append([str(r.get(c, "") or "") if c != "canadian_mentions" else int(r.get(c) or 0)
                   for c, _ in XLSX_COLUMNS])
    for i, (c, w) in enumerate(XLSX_COLUMNS, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
        ws.cell(1, i).font = Font(bold=True)
    fill = PatternFill("solid", fgColor="FFF2CC")
    mt = [c for c, _ in XLSX_COLUMNS].index("manual_tier") + 1
    nt = mt + 1
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        row[mt - 1].fill = fill
        row[nt - 1].fill = fill
        for cell in row[-2:]:                      # url, docket_url -> clickable
            if cell.value:
                cell.hyperlink = cell.value
                cell.value = "open"
                cell.font = Font(color="0563C1", underline="single")
    dv = DataValidation(type="list", formula1='"' + ",".join(TIERS) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"{ws.cell(2, mt).coordinate}:{ws.cell(max(2, len(rows) + 1), mt).coordinate}")
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    try:
        wb.save(REVIEW_XLSX)
    except PermissionError:
        print(f"Could not write {_rel(REVIEW_XLSX)}: close it in Excel and run again.")


def build_review():
    import pandas as pd

    if not INDEX_CSV.exists():
        sys.exit(f"{_rel(INDEX_CSV)} not found: run without --relabel first.")
    decisions = pd.read_csv(INDEX_CSV, dtype=str).fillna("").to_dict("records")
    by_docket = aggregate_by_docket(decisions)
    old = map_old_dockets(set(pd.read_csv(OLD_DATASET, dtype=str)["Docket_Number"].dropna().str.strip()),
                          by_docket)
    cache = load_docket_cache()

    # dockets from the old dataset that the A2AJ index does not know (possible wrong docket numbers)
    old_names = pd.read_csv(OLD_DATASET, dtype=str).set_index("Docket_Number")["Case_Name"].to_dict()
    for d in old - set(by_docket):
        by_docket[d] = {"docket": d, "case_name": old_names.get(d, ""), "canadian_mentions": 0,
                        "canadian_named": 0, "other_charter_mentions": 0, "n_decisions": 0,
                        "all_dockets": d, "missing_from_a2aj": True}

    rows = []
    for d, s in by_docket.items():
        page = cache.get(d, {})
        raw_kw, summ = page.get("keywords", ""), page.get("summary", "")
        kw = docket_subjects(raw_kw, summ)
        if kw and kw != raw_kw.strip():
            kw = "[from summary] " + kw
        s = dict(s)
        s.update(
            in_old_402=d in old,
            keywords=kw,
            summary=summ[:400],
            docket_title=page.get("title", ""),
            fetch_error=page.get("error", "") if page else ("not fetched" if d in old else ""),
            docket_keywords_charter=count_mentions(kw)["canadian"] > 0,
            docket_url=DOCKET_URL.format(d),
        )
        s["name_match"] = names_match(s.get("case_name", ""), s["docket_title"]) if s["docket_title"] else None
        for k in ("catchwords_found", "catchwords_charter", "docket_guessed", "statutes_cite_charter"):
            s[k] = str(s.get(k, "")) == "True"
        tier, reasons = suggest_tier(s)
        if s.get("missing_from_a2aj"):
            reasons.append("in the old dataset but not found in the A2AJ index under this docket number")
        s["sections_docket"] = ", ".join(tag_charter_case(kw, summ)) if tier == "core" else ""
        s["constitutional_keywords"] = constitutional_keywords(kw)
        s["short_judgment"] = 0 < int(s.get("text_chars") or 0) < SHORT_JUDGMENT_MAX
        s["n_interveners"] = sum(1 for p in page.get("parties", []) if p.get("role") == "Intervener")
        s.update(suggested_tier=tier, review=int(bool(reasons)), review_reasons="; ".join(reasons),
                 manual_tier="", notes="")
        rows.append({k: s.get(k, "") for k in REVIEW_COLUMNS})

    def _final(r):
        return (str(r.get("manual_tier") or "").strip().lower() or r["suggested_tier"])

    if REVIEW_CSV.exists():
        rows = merge_previous(rows, pd.read_csv(REVIEW_CSV, dtype=str).fillna("").to_dict("records"))
    xlsx_labels = read_xlsx_labels()
    bad = [x["docket"] for x in xlsx_labels if x["manual_tier"] and x["manual_tier"] not in TIERS]
    if bad:
        print(f"Warning: unrecognised manual_tier for dockets {', '.join(bad)} (use core/argued/incidental/none)")
    rows = merge_previous(rows, xlsx_labels)        # what was typed in Excel wins
    for r in rows:
        r["layer"] = assign_layer(_final(r), r["keywords"], r["catchwords_constitutional"])
    order = {"core": 0, "argued": 1, "incidental": 2, "none": 3}
    rows.sort(key=lambda r: (-int(r["review"]), order[r["suggested_tier"]], str(r["decision_date"])))
    out = pd.DataFrame(rows, columns=REVIEW_COLUMNS)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(REVIEW_CSV, index=False, encoding="utf-8-sig")
    write_review_xlsx([r for r in rows if int(r["review"])])

    print(f"\nWrote {_rel(REVIEW_CSV)} ({len(out)} dockets)\n")
    print("Suggested tier x in the old 402-case dataset:")
    print(pd.crosstab(out["suggested_tier"], out["in_old_402"].map({True: "in old 402", False: "not in old"}),
                      margins=True).reindex(["core", "argued", "incidental", "none", "All"]).fillna(0).astype(int))
    final = out["manual_tier"].where(out["manual_tier"].astype(str).str.strip() != "", out["suggested_tier"])
    print("\nFinal tier (after hand review) x layer:")
    print(pd.crosstab(final, out["layer"].replace("", "(outside)"), margins=True))
    print(f"\nRows to check by hand (review = 1): {int(out['review'].sum())}")
    print(f"Next: open {_rel(REVIEW_XLSX)}, choose manual_tier only where you disagree "
          "(blank = accept the suggestion), then save it.")


def year_reminder(today=None) -> str:
    """A reminder when a complete calendar year is missing from YEARS."""
    import datetime as dt
    today = today or dt.date.today()
    last_complete = today.year - 1
    if YEARS[1] < last_complete:
        return (f"Reminder: decisions are included up to {YEARS[1]}; {YEARS[1] + 1}"
                f"{'-' + str(last_complete) if last_complete > YEARS[1] + 1 else ''} can now be added "
                f"(set YEARS in this script, then run with --reindex).")
    return ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--relabel", action="store_true",
                    help="only rebuild the review file from saved data (no internet)")
    ap.add_argument("--reindex", action="store_true",
                    help="re-read the A2AJ data (e.g. after a script update); saved docket pages are reused")
    args = ap.parse_args()
    if not args.relabel:
        if args.reindex or not INDEX_CSV.exists():
            build_index()
        import pandas as pd
        decisions = pd.read_csv(INDEX_CSV, dtype=str).fillna("").to_dict("records")
        by_docket = aggregate_by_docket(decisions)
        old = map_old_dockets(set(pd.read_csv(OLD_DATASET, dtype=str)["Docket_Number"].dropna().str.strip()),
                              by_docket)
        wanted = sorted(set(by_docket) | old)   # every docket: Charter, constitutional and the rest
        fetch_dockets(wanted)
    build_review()
    if year_reminder():
        print("\n" + year_reminder())


if __name__ == "__main__":
    main()
