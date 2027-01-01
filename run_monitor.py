"""Charter Intervention Monitor, v0: poll SCC leave feed, store new grants.

Usage (PowerShell):
    $env:SCC_MONITOR_CONTACT = "you@osgoode.yorku.ca"
    uv run --with requests --with beautifulsoup4 --with lxml python monitor/run_monitor.py

What it does:
  1. Reads the SCC 'Applications for Leave' JSON feed and keeps items marked Granted.
  2. For each grant not seen before: reads the decision page (case number, province,
     lower-court citation) and the SCC docket page (keywords, summary, and the
     Registrar's schedule with the intervention deadlines).
  3. Stores everything in SQLite and prints the Charter cases with their key dates.
Recently granted cases are re-checked on later runs until their schedule/keywords appear.
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta

import requests

from scc_tracker import parse_counsel, parse_parties, parse_proceedings, parse_public_documents, summarise
from scc_parse import (classify_charter, html_to_lines, parse_item_lines,
                       parse_keywords_summary, parse_schedule)
import agent_matching
import factum_alerts
from scc_notices import NOTICES_URL, format_notice_email, mark_emailed, parse_notices, record_notices
import scc_counsel_sheets
from alerts import format_alert_email, format_subscriber_email, send_email
import brevo
from charter_tags import matches_filter, parse_filter, tag_charter_case

FEED_URL = "https://decisions.scc-csc.ca/scc-csc/scc-l-csc-a/en/json/rss.do"
DOCKET_URL = "https://www.scc-csc.ca/cases-dossiers/search-recherche/{}/"
REFRESH_DAYS = 45
PAUSE_SECONDS = 1.0
# Health-check thresholds
FEED_STALE_DAYS = 60       # newest leave decision in the feed older than this -> feed may be stuck
SCHEDULE_GRACE_DAYS = 21   # granted case with no Registrar schedule after this long -> parser may be broken
HEALTH_WINDOW_DAYS = 90    # only check cases granted within this many days
TRACK_EVERY_DAYS = 7       # re-read each undecided Charter appeal's docket this often
TRACK_MAX_PER_RUN = 20     # be polite to the SCC: at most this many docket pages per run

SCHEMA = """
CREATE TABLE IF NOT EXISTS pending_cases (
    case_no TEXT PRIMARY KEY,
    feed_item_id TEXT UNIQUE,
    title TEXT, item_url TEXT, docket_url TEXT,
    granted_on TEXT, appeal_from TEXT, lower_court_citation TEXT,
    keywords TEXT, summary TEXT,
    is_charter INTEGER, charter_basis TEXT,
    first_seen TEXT, last_checked TEXT,
    alerted INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pending_deadlines (
    case_no TEXT NOT NULL, kind TEXT NOT NULL, due_date TEXT NOT NULL, raw_text TEXT,
    PRIMARY KEY (case_no, kind)
);
CREATE TABLE IF NOT EXISTS case_events (
    case_no TEXT NOT NULL, seq INTEGER NOT NULL, date TEXT NOT NULL, text TEXT NOT NULL,
    PRIMARY KEY (case_no, seq)
);
CREATE TABLE IF NOT EXISTS case_counsel (
    case_no TEXT NOT NULL, seq INTEGER NOT NULL, party TEXT NOT NULL, role TEXT NOT NULL,
    names TEXT NOT NULL, firm TEXT, city TEXT,
    PRIMARY KEY (case_no, seq)
);
CREATE TABLE IF NOT EXISTS case_parties (
    case_no TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, status TEXT,
    PRIMARY KEY (case_no, name, role)
);
"""
TRACK_COLUMNS = {"stage": "TEXT", "hearing_date": "TEXT", "judgment_date": "TEXT", "last_tracked": "TEXT",
                 "tracked_version": "INTEGER", "public_docs": "TEXT"}
# Bump when the tracker starts reading something new from dockets (2 = counsel and agents),
# so every case is re-read once on the next run instead of waiting a week.
TRACK_VERSION = 4  # 3 = which filed documents the SCC has made public; 4 = fix for that
TAG_SEP = " | "


def ensure_schema(db):
    """Create tables, and add columns introduced after the database was first created."""
    db.executescript(SCHEMA)
    cols = {r[1] for r in db.execute("PRAGMA table_info(pending_cases)")}
    if "charter_tags" not in cols:
        db.execute("ALTER TABLE pending_cases ADD COLUMN charter_tags TEXT")
    for col, typ in TRACK_COLUMNS.items():
        if col not in cols:
            db.execute(f"ALTER TABLE pending_cases ADD COLUMN {col} {typ}")
    factum_alerts.ensure_schema(db)
    db.commit()


def retag_all(db):
    """(Re)compute Charter section tags for every Charter case from its stored keywords and summary.

    Cheap, so it runs every time: an edit to charter_tags.py applies to old cases too.
    """
    rows = db.execute("SELECT case_no, keywords, summary FROM pending_cases WHERE is_charter = 1").fetchall()
    db.executemany(
        "UPDATE pending_cases SET charter_tags = ? WHERE case_no = ?",
        [(TAG_SEP.join(tag_charter_case(kw or "", sm or "")), no) for no, kw, sm in rows])
    db.commit()


def split_tags(raw) -> list[str]:
    return [t for t in (raw or "").split(TAG_SEP) if t]


class Health:
    """Collects signs that the SCC pages or feed have changed so the Monitor is silently missing cases."""

    def __init__(self):
        self.problems: list[str] = []

    def warn(self, msg: str):
        self.problems.append(msg)
        print(f"! HEALTH: {msg}", file=sys.stderr)


def check_feed(items, health: Health, today: date):
    if not items:
        health.warn("The SCC leave feed returned no items.")
        return
    bad = [i for i in items if not all(k in i for k in ("id", "url", "title", "content_text", "date_published"))]
    if bad:
        health.warn(f"{len(bad)} feed item(s) are missing expected fields (id/url/title/content_text/date_published).")
    if not any(str(i.get("content_text", "")).startswith(("Granted", "Dismissed")) for i in items):
        health.warn("No feed item starts with 'Granted' or 'Dismissed'; the feed's wording may have changed.")
    dates = sorted(str(i.get("date_published", ""))[:10] for i in items if i.get("date_published"))
    if dates:
        try:
            newest = date.fromisoformat(dates[-1])
            if (today - newest).days > FEED_STALE_DAYS:
                health.warn(f"Newest item in the SCC leave feed is from {newest}, more than {FEED_STALE_DAYS} days ago.")
        except ValueError:
            health.warn(f"Could not read feed dates (e.g. {dates[-1]!r}).")


def check_stored_cases(db, health: Health, today: date):
    """Recently granted cases should have a Registrar schedule and docket keywords/summary."""
    window = (today - timedelta(days=HEALTH_WINDOW_DAYS)).isoformat()
    grace = (today - timedelta(days=SCHEDULE_GRACE_DAYS)).isoformat()
    rows = db.execute(
        "SELECT case_no, granted_on, keywords, summary FROM pending_cases "
        "WHERE granted_on >= ? AND granted_on <= ?", (window, grace)).fetchall()
    for case_no, granted_on, kw, summ in rows:
        has_schedule = db.execute("SELECT 1 FROM pending_deadlines WHERE case_no=? LIMIT 1", (case_no,)).fetchone()
        if not has_schedule:
            health.warn(f"Case {case_no} (leave granted {granted_on}) still has no deadlines parsed from the "
                        f"Registrar's letter: {DOCKET_URL.format(case_no)}")
        if not (kw or summ):
            health.warn(f"Case {case_no} (leave granted {granted_on}) has no keywords or summary on its docket "
                        f"page, so it cannot be classified: {DOCKET_URL.format(case_no)}")


def format_health_email(problems: list[str], run_url: str = "") -> tuple[str, str]:
    lines = ["The Charter Intervention Monitor ran but found signs that it may be missing cases.",
             "This usually means the SCC changed its website or feed. Please check:", ""]
    lines += [f"- {p}" for p in problems]
    if run_url:
        lines += ["", f"Run log: {run_url}"]
    return f"[Monitor health warning] {len(problems)} problem(s) found", "\n".join(lines)


class Fetcher:
    def __init__(self, contact: str):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = f"a2aj-charter-accelerator/0.1 (research; contact: {contact})"

    def get(self, url: str) -> str:
        time.sleep(PAUSE_SECONDS)  # be polite to the SCC servers
        r = self.session.get(url, timeout=30)
        r.raise_for_status()
        return r.content.decode("utf-8", errors="replace")  # avoids 'â' mojibake


def fetch_docket(fetcher: Fetcher, case_no: str) -> dict:
    lines = html_to_lines(fetcher.get(DOCKET_URL.format(case_no)))
    keywords, summary = parse_keywords_summary(lines)
    is_charter, basis = classify_charter(keywords, summary)
    return {"keywords": keywords, "summary": summary, "is_charter": is_charter,
            "charter_basis": basis, "deadlines": parse_schedule(lines),
            "proceedings": parse_proceedings(lines), "parties": parse_parties(lines),
            "counsel": parse_counsel(lines), "public_docs": parse_public_documents(lines)}


def save_docket(db, case_no: str, d: dict):
    db.execute(
        "UPDATE pending_cases SET keywords=?, summary=?, is_charter=?, charter_basis=?, last_checked=? "
        "WHERE case_no=?",
        (d["keywords"], d["summary"], d["is_charter"], d["charter_basis"],
         datetime.now().isoformat(timespec="seconds"), case_no))
    db.execute("DELETE FROM pending_deadlines WHERE case_no=?", (case_no,))
    db.executemany(
        "INSERT INTO pending_deadlines (case_no, kind, due_date, raw_text) VALUES (?,?,?,?)",
        [(case_no, x["kind"], x["due_date"], x["raw_text"]) for x in d["deadlines"]])
    save_tracking(db, case_no, d)


def save_tracking(db, case_no: str, d: dict, today: date | None = None):
    """Store the docket's full list of proceedings and parties, and the derived stage."""
    if not d.get("proceedings") and not d.get("parties"):
        return  # nothing read (e.g. a test page); keep what we had
    db.execute("DELETE FROM case_events WHERE case_no=?", (case_no,))
    db.executemany("INSERT INTO case_events (case_no, seq, date, text) VALUES (?,?,?,?)",
                   [(case_no, i, e["date"], e["text"]) for i, e in enumerate(d["proceedings"])])
    db.execute("DELETE FROM case_parties WHERE case_no=?", (case_no,))
    db.executemany("INSERT OR REPLACE INTO case_parties (case_no, name, role, status) VALUES (?,?,?,?)",
                   [(case_no, p["name"], p["role"], p["status"]) for p in d["parties"]])
    if "counsel" in d:
        db.execute("DELETE FROM case_counsel WHERE case_no=?", (case_no,))
        db.executemany(
            "INSERT INTO case_counsel (case_no, seq, party, role, names, firm, city) VALUES (?,?,?,?,?,?,?)",
            [(case_no, i, c["party"], c["role"], " | ".join(c["names"]), c["firm"], c["city"])
             for i, c in enumerate(d["counsel"])])
    sm = summarise(d["proceedings"], d["parties"], d["deadlines"], (today or date.today()).isoformat())
    db.execute("UPDATE pending_cases SET stage=?, hearing_date=?, judgment_date=?, last_tracked=?, tracked_version=?, "
               "public_docs=? WHERE case_no=?",
               (sm["stage"], sm["hearing_date"], sm["judgment_date"],
                datetime.now().isoformat(timespec="seconds"), TRACK_VERSION,
                json.dumps(d.get("public_docs") or {}), case_no))


def track_charter_cases(db, fetcher: Fetcher, health: Health | None = None, today: date | None = None) -> int:
    """Re-read the docket of every undecided Charter appeal about once a week.

    This keeps each case's schedule, interveners, hearing date and judgment up to date
    after the intervention window closes. Cases where a party's factum is due soon (or
    overdue) or the hearing is near are re-read daily, so the factum alerts
    (factum_alerts.py) go out within a day. Returns the number of dockets read.
    """
    health = health or Health()
    today = today or date.today()
    midnight = datetime.combine(today, datetime.min.time())
    stale = (midnight - timedelta(days=TRACK_EVERY_DAYS)).isoformat()
    rows = db.execute(
        "SELECT case_no FROM pending_cases WHERE is_charter = 1 AND (stage IS NULL OR stage != 'decided') "
        "AND (last_tracked IS NULL OR last_tracked < ? OR COALESCE(tracked_version, 1) < ?) "
        "ORDER BY last_tracked IS NOT NULL, last_tracked LIMIT ?", (stale, TRACK_VERSION, TRACK_MAX_PER_RUN)).fetchall()
    due = [r[0] for r in rows]
    for case_no in factum_alerts.watch_closely(db, today):
        last = db.execute("SELECT last_tracked FROM pending_cases WHERE case_no=?", (case_no,)).fetchone()[0]
        if case_no not in due and (not last or last < midnight.isoformat()) and len(due) < TRACK_MAX_PER_RUN:
            due.append(case_no)
    rows = [(c,) for c in due]
    for (case_no,) in rows:
        d = fetch_docket(fetcher, case_no)
        if not d["proceedings"]:
            health.warn(f"Case {case_no}: could not read the docket's list of proceedings, so its progress "
                        f"(interveners, hearing, judgment) is not being tracked: {DOCKET_URL.format(case_no)}")
        save_docket(db, case_no, d)
        db.commit()
        print(f"  > tracked {case_no}: {db.execute('SELECT stage FROM pending_cases WHERE case_no=?', (case_no,)).fetchone()[0]}")
    return len(rows)


def process_new_grants(db, fetcher: Fetcher, health: Health | None = None) -> int:
    health = health or Health()
    feed = fetcher.session.get(FEED_URL, timeout=30)
    feed.raise_for_status()
    items = feed.json().get("items") or []
    check_feed(items, health, date.today())
    known = {r[0] for r in db.execute("SELECT feed_item_id FROM pending_cases")}
    new = [i for i in items if i["content_text"].startswith("Granted") and i["id"] not in known]
    print(f"Feed: {len(items)} items, {sum(i['content_text'].startswith('Granted') for i in items)} granted, "
          f"{len(new)} new to this database")

    for it in reversed(new):  # oldest first
        info = parse_item_lines(html_to_lines(fetcher.get(it["url"] + "?iframe=true")))
        if not info["case_no"]:
            health.warn(f"Could not read the case number for granted item {it['url']} (skipped).")
            continue
        db.execute(
            "INSERT OR IGNORE INTO pending_cases (case_no, feed_item_id, title, item_url, docket_url, "
            "granted_on, appeal_from, lower_court_citation, first_seen) VALUES (?,?,?,?,?,?,?,?,?)",
            (info["case_no"], it["id"], it["title"], it["url"], DOCKET_URL.format(info["case_no"]),
             info["decision_date"] or it["date_published"], info["appeal_from"],
             info["lower_court_citation"], date.today().isoformat()))
        save_docket(db, info["case_no"], fetch_docket(fetcher, info["case_no"]))
        db.commit()
        print(f"  + {info['case_no']}  {it['title'][:80]}")
    return len(new)


def refresh_recent(db, fetcher: Fetcher):
    cutoff = (date.today() - timedelta(days=REFRESH_DAYS)).isoformat()
    rows = db.execute(
        "SELECT case_no FROM pending_cases WHERE first_seen >= ? AND ("
        " NOT EXISTS (SELECT 1 FROM pending_deadlines d WHERE d.case_no = pending_cases.case_no)"
        " OR keywords IS NULL OR keywords = '') "
        "AND (last_checked IS NULL OR last_checked < ?)",
        (cutoff, datetime.now().replace(hour=0, minute=0, second=0).isoformat(timespec="seconds"))).fetchall()
    for (case_no,) in rows:
        save_docket(db, case_no, fetch_docket(fetcher, case_no))
        db.commit()
        print(f"  ~ refreshed {case_no}")


def get_unalerted_charter_cases(db) -> list[dict]:
    return get_charter_cases_for_alert(db, only_unalerted=True)


def get_charter_cases_for_alert(db, only_unalerted: bool = True) -> list[dict]:
    rows = db.execute(
        "SELECT case_no, title, docket_url, granted_on, appeal_from, charter_tags FROM pending_cases "
        "WHERE is_charter = 1" + (" AND alerted = 0" if only_unalerted else "") + " ORDER BY granted_on"
    ).fetchall()
    cases = []
    agents = agent_matching.load_agents() if rows else None     # Stage 2: Ottawa agents for each alert
    for case_no, title, docket_url, granted_on, appeal_from, tags in rows:
        deadlines = db.execute(
            "SELECT kind, due_date FROM pending_deadlines WHERE case_no=? ORDER BY due_date", (case_no,)
        ).fetchall()
        cases.append({"case_no": case_no, "title": title, "docket_url": docket_url,
                      "granted_on": granted_on, "appeal_from": appeal_from, "deadlines": deadlines,
                      "tags": split_tags(tags),
                      "agents": agent_matching.suggest_agents(agents, split_tags(tags))})
    return cases


def mark_alerted(db, case_nos: list[str]):
    db.executemany("UPDATE pending_cases SET alerted = 1 WHERE case_no = ?", [(c,) for c in case_nos])
    db.commit()


def plan_alert_emails(cases: list[dict], wanted: list[str], mode: str) -> tuple[list[tuple[str, str]], list[dict]]:
    """Decide which emails to send for the un-alerted Charter cases.

    Returns ([(subject, body), ...], cases_to_mark_alerted).
      * no ALERT_SECTIONS: one general email with every case.
      * ALERT_SECTIONS, mode "extra" (default): a priority email with the matching cases,
        plus the general email with every case.
      * ALERT_SECTIONS, mode "only": one email with the matching cases; the rest are not
        sent and stay un-alerted (they will be sent if the filter is later widened).
    """
    if not wanted:
        return ([format_alert_email(cases)] if cases else []), cases
    matching = [c for c in cases if matches_filter(c["tags"], wanted)]
    if mode == "only":
        return ([format_alert_email(matching)] if matching else []), matching
    emails = []
    if matching:
        emails.append(format_alert_email(matching, focus=wanted))
    if cases:
        emails.append(format_alert_email(cases))
    return emails, cases


SMTP_REQUIRED = ["ALERT_SMTP_HOST", "ALERT_SMTP_PORT", "ALERT_SMTP_USER", "ALERT_SMTP_PASS", "ALERT_TO"]


def smtp_send(subject: str, body: str, to_addr: str | None = None):
    """Send one email with the ALERT_SMTP_* settings. Raises on failure."""
    send_email(
        smtp_host=os.environ["ALERT_SMTP_HOST"],
        smtp_port=int(os.environ["ALERT_SMTP_PORT"]),
        smtp_user=os.environ["ALERT_SMTP_USER"],
        smtp_pass=os.environ["ALERT_SMTP_PASS"],
        from_addr=os.environ.get("ALERT_FROM") or os.environ["ALERT_SMTP_USER"],
        to_addr=to_addr or os.environ["ALERT_TO"],
        subject=subject,
        body=body,
    )


def check_notices(db, fetcher, health: "Health | None" = None) -> list[dict]:
    """Read the SCC's Notices to the Profession; email the maintainer about new ones (scc_notices.py)."""
    try:
        notices = parse_notices(fetcher.get(NOTICES_URL))
    except Exception as e:
        if health:
            health.warn(f"Could not read the SCC's Notices to the Profession ({NOTICES_URL}): {e}")
        return []
    if not notices:
        if health:
            health.warn(f"No notices found on {NOTICES_URL}; the page layout may have changed.")
        return []
    new = record_notices(db, notices)
    if not new:
        return []
    subject, body = format_notice_email(new)
    if any(not os.environ.get(k) for k in SMTP_REQUIRED):
        print(f"\nNew SCC notice(s); email is not configured:\n{body}")
        return new
    try:
        smtp_send(subject, body, os.environ.get("HEALTH_TO") or None)
        mark_emailed(db, [n["url"] for n in new])
        print(f"\nSent: {subject}")
    except Exception as e:
        print(f"! Could not send the new-notice email: {e}", file=sys.stderr)  # retried on the next run
    return new


def capture_counsel_sheets(db, fetcher, health: "Health | None" = None, today: date | None = None) -> int:
    """Save the counsel sheet (time allowed per party and intervener) of every scheduled hearing,
    before the SCC removes the page (scc_counsel_sheets.py). Returns how many were saved."""
    today = today or date.today()
    try:
        hearings = scc_counsel_sheets.parse_schedule(fetcher.get(scc_counsel_sheets.SCHEDULE_URL))
    except Exception as e:
        if health:
            health.warn(f"Could not read the SCC's scheduled hearings ({scc_counsel_sheets.SCHEDULE_URL}): {e}")
        return 0
    saved = failed = 0
    failed_example = ""
    for h in scc_counsel_sheets.due_for_fetch(db, hearings, today):
        url = scc_counsel_sheets.SHEET_URL.format(h["case_no"])
        try:
            html = fetcher.get(url)
        except requests.HTTPError:
            continue  # not posted yet
        except Exception:
            failed += 1
            failed_example = failed_example or url
            continue
        if scc_counsel_sheets.is_not_posted(html):
            continue  # the SCC's "File not found" page, sometimes served without a 404 status
        sheet = scc_counsel_sheets.parse_counsel_sheet(html)
        if sheet["rows"]:
            scc_counsel_sheets.save_sheet(db, h["case_no"], h["case_name"], sheet, h["date"])
            saved += 1
        else:
            failed += 1   # a counsel table is on the page, but no rows could be read from it
            failed_example = failed_example or url
    if failed and not saved and health:
        health.warn(f"{failed} counsel sheet(s) could not be read; the page layout may have changed "
                    f"(e.g. {failed_example}).")
    print(f"\nCounsel sheets saved this run: {saved}")
    return saved


def send_health_warning(problems: list[str]):
    """Email the maintainer (HEALTH_TO, else ALERT_TO). Never raises."""
    if not problems:
        return
    if any(not os.environ.get(k) for k in SMTP_REQUIRED):
        print("! Health problems found but email is not configured; see the messages above.", file=sys.stderr)
        return
    run_url = ""
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
                   f"{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ['GITHUB_RUN_ID']}")
    subject, body = format_health_email(problems, run_url)
    try:
        smtp_send(subject, body, os.environ.get("HEALTH_TO") or None)
        print(f"Sent: {subject}")
    except Exception as e:
        print(f"! Could not send the health warning email: {e}", file=sys.stderr)


