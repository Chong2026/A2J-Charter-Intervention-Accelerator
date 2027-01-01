"""Build the public website of the SCC Charter Intervention Accelerator from data/monitor.sqlite.

Writes these files to site/ (published by GitHub Pages). Every page carries the same top
navigation (nav_html), with the current page marked:
  index.html    home: why the project exists, what is open for intervention now, and the tools
  about.html    how it was made: the story, how the data is created, human review, AI use, design decisions
  monitor.html  the Monitor: open Charter cases, their Charter issues and intervention deadlines
  tracker.html  every Charter appeal followed so far: stage, interveners, hearing, judgment, docket history
  agents.html   Ottawa agents who have acted for non-government interveners in Charter cases (Stage 2)
  updates.html  Rules & news: the SCC's notices on interventions (summarised), news, research, and the
                Notices to the Profession list read daily by the Monitor (data/intervention_updates.json)
  analysis.html past interveners and counsel, 2011-2025: links to the network map and the charts
  network.html  the interactive network map (copied from visualizations/, navigation added)
  charts/       heatmap and dashboards (copied from visualizations/)
  style.css     shared styles
  calendar.ics  intervention deadlines, subscribable in Outlook / Google / Apple Calendar
  cases.json    the same data as open JSON

Usage:  python build_site.py [--db data/monitor.sqlite] [--out site]
"""
import argparse
import html
import json
import os
import re
import shutil
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import agent_matching
import csv
from scc_notices import NOTICES_URL, load_notices
from alerts import KIND_LABELS
from charter_tags import LABELS
from scc_tracker import STAGE_LABELS, parse_filings

SITE_NAME = "SCC Charter Intervention Accelerator"
NAV = [  # (page, label): the same top navigation on every page
    ("monitor.html", "Monitor"),
    ("tracker.html", "Appeal tracker"),
    ("agents.html", "Ottawa agents"),
    ("updates.html", "Rules & news"),
    ("network.html", "Network map"),
    ("analysis.html", "Charts"),
    ("about.html", "How it was made"),
]
NAV_CSS = """
.site-nav { background: var(--surface); border-bottom: 1px solid var(--line);
  font: 14px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
.site-nav .nav-wrap { max-width: 860px; margin: 0 auto; padding: 10px 16px; display: flex; flex-wrap: wrap;
  align-items: center; gap: 6px 16px; }
.site-nav .brand { font-family: Georgia, "Times New Roman", serif; font-weight: 600; font-size: 16px;
  color: var(--text); text-decoration: none; margin-right: auto; }
.site-nav .links { display: flex; flex-wrap: wrap; gap: 2px 13px; }
.site-nav .links a { color: var(--muted); text-decoration: none; padding: 4px 0; border-bottom: 2px solid transparent; }
.site-nav .links a:hover { color: var(--text); }
.site-nav .links a[aria-current="page"] { color: var(--text); font-weight: 600; border-bottom-color: var(--accent); }
"""
# The network map is a stand-alone page with its own styles: give the navigation its own colours there.
NAV_CSS_STANDALONE = (".site-nav { --surface: #ffffff; --line: #e3e0d8; --text: #1d1f24; --muted: #5d6270; "
                      "--accent: #1f5c7a; }" + NAV_CSS +
                      ".site-nav .nav-wrap { max-width: none; padding: 10px 20px; }\n")  # the map is full width


def nav_html(current: str) -> str:
    """Top navigation; the current page is marked with aria-current (underlined), not as a button."""
    cur = lambda href: ' aria-current="page"' if href == current else ""  # noqa: E731
    links = "".join(f'<a href="{href}"{cur(href)}>{label}</a>' for href, label in NAV)
    return (f'<nav class="site-nav" aria-label="Site"><div class="nav-wrap">'
            f'<a class="brand" href="index.html"{cur("index.html")}>{SITE_NAME}</a>'
            f'<div class="links">{links}</div></div></nav>')


CSS = """:root {
  --bg: #fbfaf7; --surface: #ffffff; --text: #1d1f24; --muted: #5d6270; --line: #e3e0d8;
  --accent: #1f5c7a; --accent-soft: #e6f0f4; --soon: #a3341f; --soon-soft: #fbece8; --chip: #f1eee6;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #15171b; --surface: #1d2026; --text: #e8e6e1; --muted: #a2a6b0; --line: #2f333b;
    --accent: #7fb8d4; --accent-soft: #1d3440; --soon: #f08a73; --soon-soft: #3a211b; --chip: #2a2e35;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
a { color: var(--accent); }
.wrap { max-width: 860px; margin: 0 auto; padding: 0 16px; }
header { border-bottom: 1px solid var(--line); padding: 40px 0 28px; }
h1 { font-family: Georgia, "Times New Roman", serif; font-weight: 600; font-size: clamp(28px, 5vw, 38px);
  line-height: 1.15; margin: 0 0 10px; letter-spacing: -0.01em; }
.lede { color: var(--muted); max-width: 640px; margin: 0 0 18px; }
.actions { display: flex; flex-wrap: wrap; gap: 10px; }
.btn { display: inline-block; padding: 8px 14px; border: 1px solid var(--line); border-radius: 6px;
  background: var(--surface); color: var(--text); text-decoration: none; font-size: 14px; }
.btn.primary { background: var(--accent); border-color: var(--accent); color: var(--bg); }
.sender-note { color: var(--muted); font-size: 13px; margin: 12px 0 0; max-width: 640px; }
.sender-note code { color: var(--text); background: var(--surface); border: 1px solid var(--line);
  border-radius: 4px; padding: 1px 5px; word-break: break-all; }
.copy-btn { font: inherit; font-size: 12px; margin-left: 4px; padding: 2px 8px; cursor: pointer;
  border: 1px solid var(--line); border-radius: 4px; background: var(--surface); color: var(--text); }
.updated { color: var(--muted); font-size: 13px; margin-top: 14px; }
h2 { font-size: 13px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted);
  margin: 36px 0 12px; font-weight: 600; }
.filters { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 14px; }
.filters button { font: inherit; font-size: 13px; padding: 4px 10px; border-radius: 999px; cursor: pointer;
  border: 1px solid var(--line); background: var(--surface); color: var(--text); }
.filters button[aria-pressed="true"] { background: var(--accent); border-color: var(--accent); color: var(--bg); }
.case { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 18px 20px;
  margin: 0 0 12px; }
.case h3 { font-size: 18px; line-height: 1.35; margin: 0 0 4px; }
.case h3 a { color: var(--text); text-decoration: none; }
.case h3 a:hover { text-decoration: underline; }
.meta { color: var(--muted); font-size: 14px; margin: 0 0 10px; }
.issues { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 14px; }
.chip { font-size: 13px; padding: 2px 9px; border-radius: 999px; background: var(--accent-soft); color: var(--text); }
.chip-muted { background: var(--chip); color: var(--muted); }
.deadline { display: grid; grid-template-columns: 1fr auto; gap: 2px 16px; padding: 10px 12px;
  border-radius: 8px; background: var(--chip); }
.deadline.soon { background: var(--soon-soft); }
.deadline-label { grid-column: 1 / -1; font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em;
  color: var(--muted); }
.deadline-date { font-size: 20px; font-weight: 600; }
.deadline-left { align-self: center; font-size: 14px; color: var(--muted); }
.deadline.soon .deadline-left { color: var(--soon); font-weight: 600; }
.deadline.closed .deadline-date { font-size: 16px; color: var(--muted); }
details { margin-top: 10px; font-size: 14px; }
summary { cursor: pointer; color: var(--accent); }
table { border-collapse: collapse; margin-top: 8px; width: 100%; }
td { padding: 4px 0; border-bottom: 1px solid var(--line); vertical-align: top; }
td:first-child { white-space: nowrap; padding-right: 16px; color: var(--muted); }
.empty { color: var(--muted); }
.note, .section-note { color: var(--muted); font-size: 14px; margin: 8px 0 0; }
.section-note { margin: -4px 0 12px; }
tr.past td { color: var(--muted); text-decoration: line-through; text-decoration-color: var(--line); }
.deadline.passed { background: var(--chip); }
.deadline.passed .deadline-left { color: var(--muted); font-weight: 400; }
.closed-list .case { opacity: 0.8; }
footer { border-top: 1px solid var(--line); margin-top: 40px; padding: 24px 0 48px; color: var(--muted); font-size: 14px; }
footer p { margin: 0 0 10px; }
@media (max-width: 520px) { .case { padding: 16px; } .deadline { grid-template-columns: 1fr; } }
.progress {
  margin-top: 10px; font-size: 14px; }
.progress p { margin: 0 0 4px; }
.stage { display: inline-block; font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em;
  padding: 2px 8px; border-radius: 4px; background: var(--accent-soft); color: var(--text); }
.meta a { color: var(--muted); text-decoration-color: var(--line); }
.meta a:hover { color: var(--accent); }
.progress a { color: var(--accent); }
.interveners-box { margin-top: 10px; font-size: 14px; }
.interveners-box summary { color: var(--text); }
.iv-list { list-style: none; padding: 0; margin: 8px 0 0; }
.iv-list li { padding: 8px 0; border-bottom: 1px solid var(--line); }
.iv-list li:last-child { border-bottom: 0; }
.counsel { color: var(--muted); font-size: 13px; }
.status { font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; padding: 1px 6px;
  border-radius: 4px; background: var(--chip); color: var(--muted); margin-left: 4px; }
.status-active { background: var(--accent-soft); color: var(--text); }
table.materials td:first-child { white-space: nowrap; padding-right: 16px; color: var(--muted); }
table.materials td { font-size: 14px; }
.interveners { color: var(--muted); font-size: 14px; margin: 6px 0 0; }
table.history td:first-child { white-space: nowrap; }
table.history td { font-size: 13px; }
.agents ol { margin: 8px 0 0; padding-left: 20px; }
.agents li { margin: 0 0 8px; }
.agents .who { font-weight: 600; }
table.agents-table td, table.agents-table th { font-size: 14px; vertical-align: top; text-align: left;
  padding: 8px 12px 8px 0; border-bottom: 1px solid var(--line); }
table.agents-table th { color: var(--muted); font-weight: 600; font-size: 13px; }
table.agents-table td:first-child { font-weight: 600; color: var(--text); }
table.agents-table td.n, table.agents-table th.n { text-align: right; padding-right: 18px; white-space: nowrap;
  font-variant-numeric: tabular-nums; }
.wide { max-width: 1240px; }
.eyebrow { font-size: 12px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); margin: 0 0 8px; }
.tools { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px; }
.tool { display: block; background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
  padding: 16px 18px; text-decoration: none; color: var(--text); }
.tool:hover { border-color: var(--accent); }
.tool h3 { margin: 0 0 4px; font-size: 17px; color: var(--accent); }
.tool p { margin: 0; color: var(--muted); font-size: 14px; }
.tool .stat { display: block; margin-top: 10px; font-size: 13px; color: var(--text); font-weight: 600; }
.tool-group { font-size: 13px; color: var(--muted); margin: 22px 0 8px; }
.open-mini { list-style: none; padding: 0; margin: 0; background: var(--surface); border: 1px solid var(--line);
  border-radius: 10px; }
.open-mini li { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 16px; padding: 12px 18px;
  border-bottom: 1px solid var(--line); }
.open-mini li:last-child { border-bottom: 0; }
.open-mini a { color: var(--text); font-weight: 600; text-decoration: none; }
.open-mini a:hover { text-decoration: underline; }
.open-mini .due { color: var(--muted); font-size: 14px; white-space: nowrap; }
.open-mini .due.soon { color: var(--soon); font-weight: 600; }
.more { margin: 10px 0 0; font-size: 14px; }
.callout { margin: 18px 0 0; padding: 10px 14px; border-left: 3px solid var(--accent); background: var(--accent-soft);
  border-radius: 0 6px 6px 0; font-size: 14px; }
.callout a { font-weight: 600; }
.featured { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 20px 22px; }
.featured h3 { font-size: 20px; line-height: 1.3; margin: 4px 0 8px; }
.featured ul { padding-left: 20px; margin: 12px 0; }
.featured li { margin: 0 0 8px; }
.kicker { font-size: 13px; color: var(--muted); }
.kind { font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; padding: 1px 7px; border-radius: 4px;
  background: var(--chip); color: var(--muted); margin-right: 6px; }
.kind-court { background: var(--accent-soft); color: var(--text); }
.box { background: var(--chip); border-radius: 8px; padding: 12px 14px; margin: 12px 0 0; font-size: 14px; }
.box p { margin: 0 0 6px; }
.updates-list { list-style: none; padding: 0; margin: 0; }
.updates-list li { padding: 14px 0; border-bottom: 1px solid var(--line); }
.updates-list li:last-child { border-bottom: 0; }
.updates-list a.title { font-weight: 600; color: var(--text); text-decoration: none; }
.updates-list a.title:hover { text-decoration: underline; }
.updates-list p { margin: 4px 0 0; font-size: 14px; color: var(--muted); }
table.notices td { font-size: 14px; }
.story { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin: 28px 0 0; }
.story div { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 16px 18px; }
.story h3 { margin: 0 0 6px; font-size: 16px; }
.story p { margin: 0; color: var(--muted); font-size: 14px; }
.about h2 { font-size: 22px; text-transform: none; letter-spacing: 0; color: var(--text);
  font-family: Georgia, "Times New Roman", serif; margin: 40px 0 10px; }
.about h3 { font-size: 16px; margin: 22px 0 6px; }
.about p, .about li { max-width: 700px; }
.about ol, .about ul { padding-left: 22px; }
.about li { margin: 0 0 8px; }
.toc { list-style: none; padding: 0 !important; display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 14px; }
.figures { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 14px 0; }
.figures div { background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; }
.figures strong { display: block; font-size: 24px; font-variant-numeric: tabular-nums; }
.figures span { color: var(--muted); font-size: 13px; }
.decisions dt { font-weight: 600; margin: 16px 0 2px; }
.decisions dd { margin: 0; color: var(--muted); max-width: 700px; }
""" + NAV_CSS

