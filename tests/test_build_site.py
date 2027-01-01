"""Tests for the public site builder."""
import json
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

import build_site  # noqa: E402
import run_monitor  # noqa: E402

TODAY = date(2026, 10, 12)
NOW = datetime(2026, 10, 12, 14, 0, tzinfo=timezone.utc)


def make_db(path):
    db = sqlite3.connect(path)
    run_monitor.ensure_schema(db)
    rows = [  # case_no, title, granted_on, is_charter, tags, keywords
        ("42224", "His Majesty the King in right of Alberta v. Prabjot Singh Wirring - 2026-08-06", "2026-08-06", 1,
         "s. 1 | s. 2(a) | s. 15"),
        ("40001", "Old v. Closed - 2026-03-01", "2026-03-01", 1, "s. 8"),
        ("40002", "New v. Pending - 2026-10-08", "2026-10-08", 1, ""),
        ("40003", "Contract v. Dispute - 2026-09-01", "2026-09-01", 0, ""),
        ("40004", "Ancient v. Case - 2024-01-01", "2024-01-01", 1, "s. 7"),
        ("41818", "Estate of Craig Sutherland v. Murphy - 2026-07-09", "2026-07-09", 1, "s. 11(c)"),
    ]
    for no, title, granted, charter, tags in rows:
        db.execute("INSERT INTO pending_cases (case_no, title, docket_url, granted_on, appeal_from, is_charter, "
                   "charter_tags) VALUES (?,?,?,?,?,?,?)",
                   (no, title, f"https://www.scc-csc.ca/cases-dossiers/search-recherche/{no}/", granted,
                    "Alberta", charter, tags))
    deadlines = [("42224", "intervention_motion", "2026-12-01"), ("42224", "intervener_factum", "2027-02-15"),
                 ("40001", "intervention_motion", "2026-07-01"), ("40003", "intervention_motion", "2026-12-01"),
                 ("40004", "intervention_motion", "2024-05-01"),
                 # Sutherland: motion deadline passed, later steps still ahead
                 ("41818", "intervention_motion", "2026-11-16"), ("41818", "response_to_intervention_motions", "2026-11-26"),
                 ("41818", "reply_on_intervention_motions", "2026-12-03"), ("41818", "intervener_factum", "2027-01-25")]
    db.executemany("INSERT INTO pending_deadlines (case_no, kind, due_date) VALUES (?,?,?)", deadlines)
    db.commit()


def test_build_site(tmp_path):
    make_db(tmp_path / "m.sqlite")
    counts = build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "site"), TODAY, NOW)
    assert counts == {"open": 2, "pending": 1, "in_progress": 0, "closed": 1}   # 40003 not Charter; 40004 too old

    page = (tmp_path / "site" / "monitor.html").read_text(encoding="utf-8")
    assert "His Majesty the King in right of Alberta v. Prabjot Singh Wirring</a>" in page   # date suffix removed
    assert "December 1, 2026" in page and "in 50 days" in page
    assert 'data-sections="s1 s15 s2"' in page and 'data-filter="s15"' in page
    assert "Not yet set" in page and "Recently closed" in page
    assert "Contract v. Dispute" not in page and "Ancient v. Case" not in page
    assert "Law Foundation of Ontario" in page

    data = json.loads((tmp_path / "site" / "cases.json").read_text(encoding="utf-8"))
    assert [c["case_no"] for c in data["open"]] == ["41818", "42224"]
    assert data["open"][1]["charter_issues"] == ["s. 1", "s. 2(a)", "s. 15"]

    ics = (tmp_path / "site" / "calendar.ics").read_bytes().decode("utf-8")
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 4                                       # motion + intervener factum, two cases
    assert "DTSTART;VALUE=DATE:20261201" in ics and "DTEND;VALUE=DATE:20261202" in ics
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))   # RFC 5545 line length