_EMAIL = re.compile(r"^[^@\s|,;]+@[^@\s|,;]+\.[A-Za-z]{2,}$")


def parse_subscribers(raw: str | None) -> tuple[list[dict], int]:
    """ALERT_SUBSCRIBERS (a GitHub secret), one subscriber per line:

        clinic@example.org
        prof@example.ca | s. 7, s. 15

    No sections = every Charter case. Blank lines and lines starting with # are ignored.
    Returns ([{"email", "sections"}], number of unreadable lines). The same address twice
    keeps the last line."""
    subs, bad = {}, 0
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        email, _, secs = line.partition("|")
        email = email.strip()
        if not _EMAIL.match(email):
            bad += 1
            continue
        secs = secs.strip()
        subs[email.lower()] = {"email": email, "sections": [] if secs.lower() in ("", "all") else parse_filter(secs)}
    return list(subs.values()), bad


def plan_subscriber_emails(cases: list[dict], subscribers: list[dict]) -> list[tuple[str, str, str]]:
    """[(to, subject, body)]: each subscriber gets the cases matching their sections, if any."""
    out = []
    for sub in subscribers:
        mine = [c for c in cases if matches_filter(c["tags"], sub["sections"])]
        if mine:
            subject, body = format_subscriber_email(mine, sub["sections"])
            out.append((sub["email"], subject, body))
    return out