RECORDS_REQUEST_URL = "https://www.scc-csc.ca/cases-dossiers/records-documents/request-demande/"
# CanLII URL pieces per court in a neutral citation: court code -> (language, jurisdiction path)
CANLII_COURTS = {
    "ONCA": ("en", "on"), "BCCA": ("en", "bc"), "ABCA": ("en", "ab"), "SKCA": ("en", "sk"), "MBCA": ("en", "mb"),
    "NSCA": ("en", "ns"), "NBCA": ("en", "nb"), "NLCA": ("en", "nl"), "PECA": ("en", "pe"), "YKCA": ("en", "yk"),
    "NWTCA": ("en", "nt"), "NUCA": ("en", "nu"), "QCCA": ("fr", "qc"), "FCA": ("en", "ca"), "CMAC": ("en", "ca"),
    "ONSC": ("en", "on"), "ONSCDC": ("en", "on"), "BCSC": ("en", "bc"), "ABKB": ("en", "ab"), "QCCS": ("fr", "qc"),
}
SCHEDULED_HEARINGS_URL = "https://www.scc-csc.ca/cases-dossiers/hearings-audiences/scheduled-prevues/"
DOCKET_URL = "https://www.scc-csc.ca/cases-dossiers/search-recherche/{}/"

REPO_URL = "https://github.com/Chong2026/A2J-Charter-Intervention-Accelerator"
UPDATES_JSON = Path(__file__).resolve().parent / "data" / "intervention_updates.json"   # edited by hand
ORAL_CSV = Path(__file__).resolve().parent / "data" / "clean" / "oral_argument.csv"     # scripts/build_oral_argument.py
PILOT_START = "2027-04-12"   # SCC pilot on intervener oral argument: hearings on or after this date
UPDATE_KINDS = [("court", "Court notices"), ("news", "News & commentary"), ("research", "Research"),
                ("project", "This project")]
VIZ_DIR = Path(__file__).resolve().parent / "visualizations"   # built by scripts/build_visualizations.py
VIZ_FILES = {                                                  # site path -> file in visualizations/
    "network.html": "A2J_Counsel_NGO_Map.html",
    "charts/heatmap.png": "A2J_NGO_All_Sections_Heatmap.png",
    "charts/dashboard-interveners.png": "A2J_Dashboard_NGOs.png",
    "charts/dashboard-counsel.png": "A2J_Dashboard_Counsel.png",
}
CLOSED_WINDOW_DAYS = 180
PENDING_WINDOW_DAYS = 60
CALENDAR_KINDS = ("intervention_motion", "intervener_factum")
# In the calendar, cases stay listed while they have upcoming intervener deadlines.


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def clean_title(title: str) -> str:
    return re.sub(r"\s*-\s*\d{4}-\d{2}-\d{2}\s*$", "", title or "").strip()


def load_cases(db) -> list[dict]:
    cols = {r[1] for r in db.execute("PRAGMA table_info(pending_cases)")}
    col = lambda c: c if c in cols else "NULL"  # noqa: E731  (older databases lack the newer columns)
    rows = db.execute(
        f"SELECT case_no, title, docket_url, granted_on, appeal_from, lower_court_citation, {col('charter_tags')}, "
        f"{col('stage')}, {col('hearing_date')}, {col('judgment_date')}, {col('last_tracked')}, {col('public_docs')} "
        "FROM pending_cases WHERE is_charter = 1").fetchall()
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    cases = []
    for case_no, title, url, granted, frm, lower, tags, stage, hearing, judgment, tracked, public in rows:
        deadlines = [{"kind": k, "label": KIND_LABELS.get(k, k), "date": d} for k, d in db.execute(
            "SELECT kind, due_date FROM pending_deadlines WHERE case_no=? ORDER BY due_date", (case_no,))]
        motion = next((d["date"] for d in deadlines if d["kind"] == "intervention_motion"), None)
        parties = (db.execute("SELECT name, status FROM case_parties WHERE case_no=? AND role='Intervener'",
                              (case_no,)).fetchall() if "case_parties" in tables else [])
        counsel = ([{"party": pa, "role": ro, "names": [n for n in (na or "").split(" | ") if n],
                     "firm": fi or "", "city": ci or ""} for pa, ro, na, fi, ci in db.execute(
            "SELECT party, role, names, firm, city FROM case_counsel WHERE case_no=? ORDER BY seq", (case_no,))]
            if "case_counsel" in tables else [])
        events = ([{"date": d, "text": t} for d, t in db.execute(
            "SELECT date, text FROM case_events WHERE case_no=? ORDER BY seq", (case_no,))]
            if "case_events" in tables else [])
        cases.append({
            "stage": stage, "stage_label": STAGE_LABELS.get(stage or "", ""),
            "hearing_date": hearing, "judgment_date": judgment, "last_tracked": tracked,
            "interveners": [{"name": n, "status": st or ""} for n, st in parties],
            "proceedings": events, "counsel": counsel, "filings": parse_filings(events),
            "public_docs": json.loads(public) if public else {},
            "case_no": case_no, "title": clean_title(title), "docket_url": url or DOCKET_URL.format(case_no),
            "leave_granted": granted, "appeal_from": frm, "lower_court": lower,
            "charter_issues": [t for t in (tags or "").split(" | ") if t],
            "intervention_motion_deadline": motion, "deadlines": deadlines,
        })
    return cases


def canlii_url(citation: str | None) -> str | None:
    """'2025 ABCA 423' -> https://www.canlii.org/en/ab/abca/doc/2025/2025abca423/2025abca423.html"""
    m = re.fullmatch(r"\s*(\d{4})\s+([A-Z]{2,7})\s+(\d+)\s*", citation or "")
    if not m or m.group(2) not in CANLII_COURTS:
        return None
    year, court, num = m.group(1), m.group(2).lower(), m.group(3)
    lang, juris = CANLII_COURTS[m.group(2)]
    slug = f"{year}{court}{num}"
    return f"https://www.canlii.org/{lang}/{juris}/{court}/doc/{year}/{slug}/{slug}.html"


def next_step(c: dict, today: date):
    """The first scheduled step on or after today, or None."""
    iso = today.isoformat()
    return next((d for d in c["deadlines"] if d["date"] >= iso), None)


