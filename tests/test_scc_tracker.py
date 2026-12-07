"""Tests for scc_tracker, using wording copied from real SCC dockets 40990 (R. v. Wilson) and 41818 (Sutherland)."""
import sqlite3
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

import run_monitor  # noqa: E402
from scc_tracker import parse_counsel, parse_parties, parse_proceedings, summarise  # noqa: E402

HEAD = ["Supreme Court of Canada | 40990", "Docket", "Parties", "Counsel", "Summary", "Filed documents", "Webcasts",
        "Docket", "List of proceedings", "Date", "Proceeding", "Filed By", "(if applicable)"]
PARTIES = ["Parties", "Main parties", "Name", "Role", "Status",
           "His Majesty the King", "Appellant", "Active",
           "Wilson, Paul Eric", "Respondent", "Active",
           "Other parties", "Name", "Role", "Status",
           "Canadian Civil Liberties Association", "Intervener", "Active",
           "Pivot Legal Society", "Intervener", "Active",
           "Empowerment Council", "Intervener", "Denied",
           "Counsel", "Party: His Majesty the King"]

WILSON = HEAD + [
    "2025-10-24", "Judgment on the appeal rendered, CJ Ka Côt Row Mar Kas Ja Ob Mor",
    "2025-01-14", "Hearing of the appeal, 2025-01-14, CJ Ka Côt Row Mar Kas Ja Ob Mor", "Decision reserved",
    "2024-11-06", "Appeal hearing scheduled, 2025-01-14", "Decision reserved",
    "2024-08-26", "Intervener's factum, (Book Form), Completed on: 2024-08-27,", "Canadian Civil Liberties Association",
    "2024-07-15", "Order on motion for leave to intervene, By JUSTICE CÔTÉ",
    "2024-06-12", "Motion for leave to intervene, (Book Form), Completed on: 2024-06-14,", "Pivot Legal Society",
    "2024-02-22", "Judgment of the Court on the application for leave to appeal",
] + PARTIES

SUTHERLAND = HEAD + [
    "2026-11-24", "Notice of name", "Osgoode Investor Protection Clinic",
    "2026-11-16", "Motion for leave to intervene, (Book Form)", "Criminal Lawyers' Association (Ontario)",
    "2026-07-20", "Correspondence (sent by the Court) to, all parties;",
    "2026-07-09", "Judgment on leave sent to the parties",
    "Parties", "Main parties", "Name", "Role", "Status",
    "Estate of Craig Sutherland", "Appellant", "Active",
    "Murphy, Colin Patrick", "Respondent", "Active",
    "Other parties", "Name", "Role", "Status",
    "Attorney General of Ontario", "Intervener", "Pending",
    "Criminal Lawyers' Association (Ontario)", "Intervener", "Pending",
    "Osgoode Investor Protection Clinic", "Intervener", "Pending",
    "Counsel",
]
SUTH_DEADLINES = [{"kind": "intervention_motion", "due_date": "2026-11-16"},
                  {"kind": "intervener_factum", "due_date": "2027-01-25"}]


def test_proceedings_oldest_first_with_filer():
    p = parse_proceedings(WILSON)
    assert p[0] == {"date": "2024-02-22", "text": "Judgment of the Court on the application for leave to appeal"}
    assert p[-1]["text"].startswith("Judgment on the appeal rendered")
    assert {"date": "2024-06-12",
            "text": "Motion for leave to intervene, (Book Form), Completed on: 2024-06-14, | Pivot Legal Society"} in p
    assert len(p) == 7                                    # parties/counsel lines are not swallowed


def test_parties():
    parties = parse_parties(WILSON)
    assert {"name": "Wilson, Paul Eric", "role": "Respondent", "status": "Active"} in parties
    assert [x["name"] for x in parties if x["role"] == "Intervener"] == [
        "Canadian Civil Liberties Association", "Pivot Legal Society", "Empowerment Council"]


def test_summary_decided_case():
    s = summarise(parse_proceedings(WILSON), parse_parties(WILSON), [], "2026-11-30")
    assert s["stage"] == "decided" and s["judgment_date"] == "2025-10-24" and s["hearing_date"] == "2025-01-14"
    assert s["interveners_active"] == ["Canadian Civil Liberties Association", "Pivot Legal Society"]
    assert s["interveners_other"] == ["Empowerment Council (denied)"]


def test_summary_stages_over_time():
    pro, par = parse_proceedings(WILSON), parse_parties(WILSON)
    before_hearing = [e for e in pro if e["date"] <= "2024-11-06"]
    assert summarise(before_hearing, par, [], "2024-12-01")["stage"] == "hearing_scheduled"
    heard = [e for e in pro if e["date"] <= "2025-01-14"]
    assert summarise(heard, par, [], "2025-02-01")["stage"] == "heard"
    only_order = [e for e in pro if e["date"] <= "2024-07-15"]
    assert summarise(only_order, par, [], "2024-08-01")["stage"] == "interveners_decided"


