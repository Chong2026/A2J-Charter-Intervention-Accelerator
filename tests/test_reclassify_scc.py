import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "reclassify_scc", Path(__file__).resolve().parents[1] / "scripts" / "reclassify_scc.py")
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)


def test_count_mentions_separates_other_charters():
    text = ("The appellant relies on s. 7 of the Canadian Charter of Rights and Freedoms. The Charter "
            "applies. Under the Quebec Charter and the Charter of human rights and freedoms, and the "
            "Vancouver Charter, no claim arises. A charter flight is irrelevant.")
    c = rc.count_mentions(text)
    assert c == {"canadian": 2, "canadian_named": 1, "other": 3}


def test_quebec_charter_title_not_counted_as_named():
    c = rc.count_mentions("Charter of Human Rights and Freedoms, CQLR, c. C-12, s. 4")
    assert c["canadian_named"] == 0 and c["other"] == 1


def test_catchwords_detect_charter():
    text = ("R. v. X, 2015 SCC 1\n\nConstitutional law — Charter of Rights — Search and seizure — "
            "Whether search unreasonable.\n\nHeld: The appeal is allowed.\n\nCases Cited\n...")
    assert rc.catchword_signals(text) == (True, True)


def test_catchwords_without_charter_and_quebec_charter():
    text = ("Civil liability — Defamation — Quebec Charter of human rights and freedoms — Damages.\n"
            "Cases Cited\nThe Charter of Rights — mentioned only in cases cited.")
    assert rc.catchword_signals(text) == (True, False)


def test_statutes_block_sections():
    text = ("Statutes and Regulations Cited\nCanadian Charter of Rights and Freedoms, ss. 1, 7, 15.\n"
            "Criminal Code, R.S.C. 1985, c. C-46, s. 7.\nAuthors Cited\nHogg, P.")
    block = rc.statutes_block(text)
    assert "Criminal Code" in block and "Hogg" not in block
    assert rc.explicit_sections(block) == {"s. 1", "s. 7", "s. 15"}


def test_docket_numbers():
    assert rc.docket_numbers("SUPREME COURT OF CANADA Citation: R. v. Y, 2019 SCC 5 Docket: 37847") == (["37847"], False)
    assert rc.docket_numbers("File Nos.: 34216, 34217 and 34218.") == (["34216", "34217", "34218"], False)
    assert rc.docket_numbers("Something 12345 near the top") == (["12345"], True)
    assert rc.docket_numbers("no number") == ([], False)


def test_names_match():
    assert rc.names_match("R. v. Sanghera", "Hardeep Singh Sanghera v. His Majesty the King") is True
    assert rc.names_match("R. v. Sanghera", "Jones v. Smith") is False
    assert rc.names_match("Quebec (Attorney General) v. Canada (Attorney General)", "Anything") is None


def test_parse_docket_title():
    lines = ["Supreme Court of Canada | 42219", "Case information", "42219",
             "H.D. v. His Majesty the King", "(British Columbia) (Civil) (By Leave)"]
    assert rc.parse_docket_title(lines, "42219") == "H.D. v. His Majesty the King"


def base(**kw):
    s = {"canadian_mentions": 0, "canadian_named": 0, "other_charter_mentions": 0,
         "docket_keywords_charter": False, "catchwords_charter": False, "catchwords_found": True,
         "keywords": "Contracts - Good faith", "name_match": True, "fetch_error": "", "docket_guessed": False}
    s.update(kw)
    return s


def test_tiers():
    assert rc.suggest_tier(base(docket_keywords_charter=True, catchwords_charter=True, canadian_mentions=40)) == ("core", [])
    assert rc.suggest_tier(base(canadian_mentions=25))[0] == "argued"
    assert rc.suggest_tier(base(canadian_mentions=2)) == ("incidental", [])
    assert rc.suggest_tier(base()) == ("none", [])


def test_review_reasons():
    tier, why = rc.suggest_tier(base(docket_keywords_charter=True, catchwords_charter=False, canadian_mentions=3))
    assert tier == "core" and "disagree" in why[0]
    _, why = rc.suggest_tier(base(canadian_mentions=12))
    assert any("12 Charter references" in w for w in why)
    _, why = rc.suggest_tier(base(canadian_mentions=4, other_charter_mentions=9))
    assert any("Quebec" in w for w in why)
    _, why = rc.suggest_tier(base(canadian_mentions=1, name_match=False))
    assert any("docket number may be wrong" in w for w in why)


def test_aggregate_keeps_strongest_and_main_judgment():
    decs = [
        {"docket": "35000", "case_name": "Motion", "citation": "", "decision_date": "2014-01-01", "url": "",
         "sections_statutes": "", "canadian_mentions": "1", "canadian_named": "0", "other_charter_mentions": "0",
         "catchwords_found": "False", "catchwords_charter": "False", "statutes_cite_charter": "False",
         "text_chars": "500"},
        {"docket": "35000", "case_name": "A v. B", "citation": "2014 SCC 9", "decision_date": "2014-05-01",
         "url": "u", "sections_statutes": "s. 7", "canadian_mentions": "30", "canadian_named": "5",
         "other_charter_mentions": "0", "catchwords_found": "True", "catchwords_charter": "True",
         "statutes_cite_charter": "True", "text_chars": "90000"},
    ]
    agg = rc.aggregate_by_docket(decs)["35000"]
    assert agg["n_decisions"] == 2 and agg["canadian_mentions"] == 30
    assert agg["case_name"] == "A v. B" and agg["catchwords_charter"] is True