def mask(email: str) -> str:
    """'jane.doe@example.org' -> 'ja***@example.org' for logs (Actions logs are public on a public repo)."""
    user, _, domain = email.partition("@")
    return f"{user[:2]}***@{domain}"


def brevo_settings(health: "Health | None" = None) -> dict | None:
    """The Brevo settings, if subscriber alerts go through Brevo (BREVO_API_KEY is set), else None.

    BREVO_API_KEY (secret): Brevo API key. BREVO_LISTS (variable): which Brevo list holds which
    sections, e.g. "all=2, s. 7=3, s. 15=4" (see brevo.py). BREVO_SENDER (variable): the sender
    address verified in Brevo (defaults to ALERT_FROM). A setting that is missing or wrong is a
    health problem, because subscribers would silently get nothing."""
    key = (os.environ.get("BREVO_API_KEY") or "").strip()
    if not key:
        return None

    def problem(msg):
        if health:
            health.warn(msg)
        else:
            print(f"! {msg}", file=sys.stderr)

    try:
        list_map = brevo.parse_list_map(os.environ.get("BREVO_LISTS"))
    except ValueError as e:
        problem(f"Subscriber alerts not sent: {e}.")
        return None
    if not list_map:
        problem("Subscriber alerts not sent: BREVO_API_KEY is set but BREVO_LISTS is empty.")
        return None
    sender = (os.environ.get("BREVO_SENDER") or os.environ.get("ALERT_FROM") or "").strip()
    if not sender:
        problem("Subscriber alerts not sent: set BREVO_SENDER to the sender address verified in Brevo.")
        return None
    if os.environ.get("ALERT_SUBSCRIBERS"):
        print("! ALERT_SUBSCRIBERS is ignored because Brevo is set up; delete that secret.", file=sys.stderr)
    return {"api_key": key, "lists": list_map, "sender": sender}


