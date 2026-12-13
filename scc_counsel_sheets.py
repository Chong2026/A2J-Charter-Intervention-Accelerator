"""Keep a copy of the SCC's counsel sheets before they disappear.

For each scheduled hearing the SCC posts a "counsel sheet" listing every party and intervener,
their counsel (the ones who will argue in bold) and the time allowed, e.g.
https://www.scc-csc.ca/cases-dossiers/hearings-audiences/scheduled-prevues/42141/
The page is removed some time after the hearing (older ones answer 404), so the Monitor reads
the list of scheduled hearings (SCHEDULE_URL, JSON) on each run and saves every counsel sheet
it can find into the counsel_sheets tables of data/monitor.sqlite, re-reading it until the
hearing so that the last version is kept. This is the record of time actually allotted under
the SCC's 2027 intervention pilot, to set against the orders read by scc_orders.py.

Pure parsing functions plus small database helpers; the fetching is in run_monitor.py.
"""
import json
import re
from datetime import date, datetime, timedelta

from bs4 import BeautifulSoup

SCHEDULE_URL = "https://www.scc-csc.ca/data/scheduled-hearings.json"
SHEET_URL = "https://www.scc-csc.ca/cases-dossiers/hearings-audiences/scheduled-prevues/{}/"
REFRESH_DAYS = 3          # re-read a saved sheet this often until the hearing
MAX_PER_RUN = 25          # at most this many sheets per run
LOOKAHEAD_DAYS = 30       # the SCC posts a sheet a week or two before the hearing; don't ask sooner

SCHEMA = """
CREATE TABLE IF NOT EXISTS counsel_sheet_pages (
    case_no TEXT NOT NULL, hearing_date TEXT NOT NULL, case_name TEXT, page_modified TEXT,
    reply_minutes INTEGER, total TEXT, first_fetched TEXT, last_fetched TEXT,
    PRIMARY KEY (case_no, hearing_date)
);
CREATE TABLE IF NOT EXISTS counsel_sheet_rows (
    case_no TEXT NOT NULL, hearing_date TEXT NOT NULL, row_no INTEGER NOT NULL,
    role TEXT, parties TEXT, counsel TEXT, arguing TEXT, minutes INTEGER,
    PRIMARY KEY (case_no, hearing_date, row_no)
);
"""


def parse_schedule(text: str) -> list[dict]:
    """[{"case_no", "date", "case_name"}] from scheduled-hearings.json."""
    data = json.loads(text)
    rows = data.get("scheduled_hearings", data) if isinstance(data, dict) else data
    out = []
    for h in rows or []:
        no = str(h.get("case_no") or "").strip()
        if re.fullmatch(r"\d{4,6}", no):
            name = h.get("case_name") or {}
            out.append({"case_no": no, "date": h.get("start_date") or "",
                        "case_name": name.get("en", "") if isinstance(name, dict) else str(name)})
    return out


def _minutes(text: str):
    m = re.search(r"(\d+)\s*min", text or "", re.I)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*h\s*(\d*)", text or "", re.I)  # "1h30"
    return int(m.group(1)) * 60 + int(m.group(2) or 0) if m else None


def is_not_posted(html: str) -> bool:
    """True for the SCC's "File not found" page. A sheet that is not posted yet answers with this
    page, and not always with an HTTP 404 status, so it must not be read as a layout change."""
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    text = soup.get_text(" ", strip=True).lower()
    return bool(re.search(r"\b404\b", title) or "file not found" in text or "fichier non trouvé" in text)


def parse_counsel_sheet(html: str) -> dict:
    """{"hearing_date", "page_modified", "rows": [{"role", "parties", "counsel", "arguing", "minutes"}],
        "reply_minutes", "total"} from a counsel sheet page."""
    soup = BeautifulSoup(html, "lxml")
    out = {"hearing_date": "", "page_modified": "", "rows": [], "reply_minutes": None, "total": ""}
    m = re.search(r"Date modified:\s*(\d{4}-\d{2}-\d{2})", soup.get_text(" "))
    if m:
        out["page_modified"] = m.group(1)
    tables = [t for t in soup.find_all("table") if "time allowed" in t.get_text(" ").lower()]
    for table in tables:   # a hearing over several days has one table per day ("Day 1: Monday ...")
        cap = table.find("caption")
        sitting = cap.get_text(" ", strip=True) if cap else ""
        m = re.search(r"([A-Z][a-z]+)\s+(\d{1,2}),?\s+(\d{4})", sitting)
        if m and not out["hearing_date"]:
            try:
                out["hearing_date"] = datetime.strptime(" ".join(m.groups()), "%B %d %Y").date().isoformat()
            except ValueError:
                pass
        _parse_table(table, sitting, out)
    return out


