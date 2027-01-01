"""Tests for brevo.py and the Brevo path in run_monitor (no network: a fake session stands in for Brevo)."""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

import brevo  # noqa: E402
import run_monitor  # noqa: E402


def _case(no, tags):
    return {"case_no": no, "title": f"Case {no}", "granted_on": "2026-12-01", "appeal_from": "Ontario",
            "charter_basis": "docket", "docket_url": f"https://www.scc-csc.ca/cases-dossiers/search-recherche/{no}/",
            "deadlines": [("intervention_motion", "2027-01-15")], "tags": tags}


LISTS = "all=2, s. 7=3; s.15=4\ns. 2=5"


def test_parse_list_map():
    assert brevo.parse_list_map(LISTS) == [([], 2), (["s. 7"], 3), (["s. 15"], 4), (["s. 2"], 5)]
    assert brevo.parse_list_map("Every = 9") == [([], 9)]
    assert brevo.parse_list_map(None) == [] and brevo.parse_list_map(" \n# comment\n") == []
    with pytest.raises(ValueError, match="s. 7=three"):
        brevo.parse_list_map("all=2, s. 7=three")
    with pytest.raises(ValueError):
        brevo.parse_list_map("s. 7")


def test_parse_list_map_ranges():
    (sections, lid), = brevo.parse_list_map("ss. 8-14=5")
    assert lid == 5 and sections[0] == "s. 8" and "s. 14" in sections and "s. 15" not in sections
    for raw in ("s. 8 - 14=5", "s. 8–14=5", "s. 8 to 14=5"):
        assert brevo.parse_list_map(raw) == [(sections, 5)]
    lists = brevo.parse_list_map("all=2, s. 2=3, s. 7=4, s. 8-14=5, s. 15=6, s. 16-22=7")
    assert brevo.recipients_for(["s. 11(b)"], lists) == (2, 5)
    assert brevo.recipients_for(["s. 8", "s. 24(2)"], lists) == (2, 5)
    assert brevo.recipients_for(["s. 1", "s. 2(a)", "s. 15"], lists) == (2, 3, 6)
    assert brevo.recipients_for(["s. 1"], lists) == (2,)               # "s. 1" is not "s. 11" or "s. 14"
    assert brevo.recipients_for(["s. 16–22"], lists) == (2, 7)         # a tag that is itself a range
    with pytest.raises(ValueError, match="lower to a higher"):
        brevo.parse_list_map("s. 14-8=5")


def test_has_section_lists():
    assert brevo.has_section_lists(brevo.parse_list_map(LISTS))
    assert not brevo.has_section_lists(brevo.parse_list_map("all=2"))


def test_recipients_and_grouping():
    lists = brevo.parse_list_map(LISTS)
    assert brevo.recipients_for(["s. 7 – arbitrariness", "s. 15"], lists) == (2, 3, 4)
    assert brevo.recipients_for(["s. 2(b)"], lists) == (2, 5)
    assert brevo.recipients_for([], lists) == (2,)                    # section not identified: "all" only
    assert brevo.recipients_for(["s. 7"], [(["s. 15"], 4)]) == ()     # no "all" list and no match
    a, b, c = _case("1", ["s. 7"]), _case("2", ["s. 8"]), _case("3", ["s. 7 – overbreadth"])
    groups = brevo.group_by_lists([a, b, c], lists)
    assert groups == [((2, 3), [a, c]), ((2,), [b])]
    assert brevo.group_by_lists([b], [(["s. 7"], 3)]) == []          # nobody wants it