def send_brevo_campaigns(cfg: dict, campaigns: list[tuple[tuple[int, ...], str, str]], kind: str,
                         health: "Health | None" = None, session=None) -> int:
    """Send each (list ids, subject, plain-text body) as one Brevo campaign. A failure is a health
    problem (so the maintainer hears about it) and the other campaigns still go out.
    Returns how many were sent."""
    sent = 0
    for list_ids, subject, body in campaigns:
        try:
            brevo.send_campaign(api_key=cfg["api_key"], sender_email=cfg["sender"],
                                name=brevo.campaign_name(kind, list_ids), subject=subject,
                                html_body=brevo.to_html(body, brevo.has_section_lists(cfg["lists"])),
                                list_ids=list_ids,
                                **({"session": session} if session else {}))
            sent += 1
        except Exception as e:
            msg = f"Brevo did not send the {kind} email to lists {list(list_ids)}: {e}"
            if health:
                health.warn(msg)
            else:
                print(f"! {msg}", file=sys.stderr)
    if campaigns:
        print(f"Brevo {kind} campaigns: sent {sent} of {len(campaigns)}")
    return sent


def plan_brevo_alerts(cases: list[dict], list_map) -> list[tuple[tuple[int, ...], str, str]]:
    """[(list ids, subject, body)]: one campaign per group of cases going to the same Brevo lists."""
    out = []
    for list_ids, group in brevo.group_by_lists(cases, list_map):
        subject, body = format_alert_email(group)
        out.append((list_ids, subject, body))
    return out


