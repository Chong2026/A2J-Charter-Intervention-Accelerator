"""Tests for scc_notices, using the HTML of the SCC's list of Notices to the Profession (November 2026)."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from scc_notices import (NOTICES_URL, format_notice_email, load_notices, mark_emailed,  # noqa: E402
                         parse_notices, record_notices)

PAGE = """<table class="table"><tbody>
<tr>
<td data-sort="2026-11">November 2026</td>
<td><a href="26-11/">Motions for leave to intervene and oral argument at the hearing of the appeal</a> <span class="badge bg-dark-red ms-3">New</span></td>
</tr>
<tr>
<td data-sort="2024-06">June 2024</td>
<td><a href="24-06/">Amendments to the Rules</a></td>
</tr>
<tr>
<td data-sort="2017-03">March 2017</td>
<td><a href="17-03/">Allotting Time for Oral Argument</a></td>
</tr>
</tbody></table>"""


def test_parse_notices():
    rows = parse_notices(PAGE)
    assert [r["month"] for r in rows] == ["2026-11", "2024-06", "2017-03"]
    assert rows[0] == {"month": "2026-11", "url": NOTICES_URL + "26-11/",
                       "title": "Motions for leave to intervene and oral argument at the hearing of the appeal"}


def test_first_run_is_silent_then_new_notices_are_reported():
    db = sqlite3.connect(":memory:")
    assert record_notices(db, parse_notices(PAGE)) == []          # first run: everything already known
    newer = [{"month": "2027-09", "url": NOTICES_URL + "27-09/", "title": "Interventions: results of the pilot"},
             {"month": "2027-10", "url": NOTICES_URL + "27-10/", "title": "Filing of documents"}]
    new = record_notices(db, newer + parse_notices(PAGE))
    assert [n["month"] for n in new] == ["2027-09", "2027-10"]
    subject, body = format_notice_email(new)
    assert subject == "[SCC notice · interventions] Interventions: results of the pilot (+1 more)"
    assert "[about interventions / oral argument]" in body and NOTICES_URL + "27-10/" in body
    mark_emailed(db, [n["url"] for n in new])
    assert record_notices(db, newer) == []
    assert [n["month"] for n in load_notices(db)][:2] == ["2027-10", "2027-09"]


def test_load_notices_without_table():
    assert load_notices(sqlite3.connect(":memory:")) == []
