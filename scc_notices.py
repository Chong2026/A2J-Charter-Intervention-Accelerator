"""Watch the SCC's list of Notices to the Profession for new notices.

The Court announces changes to its practice on interventions (and everything else) as
Notices to the Profession, listed at NOTICES_URL. The Monitor reads that list on each run,
stores every notice in the scc_notices table, and emails the maintainer when a new one
appears, so that it can be summarised on the site's "Rules & news" page
(data/intervention_updates.json). Notices whose title is about interventions or oral
argument are marked as such in the email.
"""
import re
from datetime import datetime
from html import unescape

NOTICES_URL = "https://www.scc-csc.ca/parties/arf-lrf/notices-avis/"
INTERVENTION_WORDS = re.compile(r"interven|oral argument|amicus|hearing", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS scc_notices (
    url TEXT PRIMARY KEY, month TEXT, title TEXT, first_seen TEXT, emailed INTEGER DEFAULT 0
);
"""

# <td data-sort="2026-11">November 2026</td>
# <td><a href="26-11/">Motions for leave to intervene and oral argument ...</a> <span ...>New</span></td>
_ROW = re.compile(r'<td[^>]*data-sort="(\d{4}-\d{2})"[^>]*>.*?</td>\s*<td[^>]*>\s*<a href="([^"]+)"[^>]*>(.*?)</a>',
                  re.S | re.I)


def parse_notices(html: str) -> list[dict]:
    """[{"month": "2026-11", "url": absolute URL, "title"}], newest first as on the page."""
    out = []
    for month, href, title in _ROW.findall(html):
        url = href if href.startswith("http") else NOTICES_URL + href.lstrip("/")
        title = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", title))).strip()
        out.append({"month": month, "url": url, "title": title})
    return out


def about_interventions(title: str) -> bool:
    return bool(INTERVENTION_WORDS.search(title))


def record_notices(db, notices: list[dict], now: datetime | None = None) -> list[dict]:
    """Store the notices; return the ones not seen before that still need an email.

    On the very first run every notice already listed is stored as seen, without an email.
    """
    db.executescript(SCHEMA)
    first_run = db.execute("SELECT COUNT(*) FROM scc_notices").fetchone()[0] == 0
    stamp = (now or datetime.now()).isoformat(timespec="seconds")
    for n in notices:
        db.execute("INSERT OR IGNORE INTO scc_notices (url, month, title, first_seen, emailed) VALUES (?,?,?,?,?)",
                   (n["url"], n["month"], n["title"], stamp, 1 if first_run else 0))
    db.commit()
    rows = db.execute("SELECT url, month, title FROM scc_notices WHERE emailed = 0 ORDER BY month").fetchall()
    return [{"url": u, "month": m, "title": t} for u, m, t in rows]


def mark_emailed(db, urls: list[str]):
    db.executemany("UPDATE scc_notices SET emailed = 1 WHERE url = ?", [(u,) for u in urls])
    db.commit()


def format_notice_email(new: list[dict]) -> tuple[str, str]:
    flagged = [n for n in new if about_interventions(n["title"])]
    first = (flagged or new)[0]
    subject = (f"[SCC notice{' · interventions' if flagged else ''}] {first['title']}"
               + (f" (+{len(new) - 1} more)" if len(new) > 1 else ""))
    lines = ["The Supreme Court of Canada has posted new Notice(s) to the Profession:", ""]
    for n in new:
        tag = "  [about interventions / oral argument]" if about_interventions(n["title"]) else ""
        lines += [f"- {n['month']}  {n['title']}{tag}", f"  {n['url']}"]
    lines += ["", "If a notice matters for interveners, summarise it in data/intervention_updates.json so that it",
              "appears on the site's Rules & news page.", "", f"All notices: {NOTICES_URL}"]
    return subject, "\n".join(lines)


def load_notices(db) -> list[dict]:
    """Stored notices, newest first ([] if the table does not exist yet)."""
    try:
        rows = db.execute("SELECT url, month, title FROM scc_notices ORDER BY month DESC").fetchall()
    except Exception:
        return []
    return [{"url": u, "month": m, "title": t} for u, m, t in rows]