def send_to_subscribers(cases: list[dict], health: "Health | None" = None) -> None:
    """Send the newly alerted cases to subscribers: through Brevo if it is set up (brevo_settings),
    otherwise to each address in ALERT_SUBSCRIBERS, one email per person, addressed to them alone.
    A failure for one subscriber is reported and the others still go out."""
    cfg = brevo_settings(health)
    if cfg:
        send_brevo_campaigns(cfg, plan_brevo_alerts(cases, cfg["lists"]), "alert", health)
        return
    subs, bad = parse_subscribers(os.environ.get("ALERT_SUBSCRIBERS"))
    if bad:
        print(f"! {bad} line(s) in ALERT_SUBSCRIBERS are not 'email' or 'email | sections'; skipped.", file=sys.stderr)
    sent = failed = 0
    for to, subject, body in plan_subscriber_emails(cases, subs):
        try:
            smtp_send(subject, body, to)
            sent += 1
        except Exception as e:
            failed += 1
            print(f"! Failed to email subscriber {mask(to)}: {type(e).__name__}", file=sys.stderr)
    if subs:
        print(f"Subscribers: {len(subs)}; emailed {sent}" + (f", failed {failed}" if failed else ""))


def preview_alerts(db, n: int = 3) -> None:
    """Print the emails the Monitor would send for the n most recent Charter cases, without
    sending anything or contacting the SCC or Brevo: to check BREVO_LISTS (or ALERT_SUBSCRIBERS)
    and the wording."""
    rows = db.execute("SELECT case_no FROM pending_cases WHERE is_charter = 1 ORDER BY granted_on DESC LIMIT ?",
                      (n,)).fetchall()
    keep = {r[0] for r in rows}
    cases = [c for c in get_charter_cases_for_alert(db, only_unalerted=False) if c["case_no"] in keep]
    subject, body = format_alert_email(cases)
    print(f"=== To the maintainer (ALERT_TO) ===\nSubject: {subject}\n\n{body}\n")
    if os.environ.get("BREVO_LISTS"):
        try:
            list_map = brevo.parse_list_map(os.environ.get("BREVO_LISTS"))
        except ValueError as e:
            print(f"! {e}")
            return
        campaigns = plan_brevo_alerts(cases, list_map)
        print(f"=== Brevo: {len(campaigns)} campaign(s) from BREVO_LISTS ===")
        for list_ids, subj, b in campaigns:
            print(f"\n--- To Brevo list(s) {', '.join(map(str, list_ids))} ---\nSubject: {subj}\n\n{b}")
        return
    subs, bad = parse_subscribers(os.environ.get("ALERT_SUBSCRIBERS"))
    print(f"=== Subscribers: {len(subs)} read from ALERT_SUBSCRIBERS" + (f", {bad} unreadable line(s)" if bad else "") + " ===")
    planned = {to: (subj, b) for to, subj, b in plan_subscriber_emails(cases, subs)}
    for sub in subs:
        secs = ", ".join(sub["sections"]) or "all Charter cases"
        if sub["email"] in planned:
            subj, b = planned[sub["email"]]
            print(f"\n--- To {sub['email']} ({secs}) ---\nSubject: {subj}\n\n{b}")
        else:
            print(f"\n--- To {sub['email']} ({secs}): nothing in these cases ---")