def split_cases(cases: list[dict], today: date):
    """-> (open, pending, in_progress, closed).

    open:        motion for leave to intervene still due (today or later)
    pending:     leave recently granted, Registrar's schedule not posted yet
    in_progress: intervention motions closed, but later steps (responses, factums...) still ahead
    closed:      every scheduled step has passed, within the last CLOSED_WINDOW_DAYS
    """
    iso = today.isoformat()
    open_, pending, in_progress, closed = [], [], [], []
    for c in cases:
        m = c["intervention_motion_deadline"]
        last = c["deadlines"][-1]["date"] if c["deadlines"] else None
        if m and m >= iso:
            open_.append(c)
        elif not c["deadlines"]:
            if c["leave_granted"] and c["leave_granted"] >= (today - timedelta(days=PENDING_WINDOW_DAYS)).isoformat():
                pending.append(c)
        elif next_step(c, today):
            in_progress.append(c)
        elif last >= (today - timedelta(days=CLOSED_WINDOW_DAYS)).isoformat():
            closed.append(c)
    open_.sort(key=lambda c: c["intervention_motion_deadline"])
    pending.sort(key=lambda c: c["leave_granted"], reverse=True)
    in_progress.sort(key=lambda c: next_step(c, today)["date"])
    closed.sort(key=lambda c: c["deadlines"][-1]["date"], reverse=True)
    return open_, pending, in_progress, closed


# ---------------------------------------------------------------------------
# Calendar (RFC 5545)
# ---------------------------------------------------------------------------
def _ics_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


def build_ics(cases: list[dict], now: datetime) -> str:
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//A2J Charter Intervention Accelerator//Monitor//EN",
             "CALSCALE:GREGORIAN", "X-WR-CALNAME:SCC Charter intervention deadlines",
             "X-WR-CALDESC:Deadlines to seek leave to intervene in SCC Charter appeals"]
    for c in cases:
        issues = ", ".join(c["charter_issues"]) or "Charter"
        for d in c["deadlines"]:
            if d["kind"] not in CALENDAR_KINDS:
                continue
            start = date.fromisoformat(d["date"])
            desc = (f"{c['title']} (SCC No. {c['case_no']}). Charter issues: {issues}. "
                    f"Verify on the SCC docket before relying on this date: {c['docket_url']}")
            lines += [
                "BEGIN:VEVENT",
                f"UID:scc-{c['case_no']}-{d['kind']}@a2j-charter-monitor",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(start + timedelta(days=1)).strftime('%Y%m%d')}",
                f"SUMMARY:{_ics_escape(d['label'] + ' – ' + c['title'])}",
                f"DESCRIPTION:{_ics_escape(desc)}",
                f"URL:{c['docket_url']}",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(ln) for ln in lines) + "\r\n"


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------
def _esc(x) -> str:
    return html.escape(str(x or ""), quote=True)


def _nice_date(iso: str) -> str:
    if not iso:
        return ""
    d = date.fromisoformat(iso)
    return f"{d:%B} {d.day}, {d.year}"  # no %-d: it is not supported on Windows


def _issue_chips(tags: list[str]) -> str:
    if not tags:
        return '<span class="chip chip-muted">Section not identified</span>'
    return "".join(
        f'<span class="chip" title="{_esc(LABELS.get(t, ""))}">{_esc(t)}</span>' for t in tags)


def _section_keys(tags: list[str]) -> str:
    """Space-separated base sections for the filter, e.g. 's7 s2' (doctrines map to their section)."""
    keys = set()
    for t in tags:
        m = re.match(r"s\. (\d+)", t)
        if m:
            keys.add(f"s{m.group(1)}")
    return " ".join(sorted(keys))


def _when(iso: str, today: date) -> str:
    days = (date.fromisoformat(iso) - today).days
    if days == 0:
        return "today"
    if days > 0:
        return f"in {days} day{'s' if days != 1 else ''}"
    return f"{-days} day{'s' if days != -1 else ''} ago"


def _card(c: dict, today: date, state: str) -> str:
    m = c["intervention_motion_deadline"]
    if state == "open":
        days = (date.fromisoformat(m) - today).days
        urgency = "soon" if days <= 30 else ""
        # data-due lets the page recompute "in N days" in the reader's browser, so a page
        # built a few days ago never shows a stale countdown.
        key = (f'<div class="deadline {urgency}" data-due="{_esc(m)}"><span class="deadline-label">Motion for leave to intervene due</span>'
               f'<span class="deadline-date">{_esc(_nice_date(m))}</span><span class="deadline-left">{_when(m, today)}</span></div>')
    elif state == "in_progress":
        nxt = next_step(c, today)
        key = (f'<div class="deadline" data-due="{_esc(nxt["date"])}"><span class="deadline-label">Next: {_esc(nxt["label"])}</span>'
               f'<span class="deadline-date">{_esc(_nice_date(nxt["date"]))}</span>'
               f'<span class="deadline-left">{_when(nxt["date"], today)}</span></div>')
        if m:
            key += f'<p class="note">Motions for leave to intervene closed {_esc(_nice_date(m))}.</p>'
    elif state == "pending":
        key = ('<div class="deadline"><span class="deadline-label">Intervention deadline</span>'
               '<span class="deadline-date">Not yet set</span>'
               '<span class="deadline-left">The Registrar usually sets the schedule within days of leave</span></div>')
    else:
        key = (f'<div class="deadline closed"><span class="deadline-label">Intervention motion deadline passed</span>'
               f'<span class="deadline-date">{_esc(_nice_date(m))}</span></div>')
    iso = today.isoformat()
    rows = "".join(
        f"<tr class=\"{'past' if d['date'] < iso else ''}\"><td>{_esc(_nice_date(d['date']))}</td>"
        f"<td>{_esc(d['label'])}</td></tr>" for d in c["deadlines"])
    schedule = (f'<details{" open" if state == "in_progress" else ""}><summary>Full schedule</summary>'
                f'<table><tbody>{rows}</tbody></table></details>' if rows else "")
    progress = _progress(c, today)
    meta = [_docket_link(c), f"From {_esc(c['appeal_from'])}" if c["appeal_from"] else "",
            f"Leave granted {_esc(_nice_date(c['leave_granted']))}" if c["leave_granted"] else "",
            _lower_court_link(c)]
    return f"""
    <article class="case" id="case-{_esc(c['case_no'])}" data-sections="{_section_keys(c['charter_issues'])}">
      <h3><a href="{_esc(c['docket_url'])}">{_esc(c['title'])}</a></h3>
      <p class="meta">{' · '.join(x for x in meta if x)}</p>
      <div class="issues">{_issue_chips(c['charter_issues'])}</div>
      {key}
      {_agents_block(c) if state in ("open", "pending") else ""}
      {progress}
      {schedule}
    </article>"""


AGENTS_NOTE = ("From the SCC dockets of 2011&ndash;2025: Ottawa agents who acted for non-government interveners in "
               "Charter cases raising the same sections, at most one per firm. Whether they acted pro bono is not "
               "recorded; this is a starting point for outreach, not an endorsement.")


def _agents_block(c: dict) -> str:
    """Stage 2: Ottawa agents with experience in this case's Charter sections."""
    sug = c.get("agent_suggestions") or []
    if not sug:
        return ""
    items = []
    for a in sug:
        where = " · ".join(_esc(x) for x in (a["firm"], a["city"]) if x)
        n = a["matching_cases"]
        detail = (f"{n} past case{'s' if n != 1 else ''} on {_esc(', '.join(a['sections']))}, most recently "
                  f"{a['last_year']}" + (f"; acted for {_esc(', '.join(a['interveners']))}" if a["interveners"] else ""))
        items.append(f'<li><span class="who">{_esc(a["name"])}</span>' + (f" · {where}" if where else "") +
                     f'<br><span class="note">{detail}</span></li>')
    return (f'<details class="agents"><summary>Ottawa agents with experience in these sections</summary>'
            f'<ol>{"".join(items)}</ol><p class="note">{AGENTS_NOTE} '
            f'<a href="agents.html">All Ottawa agents</a> · <a href="network.html">Network map</a></p></details>')


