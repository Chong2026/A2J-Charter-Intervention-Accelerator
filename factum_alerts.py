"""Email alerts when a party's factum is filed, or when the SCC makes the factums public.

The tracker (run_monitor.track_charter_cases) already re-reads each open Charter appeal's
docket and stores its list of proceedings and the "Filed documents" section. This module
compares that with what has already been announced and emails the changes:

  * "appellant_factum" / "respondent_factum": the docket lists the party's factum as filed
    (scc_tracker.parse_filings). Interveners usually build on these, and the intervener
    factum deadline runs from them.
  * "factums_public": the SCC has posted the factums on the docket (normally at least two
    weeks before the hearing), so anyone can now read them.

Each (case, event) is emailed once, and is recorded in the factum_events table. An event
found long after it happened (e.g. the first run after this feature is installed, or an
old case being tracked for the first time) is recorded without an email: see FRESH_DAYS.
"""
import json
from datetime import date, timedelta

from alerts import KIND_LABELS, subscriber_footer
from charter_tags import describe, matches_filter
from scc_tracker import parse_filings

PARTY_FACTUMS = ("appellant_factum", "respondent_factum")
EVENT_LABELS = {
    "appellant_factum": "Appellant's factum filed",
    "respondent_factum": "Respondent's factum filed",
    "factums_public": "Factums now public on the SCC website",
}
FRESH_DAYS = 21          # a filing older than this when first seen is recorded, not emailed
WATCH_BEFORE_DUE = 7     # re-read the docket daily from this many days before a party factum is due...
WATCH_AFTER_DUE = 21     # ...until it is filed or this many days after the due date
WATCH_BEFORE_HEARING = 35  # and daily in the weeks before the hearing, until the factums are public

SCHEMA = """
CREATE TABLE IF NOT EXISTS factum_events (
    case_no TEXT NOT NULL, event TEXT NOT NULL, first_seen TEXT NOT NULL,
    emailed INTEGER NOT NULL DEFAULT 0,   -- 0 = to send; 1 = sent, or recorded without an email
    PRIMARY KEY (case_no, event)
);
"""


def ensure_schema(db):
    db.executescript(SCHEMA)


def _events(db, case_no: str) -> list[dict]:
    return [{"date": d, "text": t} for d, t in db.execute(
        "SELECT date, text FROM case_events WHERE case_no=? ORDER BY seq", (case_no,))]


def _deadlines(db, case_no: str) -> dict:
    return dict(db.execute("SELECT kind, due_date FROM pending_deadlines WHERE case_no=?", (case_no,)))


def current_state(db, case_no: str, public_docs_json: str | None) -> dict:
    """{event: {"date": "YYYY-MM-DD" or "", ...details}} for the events that have happened."""
    out = {}
    filings = parse_filings(_events(db, case_no))
    for kind in PARTY_FACTUMS:
        mine = [f for f in filings if f["kind"] == kind]
        if mine:
            out[kind] = {"date": mine[0]["filed"], "latest": mine[-1]}
    try:
        public = json.loads(public_docs_json or "{}")
    except ValueError:
        public = {}
    if public.get("factums") is True:
        out["factums_public"] = {"date": ""}
    return out


def detect(db, today: date | None = None) -> int:
    """Record factum events not seen before. Returns how many were queued for email."""
    ensure_schema(db)
    today = today or date.today()
    fresh_from = (today - timedelta(days=FRESH_DAYS)).isoformat()
    queued = 0
    rows = db.execute("SELECT case_no, public_docs, hearing_date, judgment_date FROM pending_cases "
                      "WHERE is_charter = 1").fetchall()
    for case_no, public_docs, hearing, judgment in rows:
        seen = {e for (e,) in db.execute("SELECT event FROM factum_events WHERE case_no=?", (case_no,))}
        for event, info in current_state(db, case_no, public_docs).items():
            if event in seen:
                continue
            if event == "factums_public":   # no date on the docket: stale once heard or decided
                fresh = not judgment and not (hearing and hearing < today.isoformat())
            else:
                fresh = info["date"] >= fresh_from
            db.execute("INSERT INTO factum_events (case_no, event, first_seen, emailed) VALUES (?,?,?,?)",
                       (case_no, event, today.isoformat(), 0 if fresh else 1))
            queued += fresh
    db.commit()
    return queued


def pending(db, tags_of) -> list[dict]:
    """The queued events, with what the email needs. tags_of(raw) -> list of Charter tags."""
    ensure_schema(db)
    rows = db.execute(
        "SELECT e.case_no, e.event, c.title, c.docket_url, c.charter_tags, c.public_docs, c.hearing_date "
        "FROM factum_events e JOIN pending_cases c ON c.case_no = e.case_no "
        "WHERE e.emailed = 0 ORDER BY e.case_no, e.event").fetchall()
    out = []
    for case_no, event, title, docket_url, tags, public_docs, hearing in rows:
        info = current_state(db, case_no, public_docs).get(event, {})
        out.append({"case_no": case_no, "event": event, "title": title, "docket_url": docket_url,
                    "tags": tags_of(tags), "hearing_date": hearing, "info": info,
                    "deadlines": _deadlines(db, case_no)})
    return out