def test_to_html_links_escapes_and_footer():
    body = "R. v. <Smith> {{ danger }} & co\n  https://www.scc-csc.ca/x/1/.\nnext line"
    out = brevo.to_html(body, choose_sections=True)
    assert '<a href="https://www.scc-csc.ca/x/1/">https://www.scc-csc.ca/x/1/</a>.' in out
    assert "&lt;Smith&gt;" in out and "&amp; co" in out
    assert "{{ danger }}" not in out and "&#123;&#123; danger &#125;&#125;" in out   # never Brevo template code
    assert '<a href="{{ unsubscribe }}">Unsubscribe</a>' in out                     # Brevo fills this in
    assert '<a href="{{ update_profile }}">Change your Charter sections</a>' in out  # and this
    assert "update_profile" not in brevo.to_html("x") and "{{ unsubscribe }}" in brevo.to_html("x")
    assert "white-space:pre-wrap" in out and "next line" in out


class FakeResponse:
    def __init__(self, status, data=None):
        self.status_code, self._data, self.text = status, data, str(data)

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeSession:
    def __init__(self, create=None, send=None):
        self.calls = []
        self.create = create or FakeResponse(201, {"id": 41})
        self.send = send or FakeResponse(204)

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        return self.send if url.endswith("/sendNow") else self.create


def test_send_campaign_creates_then_sends():
    s = FakeSession()
    cid = brevo.send_campaign(api_key="k-123", sender_email="alerts@example.org", name="n", subject="S",
                              html_body="<p>x</p>", list_ids=(2, 3), session=s)
    assert cid == 41
    (url1, payload, headers), (url2, _, _) = s.calls
    assert url1 == "https://api.brevo.com/v3/emailCampaigns" and url2.endswith("/emailCampaigns/41/sendNow")
    assert headers["api-key"] == "k-123"
    assert payload["recipients"] == {"listIds": [2, 3]} and payload["sender"]["email"] == "alerts@example.org"
    assert payload["subject"] == "S" and payload["htmlContent"] == "<p>x</p>"


def test_send_campaign_errors_never_show_the_key():
    s = FakeSession(create=FakeResponse(400, {"code": "invalid_parameter", "message": "sender is not valid"}))
    with pytest.raises(RuntimeError) as e:
        brevo.send_campaign(api_key="k-secret", sender_email="x@example.org", name="n", subject="S",
                            html_body="h", list_ids=[2], session=s)
    assert "sender is not valid" in str(e.value) and "k-secret" not in str(e.value)
    s = FakeSession(send=FakeResponse(402, {"message": "not enough credits"}))
    with pytest.raises(RuntimeError, match="campaign 41 but did not send it: 402"):
        brevo.send_campaign(api_key="k", sender_email="x@example.org", name="n", subject="S",
                            html_body="h", list_ids=[2], session=s)


def _brevo_env(monkeypatch, **extra):
    monkeypatch.setenv("BREVO_API_KEY", "k-123")
    monkeypatch.setenv("BREVO_LISTS", LISTS)
    monkeypatch.setenv("BREVO_SENDER", "alerts@example.org")
    monkeypatch.delenv("ALERT_SUBSCRIBERS", raising=False)
    for k, v in extra.items():
        monkeypatch.setenv(k, v)


def test_brevo_settings(monkeypatch, capsys):
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    assert run_monitor.brevo_settings() is None                      # not set up: old path
    _brevo_env(monkeypatch, ALERT_SUBSCRIBERS="old@example.org")
    cfg = run_monitor.brevo_settings()
    assert cfg["sender"] == "alerts@example.org" and cfg["lists"][0] == ([], 2)
    assert "delete that secret" in capsys.readouterr().err
    for broken in ("", "all=two"):
        monkeypatch.setenv("BREVO_LISTS", broken)
        health = run_monitor.Health()
        assert run_monitor.brevo_settings(health) is None and health.problems  # a health problem, not silence
    monkeypatch.setenv("BREVO_LISTS", LISTS)
    monkeypatch.delenv("BREVO_SENDER")
    monkeypatch.delenv("ALERT_FROM", raising=False)
    health = run_monitor.Health()
    assert run_monitor.brevo_settings(health) is None and "BREVO_SENDER" in health.problems[0]