def test_summary_sutherland_now():
    s = summarise(parse_proceedings(SUTHERLAND), parse_parties(SUTHERLAND), SUTH_DEADLINES, "2026-11-30")
    assert s["stage"] == "motions_closed" and s["hearing_date"] is None
    assert s["interveners_pending"] == ["Attorney General of Ontario", "Criminal Lawyers' Association (Ontario)",
                                        "Osgoode Investor Protection Clinic"]
    assert summarise(parse_proceedings(SUTHERLAND), [], SUTH_DEADLINES, "2026-10-01")["stage"] == "motions_open"


def test_page_without_proceedings():
    assert parse_proceedings(["Docket", "Summary"]) == [] and parse_parties([]) == []


class _Fetcher:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url):
        self.calls.append(url)
        no = url.rstrip("/").split("/")[-1]
        return "<html><body>" + "".join(f"<p>{ln}</p>" for ln in self.pages[no]) + "</body></html>"


def test_track_charter_cases_stores_events_and_skips_recent(tmp_path):
    db = sqlite3.connect(tmp_path / "m.sqlite")
    run_monitor.ensure_schema(db)
    db.execute("INSERT INTO pending_cases (case_no, is_charter, granted_on) VALUES ('41818', 1, '2026-07-09')")
    db.execute("INSERT INTO pending_cases (case_no, is_charter, granted_on) VALUES ('99999', 0, '2026-07-09')")
    db.commit()
    f = _Fetcher({"41818": SUTHERLAND})
    health = run_monitor.Health()
    assert run_monitor.track_charter_cases(db, f, health, date(2026, 11, 30)) == 1   # non-Charter case skipped
    assert db.execute("SELECT COUNT(*) FROM case_events WHERE case_no='41818'").fetchone() == (4,)
    assert db.execute("SELECT COUNT(*) FROM case_parties WHERE role='Intervener'").fetchone() == (3,)
    assert db.execute("SELECT stage FROM pending_cases WHERE case_no='41818'").fetchone()[0] in (
        "leave_granted", "motions_open", "motions_closed")
    assert run_monitor.track_charter_cases(db, f, health, date(2026, 11, 30)) == 0   # tracked today: not again
    assert health.problems == []


def test_track_warns_when_docket_unreadable(tmp_path):
    db = sqlite3.connect(tmp_path / "m.sqlite")
    run_monitor.ensure_schema(db)
    db.execute("INSERT INTO pending_cases (case_no, is_charter) VALUES ('1', 1)")
    health = run_monitor.Health()
    run_monitor.track_charter_cases(db, _Fetcher({"1": ["Docket", "Summary"]}), health, date(2026, 11, 30))
    assert any("could not read the docket's list of proceedings" in p for p in health.problems)


# Counsel section of docket 42224 as displayed (phone/fax/e-mail values shortened)
COUNSEL_42224 = ["Counsel", "Party: His Majesty the King in right of Alberta", "Counsel", "Name", "Stéphane Sérafin",
    "Contact information", "Alberta Justice", "10th Floor 102A Tower", "10025 102A Avenue", "Edmonton, Alberta",
    "T5J 2Z2", "Telephone: (587) 000-0000", "FAX: (780) 000-0000", "Email: x@example.ca",
    "Agent", "Name", "Léa Desjardins", "Contact information", "Gowling WLG (Canada) LLP", "160 Elgin Street",
    "Suite 2600", "Ottawa, Ontario", "K1P 1C3", "Telephone: (613) 000-0000",
    "Party: Wirring, Prabjot Singh", "Counsel", "Name", "Avnish Nanda", "Contact information", "Nanda & Company",
    "10007 - 80 Avenue N.W.", "Edmonton, Alberta", "T6E 1T4",
    "Party: Attorney General of Quebec", "Counsel", "Names", "Fiona Émond", "Frédéric Perreault",
    "Contact information", "Ministère de la Justice du Québec", "Direction du droit constitutionnel et autochtone",
    "1200, route de l'Église, 4e étage", "Québec, Quebec", "G1V 4M1",
    "Agent", "Name", "Pierre Landry", "Contact information", "Noël et Associés, s.e.n.c.r.l.", "225, montée Paiment",
    "2e étage", "Gatineau, Quebec", "J8P 6M7",
    "Summary", "Keywords"]