def build_agents_html(rows: list[dict], now: datetime) -> str:
    """agents.html: every Ottawa agent who acted for a non-government intervener in a Charter case."""
    keys = sorted({k for r in rows for k in _section_keys(r["sections"]).split()}, key=lambda k: int(k[1:]))
    filters = "".join(f'<button type="button" data-filter="{k}">s. {"16–23" if k == "s16" else k[1:]}</button>'
                      for k in keys)
    body = []
    for r in rows:
        counts = {}
        for sec, n in r["section_counts"].items():
            k = _section_keys([sec])
            if k:
                counts[k] = counts.get(k, 0) + n
        top = ", ".join(r["sections"][:4])
        body.append(
            f'<tr data-counts="{_esc(json.dumps(counts))}" data-total="{r["cases"]}">'
            f'<td>{_esc(r["name"])}</td><td>{_esc(r["firm"])}</td><td>{_esc(r["city"])}</td>'
            f'<td class="n count">{r["cases"]}</td><td class="n">{r["last_year"]}</td>'
            f'<td>{_esc(top)}</td><td>{_esc("; ".join(r["interveners"]))}</td></tr>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ottawa agents · {SITE_NAME}</title>
<link rel="stylesheet" href="style.css"></head>
<body>
{nav_html("agents.html")}
<header><div class="wrap">
  <h1>Ottawa agents in SCC Charter cases</h1>
  <p class="lede">Every party before the Supreme Court of Canada needs an Ottawa agent. These lawyers acted as
    agent for non-government interveners in Charter cases decided from 2011 to 2025, according to the SCC dockets.
    Pick a section to rank them by experience in it.</p>
  <p class="updated">{len(rows)} agents · whether an agent acted pro bono is not recorded on the docket; contact details
    are on each SCC docket. Not an endorsement.</p>
</div></header>
<main class="wrap wide">
  <div class="filters" role="group" aria-label="Rank by Charter section"><button type="button" data-filter="" aria-pressed="true">All sections</button>{filters}</div>
  <table class="agents-table"><thead><tr><th>Agent</th><th>Firm (most recent)</th><th>City</th>
    <th id="count-head" class="n">Charter cases</th><th class="n">Last</th><th>Main sections</th><th>Interveners most often acted for</th></tr></thead>
  <tbody id="agents">{"".join(body)}</tbody></table>
</main>
<script>
(function () {{
  var buttons = document.querySelectorAll('.filters button'), tbody = document.getElementById('agents');
  var rows = Array.prototype.slice.call(tbody.querySelectorAll('tr'));
  buttons.forEach(function (b) {{
    b.addEventListener('click', function () {{
      var key = b.getAttribute('data-filter');
      buttons.forEach(function (x) {{ x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); }});
      document.getElementById('count-head').textContent = key ? 'Cases on s. ' + key.slice(1) : 'Charter cases';
      var n = function (r) {{ return key ? (JSON.parse(r.getAttribute('data-counts'))[key] || 0) : +r.getAttribute('data-total'); }};
      rows.sort(function (a, b) {{ return n(b) - n(a); }});
      rows.forEach(function (r) {{ r.hidden = n(r) === 0; r.querySelector('.count').textContent = n(r); tbody.appendChild(r); }});
    }});
  }});
}})();
</script>
</body></html>
"""


def _lower_court_link(c: dict) -> str:
    cit = c.get("lower_court")
    if not cit:
        return ""
    url = canlii_url(cit)
    return (f'<a href="{_esc(url)}" title="Court of appeal decision on CanLII">{_esc(cit)} '
            f'<span aria-hidden="true">↗</span></a>') if url else _esc(cit)


def _fmt_filing(f: dict) -> str:
    s = f"filed {_nice_date(f['filed'])}"
    if f["complete"] and f["complete"] != f["filed"]:
        s += f" (complete {_nice_date(f['complete'])})"
    elif f["incomplete"]:
        s += " (incomplete)"
    return s


def _materials_block(c: dict, today: date) -> str:
    """What has been filed with the SCC, and whether the SCC has posted it publicly."""
    if not c.get("stage"):
        return ""
    due = {d["kind"]: d["date"] for d in c["deadlines"]}
    fil = c.get("filings") or []
    rows = []
    for kind, label, due_kind in [("appellant_factum", "Appellant's factum", "appellant_factum"),
                                  ("respondent_factum", "Respondent's factum", "respondent_factum")]:
        mine = [f for f in fil if f["kind"] == kind]
        if mine:
            status = _fmt_filing(mine[-1])
        elif due.get(due_kind):
            status = f"not filed yet · due {_nice_date(due[due_kind])}"
        else:
            status = "not filed yet"
        rows.append((label, status))
    ivf = [f for f in fil if f["kind"] == "intervener_factum"]
    n_iv = len([i for i in c.get("interveners") or [] if i["status"] in ("Active", "Granted")])
    if ivf or n_iv or due.get("intervener_factum"):
        status = f"{len(ivf)} filed" + (f" of {n_iv} active interveners" if n_iv else "")
        if due.get("intervener_factum"):
            status += f" · due {_nice_date(due['intervener_factum'])}"
        if ivf:
            status += " — " + "; ".join(f["by"] for f in ivf if f["by"])
        rows.append(("Interveners' factums", status))
    pub = c.get("public_docs") or {}
    def flag(key):  # noqa: E306
        return {True: "posted", False: "not posted yet", None: "unknown"}[pub.get(key)]
    table = "".join(f"<tr><td>{_esc(a)}</td><td>{_esc(b)}</td></tr>" for a, b in rows)
    public_line = (f'On the SCC website: factums <strong>{flag("factums")}</strong> · leave memorandums '
                   f'<strong>{flag("memorandums")}</strong>. ')
    if pub.get("factums") is not True:
        public_line += ("The SCC posts factums at least 2 weeks before the hearing. Before then, ask the filing "
                        f"party's counsel for a copy or <a href=\"{RECORDS_REQUEST_URL}\">request it from the SCC</a>.")
    else:
        public_line += f'<a href="{_esc(c["docket_url"])}">Open them on the docket ↗</a>'
    filed_names = [lbl.lower() for lbl, st in rows if st.startswith("filed") or st[:1].isdigit() and not st.startswith("0 ")]
    filed_txt = (", ".join(filed_names) + " filed") if filed_names else "no factums filed yet"
    pub_txt = {True: "factums public on SCC site", False: "not yet public on SCC site", None: "SCC site status unknown"}[
        pub.get("factums")]
    return (f'<details class="interveners-box"><summary>Materials — {_esc(filed_txt[:1].upper() + filed_txt[1:])} · '
            f'{_esc(pub_txt)}</summary>'
            f'<table class="materials"><tbody>{table}</tbody></table><p class="note">{public_line}</p></details>')


def _docket_link(c: dict) -> str:
    return (f'<a href="{_esc(c["docket_url"])}" title="Open the SCC docket">SCC No. {_esc(c["case_no"])} '
            f'<span aria-hidden="true">↗</span></a>')


def _counsel_line(entries: list[dict]) -> str:
    """'Counsel: A, B (Firm, City) · Agent: C (Firm, Ottawa)'."""
    out = []
    for e in entries:
        where = ", ".join(x for x in (e["firm"], e["city"]) if x)
        out.append(f'{_esc(e["role"])}: {_esc(", ".join(e["names"]))}' + (f" ({_esc(where)})" if where else ""))
    return " · ".join(out)


STATUS_WORDS = {"Active": "active", "Granted": "active", "Pending": "pending", "": "listed"}
# "Active" is the SCC docket's word for an intervener that is in the appeal: granted leave by a judge,
# or an attorney general intervening as of right on a constitutional question.


def _interveners_block(c: dict, open_: bool = False) -> str:
    """Interveners with their status, counsel and agents (from the docket's Parties and Counsel sections)."""
    ivs = c.get("interveners") or []
    if not ivs:
        return ""
    by_party = {}
    for e in c.get("counsel") or []:
        by_party.setdefault(e["party"].casefold(), []).append(e)
    order = {"Active": 0, "Granted": 0, "Pending": 1}
    items = []
    for iv in sorted(ivs, key=lambda i: (order.get(i["status"], 2), i["name"])):
        status = STATUS_WORDS.get(iv["status"], iv["status"].lower())
        lawyers = _counsel_line(by_party.get(iv["name"].casefold(), []))
        items.append(f'<li><strong>{_esc(iv["name"])}</strong> <span class="status status-{_esc(status)}">{_esc(status)}</span>'
                     + (f'<br><span class="counsel">{lawyers}</span>' if lawyers else "") + "</li>")
    summary = _interveners_text(c)
    return (f'<details class="interveners-box"{" open" if open_ else ""}><summary>Interveners and counsel — '
            f'{_esc(summary)}</summary><ul class="iv-list">{"".join(items)}</ul></details>')


def _hearing_line(c: dict, today: date) -> str:
    if c.get("judgment_date"):
        return f"Judgment {_esc(_nice_date(c['judgment_date']))}"
    link = f'<a href="{SCHEDULED_HEARINGS_URL}">SCC scheduled hearings ↗</a>'
    if c.get("hearing_date"):
        verb = "Heard" if c["hearing_date"] <= today.isoformat() else "Hearing"
        return f"{verb} {_esc(_nice_date(c['hearing_date']))} · {link}"
    return f"Hearing date not set yet · {link}"


def _interveners_text(c: dict) -> str:
    groups = {}
    for i in c.get("interveners", []):
        groups.setdefault(i["status"] or "Listed", []).append(i["name"])
    order = ["Active", "Granted", "Pending", "Listed"]
    names = {"Active": "active", "Granted": "active", "Pending": "pending", "Listed": "listed"}
    parts = []
    for st in order + sorted(k for k in groups if k not in order):
        if st in groups:
            parts.append(f"{len(groups[st])} {names.get(st, st.lower())}: " + "; ".join(groups[st]))
    return " · ".join(parts)


def _progress(c: dict, today: date) -> str:
    """Stage, hearing and interveners as last read from the docket (empty until the case is tracked)."""
    if not c.get("stage"):
        return ""
    bits = [f'<span class="stage">{_esc(c["stage_label"])}</span>', _hearing_line(c, today)]
    return f'<div class="progress"><p>{" · ".join(bits)}</p>{_interveners_block(c)}{_materials_block(c, today)}</div>'


def build_tracker_html(cases: list[dict], today: date, now: datetime) -> str:
    """tracker.html: every Charter appeal the Monitor has seen, with its stage and full docket history."""
    rows_html = []
    ordered = sorted(cases, key=lambda c: c["leave_granted"] or "", reverse=True)
    for c in ordered:
        events = "".join(f"<tr><td>{_esc(e['date'])}</td><td>{_esc(e['text'])}</td></tr>"
                         for e in reversed(c.get("proceedings") or []))
        history = (f'<details><summary>Docket history ({len(c["proceedings"])} entries)</summary>'
                   f'<table class="history"><tbody>{events}</tbody></table></details>') if events else \
            '<p class="note">Docket history not read yet.</p>'
        nxt = next_step(c, today)
        nxt_html = (f'<p class="note">Next scheduled step: {_esc(nxt["label"])}, {_esc(_nice_date(nxt["date"]))}</p>'
                    if nxt and not c.get("judgment_date") else "")
        main_counsel = [e for e in c.get("counsel") or []
                        if e["party"].casefold() not in {i["name"].casefold() for i in c.get("interveners") or []}]
        parties_html = ""
        if main_counsel:
            by_party = {}
            for e in main_counsel:
                by_party.setdefault(e["party"], []).append(e)
            lis = "".join(f'<li><strong>{_esc(p)}</strong><br><span class="counsel">{_counsel_line(es)}</span></li>'
                          for p, es in by_party.items())
            parties_html = (f'<details class="interveners-box"><summary>Parties\u2019 counsel</summary>'
                            f'<ul class="iv-list">{lis}</ul></details>')
        rows_html.append(f"""
    <article class="case">
      <h3><a href="{_esc(c['docket_url'])}">{_esc(c['title'])}</a></h3>
      <p class="meta">{_docket_link(c)} · Leave granted {_esc(_nice_date(c['leave_granted']))}
        {(' · ' + _lower_court_link(c)) if c.get('lower_court') else ''}</p>
      <div class="issues">{_issue_chips(c['charter_issues'])}</div>
      <p><span class="stage">{_esc(c.get('stage_label') or 'Not tracked yet')}</span> · {_hearing_line(c, today)}</p>
      {nxt_html}
      {_interveners_block(c)}
      {_materials_block(c, today)}
      {parties_html}
      {history}
    </article>""")
    body = "".join(rows_html) or '<p class="empty">No Charter appeals tracked yet.</p>'
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Appeal tracker · {SITE_NAME}</title>
<link rel="stylesheet" href="style.css"></head>
<body>
{nav_html("tracker.html")}
<header><div class="wrap">
  <h1>Charter Appeal Tracker</h1>
  <p class="lede">Every Charter appeal the Monitor has followed since leave was granted: its stage, interveners,
    hearing and judgment, and the full list of proceedings from the SCC docket.</p>
  <div class="actions"><a class="btn" href="cases.json">Data (JSON)</a></div>
  <p class="updated">Updated {_esc(_nice_date(now.date().isoformat()))} · each docket re-read about once a week until judgment</p>
</div></header>
<main class="wrap">{body}</main>
</body></html>
"""


def _month_or_date(s: str) -> str:
    """'2026-11-19' -> 'November 19, 2026'; '2021-11' -> 'November 2021'."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s or ""):
        return _nice_date(s)
    if re.fullmatch(r"\d{4}-\d{2}", s or ""):
        d = date.fromisoformat(s + "-01")
        return f"{d:%B} {d.year}"
    return s or ""


def load_updates(path: Path | None = None) -> list[dict]:
    """Entries of data/intervention_updates.json, newest first ([] if the file is missing)."""
    path = path or UPDATES_JSON
    if not path.exists():
        return []
    rows = json.loads(path.read_text(encoding="utf-8")).get("updates", [])
    return sorted(rows, key=lambda u: u.get("date", ""), reverse=True)


def oral_baseline(path: Path | None = None) -> dict | None:
    """Headline figures of the oral-argument baseline (hearings 2022-2025), or None if not built."""
    path = path or ORAL_CSV
    if not path.exists():
        return None
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("period") == "2022-2025"]
    ngo = [r for r in rows if r["type_group"] == "Non-government"]
    ngo_oral = [r for r in ngo if r["status"] == "oral"]
    ag_oral = [r for r in rows if r["type_group"] == "Attorney General" and r["status"] == "oral"]
    if not ngo or not ngo_oral:
        return None
    pct = lambda n, d: round(100 * n / d) if d else 0  # noqa: E731
    return {"ngo_filings": len(ngo), "ngo_oral_pct": pct(len(ngo_oral), len(ngo)),
            "ngo_five_pct": pct(sum(r["minutes"] == "5" for r in ngo_oral), len(ngo_oral)),
            "ag_ten_pct": pct(sum(r["minutes"] == "10" for r in ag_oral), len(ag_oral))}