def test_merge_previous_keeps_manual_labels():
    rows = [{"docket": "1", "manual_tier": "", "notes": ""}, {"docket": "2", "manual_tier": "", "notes": ""}]
    prev = [{"docket": "1", "manual_tier": "argued", "notes": "s. 2(d) in reasons"}]
    out = rc.merge_previous(rows, prev)
    assert out[0]["manual_tier"] == "argued" and out[0]["notes"] == "s. 2(d) in reasons"
    assert out[1]["manual_tier"] == ""


def test_map_old_dockets_uses_secondary_numbers():
    by = {"34216": {"all_dockets": "34216 34217"}, "35000": {"all_dockets": "35000"}}
    assert rc.map_old_dockets({"34217", "35000", "11111"}, by) == {"34216", "35000", "11111"}


def test_docket_subjects_prefers_keywords():
    assert rc.docket_subjects("Charter of Rights - Search", "whatever") == "Charter of Rights - Search"


def test_docket_subjects_from_old_style_summary():
    summ = ("Case summaries are prepared by the Office of the Registrar of the Supreme Court of Canada "
            "(Law Branch). Please note that summaries are not provided to the Judges of the Court. They are "
            "placed on the Court file and website for information purposes only. Charter of Rights - "
            "Freedom of association - Agricultural workers - Whether the Act infringes s. 2(d)? The "
            "respondents are farm workers in Ontario. They sought a declaration - which was refused.")
    out = rc.docket_subjects("None.", summ)
    assert out.startswith("Charter of Rights - Freedom of association")
    assert out.endswith("infringes s. 2(d)?") and "farm workers" not in out
    assert rc.docket_subjects("None.", "Case summaries ... for information purposes only. The facts are simple.") == ""


def test_charter_snippets_skip_headnote_and_quebec():
    text = ("Constitutional law — Charter of Rights — Expression.\nCases Cited\nR. v. X.\n"
            "Statutes and Regulations Cited\nCanadian Charter of Rights and Freedoms, s. 2(b).\nAuthors Cited\n"
            "Hogg.\n" + "filler " * 100 + "The appellant argues that the by-law infringes s. 2(b) of the Charter. "
            + "more " * 100 + "Under the Quebec Charter nothing follows.")
    snips = rc.charter_snippets(text)
    assert snips.count("|||") == 0 and "infringes s. 2(b) of the Charter" in snips
    assert "Expression" not in snips and "Quebec" not in snips


def test_other_charters_community_un_royal():
    c = rc.count_mentions("s. 197 of the Community Charter; the Charter of the United Nations; "
                          "the Royal Charter of 1670; the UN Charter")
    assert c["canadian"] == 0 and c["other"] == 4


def test_xlsx_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "REVIEW_XLSX", tmp_path / "r.xlsx")
    rows = [{"docket": "35000", "case_name": "A v. B", "suggested_tier": "argued", "manual_tier": "",
             "notes": "", "canadian_mentions": "12", "url": "https://x", "docket_url": "https://y"}]
    rc.write_review_xlsx(rows)
    from openpyxl import load_workbook
    wb = load_workbook(tmp_path / "r.xlsx")
    ws = wb.active
    head = [c.value for c in ws[1]]
    ws.cell(2, head.index("manual_tier") + 1).value = "Incidental"
    ws.cell(2, head.index("notes") + 1).value = "Charter values only"
    wb.save(tmp_path / "r.xlsx")
    assert rc.read_xlsx_labels() == [{"docket": "35000", "manual_tier": "incidental", "notes": "Charter values only"}]


def test_layers():
    assert rc.assign_layer("core", "", False) == "charter"
    assert rc.assign_layer("argued", "", False) == "charter"
    assert rc.assign_layer("incidental", "Constitutional law - Division of powers - Securities", False) == "constitutional"
    assert rc.assign_layer("none", "Aboriginal law - Treaty rights - Duty to consult", False) == "constitutional"
    assert rc.assign_layer("none", "Contracts - Good faith", "True") == "constitutional"
    assert rc.assign_layer("none", "Contracts - Good faith", False) == ""


def test_catchword_constitutional_pattern():
    head = "Aboriginal law — Treaty rights — Limitation periods.\\n"
    assert rc._CATCHWORD_CONSTITUTIONAL.search(head)
    assert not rc._CATCHWORD_CONSTITUTIONAL.search("The constitutional law of Canada is settled.")


def test_docket_correction_applied():
    decs = [{"docket": "36565", "all_dockets": "36565", "citation": "2016 SCC 11", "case_name": "R. v. Borowiec",
             "decision_date": "2016-03-24", "url": "", "sections_statutes": "", "canadian_mentions": "0",
             "canadian_named": "0", "other_charter_mentions": "0", "catchwords_found": "True",
             "catchwords_charter": "False", "statutes_cite_charter": "False", "text_chars": "33848"}]
    by = rc.aggregate_by_docket(decs)
    assert list(by) == ["36585"] and by["36585"]["case_name"] == "R. v. Borowiec"


def test_year_reminder():
    import datetime as dt
    assert rc.year_reminder(dt.date(2026, 12, 5)) == ""
    assert "2026 can now be added" in rc.year_reminder(dt.date(2027, 3, 1))
