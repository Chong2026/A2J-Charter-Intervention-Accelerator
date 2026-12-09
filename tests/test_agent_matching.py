import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

import agent_matching as am  # noqa: E402
from alerts import format_alert_email  # noqa: E402

CASES = [  # docket, citation, year, layer, docket sections, cited sections
    ("1", "2024 SCC 1", "2024", "charter", "s. 2(a), s. 1", "s. 15"),
    ("2", "2022 SCC 2", "2022", "charter", "s. 8", "s. 24(2)"),
    ("3", "2014 SCC 3", "2014", "charter", "s. 2(a)", ""),
    ("4", "2023 SCC 4", "2023", "constitutional", "", ""),
    ("5", "2021 SCC 5", "2021", "charter", "s. 15", ""),
]
INTERVENERS = [  # docket, filing_id, intervener, government
    ("1", "1-01", "Canadian Civil Liberties Association", "0"),
    ("1", "1-02", "Attorney General of Ontario", "1"),
    ("2", "2-01", "Criminal Lawyers' Association (Ontario)", "0"),
    ("3", "3-01", "Evangelical Fellowship of Canada", "0"),
    ("4", "4-01", "Assembly of First Nations", "0"),
    ("5", "5-01", "Women's Legal Education and Action Fund", "0"),
]
COUNSEL = [  # docket, filing_id, role, lawyer, firm, city
    ("1", "1-01", "Agent", "Marie-France Major", "Supreme Advocacy LLP", "Ottawa"),
    ("1", "1-01", "Counsel", "Jane Counsel", "Big Firm LLP", "Toronto"),
    ("1", "1-02", "Agent", "Government Agent", "Gov Agents LLP", "Ottawa"),        # AG: not counted
    ("2", "2-01", "Agent", "Marie-France Major", "Supreme Advocacy LLP", "Ottawa"),
    ("3", "3-01", "Agent", "Old Agent", "Retired LLP", "Ottawa"),                   # last acted 2014
    ("4", "4-01", "Agent", "Outside Layer", "Other LLP", "Ottawa"),                 # not a Charter case
    ("5", "5-01", "Agent", "Second Partner", "Supreme Advocacy LLP", "Ottawa"),     # same firm as Major
    ("5", "5-01", "Agent", "Nadia Effendi", "Borden Ladner Gervais LLP", "Ottawa"),
]


def _write(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def make_clean(tmp_path):
    _write(tmp_path / "cases.csv",
           ["docket", "citation", "case_name", "year", "layer", "charter_sections_docket", "charter_sections_cited"],
           [(d, c, f"Case {d}", y, l, s1, s2) for d, c, y, l, s1, s2 in CASES])
    _write(tmp_path / "interveners.csv", ["docket", "filing_id", "intervener", "government"], INTERVENERS)
    _write(tmp_path / "counsel.csv", ["docket", "filing_id", "role", "lawyer", "firm", "city"], COUNSEL)
    return am.load_agents(tmp_path)


def test_section_grouping():
    assert am.case_sections("s. 7 – overbreadth, s. 11(b)", "s. 2, s. 2(b)") == ["s. 2(b)", "s. 7", "s. 11"]
    assert am.related_sections(["s. 2(a)"]) == {"s. 2(a)", "s. 2"}


def test_load_agents_only_counts_non_government_charter_cases(tmp_path):
    agents = make_clean(tmp_path)
    names = {a["name"] for a in agents.values()}
    assert names == {"Marie-France Major", "Old Agent", "Second Partner", "Nadia Effendi"}
    major = agents[am.lawyer_key("Marie-France Major")]
    assert len(major["cases"]) == 2 and major["last_year"] == 2024 and major["firm"] == "Supreme Advocacy LLP"


def test_suggest_agents_matches_sections_one_per_firm(tmp_path):
    agents = make_clean(tmp_path)
    sug = am.suggest_agents(agents, ["s. 1", "s. 2(a)", "s. 15"])
    names = [s["name"] for s in sug]
    assert names == ["Marie-France Major", "Nadia Effendi"]       # Old Agent inactive; Second Partner same firm
    assert sug[0]["sections"] == ["s. 2(a)", "s. 15"] and sug[0]["interveners"] == ["Canadian Civil Liberties Association"]
    assert am.suggest_agents(agents, ["s. 1"]) == []               # s. 1 alone is not matched
    assert am.suggest_agents(agents, []) == []
    assert am.suggest_agents(None, ["s. 8"]) == []
    assert [s["name"] for s in am.suggest_agents(agents, ["s. 2(a)"], active_since=2010)] == \
        ["Marie-France Major", "Old Agent"]


def test_missing_dataset_returns_none(tmp_path):
    assert am.load_agents(tmp_path) is None


def test_directory(tmp_path):
    rows = am.directory(make_clean(tmp_path))
    assert rows[0]["name"] == "Marie-France Major" and rows[0]["cases"] == 2
    assert "s. 1" not in rows[0]["section_counts"]


def test_alert_email_lists_agents(tmp_path):
    agents = make_clean(tmp_path)
    case = {"case_no": "42224", "title": "A v. B", "granted_on": "2026-07-09", "appeal_from": "Alberta",
            "docket_url": "https://example.org", "deadlines": [("intervention_motion", "2026-12-01")],
            "tags": ["s. 2(a)"], "agents": am.suggest_agents(agents, ["s. 2(a)"])}
    body = format_alert_email([case])[1]
    assert "Ottawa agents who have acted for non-government interveners" in body
    assert "Marie-France Major (Supreme Advocacy LLP, Ottawa) - 1 case on s. 2(a), last 2024" in body
    case.pop("agents")
    assert "Ottawa agents" not in format_alert_email([case])[1]