def send_brevo_test(db, list_id: str, session=None) -> int:
    """Send the most recent Charter case as a [TEST] Brevo campaign to one Brevo list only (a test
    list holding just the maintainer), to check the Brevo key, sender and wording without waiting
    for a new case. Nothing is marked as alerted. Returns the Brevo campaign id."""
    if not str(list_id).strip().isdigit():
        raise SystemExit(f"--brevo-test needs a Brevo list ID (a number), not '{list_id}'.")
    cfg = brevo_settings()
    if not cfg:
        raise SystemExit("Set BREVO_API_KEY, BREVO_LISTS and BREVO_SENDER (or ALERT_FROM) first.")
    row = db.execute("SELECT case_no FROM pending_cases WHERE is_charter = 1 ORDER BY granted_on DESC LIMIT 1").fetchone()
    if not row:
        raise SystemExit("No Charter case in the database to send as a test.")
    cases = [c for c in get_charter_cases_for_alert(db, only_unalerted=False) if c["case_no"] == row[0]]
    subject, body = format_alert_email(cases)
    body = ("This is a test of the SCC Charter Intervention Monitor's email alerts. "
            "It repeats the most recent Charter case; nothing new has been granted.\n\n" + body)
    cid = brevo.send_campaign(api_key=cfg["api_key"], sender_email=cfg["sender"],
                              name=brevo.campaign_name("test", (int(list_id),)), subject=f"[TEST] {subject}",
                              html_body=brevo.to_html(body, brevo.has_section_lists(cfg["lists"])),
                              list_ids=(int(list_id),),
                              **({"session": session} if session else {}))
    print(f"Sent a [TEST] alert as Brevo campaign {cid} to list {int(list_id)} only.")
    return cid