def test_send_to_subscribers_uses_brevo_not_smtp(monkeypatch):
    _brevo_env(monkeypatch)
    sent = []
    monkeypatch.setattr(run_monitor, "smtp_send", lambda *a, **k: pytest.fail("no SMTP to subscribers"))
    monkeypatch.setattr(brevo, "send_campaign", lambda **kw: sent.append(kw) or 7)
    run_monitor.send_to_subscribers([_case("1", ["s. 7"]), _case("2", ["s. 8"])])
    assert [tuple(kw["list_ids"]) for kw in sent] == [(2, 3), (2,)]
    assert "Case 1" in sent[0]["html_body"] and "Case 2" not in sent[0]["html_body"]
    assert sent[0]["subject"] == "1 new Charter case granted leave to appeal at the SCC"
    assert "{{ unsubscribe }}" in sent[1]["html_body"]
    assert all("{{ update_profile }}" in kw["html_body"] for kw in sent)


def test_no_change_sections_link_while_everyone_gets_every_case(monkeypatch):
    _brevo_env(monkeypatch, BREVO_LISTS="all=2")
    sent = []
    monkeypatch.setattr(brevo, "send_campaign", lambda **kw: sent.append(kw) or 7)
    run_monitor.send_to_subscribers([_case("1", ["s. 7"]), _case("2", ["s. 8"])])
    assert [tuple(kw["list_ids"]) for kw in sent] == [(2,)]
    assert "update_profile" not in sent[0]["html_body"] and "{{ unsubscribe }}" in sent[0]["html_body"]


def test_brevo_failure_is_a_health_problem_and_others_still_go(monkeypatch):
    _brevo_env(monkeypatch)
    sent = []

    def fake(**kw):
        if tuple(kw["list_ids"]) == (2, 3):
            raise RuntimeError("Brevo refused the campaign: 401 unauthorized")
        sent.append(kw["list_ids"])
    monkeypatch.setattr(brevo, "send_campaign", fake)
    health = run_monitor.Health()
    run_monitor.send_to_subscribers([_case("1", ["s. 7"]), _case("2", ["s. 8"])], health)
    assert sent == [(2,)]
    assert len(health.problems) == 1 and "401 unauthorized" in health.problems[0]


def test_plan_brevo_factum_updates_groups_events():
    events = [
        {"case_no": "1", "title": "Case 1", "docket_url": "u1", "tags": ["s. 15"], "event": "factums_public",
         "info": {}, "deadlines": {}},
        {"case_no": "2", "title": "Case 2", "docket_url": "u2", "tags": ["s. 8"], "event": "factums_public",
         "info": {}, "deadlines": {}},
    ]
    plan = run_monitor.plan_brevo_factum_updates(events, brevo.parse_list_map(LISTS), date(2026, 12, 17))
    assert [p[0] for p in plan] == [(2, 4), (2,)]
    assert "Case 1" in plan[0][2] and "Case 2" not in plan[0][2]


def test_send_brevo_test_goes_to_one_list_only(monkeypatch, tmp_path):
    import sqlite3
    _brevo_env(monkeypatch)
    db = sqlite3.connect(":memory:")
    run_monitor.ensure_schema(db)
    with pytest.raises(SystemExit, match="No Charter case"):
        run_monitor.send_brevo_test(db, "7")
    monkeypatch.setattr(run_monitor, "get_charter_cases_for_alert",
                        lambda db, only_unalerted=True: [_case("9", ["s. 7"])])
    db.execute("INSERT INTO pending_cases (case_no, title, granted_on, is_charter) VALUES ('9', 'Case 9', '2026-12-01', 1)")
    sent = []
    monkeypatch.setattr(brevo, "send_campaign", lambda **kw: sent.append(kw) or 55)
    assert run_monitor.send_brevo_test(db, "7") == 55
    assert sent[0]["list_ids"] == (7,) and sent[0]["subject"].startswith("[TEST] ")
    assert "This is a test" in sent[0]["html_body"] and "Case 9" in sent[0]["html_body"]
    with pytest.raises(SystemExit, match="a number"):
        run_monitor.send_brevo_test(db, "all")
