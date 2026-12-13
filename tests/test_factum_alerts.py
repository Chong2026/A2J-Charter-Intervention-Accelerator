"""Factum alerts: an email when a party's factum is filed or the factums are made public."""
import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

import factum_alerts  # noqa: E402
import run_monitor  # noqa: E402

TODAY = date(2026, 12, 15)
APPELLANT = "Appellant's factum, (Book Form), Completed on: 2026-10-23, | His Majesty the King"
RESPONDENT = "Respondent's factum, (Book Form), Completed on: 2026-12-15, | Attorney General of Canada"


def make_db(cases):
    """cases: {case_no: {"tags", "events": [(date, text)], "deadlines": {kind: date}, "public", "hearing"}}"""
    db = sqlite3.connect(":memory:")
    run_monitor.ensure_schema(db)
    for no, c in cases.items():
        db.execute("INSERT INTO pending_cases (case_no, title, docket_url, is_charter, charter_tags, stage, "
                   "hearing_date, public_docs, last_tracked) VALUES (?,?,?,?,?,?,?,?,?)",
                   (no, f"Case {no}", f"https://scc/{no}/", 1, " | ".join(c.get("tags", [])),
                    c.get("stage", "motions_closed"), c.get("hearing"),
                    json.dumps({"factums": c.get("public", False)}), c.get("last_tracked")))
        db.executemany("INSERT INTO case_events (case_no, seq, date, text) VALUES (?,?,?,?)",
                       [(no, i, d, t) for i, (d, t) in enumerate(c.get("events", []))])
        db.executemany("INSERT INTO pending_deadlines (case_no, kind, due_date) VALUES (?,?,?)",
                       [(no, k, d) for k, d in c.get("deadlines", {}).items()])
    db.commit()
    return db


def add_event(db, case_no, d, text):
    seq = db.execute("SELECT COUNT(*) FROM case_events WHERE case_no=?", (case_no,)).fetchone()[0]
    db.execute("INSERT INTO case_events (case_no, seq, date, text) VALUES (?,?,?,?)", (case_no, seq, d, text))


def test_old_filings_are_recorded_without_an_email_and_new_ones_are_queued_once():
    db = make_db({"41818": {"tags": ["s. 11(c)"], "events": [("2026-10-19", APPELLANT)],
                            "deadlines": {"respondent_factum": "2026-12-14", "intervener_factum": "2027-01-25"}}})
    assert factum_alerts.detect(db, TODAY) == 0                # filed in October: too old to announce
    assert factum_alerts.pending(db, run_monitor.split_tags) == []

    add_event(db, "41818", "2026-12-14", RESPONDENT)
    assert factum_alerts.detect(db, TODAY) == 1
    assert factum_alerts.detect(db, TODAY) == 0                # same event is not queued twice
    events = factum_alerts.pending(db, run_monitor.split_tags)
    assert [(e["case_no"], e["event"]) for e in events] == [("41818", "respondent_factum")]

    factum_alerts.mark_emailed(db, events)
    assert factum_alerts.pending(db, run_monitor.split_tags) == []


def test_factums_made_public_before_the_hearing():
    db = make_db({"1": {"hearing": "2027-01-20"}, "2": {"hearing": "2026-11-01", "public": True}})
    db.execute("UPDATE pending_cases SET public_docs=? WHERE case_no='1'", (json.dumps({"factums": True}),))
    assert factum_alerts.detect(db, TODAY) == 1                # case 2 was already heard: recorded silently
    assert [(e["case_no"], e["event"]) for e in factum_alerts.pending(db, run_monitor.split_tags)] == \
        [("1", "factums_public")]


def test_email_wording():
    db = make_db({"41818": {"tags": ["s. 11(c)"], "events": [("2026-12-14", RESPONDENT)],
                            "deadlines": {"respondent_factum": "2026-12-14", "intervener_factum": "2027-01-25",
                                          "appellant_factum": "2026-10-19"}}})
    factum_alerts.detect(db, TODAY)
    subject, body = factum_alerts.format_factum_email(factum_alerts.pending(db, run_monitor.split_tags),
                                                      today=TODAY)
    assert subject == "Respondent's factum filed: Case 41818"
    assert ("--> Respondent's factum filed 2026-12-14 by Attorney General of Canada; complete 2026-12-15"
            in body)
    assert "Intervener factum due: 2027-01-25" in body
    assert "Respondent's factum due" not in body               # it was just filed
    assert "https://scc/41818/" in body


def test_incomplete_filing_is_said_plainly():
    text = "Appellant's factum, (Book Form), Incomplete, (Printed version due on 2026-12-20) | Crown"
    db = make_db({"9": {"events": [("2026-12-10", text)]}})
    factum_alerts.detect(db, TODAY)
    _, body = factum_alerts.format_factum_email(factum_alerts.pending(db, run_monitor.split_tags), today=TODAY)
    assert "2026-12-10 by Crown; marked incomplete by the Registry so far" in body