def build_updates_html(updates: list[dict], notices: list[dict], baseline: dict | None,
                       cases: list[dict], now: datetime) -> str:
    """updates.html: rules and news on interventions."""
    featured = next((u for u in updates if u.get("featured")), None)
    feat_html = ""
    if featured:
        points = "".join(f"<li>{_esc(p)}</li>" for p in featured.get("points", []))
        links = f'<a href="{_esc(featured["url"])}">Read the Notice ↗</a>'
        if featured.get("url_fr"):
            links += f' · <a href="{_esc(featured["url_fr"])}" lang="fr">Version française ↗</a>'
        base = ""
        if baseline:
            base = (f'<div class="box"><p><strong>Before the pilot.</strong> In the Charter appeals heard in 2022&ndash;2025, '
                    f'{baseline["ngo_oral_pct"]}% of non-government interveners were allowed to argue orally, and '
                    f'{baseline["ngo_five_pct"]}% of those had five minutes; {baseline["ag_ten_pct"]}% of Attorneys General '
                    f'who argued had ten minutes.</p><p><a href="{REPO_URL}/blob/main/docs/ORAL_ARGUMENT.md">Method and '
                    f'data</a> &middot; from the orders on the SCC dockets.</p></div>')
        pilot = sorted((c for c in cases if (c.get("hearing_date") or "") >= PILOT_START),
                       key=lambda c: c["hearing_date"])
        if pilot:
            lis = "".join(f'<li><a href="monitor.html#case-{_esc(c["case_no"])}">{_esc(c["title"])}</a> '
                          f'&middot; hearing {_esc(_nice_date(c["hearing_date"]))}</li>' for c in pilot)
            pilot_html = f'<p><strong>Followed appeals heard under the pilot</strong></p><ul>{lis}</ul>'
        else:
            pilot_html = ('<p><strong>Followed appeals heard under the pilot.</strong> None of the Charter appeals '
                          'followed by the <a href="monitor.html">Monitor</a> has a hearing date on or after April 12, '
                          '2027 yet; they will be listed here when the Court sets one.</p>')
        feat_html = f"""
  <article class="featured" id="featured">
    <p class="kicker"><span class="kind kind-court">Court notice</span>{_esc(_month_or_date(featured["date"]))} &middot; {_esc(featured["source"])}</p>
    <h3>{_esc(featured["title"])}</h3>
    <p>{_esc(featured["summary"])}</p>
    <ul>{points}</ul>
    <p class="note">Summary by this project, not by the Court. {links}</p>
    {base}
    <div class="box">{pilot_html}</div>
  </article>"""

    labels = dict(UPDATE_KINDS)
    items = []
    for u in updates:
        k = u.get("kind", "news")
        items.append(
            f'<li data-kind="{_esc(k)}"><p class="kicker" style="margin:0 0 4px"><span class="kind kind-{_esc(k)}">'
            f'{_esc(labels.get(k, k))}</span>{_esc(_month_or_date(u.get("date", "")))} &middot; {_esc(u.get("source", ""))}</p>'
            f'<a class="title" href="{_esc(u["url"])}">{_esc(u["title"])}</a><p>{_esc(u.get("summary", ""))}</p></li>')
    present = [k for k, _ in UPDATE_KINDS if any(u.get("kind") == k for u in updates)]
    filters = "".join(f'<button type="button" data-filter="{k}">{_esc(labels[k])}</button>' for k in present)

    if notices:
        rows = "".join(f'<tr><td>{_esc(_month_or_date(n["month"]))}</td><td><a href="{_esc(n["url"])}">{_esc(n["title"])}</a></td></tr>'
                       for n in notices[:12])
        notices_html = (f'<table class="notices"><tbody>{rows}</tbody></table>'
                        f'<p class="note">Read from the <a href="{NOTICES_URL}">SCC\'s list</a> on every Monitor run. A new '
                        f'notice is emailed to the maintainer and, if it concerns interventions, summarised above.</p>')
    else:
        notices_html = (f'<p class="note">The Monitor reads the <a href="{NOTICES_URL}">SCC\'s list of Notices to the '
                        f'Profession</a> on every run; it will be shown here after the next run.</p>')

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rules &amp; news · {SITE_NAME}</title>
<link rel="stylesheet" href="style.css"></head>
<body>
{nav_html("updates.html")}
<header><div class="wrap">
  <h1>Rules &amp; news on interventions</h1>
  <p class="lede">Changes to how the Supreme Court of Canada handles interventions, from the Court's own notices, with
    news and research worth knowing. Summaries are written by this project: always read the original.</p>
  <p class="updated">Updated {_esc(_nice_date(now.date().isoformat()))}</p>
</div></header>
<main class="wrap">
  {feat_html}
  <h2>All updates</h2>
  {f'<div class="filters" role="group" aria-label="Filter by type"><button type="button" data-filter="" aria-pressed="true">All</button>{filters}</div>' if len(present) > 1 else ''}
  <ul class="updates-list" id="updates">{"".join(items) or '<li class="empty">Nothing yet.</li>'}</ul>
  <h2>SCC Notices to the Profession</h2>
  {notices_html}
</main>
<footer><div class="wrap">
  <p>Know of a ruling, news report or study on interventions that belongs here?
    <a href="{REPO_URL}/issues">Suggest it on GitHub</a>. Entries live in <code>data/intervention_updates.json</code>.</p>
  {FOOTER_ABOUT}