def _parse_table(table, sitting: str, out: dict):
    for tr in table.select("tbody tr"):
        th = tr.find("th")
        tds = tr.find_all("td")
        if th is not None and tds:
            label = th.get_text(" ", strip=True).lower()
            if label.startswith("reply"):
                out["reply_minutes"] = _minutes(tds[-1].get_text(" ", strip=True))
            elif label.startswith("total"):
                out["total"] = tds[-1].get_text(" ", strip=True)
            continue
        if len(tds) < 3:
            continue
        counsel = [li.get_text(" ", strip=True) for li in tds[0].find_all("li")]
        arguing = [s.get_text(" ", strip=True) for s in tds[0].find_all("strong")]
        lines = [x.strip() for x in tds[1].get_text("\n").split("\n") if x.strip()]
        role = ""
        if lines and re.match(r"for the ", lines[0], re.I):
            role = re.sub(r"^for the\s+", "", lines.pop(0), flags=re.I)
            dockets = re.search(r"\(([\d\s,-]+)\)\s*$", role)       # joint hearing: "Intervener (41516-41644)"
            role = re.sub(r"\s*\([\d\s,-]+\)\s*$", "", role)
            role = re.sub(r"s$", "", role.strip()).capitalize()      # Interveners -> Intervener
            if dockets:
                lines.append(f"(in {dockets.group(1).strip()})")
        out["rows"].append({"role": role, "parties": " / ".join(lines), "counsel": counsel,
                            "arguing": arguing, "minutes": _minutes(tds[2].get_text(" ", strip=True)),
                            "sitting": sitting})


def ensure_schema(db):
    db.executescript(SCHEMA)


def due_for_fetch(db, hearings: list[dict], today: date) -> list[dict]:
    """Scheduled hearings whose counsel sheet has not been saved, or was last read more than
    REFRESH_DAYS ago (until the day of the hearing)."""
    ensure_schema(db)
    out = []
    for h in hearings:
        if h["date"] and h["date"] < today.isoformat():
            continue
        if h["date"] and h["date"] > (today + timedelta(days=LOOKAHEAD_DAYS)).isoformat():
            continue   # too early: the sheet won't be posted yet
        row = db.execute("SELECT MAX(last_fetched) FROM counsel_sheet_pages WHERE case_no=?",
                         (h["case_no"],)).fetchone()
        last = row[0] if row else None
        if not last or last[:10] <= (today - timedelta(days=REFRESH_DAYS)).isoformat() or \
                (h["date"] and h["date"] <= (today + timedelta(days=1)).isoformat() and last[:10] < today.isoformat()):
            out.append(h)
    return out[:MAX_PER_RUN]


def save_sheet(db, case_no: str, case_name: str, sheet: dict, scheduled_date: str, now: datetime | None = None):
    ensure_schema(db)
    stamp = (now or datetime.now()).isoformat(timespec="seconds")
    hd = sheet["hearing_date"] or scheduled_date
    db.execute("INSERT INTO counsel_sheet_pages (case_no, hearing_date, case_name, page_modified, reply_minutes, "
               "total, first_fetched, last_fetched) VALUES (?,?,?,?,?,?,?,?) "
               "ON CONFLICT(case_no, hearing_date) DO UPDATE SET case_name=excluded.case_name, "
               "page_modified=excluded.page_modified, reply_minutes=excluded.reply_minutes, total=excluded.total, "
               "last_fetched=excluded.last_fetched",
               (case_no, hd, case_name, sheet["page_modified"], sheet["reply_minutes"], sheet["total"], stamp, stamp))
    db.execute("DELETE FROM counsel_sheet_rows WHERE case_no=? AND hearing_date=?", (case_no, hd))
    db.executemany("INSERT INTO counsel_sheet_rows (case_no, hearing_date, row_no, role, parties, counsel, arguing, "
                   "minutes) VALUES (?,?,?,?,?,?,?,?)",
                   [(case_no, hd, i, r["role"], r["parties"], "; ".join(r["counsel"]), "; ".join(r["arguing"]),
                     r["minutes"]) for i, r in enumerate(sheet["rows"], 1)])
    db.commit()


def load_rows(db) -> list[dict]:
    """Every saved counsel-sheet row, with its hearing ([] if nothing saved yet)."""
    try:
        cur = db.execute(
            "SELECT r.case_no, r.hearing_date, p.case_name, r.row_no, r.role, r.parties, r.counsel, r.arguing, "
            "r.minutes, p.reply_minutes, p.page_modified, p.last_fetched FROM counsel_sheet_rows r "
            "JOIN counsel_sheet_pages p USING (case_no, hearing_date) ORDER BY r.hearing_date, r.case_no, r.row_no")
    except Exception:
        return []
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]