def maybe_send_alerts(db, health: "Health | None" = None):
    """Email the not-yet-alerted Charter cases, if SMTP is configured.

    ALERT_SECTIONS (e.g. "s. 7, s. 15") picks sections of special interest, and
    ALERT_SECTIONS_MODE says what to do with them: "extra" (default) sends an additional
    priority email for matching cases on top of the general alert; "only" sends just the
    matching cases. See plan_alert_emails.
    """
    wanted = parse_filter(os.environ.get("ALERT_SECTIONS"))
    mode = (os.environ.get("ALERT_SECTIONS_MODE") or "extra").strip().lower()
    if mode not in ("extra", "only"):
        print(f"\n! Unknown ALERT_SECTIONS_MODE '{mode}', using 'extra'.", file=sys.stderr)
        mode = "extra"
    cases = get_unalerted_charter_cases(db)
    emails, to_mark = plan_alert_emails(cases, wanted, mode)
    if wanted:
        n = sum(matches_filter(c["tags"], wanted) for c in cases)
        print(f"\nSections of interest: {', '.join(wanted)} (mode: {mode}); "
              f"{n} of {len(cases)} un-alerted Charter case(s) match")
    if not emails:
        print("\nNo new Charter-case alerts to send.")
        return

    missing = [k for k in SMTP_REQUIRED if not os.environ.get(k)]
    if missing:
        print(f"\n{len(to_mark)} Charter case(s) awaiting alert, but email is not configured "
              f"(missing: {', '.join(missing)}). Set these environment variables to enable email.")
        return

    for subject, body in emails:
        try:
            smtp_send(subject, body)
        except Exception as e:
            print(f"\n! Failed to send alert email: {e}", file=sys.stderr)
            return  # nothing marked, so the next run tries again
        print(f"\nSent: {subject}")

    send_to_subscribers(to_mark, health)
    mark_alerted(db, [c["case_no"] for c in to_mark])
    print(f"Marked {len(to_mark)} Charter case(s) as alerted.")