def mark_emailed(db, events: list[dict]):
    db.executemany("UPDATE factum_events SET emailed = 1 WHERE case_no=? AND event=?",
                   [(e["case_no"], e["event"]) for e in events])
    db.commit()


def _filing_line(latest: dict) -> str:
    s = latest["filed"]
    if latest.get("by"):
        s += f" by {latest['by']}"
    if latest.get("complete"):
        s += f"; complete {latest['complete']}"
    elif latest.get("incomplete"):
        s += "; marked incomplete by the Registry so far"
    return s


def format_factum_email(events: list[dict], sections: list[str] | None = None,
                        today: date | None = None) -> tuple[str, str]:
    """(subject, plain-text body) for a list of events from pending()."""
    today_iso = (today or date.today()).isoformat()
    if not events:
        return "", ""
    if len(events) == 1:
        e = events[0]
        subject = f"{EVENT_LABELS[e['event']]}: {e['title']}"
    else:
        n_cases = len({e["case_no"] for e in events})
        subject = (f"{len(events)} factum updates on {n_cases} Charter appeal"
                   f"{'s' if n_cases != 1 else ''} at the SCC")
    if sections:
        subject = f"[{', '.join(sections)}] {subject}"
    lines = ["The Charter Intervention Monitor found these factum updates"
             + (f" on cases raising {', '.join(sections)}:" if sections else ":"), ""]
    upcoming = ("respondent_factum", "intervener_factum", "ag_intervener_factum")
    for e in events:
        lines.append(f"{e['title']}")
        lines.append(f"  Case No. {e['case_no']}  |  {e['docket_url']}")
        if e["tags"]:
            lines.append(f"  Charter issues: {describe(e['tags'])}")
        if e["event"] in PARTY_FACTUMS:
            latest = e["info"].get("latest")
            lines.append(f"  --> {EVENT_LABELS[e['event']]}" + (f" {_filing_line(latest)}" if latest else ""))
            lines.append("  The SCC usually posts factums on the docket at least 2 weeks before the hearing; "
                         "until then, ask the filing party's counsel for a copy.")
        else:
            lines.append(f"  --> {EVENT_LABELS[e['event']]}. Download them from the docket's "
                         "\"Filed documents\" section.")
        next_dates = [(k, d) for k, d in e["deadlines"].items()
                      if k in upcoming and d >= today_iso
                      and not (e["event"] == "respondent_factum" and k == "respondent_factum")]
        for kind, due in sorted(next_dates, key=lambda x: x[1]):
            lines.append(f"  {KIND_LABELS.get(kind, kind)}: {due}")
        if e.get("hearing_date"):
            lines.append(f"  Hearing: {e['hearing_date']}")
        lines.append("")
    lines.append("-- A2J Charter Intervention Accelerator (SCC Charter Intervention Monitor)")
    return subject, "\n".join(lines)


def plan_emails(events: list[dict], subscribers: list[dict], wanted: list[str], mode: str,
                today: date | None = None):
    """-> (maintainer email or None, [(to, subject, body)] for subscribers).

    The maintainer gets every event, except with ALERT_SECTIONS_MODE "only", where they get
    the events on matching cases. Each subscriber gets the events on cases matching their sections.
    """
    mine = [e for e in events if matches_filter(e["tags"], wanted)] if (wanted and mode == "only") else events
    maintainer = format_factum_email(mine, today=today) if mine else None
    subs = []
    for sub in subscribers:
        theirs = [e for e in events if matches_filter(e["tags"], sub["sections"])]
        if theirs:
            subject, body = format_factum_email(theirs, sub["sections"] or None, today)
            subs.append((sub["email"], subject, body + "\n" + subscriber_footer(sub["sections"])))
    return maintainer, subs


def watch_closely(db, today: date | None = None) -> list[str]:
    """Charter cases whose docket should be re-read daily rather than weekly: a party factum
    is due soon or overdue and not yet filed, or the hearing is near and the factums are not public."""
    today = today or date.today()
    out = []
    rows = db.execute("SELECT case_no, public_docs, hearing_date FROM pending_cases "
                      "WHERE is_charter = 1 AND (stage IS NULL OR stage != 'decided')").fetchall()
    for case_no, public_docs, hearing in rows:
        state = current_state(db, case_no, public_docs)
        due = _deadlines(db, case_no)
        close = False
        for kind in PARTY_FACTUMS:
            if kind in state or not due.get(kind):
                continue
            try:
                d = date.fromisoformat(due[kind])
            except ValueError:
                continue
            if d - timedelta(days=WATCH_BEFORE_DUE) <= today <= d + timedelta(days=WATCH_AFTER_DUE):
                close = True
        if hearing and "factums_public" not in state:
            try:
                h = date.fromisoformat(hearing)
            except ValueError:
                continue
            if h - timedelta(days=WATCH_BEFORE_HEARING) <= today <= h:
                close = True
        if close:
            out.append(case_no)
    return out