</div></footer>
<script>
(function () {{
  var buttons = document.querySelectorAll('.filters button');
  buttons.forEach(function (b) {{
    b.addEventListener('click', function () {{
      var key = b.getAttribute('data-filter');
      buttons.forEach(function (x) {{ x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); }});
      document.querySelectorAll('#updates li[data-kind]').forEach(function (li) {{
        li.hidden = key && li.getAttribute('data-kind') !== key;
      }});
    }});
  }});
}})();
</script>
</body></html>
"""


FOOTER_ABOUT = (f'<p>Part of the <a href="{REPO_URL}">A2J Charter Intervention Accelerator</a>, funded through the '
                'Innovation Fellowship of the Access to Algorithmic Justice (A2AJ) Project at Osgoode Hall Law School, '
                'York University, with support from the Law Foundation of Ontario. Code under the MIT Licence.</p>')


CLEAN_DIR = Path(__file__).resolve().parent / "data" / "clean"
REVIEW_CSV = Path(__file__).resolve().parent / "data" / "reclassify" / "scc_charter_review.csv"
VALIDATION_CSV = Path(__file__).resolve().parent / "data" / "classifier_validation_reclassified.csv"


def _read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def dataset_stats(clean_dir: Path | None = None, review_csv: Path | None = None,
                  validation_csv: Path | None = None) -> dict:
    """Figures for the home and About pages, counted from the files in the repository on every build,
    so the pages never drift from the data. A missing file just leaves its figures out."""
    clean_dir = clean_dir or CLEAN_DIR
    st: dict = {}
    try:
        cases = _read_csv(clean_dir / "cases.csv")
        charter = [c for c in cases if c.get("layer") == "charter"]
        old = [c for c in cases if c.get("in_old_402") == "True"]
        st.update(cases=len(cases), charter=len(charter),
                  core=sum(c.get("tier") == "core" for c in charter),
                  argued=sum(c.get("tier") == "argued" for c in charter),
                  constitutional=sum(c.get("layer") == "constitutional" for c in cases),
                  old=len(old), old_not_charter=sum(c.get("layer") != "charter" for c in old),
                  old_missing=sum(c.get("in_old_402") != "True" for c in charter))
        iv = [r for r in _read_csv(clean_dir / "interveners.csv") if r.get("layer") == "charter"]
        st.update(interventions=len(iv), interveners=len({r["intervener"] for r in iv}),
                  ngo_share=round(100 * sum(r.get("intervener_type") == "NGO" for r in iv) / len(iv)) if iv else 0)
    except (OSError, KeyError):
        pass
    try:
        st["hand_checked"] = sum(bool((r.get("manual_tier") or "").strip())
                                 for r in _read_csv(review_csv or REVIEW_CSV))
    except OSError:
        pass
    try:
        v = _read_csv(validation_csv or VALIDATION_CSV)
        tp = sum(r["manual_label"] == "charter" and r["predicted"] == "1" for r in v)
        flagged = sum(r["predicted"] == "1" for r in v)
        actual = sum(r["manual_label"] == "charter" for r in v)
        if flagged and actual:
            st.update(precision=f"{100 * tp / flagged:.1f}", recall=f"{100 * tp / actual:.1f}",
                      tp=tp, flagged=flagged, actual=actual, validated=len(v))
    except (OSError, KeyError):
        pass
    return st


def _story_strip(st: dict) -> str:
    """Three short cards under the home page header: why it matters, the gap, how it works."""
    why = ("Interveners bring perspectives the parties may not, and they help shape what the Charter means. "
           + (f"In the {st['charter']} Charter cases the SCC decided from 2011 to 2025 there were "
              f"{st['interventions']:,} interventions, {st['ngo_share']}% of them by non-government organisations."
              if "interventions" in st else ""))
    return f"""<div class="story">
    <div><h3>Why interventions matter</h3><p>{why}</p></div>
    <div><h3>The gap</h3><p>Leave grants and intervention deadlines are posted case by case on the SCC's dockets.
      Watching them takes time that small clinics and community groups rarely have, and from April 2027 interveners
      must also ask for oral argument in the leave motion itself.</p></div>
    <div><h3>How it works</h3><p>Every day the Monitor reads the SCC's leave decisions, flags Charter appeals and
      reads the deadlines from the docket. The tools run on fixed rules, not an AI model, and every result links to
      its SCC docket. <a href="about.html">How it was made &rarr;</a></p></div>
  </div>"""


def build_about_html(cases: list[dict], n_agents: int, now: datetime, st: dict | None = None) -> str:
    """about.html: the project's story, how the data is created, human review, AI use and design decisions."""
    st = dataset_stats() if st is None else st

    def fig(key, label, fmt="{:,}"):
        return f"<div><strong>{fmt.format(st[key])}</strong><span>{label}</span></div>" if key in st else ""

    figures = "".join([
        f"<div><strong>{len(cases)}</strong><span>Charter appeals followed by the Monitor since September 2026</span></div>",
        fig("charter", "Charter cases decided 2011&ndash;2025, read from the dockets"),
        fig("interventions", "interventions in those cases"),
        fig("interveners", "distinct interveners"),
        f"<div><strong>{n_agents}</strong><span>Ottawa agents with Charter-case experience</span></div>" if n_agents else "",
    ])
    rebuild = (f"""<p>The first version of the dataset (a 2026 course project) picked {st['old']} cases with one keyword
      search over the judgments. On review, {st['old_not_charter']} of them were not Charter cases and
      {st['old_missing']} Charter cases were missing. So the dataset was rebuilt from the SCC Registry docket of every
      appeal decided from 2011 to 2025 ({st['cases']} cases):</p>""" if "old" in st else "<p>The past-cases dataset was rebuilt from the SCC Registry dockets:</p>")
    tiers = (f"<p>The result: {st['charter']} Charter cases ({st['core']} core, {st['argued']} argued), plus "
             f"{st['constitutional']} other constitutional and Aboriginal law cases kept as a separate layer.</p>"
             if "charter" in st else "")
    hand = (f"<strong>{st['hand_checked']} cases checked by hand.</strong> " if "hand_checked" in st else
            "<strong>Cases checked by hand.</strong> ")
    accuracy = (f"""<li><strong>The Monitor's classifier is tested against that answer key.</strong> Run over all
      {st['validated']} dockets, it is right {st['precision']}% of the time when it flags a case
      ({st['tp']} of {st['flagged']}), and it catches {st['recall']}% of Charter cases ({st['tp']} of {st['actual']}).
      The missed cases argue the Charter without naming it in the Registry's keywords. The test can be re-run offline:
      <code>python scripts/validate_classifier.py reclassified</code>.</li>""" if "precision" in st else "")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>How it was made · {SITE_NAME}</title>
<meta name="description" content="Why the SCC Charter Intervention Accelerator exists, how its data is made and checked, and the design decisions behind it.">
<link rel="stylesheet" href="style.css"></head>
<body>
{nav_html("about.html")}
<header><div class="wrap">
  <p class="eyebrow">About this project</p>
  <h1>How it was made</h1>
  <p class="lede">Why this project exists, where every figure on the site comes from, what a person checked by hand,
    how AI was and was not used, and the choices behind the design.</p>
  <ul class="toc">
    <li><a href="#story">The story</a></li><li><a href="#data">How the data is created</a></li>
    <li><a href="#review">Human review</a></li><li><a href="#ai">Built with AI</a></li>
    <li><a href="#decisions">Design decisions</a></li><li><a href="#limits">Limits</a></li>
    <li><a href="#next">The bigger picture</a></li>
  </ul>
</div></header>
<main class="wrap about">

  <h2 id="story">The story</h2>
  <p>Third-party interveners are how people who are not parties to a case, such as legal clinics, community
    organisations, unions and rights groups, bring their perspective to the Supreme Court of Canada. In Charter appeals
    they can speak for people most affected by the outcome who are not before the Court.</p>
  <p>But intervening starts with timing. The Court posts its leave decisions, and the Registrar later sets each
    appeal's deadline for a motion for leave to intervene in a letter on that appeal's docket. Watching every docket
    takes time that small clinics and community groups rarely have. This project began as a
    map of who has intervened in Charter cases and who acted for them, and grew into a set of tools that find the
    appeals in time, follow them to judgment, and point to experienced Ottawa agents.</p>
  <div class="figures">{figures}</div>

  <h2 id="data">How the data is created</h2>
  <h3>Current appeals: the Monitor, every day</h3>
  <ol>
    <li>Read the SCC's public feed of leave decisions and keep the granted applications.</li>
    <li>Open each docket and flag Charter cases from the Registry's subject keywords and case summary.</li>
    <li>Tag the Charter sections at issue and read the intervention deadlines from the Registrar's scheduling letter.</li>
    <li>Store everything in a database and keep re-reading the docket until judgment: interveners, counsel and
      Ottawa agents, factums filed and posted, the hearing and the judgment.</li>
    <li>Rebuild this website, and email alerts for new Charter appeals and factum updates, by Charter section.</li>
    <li>Check its own health: if the SCC's feed or pages change in a way that could make it miss cases, it sends a
      warning.</li>
  </ol>
  <p>It runs on GitHub Actions. The SCC's dockets are read about one page per second, with a contact address in every
    request, and every case on the site links back to its docket.</p>
  <h3>Past cases: the 2011&ndash;2025 dataset</h3>
  {rebuild}
  <ul>
    <li>Each case was sorted into a tier from three independent signals: the Registry's subject keywords, the
      headnote catchwords, and how often the judgment refers to the Canadian Charter (not the Quebec Charter or other
      "charters").</li>
    <li>Interveners and counsel were re-read from each docket. Joint filings were split into their members, spelling
      variants of the same organisation were merged, and every intervener was typed (Attorney General, government,
      Indigenous government, NGO, union, company, individual).</li>
  </ul>
  {tiers}
  <p>The method is written up in
    <a href="{REPO_URL}/blob/main/docs/CHARTER_RECLASSIFICATION.md">the reclassification notes</a> and
    <a href="{REPO_URL}/blob/main/docs/CLEAN_DATASET.md">the dataset notes</a>; the tables are
    <a href="{REPO_URL}/tree/main/data/clean">open data (CSV)</a>.</p>

  <h2 id="review">Human review</h2>
  <ul>
    <li>{hand}Where the signals disagreed or looked doubtful, a person read the case and decided its tier under
      written rules (for example: keep a case as a Charter case if a Charter question was before the Court at any
      stage). The other cases keep their suggested tier.</li>
    {accuracy}
    <li><strong>Built with practitioners.</strong> The Monitor's design follows interviews with three SCC intervention
      practitioners. They asked for alerts by Charter section, for each appeal to be followed after the first alert,
      and for notice when the parties file their factums; all three are now on the site and in the alerts.</li>
    <li><strong>Always verify.</strong> The tools point to the source; they do not replace it. Every date should be
      confirmed on the SCC docket and in the Rules of the Supreme Court of Canada.</li>
  </ul>

  <h2 id="ai">Built with AI, checked by a person</h2>
  <ul>
    <li><strong>No AI in the running tools.</strong> The Monitor, the Charter classifier, deadline extraction and
      agent matching run on fixed rules: keyword matching and reading the SCC's own pages. The same input always gives
      the same result, and every result can be traced to a docket.</li>
    <li><strong>AI as a coding assistant.</strong> The code was written with Claude (Anthropic), through Claude Code.
      Every change was reviewed before it was merged, and the code is covered by automated tests.</li>
    <li><strong>Separate AI sessions for separate jobs.</strong> Each larger change, such as fixing a false health
      warning or adding factum alerts, was handed to its own Claude Code session working on its own branch. Each
      session proposed its change as a pull request with a plain-language description and tests, and I read each one
      and merged it only when it was right.</li>
    <li><strong>Data.</strong> The original course dataset used a language model to extract intervener and counsel
      names. The rebuilt dataset reads them from the dockets with rule-based code instead.</li>
    <li><strong>Public data only.</strong> The project uses only public SCC and A2AJ data.</li>
  </ul>

  <h2 id="decisions">Design decisions</h2>
  <dl class="decisions">
    <dt>Deadlines from the Registrar's letter, not from the Rules</dt>
    <dd>The Registrar sets the actual dates for each appeal, so reading them from the docket is more reliable than
      computing them.</dd>
    <dt>Fixed rules rather than an AI model in the tools</dt>
    <dd>Lawyers need to know why a case was flagged. Rules give the same answer every time and can be checked and
      corrected; the Charter section tags are a table a lawyer can edit.</dd>
    <dt>Finish the Monitor first</dt>
    <dd>The practitioners said early notice and following each appeal mattered more than Ottawa agents, so section
      alerts, the appeal tracker and factum alerts came before more agent work.</dd>
    <dt>Ottawa agents as a starting point, not a recommendation</dt>
    <dd>Agents are ranked by experience in the same Charter sections, one per firm so users see a spread of firms.
      The docket does not say whether an agent acted pro bono, so the site does not claim it.</dd>
    <dt>A static site rebuilt every day</dt>
    <dd>No server and no running cost, and nothing to go down between runs. Deadlines are also published as a
      calendar feed and the data as open JSON and CSV.</dd>
    <dt>Subscribers' addresses are never published</dt>
    <dd>Alert subscribers are kept out of the public repository and the site.</dd>
    <dt>Open, with the Court's terms respected</dt>
    <dd>Code is under the MIT Licence and the project's own data work under CC BY 4.0. Docket information is
      reproduced for non-commercial use under the SCC's terms, as a copy and not an official version.</dd>
  </dl>

  <h2 id="limits">Limits</h2>
  <ul>
    <li>The site lists only appeals the classifier flags, so a Charter appeal it misses does not appear.</li>
    <li>The past-cases dataset ends with 2025 decisions; 2026 decisions will be added once the A2AJ data covers the
      full year.</li>
    <li>Agent suggestions reflect docket appearances only, not pro bono work or current availability.</li>
  </ul>

  <h2 id="next">The bigger picture</h2>
  <p>The SCC's pilot for hearings from April 12, 2027 ends oral argument by default for interveners: each must ask
    for it in the leave motion and explain why it would help the Court. In 2022&ndash;2025, 97% of non-government
    interveners argued orally. The project holds that baseline and will follow every Charter appeal heard under the
    pilot, so its effect on public-interest interveners can be measured
    (<a href="updates.html">Rules &amp; news</a>).</p>
  <p>Next: opening the email alerts to a small group of practitioners, looking at intervention in the provincial
    Courts of Appeal, adding 2026 decisions, and a toolkit to help prepare an intervention.</p>

  <h2 id="thanks">Acknowledgements</h2>
  <p>Built by Chong Tan as an Innovation Fellow (2026&ndash;2027) of the Access to Algorithmic Justice (A2AJ) Project at
    Osgoode Hall Law School, York University, with support from the Law Foundation of Ontario. It uses the A2AJ
    Canadian case law dataset for case identification. Thanks to the intervention practitioners who shared their
    advice.</p>