def maybe_send_factum_alerts(db, today: date | None = None, health: "Health | None" = None) -> None:
    """Email new factum filings and newly public factums (factum_alerts.py) to the maintainer
    (ALERT_TO) and to each subscriber whose sections match. Events stay queued, and are tried
    again on the next run, if email is not configured or the maintainer's email fails."""
    queued = factum_alerts.detect(db, today)
    events = factum_alerts.pending(db, split_tags)
    if not events:
        print("\nNo new factum updates to send.")
        return
    print(f"\n{len(events)} factum update(s) to send ({queued} new this run).")
    missing = [k for k in SMTP_REQUIRED if not os.environ.get(k)]
    if missing:
        print(f"Factum updates not emailed: email is not configured (missing: {', '.join(missing)}).")
        return
    wanted = parse_filter(os.environ.get("ALERT_SECTIONS"))
    mode = (os.environ.get("ALERT_SECTIONS_MODE") or "extra").strip().lower()
    cfg = brevo_settings(health)
    subs = [] if cfg else parse_subscribers(os.environ.get("ALERT_SUBSCRIBERS"))[0]
    maintainer, to_subs = factum_alerts.plan_emails(events, subs, wanted, mode, today)
    if maintainer:
        try:
            smtp_send(*maintainer)
        except Exception as e:
            print(f"! Failed to send the factum update email: {e}", file=sys.stderr)
            return  # nothing marked, so the next run tries again
        print(f"Sent: {maintainer[0]}")
    sent = failed = 0
    for to, subject, body in to_subs:
        try:
            smtp_send(subject, body, to)
            sent += 1
        except Exception as e:
            failed += 1
            print(f"! Failed to email subscriber {mask(to)}: {type(e).__name__}", file=sys.stderr)
    if subs:
        print(f"Factum updates to subscribers: emailed {sent}" + (f", failed {failed}" if failed else ""))
    if cfg:
        send_brevo_campaigns(cfg, plan_brevo_factum_updates(events, cfg["lists"], today), "factum update", health)
    factum_alerts.mark_emailed(db, events)


def plan_brevo_factum_updates(events: list[dict], list_map, today: date | None = None):
    """[(list ids, subject, body)]: one campaign per group of factum updates going to the same Brevo lists."""
    out = []
    for list_ids, group in brevo.group_by_lists(events, list_map):
        subject, body = factum_alerts.format_factum_email(group, None, today)
        out.append((list_ids, subject, body))
    return out


def report(db):
    print("\n=== Charter cases with leave granted ===")
    cases = db.execute(
        "SELECT case_no, title, granted_on, appeal_from, charter_basis, charter_tags FROM pending_cases "
        "WHERE is_charter = 1 ORDER BY granted_on DESC").fetchall()
    if not cases:
        print("(none yet)")
    for case_no, title, granted_on, appeal_from, basis, tags in cases:
        print(f"\n{case_no}  {title[:90]}\n  leave granted {granted_on}, from {appeal_from}, Charter flag via {basis}")
        print(f"  Charter issues: {', '.join(split_tags(tags)) or 'section not identified'}")
        for kind, due in db.execute(
                "SELECT kind, due_date FROM pending_deadlines WHERE case_no=? ORDER BY due_date", (case_no,)):
            print(f"    {due}  {kind}")
    total = db.execute("SELECT COUNT(*) FROM pending_cases").fetchone()[0]
    print(f"\n{total} granted case(s) stored in total; {len(cases)} flagged as Charter.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/monitor.sqlite", help="SQLite file (default: data/monitor.sqlite)")
    ap.add_argument("--preview-alerts", action="store_true",
                    help="print the emails for the 3 most recent Charter cases (maintainer and each subscriber "
                         "or Brevo list in BREVO_LISTS) without sending anything or contacting the SCC")
    ap.add_argument("--brevo-test", metavar="LIST_ID",
                    help="send the most recent Charter case as a [TEST] email to this one Brevo list only "
                         "(a test list with just you), without contacting the SCC")
    args = ap.parse_args()
    if args.brevo_test:
        db = sqlite3.connect(args.db)
        ensure_schema(db)
        send_brevo_test(db, args.brevo_test)
        return
    if args.preview_alerts:
        db = sqlite3.connect(args.db)
        ensure_schema(db)
        preview_alerts(db)
        return

    contact = os.environ.get("SCC_MONITOR_CONTACT")
    if not contact:
        sys.exit('Set your contact email first, e.g. PowerShell:  $env:SCC_MONITOR_CONTACT = "you@osgoode.yorku.ca"')

    os.makedirs(os.path.dirname(args.db) or ".", exist_ok=True)
    db = sqlite3.connect(args.db)
    ensure_schema(db)
    fetcher = Fetcher(contact)
    health = Health()
    try:
        process_new_grants(db, fetcher, health)
        refresh_recent(db, fetcher)
        track_charter_cases(db, fetcher, health)
        check_notices(db, fetcher, health)
        capture_counsel_sheets(db, fetcher, health)
        retag_all(db)
        check_stored_cases(db, health, date.today())
        maybe_send_alerts(db, health)
        maybe_send_factum_alerts(db, health=health)
        report(db)
    except Exception as e:
        health.warn(f"The Monitor crashed: {type(e).__name__}: {e}")
        send_health_warning(health.problems)
        raise
    if health.problems:
        send_health_warning(health.problems)
        sys.exit(2)  # marks the GitHub Actions run as failed, so GitHub also notifies you


if __name__ == "__main__":
    main()
