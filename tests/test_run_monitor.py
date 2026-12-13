"""Offline end-to-end test of run_monitor using canned pages (no network)."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
sys.path.insert(0, str(Path(__file__).parent))

import run_monitor  # noqa: E402
import test_scc_parse as fx  # noqa: E402


def as_html(lines):
    return "<html><body>" + "".join(f"<p>{ln}</p>" for ln in lines) + "</body></html>"


FEED = {"items": [
    {"id": "21602", "content_text": "Granted - New document published on 2026-08-06",
     "title": "His Majesty the King in right of Alberta v. Prabjot Singh Wirring - 2026-08-06",
     "url": "https://decisions.scc-csc.ca/scc-csc/scc-l-csc-a/en/item/21602/index.do", "date_published": "2026-08-06"},
    {"id": "21559", "content_text": "Granted - New document published on 2026-07-02",
     "title": "H.D. v. His Majesty the King in Right of the Province of British Columbia - 2026-07-02",
     "url": "https://decisions.scc-csc.ca/scc-csc/scc-l-csc-a/en/item/21559/index.do", "date_published": "2026-07-02"},
    {"id": "21659", "content_text": "Dismissed - New document published on 2026-09-17",
     "title": "Someone v. Someone - 2026-09-17",
     "url": "https://decisions.scc-csc.ca/scc-csc/scc-l-csc-a/en/item/21659/index.do", "date_published": "2026-09-17"},
]}

PAGES = {
    "https://decisions.scc-csc.ca/scc-csc/scc-l-csc-a/en/item/21602/index.do?iframe=true": as_html(fx.ITEM_ALBERTA),
    "https://decisions.scc-csc.ca/scc-csc/scc-l-csc-a/en/item/21559/index.do?iframe=true": as_html(fx.ITEM_BC),
    "https://www.scc-csc.ca/cases-dossiers/search-recherche/42224/": as_html(fx.DOCKET_ALBERTA),
    "https://www.scc-csc.ca/cases-dossiers/search-recherche/42219/": as_html(fx.DOCKET_BC),
}


class FakeResponse:
    def json(self):
        return FEED

    def raise_for_status(self):
        pass


class FakeFetcher:
    class session:  # noqa: N801
        @staticmethod
        def get(url, timeout=30):
            assert url == run_monitor.FEED_URL
            return FakeResponse()

    def get(self, url):
        return PAGES[url]


def test_end_to_end(tmp_path, capsys, monkeypatch):
    db = sqlite3.connect(tmp_path / "m.sqlite")
    run_monitor.ensure_schema(db)
    f = FakeFetcher()

    assert run_monitor.process_new_grants(db, f) == 2          # dismissed item ignored
    assert run_monitor.process_new_grants(db, f) == 0          # idempotent on second run
    run_monitor.refresh_recent(db, f)                          # nothing due for refresh today
    run_monitor.retag_all(db)
    monkeypatch.delenv("ALERT_SECTIONS", raising=False)

    # No SMTP env vars set -> alert is skipped, not marked as sent
    for k in ["ALERT_SMTP_HOST", "ALERT_SMTP_PORT", "ALERT_SMTP_USER", "ALERT_SMTP_PASS", "ALERT_TO"]:
        monkeypatch.delenv(k, raising=False)
    run_monitor.maybe_send_alerts(db)
    unsent = db.execute("SELECT alerted FROM pending_cases WHERE is_charter=1").fetchall()
    assert all(a == 0 for (a,) in unsent)

    rows = dict(db.execute("SELECT case_no, is_charter FROM pending_cases"))
    assert rows == {"42224": 1, "42219": 0}
    due = db.execute("SELECT due_date FROM pending_deadlines WHERE case_no='42224' AND kind='intervention_motion'").fetchone()
    assert due == ("2026-12-01",)
    assert db.execute("SELECT COUNT(*) FROM pending_deadlines").fetchone()[0] == 15

    # Now configure SMTP and send: should call send_email once and mark cases alerted
    monkeypatch.setenv("ALERT_SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("ALERT_SMTP_PORT", "465")
    monkeypatch.setenv("ALERT_SMTP_USER", "me@gmail.com")
    monkeypatch.setenv("ALERT_SMTP_PASS", "pw")
    monkeypatch.setenv("ALERT_TO", "me@gmail.com")
    outbox = []
    def fake_send_email(**kwargs):
        outbox.append(kwargs)
    monkeypatch.setattr(run_monitor, "send_email", fake_send_email)

    # "only" mode with sections 42224 (s. 1, s. 2(a), s. 15) does not raise: nothing sent, still un-alerted
    monkeypatch.setenv("ALERT_SECTIONS", "s.7 - arbitrariness, s 8")
    monkeypatch.setenv("ALERT_SECTIONS_MODE", "only")
    run_monitor.maybe_send_alerts(db)
    assert outbox == []
    assert db.execute("SELECT alerted FROM pending_cases WHERE case_no='42224'").fetchone() == (0,)

    # Default "extra" mode with a matching section: priority email first, then the general one
    monkeypatch.setenv("ALERT_SECTIONS", "s. 2")
    monkeypatch.delenv("ALERT_SECTIONS_MODE")
    run_monitor.maybe_send_alerts(db)
    assert [m["subject"] for m in outbox] == [
        "[s. 2] 1 new Charter case granted leave to appeal at the SCC",
        "1 new Charter case granted leave to appeal at the SCC",
    ]
    assert "Priority alert" in outbox[0]["body"]
    sent = outbox[-1]
    assert "Charter issues: s. 1 reasonable limits; s. 2(a) freedom of religion/conscience; s. 15 equality" in sent["body"]
    assert "42224" in sent["body"] and "2026-12-01" in sent["body"]
    assert "42219" not in sent["body"]  # 42219 is not Charter, must not appear
    alerted = dict(db.execute("SELECT case_no, alerted FROM pending_cases WHERE is_charter=1"))
    assert alerted == {"42224": 1}
    # Calling again should be a no-op (nothing left to alert)
    outbox.clear()
    run_monitor.maybe_send_alerts(db)
    assert outbox == []

    run_monitor.report(db)
    out = capsys.readouterr().out
    assert "Charter issues: s. 1, s. 2(a), s. 15" in out
    assert "42224" in out and "2026-12-01  intervention_motion" in out and "42219" not in out.split("=== Charter")[1]


def test_ensure_schema_adds_column_to_old_database(tmp_path):
    db = sqlite3.connect(tmp_path / "old.sqlite")
    db.executescript(run_monitor.SCHEMA)          # database created before charter_tags existed
    db.execute("INSERT INTO pending_cases (case_no, is_charter, keywords, summary) VALUES "
               "('1', 1, 'Constitutional law — Charter of Rights — Search and seizure', '')")
    run_monitor.ensure_schema(db)
    run_monitor.ensure_schema(db)                 # safe to run twice
    run_monitor.retag_all(db)
    assert db.execute("SELECT charter_tags FROM pending_cases").fetchone() == ("s. 8",)


def _case(no, tags):
    return {"case_no": no, "title": f"Case {no}", "docket_url": "u", "granted_on": "2026-10-01",
            "appeal_from": "Ontario", "deadlines": [], "tags": tags}


def test_plan_alert_emails_modes():
    a, b = _case("1", ["s. 7 – arbitrariness"]), _case("2", ["s. 8"])
    # no sections chosen: one general email, both marked
    emails, marked = run_monitor.plan_alert_emails([a, b], [], "extra")
    assert len(emails) == 1 and marked == [a, b]
    # extra: priority email (case 1) + general email (both), both marked
    emails, marked = run_monitor.plan_alert_emails([a, b], ["s. 7"], "extra")
    assert [e[0] for e in emails] == ["[s. 7] 1 new Charter case granted leave to appeal at the SCC",
                                      "2 new Charter cases granted leave to appeal at the SCC"]
    assert marked == [a, b]
    # extra with no match: just the general email
    emails, marked = run_monitor.plan_alert_emails([b], ["s. 7"], "extra")
    assert [e[0] for e in emails] == ["1 new Charter case granted leave to appeal at the SCC"]
    # only: just case 1; case 2 stays un-alerted
    emails, marked = run_monitor.plan_alert_emails([a, b], ["s. 7"], "only")
    assert len(emails) == 1 and "Case 2" not in emails[0][1] and marked == [a]


def test_parse_subscribers():
    raw = """
    # pilot subscribers
    clinic@example.org
    Prof.Name@example.ca | s.7, s 15
    all@example.com | all
    not an email | s. 7
    clinic@example.org | s. 8
    """
    subs, bad = run_monitor.parse_subscribers(raw)
    assert bad == 1
    assert subs == [{"email": "clinic@example.org", "sections": ["s. 8"]},       # later line wins
                    {"email": "Prof.Name@example.ca", "sections": ["s. 7", "s. 15"]},
                    {"email": "all@example.com", "sections": []}]
    assert run_monitor.parse_subscribers(None) == ([], 0)


def test_plan_subscriber_emails_filters_by_section():
    a, b = _case("1", ["s. 7 – arbitrariness"]), _case("2", ["s. 8"])
    subs = [{"email": "seven@example.org", "sections": ["s. 7"]},
            {"email": "every@example.org", "sections": []},
            {"email": "fifteen@example.org", "sections": ["s. 15"]}]
    plan = run_monitor.plan_subscriber_emails([a, b], subs)
    assert [p[0] for p in plan] == ["seven@example.org", "every@example.org"]      # nothing for s. 15
    to, subject, body = plan[0]
    assert subject == "[s. 7] 1 new Charter case granted leave to appeal at the SCC"
    assert "Case 1" in body and "Case 2" not in body
    assert "Priority alert" not in body and "raising s. 7" in body
    assert "You are receiving this because you asked for alerts" in body and "reply to this message" in body
    assert "Case 1" in plan[1][2] and "Case 2" in plan[1][2] and "every new Charter case" in plan[1][2]


def test_send_to_subscribers_one_email_each_and_survives_failures(monkeypatch, capsys):
    sent = []

    def fake_send(subject, body, to_addr=None):
        if to_addr == "broken@example.org":
            raise OSError("mailbox unavailable")
        sent.append(to_addr)
    monkeypatch.setattr(run_monitor, "smtp_send", fake_send)
    monkeypatch.setenv("ALERT_SUBSCRIBERS", "a@example.org\nbroken@example.org\nb@example.org | s. 8")
    run_monitor.send_to_subscribers([_case("1", ["s. 8"])])
    assert sent == ["a@example.org", "b@example.org"]
    out = capsys.readouterr()
    assert "emailed 2, failed 1" in out.out and "br***@example.org" in out.err and "broken@" not in out.err


def test_mask():
    assert run_monitor.mask("jane.doe@example.org") == "ja***@example.org"


def test_check_notices_records_and_reports_new(monkeypatch):
    from scc_notices import NOTICES_URL
    page_1 = '<tr><td data-sort="2024-06">June 2024</td><td><a href="24-06/">Amendments to the Rules</a></td></tr>'
    page_2 = ('<tr><td data-sort="2027-09">September 2027</td><td><a href="27-09/">Interventions</a></td></tr>' + page_1)

    class FakeFetcher:
        def __init__(self, page):
            self.page = page

        def get(self, url):
            assert url == NOTICES_URL
            return self.page

    for k in run_monitor.SMTP_REQUIRED:
        monkeypatch.delenv(k, raising=False)
    db = sqlite3.connect(":memory:")
    assert run_monitor.check_notices(db, FakeFetcher(page_1)) == []          # first run: nothing new
    new = run_monitor.check_notices(db, FakeFetcher(page_2))
    assert [n["title"] for n in new] == ["Interventions"]
    health = run_monitor.Health()
    run_monitor.check_notices(db, FakeFetcher("<html>layout changed</html>"), health)
    assert health.problems and "layout may have changed" in health.problems[0]


def test_capture_counsel_sheets():
    import requests
    from datetime import date as _date
    import scc_counsel_sheets
    from test_scc_counsel_sheets import SCHEDULE, SHEET

    class FakeFetcher:
        def get(self, url):
            if url == scc_counsel_sheets.SCHEDULE_URL:
                return SCHEDULE
            if url.endswith("/42141/"):
                return SHEET
            raise requests.HTTPError("404")          # 42501: sheet not posted yet

    db = sqlite3.connect(":memory:")
    assert run_monitor.capture_counsel_sheets(db, FakeFetcher(), today=_date(2026, 10, 1)) == 1
    assert [r["minutes"] for r in scc_counsel_sheets.load_rows(db)] == [60, 10, 5]


def test_capture_counsel_sheets_not_posted_page_is_not_a_failure():
    """The SCC answers an unposted counsel sheet with its "File not found" page, sometimes without
    a 404 status. That must not raise a health warning (it did on Dec 12 and 13, 2026)."""
    import json
    from datetime import date as _date
    import scc_counsel_sheets

    schedule = json.dumps({"scheduled_hearings": [
        {"case_no": "41976", "start_date": "2027-01-12", "case_name": {"en": "A v. B"}},
        {"case_no": "42170", "start_date": "2027-01-13", "case_name": {"en": "C v. D"}},
        {"case_no": "42332", "start_date": "2027-03-24", "case_name": {"en": "E v. F"}}]})
    not_found = ("<html><head><title>Supreme Court of Canada | 404</title></head><body>"
                 "<h1>Server Message File not found / Message du serveur - Fichier non trouvé</h1>"
                 "<h2>HTTP 404: File not found</h2></body></html>")
    asked = []

    class FakeFetcher:
        def get(self, url):
            asked.append(url)
            return schedule if url == scc_counsel_sheets.SCHEDULE_URL else not_found

    db = sqlite3.connect(":memory:")
    health = run_monitor.Health()
    assert run_monitor.capture_counsel_sheets(db, FakeFetcher(), health, today=_date(2026, 12, 13)) == 0
    assert health.problems == []
    assert not any("/42332/" in u for u in asked)   # March hearing: too early to ask


def test_capture_counsel_sheets_unreadable_sheet_still_warns():
    import json
    from datetime import date as _date
    import scc_counsel_sheets

    schedule = json.dumps({"scheduled_hearings": [
        {"case_no": "41976", "start_date": "2027-01-12", "case_name": {"en": "A v. B"}}]})
    changed = "<html><title>Counsel</title><body><div>Counsel | Parties | Time allowed</div></body></html>"

    class FakeFetcher:
        def get(self, url):
            return schedule if url == scc_counsel_sheets.SCHEDULE_URL else changed

    health = run_monitor.Health()
    run_monitor.capture_counsel_sheets(sqlite3.connect(":memory:"), FakeFetcher(), health,
                                       today=_date(2026, 12, 13))
    assert health.problems and "/41976/" in health.problems[0]