def test_case_moves_to_in_progress_after_motion_deadline(tmp_path):
    make_db(tmp_path / "m.sqlite")
    nov30 = date(2026, 11, 30)
    counts = build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "site"), nov30,
                                   datetime(2026, 11, 30, 14, 0, tzinfo=timezone.utc))
    assert counts["in_progress"] == 1 and counts["open"] == 1          # Sutherland in progress; Wirring still open
    page = (tmp_path / "site" / "monitor.html").read_text(encoding="utf-8")
    assert "In progress" in page
    assert "Next: Replies on intervention motions due" in page and "December 3, 2026" in page and "in 3 days" in page
    assert "Motions for leave to intervene closed November 16, 2026" in page
    assert 'data-due="2026-12-03"' in page                              # recomputed in the browser
    assert '<tr class="past"><td>November 16, 2026' in page
    ics = (tmp_path / "site" / "calendar.ics").read_text(encoding="utf-8")
    assert "scc-41818-intervener_factum" in ics                         # still on the calendar
    data = json.loads((tmp_path / "site" / "cases.json").read_text(encoding="utf-8"))
    assert [c["case_no"] for c in data["in_progress"]] == ["41818"]


def test_html_is_escaped(tmp_path):
    db = sqlite3.connect(tmp_path / "m.sqlite")
    run_monitor.ensure_schema(db)
    db.execute("INSERT INTO pending_cases (case_no, title, granted_on, is_charter, charter_tags) "
               "VALUES ('1', '<script>alert(1)</script> v. R', '2026-10-01', 1, '')")
    db.commit()
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "site"), TODAY, NOW)
    page = (tmp_path / "site" / "monitor.html").read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page


def test_empty_database(tmp_path):
    sqlite3.connect(tmp_path / "m.sqlite").close()
    db = sqlite3.connect(tmp_path / "m.sqlite"); run_monitor.ensure_schema(db); db.close()
    counts = build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "site"), TODAY, NOW)
    assert counts == {"open": 0, "pending": 0, "in_progress": 0, "closed": 0}
    assert "No Charter appeal is currently open" in (tmp_path / "site" / "monitor.html").read_text(encoding="utf-8")


def test_tracker_page_and_progress(tmp_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from test_scc_tracker import SUTH_DEADLINES, SUTHERLAND  # noqa: E402
    from scc_tracker import parse_parties, parse_proceedings

    make_db(tmp_path / "m.sqlite")
    db = sqlite3.connect(tmp_path / "m.sqlite")
    run_monitor.save_tracking(db, "41818", {"proceedings": parse_proceedings(SUTHERLAND),
                                            "parties": parse_parties(SUTHERLAND),
                                            "deadlines": SUTH_DEADLINES}, today=date(2026, 11, 30))
    db.commit()
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "site"), date(2026, 11, 30),
                          datetime(2026, 11, 30, 14, 0, tzinfo=timezone.utc))
    page = (tmp_path / "site" / "monitor.html").read_text(encoding="utf-8")
    assert "Intervention motions closed" in page
    assert "Interveners and counsel — 3 pending: Attorney General of Ontario; Criminal Lawyers&#x27; Association (Ontario)" in page
    assert 'href="https://www.scc-csc.ca/cases-dossiers/search-recherche/41818/" title="Open the SCC docket">SCC No. 41818' in page
    assert "Hearing date not set yet" in page and "hearings-audiences/scheduled-prevues" in page
    assert 'href="tracker.html"' in page
    tracker = (tmp_path / "site" / "tracker.html").read_text(encoding="utf-8")
    assert "Estate of Craig Sutherland v. Murphy" in tracker and "Docket history (4 entries)" in tracker
    assert "Not tracked yet" in tracker                                  # cases whose docket was not re-read
    assert (tmp_path / "site" / "style.css").exists()
    data = json.loads((tmp_path / "site" / "cases.json").read_text(encoding="utf-8"))
    suth = next(c for c in data["all_charter_appeals"] if c["case_no"] == "41818")
    assert suth["stage"] == "motions_closed" and len(suth["interveners"]) == 3


def test_canlii_url():
    assert build_site.canlii_url("2025 ABCA 423") == \
        "https://www.canlii.org/en/ab/abca/doc/2025/2025abca423/2025abca423.html"
    assert build_site.canlii_url("2025 ONCA 227") == \
        "https://www.canlii.org/en/on/onca/doc/2025/2025onca227/2025onca227.html"
    assert build_site.canlii_url("2026 QCCA 605").startswith("https://www.canlii.org/fr/qc/qcca/doc/2026/")
    assert build_site.canlii_url("2025 XYZ 1") is None and build_site.canlii_url(None) is None