</main>
<footer><div class="wrap">
  <p><strong>Always verify.</strong> A research tool, not legal advice. Case information is reproduced from the dockets
    on the <a href="https://www.scc-csc.ca/">Supreme Court of Canada website</a>; not an official version, and not
    affiliated with or endorsed by the Court.</p>
  <p class="updated">Figures updated {_esc(_nice_date(now.date().isoformat()))} &middot;
    <a href="{REPO_URL}">Source code and data</a></p>
</div></footer>
</body></html>
"""


def _subscribe_button() -> str:
    # SUBSCRIBE_URL (a repository variable): sign-up form or mailto: link for email alerts
    sub_url = (os.environ.get("SUBSCRIBE_URL") or "").strip()
    return f'<a class="btn primary" href="{_esc(sub_url)}">Get email alerts</a>' if sub_url else ""


_EMAIL_ADDR = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[A-Za-z]{2,}$")


def _sender_note() -> str:
    """Under the sign-up button: the address the alerts come from, with a Copy button, so
    subscribers can add it to their contacts or safe senders and keep alerts out of spam.
    ALERT_SENDER_ADDRESS (a repository variable) is the address as subscribers see it, e.g. the
    one Brevo sends from. Shown only with a sign-up link, and only if it looks like an address."""
    addr = (os.environ.get("ALERT_SENDER_ADDRESS") or "").strip()
    if not addr or not (os.environ.get("SUBSCRIBE_URL") or "").strip() or not _EMAIL_ADDR.match(addr):
        return ""
    a = _esc(addr)
    return (f'<p class="sender-note">Alerts come from <code>{a}</code>'
            f'<button type="button" class="copy-btn" data-copy="{a}">Copy</button>. '
            'Add it to your contacts or safe senders so the alerts do not land in spam.</p>\n'
            '<script>document.querySelectorAll(".copy-btn").forEach(function (b) {'
            ' b.addEventListener("click", function () { var t = b.getAttribute("data-copy");'
            ' var done = function () { b.textContent = "Copied"; setTimeout(function () { b.textContent = "Copy"; }, 2000); };'
            ' if (navigator.clipboard) { navigator.clipboard.writeText(t).then(done, function () { prompt("Copy this address:", t); }); }'
            ' else { prompt("Copy this address:", t); } }); });</script>')


def build_home_html(cases: list[dict], n_agents: int, today: date, now: datetime,
                    featured: dict | None = None) -> str:
    """index.html: why the project exists, what is open for intervention now, and a map of the tools."""
    open_, pending, in_progress, _ = split_cases(cases, today)
    stats = dataset_stats()
    items = []
    for c in open_:
        m = c["intervention_motion_deadline"]
        soon = " soon" if (date.fromisoformat(m) - today).days <= 30 else ""
        items.append(f'<li><a href="monitor.html#case-{_esc(c["case_no"])}">{_esc(c["title"])}</a>'
                     f'<span class="due{soon}" data-due="{_esc(m)}">Motion due {_esc(_nice_date(m))} · '
                     f'<span class="deadline-left">{_when(m, today)}</span></span></li>')
    for c in pending:
        items.append(f'<li><a href="monitor.html#case-{_esc(c["case_no"])}">{_esc(c["title"])}</a>'
                     f'<span class="due">Leave granted; deadline not yet set</span></li>')
    open_html = (f'<ul class="open-mini">{"".join(items)}</ul>' if items else
                 '<p class="empty">No Charter appeal is open for intervention motions right now.</p>')
    subscribe = _subscribe_button()
    n_open = len(open_) + len(pending)
    callout = (f'<p class="callout">{_esc(_month_or_date(featured["date"]))}: {_esc(featured["title"])}. '
               f'<a href="updates.html#featured">What changes &rarr;</a></p>' if featured else "")

    def tool(href, title, text, stat):
        return (f'<a class="tool" href="{href}"><h3>{title}</h3><p>{text}</p>'
                f'<span class="stat">{stat}</span></a>')

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{SITE_NAME}</title>
<meta name="description" content="Tools for finding and preparing Charter interventions at the Supreme Court of Canada.">
<link rel="stylesheet" href="style.css"></head>
<body>
{nav_html("index.html")}
<header><div class="wrap">
  <h1>{SITE_NAME}</h1>
  <p class="lede">When the Supreme Court of Canada agrees to hear a Charter appeal, legal clinics, community
    organisations and pro bono counsel have a short window to ask to intervene. These free tools help them find
    those appeals in time, meet the deadlines, and see who has intervened before and who acted for them.</p>
  <div class="actions">{subscribe}<a class="btn{'' if subscribe else ' primary'}" href="monitor.html">Open Charter appeals</a>
    <a class="btn" href="calendar.ics">Add deadlines to your calendar</a></div>
  {_sender_note()}
  {callout}
  <p class="updated">Updated {_esc(_nice_date(now.date().isoformat()))}</p>
</div></header>
<main class="wrap">
  {_story_strip(stats)}
  <h2>Open for intervention now</h2>
  {open_html}
  <p class="more"><a href="monitor.html">All open cases, schedules and suggested Ottawa agents in the Monitor &rarr;</a></p>

  <h2>Tools</h2>
  <p class="tool-group">Current appeals</p>
  <div class="tools">
    {tool("monitor.html", "Monitor", "Charter appeals the SCC has agreed to hear, with the deadline to seek leave to intervene. Checked daily; email alerts by Charter section.", f"{n_open} open now")}
    {tool("tracker.html", "Appeal tracker", "Every Charter appeal followed since leave was granted: stage, interveners, hearing, judgment and docket history.", f"{len(cases)} appeals followed")}
    {tool("agents.html", "Ottawa agents", "Agents who acted for non-government interveners in Charter cases, ranked by experience in each section.", f"{n_agents} agents")}
  </div>
  <p class="tool-group">Rules and practice</p>
  <div class="tools">
    {tool("updates.html", "Rules &amp; news", "The Court's notices on interventions in plain language, with news and research. New SCC notices are checked daily.", "Oral-argument pilot from April 12, 2027" if featured else "Notices, news and research")}
  </div>
  <p class="tool-group">Past cases, 2011&ndash;2025</p>
  <div class="tools">
    {tool("network.html", "Network map", "Who intervened in which Charter cases, with whom, and which counsel and agents acted for them. Search any name.", "258 Charter cases")}
    {tool("analysis.html", "Charts", "The most active non-government interveners and counsel, by Charter section.", "Heatmap and dashboards")}
  </div>
</main>
<footer><div class="wrap">
  <p><strong>Always verify.</strong> A research tool, not legal advice. Confirm every date on the SCC docket and in
    the Rules of the Supreme Court of Canada. Case information is reproduced from the dockets on the
    <a href="https://www.scc-csc.ca/">Supreme Court of Canada website</a>; not an official version, and not
    affiliated with or endorsed by the Court.</p>
  {FOOTER_ABOUT}
  <p><a href="{REPO_URL}">Source code and data</a></p>
</div></footer>
<script>
(function () {{
  var parts = new Intl.DateTimeFormat('en-CA', {{ timeZone: 'America/Toronto', year: 'numeric', month: '2-digit', day: '2-digit' }}).format(new Date());
  var today = Date.parse(parts + 'T00:00:00Z');
  document.querySelectorAll('[data-due]').forEach(function (el) {{
    var days = Math.round((Date.parse(el.getAttribute('data-due') + 'T00:00:00Z') - today) / 86400000);
    var out = el.querySelector('.deadline-left');
    if (out) out.textContent = days === 0 ? 'today' : days > 0 ? 'in ' + days + ' day' + (days === 1 ? '' : 's')
                                          : (-days) + ' day' + (days === -1 ? '' : 's') + ' ago';
  }});
}})();
</script>
</body></html>
"""