def test_parse_counsel():
    c = parse_counsel(COUNSEL_42224)
    assert c[0] == {"party": "His Majesty the King in right of Alberta", "role": "Counsel",
                    "names": ["Stéphane Sérafin"], "firm": "Alberta Justice", "city": "Edmonton"}
    assert c[1] == {"party": "His Majesty the King in right of Alberta", "role": "Agent",
                    "names": ["Léa Desjardins"], "firm": "Gowling WLG (Canada) LLP", "city": "Ottawa"}
    assert c[3]["names"] == ["Fiona Émond", "Frédéric Perreault"] and c[3]["city"] == "Québec"
    assert c[4] == {"party": "Attorney General of Quebec", "role": "Agent", "names": ["Pierre Landry"],
                    "firm": "Noël et Associés, s.e.n.c.r.l.", "city": "Gatineau"}
    assert len(c) == 5
    assert not any("Telephone" in str(x) or "@" in str(x) for x in c)   # contact details are not kept
    assert parse_counsel(["Docket", "Summary"]) == []


def test_party_names_lose_trailing_commas():
    lines = ["Main parties", "Osgoode Investor Protection Clinic,", "Intervener", "Pending", "Counsel"]
    assert parse_parties(lines)[0]["name"] == "Osgoode Investor Protection Clinic"


def test_leave_stage_intervention_decision_does_not_count():
    pro = [{"date": "2026-10-22", "text": "Judgment of the Court on the application for leave to appeal, ..."},
           {"date": "2026-10-22", "text": "Decision on motion for leave to intervene, See decision on application"}]
    s = summarise(pro, [], [{"kind": "intervention_motion", "due_date": "2027-03-01"}], "2026-12-01")
    assert s["stage"] == "motions_open"
    later = pro + [{"date": "2027-03-20", "text": "Order on motion for leave to intervene, By JUSTICE X"}]
    assert summarise(later, [], [{"kind": "intervention_motion", "due_date": "2027-03-01"}], "2027-03-25")["stage"] \
        == "interveners_decided"


def test_old_tracking_is_reread_once_for_counsel(tmp_path):
    db = sqlite3.connect(tmp_path / "m.sqlite")
    run_monitor.ensure_schema(db)
    db.execute("INSERT INTO pending_cases (case_no, is_charter, last_tracked, tracked_version) "
               "VALUES ('41818', 1, '2026-12-01T09:00:00', 1)")     # tracked today, but before counsel existed
    db.commit()
    f = _Fetcher({"41818": SUTHERLAND + COUNSEL_42224[1:]})
    assert run_monitor.track_charter_cases(db, f, run_monitor.Health(), date(2026, 12, 1)) == 1
    assert db.execute("SELECT COUNT(*) FROM case_counsel WHERE case_no='41818'").fetchone() == (5,)
    assert run_monitor.track_charter_cases(db, f, run_monitor.Health(), date(2026, 12, 1)) == 0


def test_parse_filings():
    from scc_tracker import parse_filings
    pro = [
        {"date": "2026-10-13", "text": "Appellant's record, (Book Form), (2 volumes) | Neil Alan Lymer"},
        {"date": "2026-10-13", "text": "Appellant's factum, (Book Form), Amended version required (Rec'd 2026-11-02), "
                                       "Completed on: 2026-11-17, (Printed version filed on 2026-10-21) | Neil Alan Lymer"},
        {"date": "2026-11-03", "text": "Appellant's factum, (Book Form), Incomplete, (Printed version due on 2026-11-10) "
                                       "| His Majesty the King in right of Alberta"},
        {"date": "2024-08-26", "text": "Intervener's factum, (Book Form), Completed on: 2024-08-27, | Canadian Civil Liberties Association"},
        {"date": "2024-04-17", "text": "Intervener's memorandum of argument on application for leave, (Book Form) | X"},
    ]
    f = parse_filings(pro)
    assert [x["kind"] for x in f] == ["appellant_factum", "appellant_factum", "intervener_factum"]
    assert f[0] == {"kind": "appellant_factum", "label": "Appellant's factum", "filed": "2026-10-13",
                    "by": "Neil Alan Lymer", "complete": "2026-11-17", "incomplete": False}
    assert f[1]["incomplete"] and not f[1]["complete"]
    assert f[2]["by"] == "Canadian Civil Liberties Association" and f[2]["complete"] == "2024-08-27"


def test_parse_public_documents():
    from scc_tracker import parse_public_documents
    page = ["Filed documents", "Memorandums of argument on application for leave to appeal",
            "Memorandums of argument ... will be posted here 30 days after leave", "Downloadable PDFs", "Not available",
            "Related links", "Accessibility", "Restrictions",
            "Factums on appeal", "The factums ... will be posted here at least 2 weeks before the hearing",
            "Downloadable PDFs", "Appellant's factum", "Respondent's factum", "Related links", "Accessibility",
            "Condensed books", "Downloadable PDFs", "Not available.", "Webcasts", "Not available"]
    assert parse_public_documents(page) == {"memorandums": False, "factums": True, "condensed_books": False}
    assert parse_public_documents(["Docket"]) == {"memorandums": None, "factums": None, "condensed_books": None}