def test_subscribers_get_only_their_sections():
    db = make_db({"1": {"tags": ["s. 7 – arbitrariness"], "events": [("2026-12-10", APPELLANT)]},
                  "2": {"tags": ["s. 15"], "events": [("2026-12-11", RESPONDENT)]}})
    factum_alerts.detect(db, TODAY)
    events = factum_alerts.pending(db, run_monitor.split_tags)
    subs = [{"email": "a@x.org", "sections": ["s. 7"]}, {"email": "b@x.org", "sections": []},
            {"email": "c@x.org", "sections": ["s. 2"]}]
    maintainer, to_subs = factum_alerts.plan_emails(events, subs, [], "extra", TODAY)
    assert maintainer[0] == "2 factum updates on 2 Charter appeals at the SCC"
    by = {to: (s, b) for to, s, b in to_subs}
    assert set(by) == {"a@x.org", "b@x.org"}                    # c@ follows s. 2: nothing for them
    assert by["a@x.org"][0].startswith("[s. 7] Appellant's factum filed")
    assert "Case 2" not in by["a@x.org"][1]
    assert "reply to this message" in by["a@x.org"][1]
    assert "Case 1" in by["b@x.org"][1] and "Case 2" in by["b@x.org"][1]

    maintainer, _ = factum_alerts.plan_emails(events, [], ["s. 15"], "only", TODAY)
    assert "Case 2" in maintainer[1] and "Case 1" not in maintainer[1]
    maintainer, _ = factum_alerts.plan_emails(events, [], ["s. 3"], "only", TODAY)
    assert maintainer is None


def test_watch_closely():
    db = make_db({
        "due_soon": {"deadlines": {"respondent_factum": "2026-12-14"}},
        "filed": {"deadlines": {"appellant_factum": "2026-12-14"}, "events": [("2026-12-14", APPELLANT)]},
        "far": {"deadlines": {"respondent_factum": "2027-03-01"}},
        "hearing_near": {"hearing": "2027-01-10"},
        "hearing_near_public": {"hearing": "2027-01-10", "public": True},
        "decided": {"deadlines": {"respondent_factum": "2026-12-14"}, "stage": "decided"},
    })
    assert sorted(factum_alerts.watch_closely(db, TODAY)) == ["due_soon", "hearing_near"]


def test_track_reads_watched_cases_daily(monkeypatch):
    yesterday = datetime(2026, 12, 14, 12).isoformat()
    db = make_db({"watched": {"deadlines": {"respondent_factum": "2026-12-14"}, "last_tracked": yesterday},
                  "quiet": {"deadlines": {"respondent_factum": "2027-03-01"}, "last_tracked": yesterday}})
    db.execute("UPDATE pending_cases SET tracked_version=?", (run_monitor.TRACK_VERSION,))
    read = []
    monkeypatch.setattr(run_monitor, "fetch_docket", lambda f, no: read.append(no) or {
        "proceedings": [{"date": "2026-12-14", "text": RESPONDENT}], "parties": [], "deadlines": [],
        "keywords": "", "summary": "", "is_charter": 1, "charter_basis": "", "public_docs": {}})
    monkeypatch.setattr(run_monitor, "save_docket", lambda db, no, d: db.execute(
        "UPDATE pending_cases SET last_tracked=? WHERE case_no=?", (datetime.now().isoformat(), no)))
    assert run_monitor.track_charter_cases(db, None, today=TODAY) == 1
    assert read == ["watched"]


def test_maybe_send_factum_alerts(monkeypatch):
    db = make_db({"1": {"tags": ["s. 8"], "events": [("2026-12-14", RESPONDENT)]}})
    for k in run_monitor.SMTP_REQUIRED + ["ALERT_SECTIONS", "ALERT_SECTIONS_MODE"]:
        monkeypatch.delenv(k, raising=False)
    run_monitor.maybe_send_factum_alerts(db, TODAY)            # email not configured: stays queued
    assert len(factum_alerts.pending(db, run_monitor.split_tags)) == 1

    for k, v in {"ALERT_SMTP_HOST": "h", "ALERT_SMTP_PORT": "465", "ALERT_SMTP_USER": "u@x.org",
                 "ALERT_SMTP_PASS": "p", "ALERT_TO": "me@x.org"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("ALERT_SUBSCRIBERS", "s8@x.org | s. 8\ns15@x.org | s. 15")

    def failing(**kw):
        raise OSError("smtp down")
    monkeypatch.setattr(run_monitor, "send_email", failing)
    run_monitor.maybe_send_factum_alerts(db, TODAY)            # failure: stays queued for the next run
    assert len(factum_alerts.pending(db, run_monitor.split_tags)) == 1

    outbox = []
    monkeypatch.setattr(run_monitor, "send_email", lambda **kw: outbox.append(kw))
    run_monitor.maybe_send_factum_alerts(db, TODAY)
    assert [m["to_addr"] for m in outbox] == ["me@x.org", "s8@x.org"]
    assert factum_alerts.pending(db, run_monitor.split_tags) == []
    outbox.clear()
    run_monitor.maybe_send_factum_alerts(db, TODAY)            # nothing sent twice
    assert outbox == []