def test_materials_block():
    c = {"stage": "motions_closed", "docket_url": "https://d/42227/",
         "deadlines": [{"kind": "respondent_factum", "date": "2026-12-14", "label": "x"},
                       {"kind": "intervener_factum", "date": "2027-01-25", "label": "y"}],
         "filings": [{"kind": "appellant_factum", "label": "Appellant's factum", "filed": "2026-10-13",
                      "by": "Neil Alan Lymer", "complete": "2026-11-17", "incomplete": False}],
         "interveners": [{"name": "AGO", "status": "Pending"}],
         "public_docs": {"memorandums": False, "factums": False, "condensed_books": False}}
    html = build_site._materials_block(c, date(2026, 12, 2))
    assert "filed October 13, 2026 (complete November 17, 2026)" in html
    assert "Respondent&#x27;s factum</td><td>not filed yet · due December 14, 2026" in html
    assert "0 filed · due January 25, 2027" in html
    assert "factums <strong>not posted yet</strong>" in html and "request-demande" in html
    c["public_docs"]["factums"] = True
    assert "factums <strong>posted</strong>" in build_site._materials_block(c, date(2026, 12, 2))
    assert build_site._materials_block({"stage": None}, date(2026, 12, 2)) == ""


def test_copy_visualizations(tmp_path):
    viz = tmp_path / "viz"
    viz.mkdir()
    for name in build_site.VIZ_FILES.values():
        (viz / name).write_bytes(b"x")
    out = tmp_path / "site"
    out.mkdir()
    assert build_site.copy_visualizations(out, viz) == 4
    assert (out / "network.html").exists() and (out / "charts" / "heatmap.png").exists()
    page = (out / "analysis.html").read_text(encoding="utf-8")
    assert 'href="network.html"' in page and 'src="charts/dashboard-counsel.png"' in page


def test_copy_visualizations_skipped_without_map(tmp_path):
    (tmp_path / "viz").mkdir()
    (tmp_path / "site").mkdir()
    assert build_site.copy_visualizations(tmp_path / "site", tmp_path / "viz") == 0
    assert not (tmp_path / "site" / "analysis.html").exists()


def test_subscribe_button_and_agents_page(tmp_path, monkeypatch):
    make_db(tmp_path / "m.sqlite")
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "a"), TODAY, NOW)
    assert "Get email alerts" not in (tmp_path / "a" / "monitor.html").read_text(encoding="utf-8")
    monkeypatch.setenv("SUBSCRIBE_URL", "https://forms.example.org/charter-alerts")
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "b"), TODAY, NOW)
    page = (tmp_path / "b" / "monitor.html").read_text(encoding="utf-8")
    assert 'href="https://forms.example.org/charter-alerts">Get email alerts</a>' in page
    assert (tmp_path / "b" / "agents.html").exists() and 'href="agents.html"' in page


def test_home_page_and_navigation(tmp_path):
    make_db(tmp_path / "m.sqlite")
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "site"), TODAY, NOW)
    home = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert "<h1>SCC Charter Intervention Accelerator</h1>" in home
    # open cases listed on the home page, each linking to its card in the Monitor
    assert 'href="monitor.html#case-42224"' in home and "Motion due December 1, 2026" in home
    assert 'href="monitor.html#case-40002"' in home and "deadline not yet set" in home
    assert "Ancient v. Case" not in home
    monitor = (tmp_path / "site" / "monitor.html").read_text(encoding="utf-8")
    assert 'id="case-42224"' in monitor
    # one navigation bar on every page; the current page is marked, not drawn as a button
    for page, current in [("index.html", "index.html"), ("monitor.html", "monitor.html"),
                          ("tracker.html", "tracker.html"), ("agents.html", "agents.html")]:
        html = (tmp_path / "site" / page).read_text(encoding="utf-8")
        assert html.count('class="site-nav"') == 1
        nav = html[html.index('class="site-nav"'):html.index("</nav>")]
        assert nav.count('aria-current="page"') == 1 and f'href="{current}" aria-current="page"' in nav
    assert 'class="btn primary" href="network.html"' not in monitor


def test_network_map_gets_navigation():
    page = ("<html><head><style>main { height:calc(100vh - 175px); }</style></head><body>\n<p class=\"sub\">Source."
            ' <a href="https://x.io/analysis.html">Charts</a> · <a href="https://x.io/">Open Charter cases (Monitor)</a>'
            "</p><main></main></body></html>")
    out = build_site.add_nav_to_network(page)
    assert "Open Charter cases (Monitor)" not in out and "Source.</p>" in out
    assert 'href="network.html" aria-current="page"' in out and "calc(100vh - 220px)" in out
    assert build_site.add_nav_to_network(out) == out          # not added twice
    assert build_site.add_nav_to_network("x") == "x"          # not an HTML page: left alone