def build_html(cases: list[dict], today: date, now: datetime) -> str:
    """monitor.html: the Monitor (open Charter cases and their intervention deadlines)."""
    open_, pending, in_progress, closed = split_cases(cases, today)
    shown = open_ + pending
    sections = sorted({k for c in shown for k in _section_keys(c["charter_issues"]).split()},
                      key=lambda k: int(k[1:]))
    filters = "".join(f'<button type="button" data-filter="{k}">s. {k[1:]}</button>' for k in sections)
    open_html = "".join(_card(c, today, "open") for c in open_) or \
        '<p class="empty">No Charter appeal is currently open for intervention motions.</p>'
    pending_html = "".join(_card(c, today, "pending") for c in pending)
    progress_html = "".join(_card(c, today, "in_progress") for c in in_progress)
    closed_html = "".join(_card(c, today, "closed") for c in closed)
    updated = _nice_date(now.date().isoformat())
    subscribe = _subscribe_button()
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Monitor · {SITE_NAME}</title>
<meta name="description" content="Supreme Court of Canada Charter appeals open for intervention, with deadlines.">
<style>
{CSS}</style>
</head>
<body>
{nav_html("monitor.html")}
<header>
  <div class="wrap">
    <h1>Charter Intervention Monitor</h1>
    <p class="lede">Charter appeals the Supreme Court of Canada has agreed to hear, with the deadline to
      seek leave to intervene. Built for legal clinics and pro bono counsel deciding whether to bring
      a community's perspective to the Court.</p>
    <div class="actions">
      {subscribe}<a class="btn{'' if subscribe else ' primary'}" href="calendar.ics">Add deadlines to your calendar</a>
      <a class="btn" href="cases.json">Data (JSON)</a>
    </div>
    {_sender_note()}
    <p class="updated">Updated {_esc(updated)} · checked daily against the SCC's leave decisions</p>
  </div>
</header>
<main class="wrap">
  <h2>Open for intervention</h2>
  {f'<div class="filters" role="group" aria-label="Filter by Charter section"><button type="button" data-filter="" aria-pressed="true">All</button>{filters}</div>' if filters else ''}
  <div id="open-list">{open_html}{pending_html}</div>
  {f'<h2>In progress</h2><p class="section-note">The window to seek leave to intervene has closed; these appeals are still moving towards a hearing.</p><div>{progress_html}</div>' if progress_html else ''}
  {f'<h2>Recently closed</h2><div class="closed-list">{closed_html}</div>' if closed_html else ''}
</main>
<footer>
  <div class="wrap">
    <p><strong>How this works.</strong> Each day the Monitor reads the SCC's public feed of leave decisions,
      keeps the applications that were granted, and flags Charter cases from the subject keywords and
      summary the Registry posts on each docket. Tested on 872 SCC appeals from 2011 to 2025 that were
      reviewed by hand, 98% of the cases it flags are Charter cases and it catches about 4 in 5 Charter
      cases (79%); the ones it misses argue the Charter without naming it in the keywords or summary.
      Deadlines come from the Registrar's scheduling letter on the docket.</p>
    <p><strong>Always verify.</strong> This is a research tool, not legal advice. Confirm every date on the
      SCC docket and in the <a href="https://laws-lois.justice.gc.ca/eng/regulations/SOR-2002-156/">Rules of the Supreme Court of
      Canada</a> before relying on it. Some Charter cases may be missed or mislabelled.</p>
    <p><strong>Source.</strong> Case information is reproduced from the dockets on the
      <a href="https://www.scc-csc.ca/">Supreme Court of Canada website</a>; each case links to its docket.
      This is not an official version and is not affiliated with or endorsed by the Court.</p>
    {FOOTER_ABOUT}
  </div>
</footer>
<script>
(function () {{
  // Recompute countdowns against the reader's own date (Toronto time), so they stay right
  // even if the page has not been rebuilt for a few days.
  var parts = new Intl.DateTimeFormat('en-CA', {{ timeZone: 'America/Toronto', year: 'numeric', month: '2-digit', day: '2-digit' }}).format(new Date());
  var today = Date.parse(parts + 'T00:00:00Z');
  document.querySelectorAll('[data-due]').forEach(function (el) {{
    var days = Math.round((Date.parse(el.getAttribute('data-due') + 'T00:00:00Z') - today) / 86400000);
    var out = el.querySelector('.deadline-left');
    if (!out) return;
    out.textContent = days === 0 ? 'today' : days > 0 ? 'in ' + days + ' day' + (days === 1 ? '' : 's')
                                          : (-days) + ' day' + (days === -1 ? '' : 's') + ' ago';
    if (days < 0) {{ el.classList.remove('soon'); el.classList.add('passed'); }}
  }});
}})();
(function () {{
  var buttons = document.querySelectorAll('.filters button');
  buttons.forEach(function (b) {{
    b.addEventListener('click', function () {{
      var key = b.getAttribute('data-filter');
      buttons.forEach(function (x) {{ x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); }});
      document.querySelectorAll('#open-list .case').forEach(function (card) {{
        var secs = (card.getAttribute('data-sections') || '').split(' ');
        card.hidden = key && secs.indexOf(key) === -1;
      }});
    }});
  }});
}})();
</script>
</body>
</html>
"""


def build_site(db_path: str, out_dir: str, today: date | None = None, now: datetime | None = None,
               agents_dir: str | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = today or now.date()
    db = sqlite3.connect(db_path)
    cases = load_cases(db)
    open_, pending, in_progress, closed = split_cases(cases, today)
    agents = agent_matching.load_agents(agents_dir)
    for c in open_ + pending:
        c["agent_suggestions"] = agent_matching.suggest_agents(agents, c["charter_issues"])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    directory = agent_matching.directory(agents) if agents else []
    if agents:
        (out / "agents.html").write_text(build_agents_html(directory, now), encoding="utf-8")
    updates = load_updates()
    featured = next((u for u in updates if u.get("featured")), None)
    (out / "index.html").write_text(build_home_html(cases, len(directory), today, now, featured), encoding="utf-8")
    (out / "updates.html").write_text(build_updates_html(updates, load_notices(db), oral_baseline(), cases, now),
                                      encoding="utf-8")
    (out / "monitor.html").write_text(build_html(cases, today, now), encoding="utf-8")
    (out / "about.html").write_text(build_about_html(cases, len(directory), now), encoding="utf-8")
    (out / "calendar.ics").write_text(build_ics(open_ + pending + in_progress, now), encoding="utf-8", newline="")
    (out / "cases.json").write_text(json.dumps({
        "generated": now.isoformat(timespec="seconds"), "source": REPO_URL,
        "open": open_, "schedule_pending": pending, "in_progress": in_progress, "recently_closed": closed,
        "all_charter_appeals": sorted(cases, key=lambda c: c["leave_granted"] or "", reverse=True),
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "style.css").write_text(CSS, encoding="utf-8")
    (out / "tracker.html").write_text(build_tracker_html(cases, today, now), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    copy_visualizations(out)
    return {"open": len(open_), "pending": len(pending), "in_progress": len(in_progress), "closed": len(closed)}


def build_analysis_html() -> str:
    """analysis.html: who intervened in past SCC Charter cases and who acted for them (2011-2025)."""
    charts = [
        ("charts/heatmap.png", "Non-government interveners by Charter section",
         "The 40 most active non-government interveners in SCC Charter cases, and how many of their cases "
         "raised each Charter section."),
        ("charts/dashboard-interveners.png", "Most active interveners, ten most litigated sections",
         "Top non-government interveners in each of the ten Charter sections most often raised."),
        ("charts/dashboard-counsel.png", "Counsel most often acting for interveners",
         "Lawyers most often counsel of record for non-government interveners, same ten sections."),
    ]
    figs = "".join(
        f'<section class="card"><h2>{_esc(t)}</h2><p class="lede">{_esc(d)}</p>'
        f'<a href="{src}"><img src="{src}" alt="{_esc(t)}" style="width:100%;height:auto"></a></section>'
        for src, t, d in charts)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Charts · {SITE_NAME}</title>
<link rel="stylesheet" href="style.css"></head>
<body>
{nav_html("analysis.html")}
<header><div class="wrap">
  <h1>Charts: past interveners and counsel, 2011&ndash;2025</h1>
  <p class="lede">The most active non-government interveners in the 258 Charter cases the Supreme Court of Canada
    decided from 2011 to 2025, and the counsel who acted for them, read from the SCC Registry dockets. To look up a
    particular organisation or lawyer, use the <a href="network.html">network map</a>.</p>
  <div class="actions"><a class="btn" href="{REPO_URL}/tree/main/data/clean">Data (CSV)</a></div>
</div></header>
<main class="wrap">{figs}</main>
</body></html>
"""


def add_nav_to_network(page: str) -> str:
    """Put the site navigation at the top of the stand-alone network map page."""
    if "<body>" not in page or 'class="site-nav"' in page:
        return page
    page = page.replace("</head>", f"<style>{NAV_CSS_STANDALONE}</style>\n</head>", 1)
    page = page.replace("<body>", "<body>\n" + nav_html("network.html"), 1)
    # the map's own links to the charts and the Monitor are now in the navigation
    page = re.sub(r'\s*<a href="[^"]*analysis\.html">Charts</a> · <a href="[^"]*">Open Charter cases \(Monitor\)</a>',
                  "", page)
    # the map fills the window below its header: leave room for the navigation bar
    return page.replace("calc(100vh - 175px)", "calc(100vh - 220px)")


def copy_visualizations(out: Path, viz_dir: Path | None = None) -> int:
    """Copy the network map and charts into the site, with analysis.html linking them. Skipped if missing."""
    viz_dir = viz_dir or VIZ_DIR
    if not (viz_dir / VIZ_FILES["network.html"]).exists():
        return 0
    n = 0
    for dest, src in VIZ_FILES.items():
        if (viz_dir / src).exists():
            (out / dest).parent.mkdir(parents=True, exist_ok=True)
            if dest == "network.html":
                (out / dest).write_text(add_nav_to_network((viz_dir / src).read_text(encoding="utf-8")),
                                        encoding="utf-8")
            else:
                shutil.copyfile(viz_dir / src, out / dest)
            n += 1
    (out / "analysis.html").write_text(build_analysis_html(), encoding="utf-8")
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/monitor.sqlite")
    ap.add_argument("--out", default="site")
    args = ap.parse_args()
    counts = build_site(args.db, args.out)
    print(f"Built {args.out}/: {counts['open']} open, {counts['pending']} awaiting schedule, "
          f"{counts['in_progress']} in progress, {counts['closed']} recently closed.")


if __name__ == "__main__":
    main()