def test_updates_page(tmp_path):
    make_db(tmp_path / "m.sqlite")
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "site"), TODAY, NOW)
    page = (tmp_path / "site" / "updates.html").read_text(encoding="utf-8")
    assert 'href="updates.html" aria-current="page"' in page
    assert 'id="featured"' in page and "https://www.scc-csc.ca/parties/arf-lrf/notices-avis/26-11/" in page
    assert "Not stated in the Notice" in page and 'data-kind="news"' in page
    home = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert 'href="updates.html#featured"' in home


def test_updates_helpers(tmp_path):
    assert build_site._month_or_date("2021-11") == "November 2021"
    assert build_site._month_or_date("2026-11-19") == "November 19, 2026"
    f = tmp_path / "u.json"
    f.write_text('{"updates": [{"date": "2017-03", "title": "a"}, {"date": "2026-11-19", "title": "b"}]}',
                 encoding="utf-8")
    assert [u["title"] for u in build_site.load_updates(f)] == ["b", "a"]
    assert build_site.load_updates(tmp_path / "missing.json") == []
    csvf = tmp_path / "o.csv"
    csvf.write_text("period,type_group,status,minutes\n2022-2025,Non-government,oral,5\n"
                    "2022-2025,Non-government,written_only,0\n2022-2025,Attorney General,oral,10\n", encoding="utf-8")
    assert build_site.oral_baseline(csvf) == {"ngo_filings": 2, "ngo_oral_pct": 50, "ngo_five_pct": 100, "ag_ten_pct": 100}


def test_about_page_and_story(tmp_path):
    make_db(tmp_path / "m.sqlite")
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "site"), TODAY, NOW)
    about = (tmp_path / "site" / "about.html").read_text(encoding="utf-8")
    assert 'href="about.html" aria-current="page"' in about
    for anchor in ("story", "data", "review", "ai", "decisions", "limits", "next"):
        assert f'id="{anchor}"' in about
    assert "Law Foundation of Ontario" in about and "Access to Algorithmic Justice" in about
    home = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert 'class="story"' in home and 'href="about.html">How it was made' in home


def test_dataset_stats_counts_the_repository_files():
    st = build_site.dataset_stats()
    assert st["charter"] == st["core"] + st["argued"]
    assert st["old_not_charter"] <= st["old"] and 0 < st["ngo_share"] < 100
    assert st["tp"] <= st["flagged"] and st["tp"] <= st["actual"]


def test_dataset_stats_missing_files(tmp_path):
    st = build_site.dataset_stats(tmp_path, tmp_path / "none.csv", tmp_path / "none.csv")
    assert st == {}
    page = build_site.build_about_html([], 0, NOW, st)
    assert "How it was made" in page and "None" not in page


def test_sender_note_with_copy_button(tmp_path, monkeypatch):
    make_db(tmp_path / "m.sqlite")
    monkeypatch.setenv("ALERT_SENDER_ADDRESS", "alerts@123.brevosend.com")
    monkeypatch.delenv("SUBSCRIBE_URL", raising=False)
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "a"), TODAY, NOW)
    assert 'class="sender-note"' not in (tmp_path / "a" / "monitor.html").read_text(encoding="utf-8")  # no sign-up, no note
    monkeypatch.setenv("SUBSCRIBE_URL", "https://forms.example.org/charter-alerts")
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "b"), TODAY, NOW)
    for page in ("index.html", "monitor.html"):
        html = (tmp_path / "b" / page).read_text(encoding="utf-8")
        assert "Alerts come from <code>alerts@123.brevosend.com</code>" in html
        assert 'class="copy-btn" data-copy="alerts@123.brevosend.com">Copy</button>' in html
        assert "navigator.clipboard" in html
    monkeypatch.setenv("ALERT_SENDER_ADDRESS", 'x"><script>@evil.com')
    build_site.build_site(str(tmp_path / "m.sqlite"), str(tmp_path / "c"), TODAY, NOW)
    assert 'class="sender-note"' not in (tmp_path / "c" / "monitor.html").read_text(encoding="utf-8")   # not an address
