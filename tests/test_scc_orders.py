"""Tests for scc_orders, using wording copied from real SCC dockets (shortened where marked "...").

41979 Saskatchewan v. UR Pride (2026), 35423 Saskatchewan Federation of Labour (2014),
38663 GGPPA References (2019-2020), 40990 R. v. Wilson (2024), 37748 Vavilov (2018),
32987 CBC v. The Queen (2010).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from scc_orders import (appearance_notices, classify, final_status, find_named, hearing_date,  # noqa: E402
                        minutes_in, name_key, oral_rulings, split_sentences)

UR_PRIDE_LEAVE = (
    "Decision on the motion for leave to intervene, Côt, UPON APPLICATIONS by the Public Interest Litigation "
    "Institute, Advocates’ Society, British Columbia Civil Liberties Association, Women’s Legal Education and "
    "Action Fund Inc., Canadian Civil Liberties Association, Start Proud, Justice for Children and Youth and "
    "International Commission of Jurists (Canada) for leave to intervene in the above appeal;AND UPON APPLICATIONS "
    "by the International Commission of Jurists (Canada), Justice for Children and Youth and Start Proud for an order "
    "extending the time to serve and file their motions for leave to intervene; AND THE MATERIAL FILED having been "
    "read;IT IS HEREBY ORDERED THAT:The motions for extension of time are granted. The motions for leave to "
    "intervene are granted, and the twenty-two (22) interveners or group of interveners shall each be entitled to "
    "serve and file a factum not to exceed ten (10) pages in length and book of authorities, if any, on or before "
    "June 9, 2026. The Attorney General of Canada, Attorney General of Quebec, Attorney General of Manitoba, "
    "Attorney General of British Columbia and Attorney General of Alberta are each granted permission to present "
    "oral argument not exceeding ten (10) minutes at the hearing of the appeal.All other interveners or groups of "
    "interveners are each granted permission to present oral argument not exceeding five (5) minutes at the hearing "
    "of the appeal.The appellant and the respondent shall each be entitled to serve and file a single factum in "
    "reply to all interventions, not to exceed ten (10) pages in length on or before June 23, 2026.Judgment "
    "accordingly")
UR_PRIDE_AGO = (
    "Decision on motion to extend time, Ka, UPON APPLICATION by the Attorney General of Ontario for an order "
    "extending the time to serve and file his notice of intervention respecting a constitutional question;AND THE "
    "MATERIAL FILED having been read;IT IS HEREBY ORDERED THAT:The motion for an extension of time to serve and "
    "file a notice of intervention is granted, and the Attorney General of Ontario’s notice of intervention "
    "respecting a constitutional question, dated April 30, 2026, is accepted for filing. The Attorney General of "
    "Ontario shall be entitled to serve and file his factum and a book of authorities, if any, on or before June 9, "
    "2026, and is granted permission to present oral argument not exceeding ten (10) minutes at the hearing of the "
    "appeal. The intervener is not entitled to express a position on the disposition of the appeal.Granted")
UR_PRIDE_ROSTER = {
    "AGC": ["Attorney General of Canada"], "AGQ": ["Attorney General of Quebec"],
    "AGO": ["Attorney General of Ontario"], "BCCLA": ["British Columbia Civil Liberties Association"],
    "CCLA": ["Canadian Civil Liberties Association"], "LEAF": ["Women's Legal Education and Action Fund Inc."],
    "SP": ["Start Proud"],
}


def test_minutes_in():
    assert minutes_in("not exceeding ten (10) minutes at the hearing") == 10
    assert minutes_in("not exceeding 10 minutes") == 10
    assert minutes_in("not exceeding fifteen minutes") == 15
    assert minutes_in("the said twenty-one (21) interveners ... not exceeding five (5) minutes") == 5
    assert minutes_in("present oral argument at the hearing") is None


def test_name_key_and_matching():
    assert name_key("Attorney General for Saskatchewan") == name_key("Attorney General of Saskatchewan")
    assert name_key("The Attorney General of Québec") == "attorney general of quebec"
    assert name_key("Women’s Legal Education and Action Fund Inc. (jointly)") == \
        "women s legal education and action fund inc"
    keys = {k: [name_key(n) for n in v] for k, v in UR_PRIDE_ROSTER.items()}
    # BCCLA's name does not also count as CCLA's
    assert find_named("the British Columbia Civil Liberties Association", keys) == {"BCCLA"}


def test_split_sentences_on_run_together_orders():
    parts = split_sentences("are granted.The said interveners are each granted ten (10) minutes.4. The factums")
    assert parts == ["are granted.", "The said interveners are each granted ten (10) minutes.", "4. The factums"]


def test_classify():
    assert classify("All other interveners are each granted permission to present oral argument not exceeding "
                    "five (5) minutes at the hearing of the appeal.") == \
        {"kind": "grant", "scope": "all_other", "minutes": 5, "additional": False}
    assert classify("The factum of the Criminal Lawyers’ Association will be considered without the need for oral "
                    "argument.")["kind"] == "written"
    assert classify("The decision with respect to the requests to present oral argument is deferred to a date "
                    "following receipt and consideration of the written arguments.")["kind"] == "deferred"
    assert classify("The applicant is granted permission to present oral argument not exceeding ten (10) minutes "
                    "at the hearing of the motion.") is None


def test_ur_pride_named_all_other_and_later_order():
    proceedings = [{"date": "2026-04-28", "text": UR_PRIDE_LEAVE}, {"date": "2026-06-02", "text": UR_PRIDE_AGO}]
    state, audit = oral_rulings(proceedings, UR_PRIDE_ROSTER)
    assert state["AGC"]["minutes"] == 10 and state["AGQ"]["minutes"] == 10
    assert state["CCLA"]["minutes"] == 5 and state["BCCLA"]["minutes"] == 5 and state["SP"]["minutes"] == 5
    assert state["LEAF"]["scope"] == "all_other"
    assert state["AGO"] == {**state["AGO"], "status": "oral", "minutes": 10, "date": "2026-06-02", "scope": "named"}
    assert {a["scope"] for a in audit} == {"named", "all_other"}


SFL_LEAVE = (
    "Decision on the motion for leave to intervene, CJ, UPON APPLICATIONS for leave to intervene in the above "
    "appeal by the Saskatchewan Union of Nurses, the SEIU-West, the Canadian Civil Liberties Association, "
    "the Canadian Constitution Foundation ...;AND THE MATERIAL FILED having been read;IT IS HEREBY ORDERED THAT:"
    "The motions for leave to intervene of the Saskatchewan Union of Nurses, the SEIU-West, the Canadian "
    "Constitution Foundation are granted and the said interveners shall be entitled to each serve and file a factum "
    "not to exceed 10 pages in length in this appeal on or before May 2, 2014.The motions for leave to intervene of "
    "the Canadian Civil Liberties Association are dismissed.Interveners shall consult to avoid repetition in their "
    "written arguments.The requests to present oral argument are deferred to a date following receipt and "
    "consideration of the written arguments of the parties and the interveners.Allowed in part")
SFL_ORDER = (
    "Order by, CJ, FURTHER TO THE ORDER dated February 11, 2014, deferring the request of the appellants for both "
    "the appellants and respondent to present oral argument not exceeding 90 minutes at the hearing of the appeal;"
    "AND FURTHER TO THE ORDERS dated April 8, 2014 and April 9, 2014, granting leave to intervene to the "
    "Saskatchewan Union of Nurses, the SEIU-West, the Canadian Constitution Foundation;IT IS HEREBY FURTHER ORDERED "
    "THAT: 1. The request of the appellants for both the appellants and respondent to present oral argument not "
    "exceeding 90 minutes at the hearing of the appeal is denied. 2. The appellants are permitted to present a reply "
    "of 15 minutes at the hearing of the appeal, in addition to 60 minutes for oral argument.3. The Saskatchewan "
    "Union of Nurses, the Canadian Constitution Foundation are each granted permission to present oral argument not "
    "exceeding 10 minutes at the hearing of the appeal.4. The factums of the SEIU-West will be considered without "
    "the need for oral argument.5. All the interveners shall take the necessary steps to avoid duplicative "
    "submissions at the hearing.Allowed in part")


def test_sfl_deferred_then_decided():
    roster = {"SUN": ["Saskatchewan Union of Nurses"], "SEIU": ["SEIU-West"],
              "CCF": ["Canadian Constitution Foundation"], "AGA": ["Attorney General of Alberta"]}
    state, _ = oral_rulings([{"date": "2014-04-08", "text": SFL_LEAVE}], roster)
    assert {state[k]["status"] for k in ("SUN", "SEIU", "CCF")} == {"deferred"}
    state, _ = oral_rulings([{"date": "2014-04-08", "text": SFL_LEAVE}, {"date": "2014-05-08", "text": SFL_ORDER}],
                            roster)
    assert state["SUN"]["minutes"] == 10 and state["CCF"]["minutes"] == 10
    assert state["SEIU"]["status"] == "written_only" and state["SEIU"]["minutes"] == 0
    assert "AGA" not in state  # the appellants' time is not given to anyone else


def test_said_interveners_and_later_variation():
    leave = ("Decision on the motion for leave to intervene, CJ, UPON APPLICATIONS by Progress Alberta Communications "
             "Limited; Canadian Labour Congress; Amnesty International Canada for leave to intervene in the above "
             "appeals;IT IS HEREBY ORDERED THAT:The motions for leave to intervene are granted.The said twenty-one "
             "(21) interveners or groups of interveners are each granted permission to present oral argument not "
             "exceeding five (5) minutes at the hearing of the appeals.AND IT IS HEREBY FURTHER ORDERED THAT:The "
             "Attorney General of Quebec and the Attorney General of Alberta are each granted permission to present "
             "oral argument not exceeding five (5) minutes at the hearing of the appeal.Granted")
    varied = ("Order by, CJ, UPON REQUEST by the intervener, Attorney General of Alberta, for an order granting "
              "additional time for oral argument at the hearing of the appeals;IT IS HEREBY ORDERED THAT:The order "
              "dated December 4, 2019, is varied and the interveners, Attorney General of Quebec and the Attorney "
              "General of Alberta, are each granted permission to present oral argument not exceeding fifteen (15) "
              "minutes at the hearing of the appeals.Allowed in part")
    roster = {"PA": ["Progress Alberta Communications Limited"], "CLC": ["Canadian Labour Congress"],
              "AI": ["Amnesty International Canada"], "AGQ": ["Attorney General of Quebec"],
              "AGA": ["Attorney General of Alberta"]}
    state, _ = oral_rulings([{"date": "2019-12-04", "text": leave}, {"date": "2020-01-21", "text": varied}], roster)
    assert state["PA"]["minutes"] == 5 and state["AI"]["scope"] == "implicit"
    assert state["AGQ"]["minutes"] == 15 and state["AGA"]["minutes"] == 15


def test_refused_applicants_are_not_given_time():
    text = ("Decision on the motion for leave to intervene, Côt, UPON APPLICATIONS by Pivot Legal Society;Canadian "
            "Civil Liberties Association;Empowerment Council;IT IS HEREBY ORDERED THAT:The motions for leave to "
            "intervene by Pivot Legal Society; Canadian Civil Liberties Association are granted.The said interveners "
            "or groups of interveners are each granted permission to present oral argument not exceeding five (5) "
            "minutes at the hearing of the appeal. Leave to intervene is denied to Empowerment Council; as these "
            "motions raise new issues.Judgment accordingly")
    roster = {"PIVOT": ["Pivot Legal Society"], "CCLA": ["Canadian Civil Liberties Association"],
              "EC": ["Empowerment Council"]}
    state, _ = oral_rulings([{"date": "2024-07-15", "text": text}], roster)
    assert state["PIVOT"]["minutes"] == 5 and state["CCLA"]["minutes"] == 5
    assert "EC" not in state


def test_rule_71_3_motion_granted_without_minutes():
    text = ("Decision on motion to extend time, CJ, THE CHIEF JUSTICE:UPON REQUEST by the intervener, Progress "
            "Alberta Communications Limited, for an order extending the time to file and serve their factum and "
            "book of authorities to January 28, 2020, and for permission to present oral argument at the hearing of "
            "the appeal pursuant to Rule 71(3) of the Rules of the Supreme Court of Canada;AND THE MATERIAL FILED "
            "having been read;IT IS HEREBY ORDERED THAT:The motion is granted.Granted")
    state, _ = oral_rulings([{"date": "2020-03-03", "text": text}],
                            {"PA": ["Progress Alberta Communications Limited"]})
    assert state["PA"]["status"] == "oral" and state["PA"]["minutes"] is None


def test_written_submissions_of():
    text = ("Order by, THE CHIEF JUSTICE, CJ, FURTHER TO THE ORDER dated September 24, 2018, granting leave to "
            "intervene to the Canadian Council for Refugees; the Queen’s Prison Law Clinic;IT IS HEREBY FURTHER "
            "ORDERED THAT:The Queen’s Prison Law Clinic is granted permission to present oral argument not exceeding "
            "ten (10) minutes at the hearing of the appeals.The Court will consider the written submissions of the "
            "Canadian Council for Refugees as set out in their factums.Allowed in part")
    state, _ = oral_rulings([{"date": "2018-11-23", "text": text}],
                            {"CCR": ["Canadian Council for Refugees"], "QPLC": ["Queen's Prison Law Clinic"]})
    assert state["QPLC"]["minutes"] == 10
    assert state["CCR"]["status"] == "written_only"


def test_appearance_notices_and_final_status():
    procs = [
        {"date": "2024-12-19", "text": "Notice of appearance, (Letter Form), Matthew Gourlay and Brandon Chung will "
                                       "appear before the court. Matthew Gourlay will present the oral arguments. , "
                                       "(Printed version due on 2024-12-19) | Criminal Lawyers’ Association (Ontario)"},
        {"date": "2024-12-20", "text": "Notice of appearance, (Letter Form), The intervener will rely on written "
                                       "submissions only. | Pivot Legal Society"},
        {"date": "2025-01-14", "text": "Hearing of the appeal, 2025-01-14, CJ Ka Côt | Decision reserved"},
    ]
    roster = {"CLA": ["Criminal Lawyers' Association (Ontario)"], "PIVOT": ["Pivot Legal Society"],
              "X": ["Someone Else Association"]}
    notices = appearance_notices(procs, roster)
    assert notices["CLA"]["notice"] == "oral" and notices["PIVOT"]["notice"] == "written_only"
    assert hearing_date(procs) == "2025-01-14"
    assert final_status(None, notices["CLA"]) == {"status": "oral", "minutes": None, "basis": "notice"}
    assert final_status({"status": "oral", "minutes": 5}, notices["CLA"])["basis"] == "order"
    assert final_status({"status": "deferred", "minutes": None}, None)["status"] == "deferred_no_ruling"
    assert final_status(None, None)["status"] == "not_found"


def test_mode_wording_is_kept_for_the_pilot():
    text = ("Order by, CJ, IT IS HEREBY ORDERED THAT:Counsel for the Canadian Civil Liberties Association may appear "
            "in person at the hearing of the appeal.Granted")
    state, audit = oral_rulings([{"date": "2027-05-01", "text": text}], {"CCLA": ["Canadian Civil Liberties Association"]})
    assert state == {}
    assert audit[0]["kind"] == "mode" and audit[0]["filings"] == ["CCLA"]


def test_paragraphs_joined_with_pipes_and_additional_disbursements():
    # Newer docket pages put each paragraph on its own line (37250, 2017); "additional
    # disbursements" must not be read as "additional minutes".
    text = ("Decision on the motion for leave to intervene, Br, UPON APPLICATIONS by the Attorney General of Canada, "
            "the Defence for Children International – Canada and the Barbra Schlifer Commemorative Clinic for leave "
            "to intervene in the above appeal; | AND THE MATERIAL FILED having been read; | IT IS HEREBY ORDERED "
            "THAT: | The motions for leave to intervene are granted and the five (5) said interveners shall be "
            "entitled to each serve and file a factum not to exceed ten (10) pages in length on or before October "
            "25, 2017. | The said five (5) interveners are each granted permission to present oral argument not "
            "exceeding five (5) minutes at the hearing of the appeal. | Pursuant to Rule 59(1)(a) of the Rules of "
            "the Supreme Court of Canada, the interveners shall pay to the appellant and the respondents any "
            "additional disbursements resulting from their interventions. | Granted")
    roster = {"AGC": ["Attorney General of Canada"], "DCI": ["Defence for Children International – Canada"],
              "BS": ["Barbra Schlifer Commemorative Clinic"]}
    state, _ = oral_rulings([{"date": "2017-09-26", "text": text}], roster)
    assert {k: v["minutes"] for k, v in state.items()} == {"AGC": 5, "DCI": 5, "BS": 5}


def test_rule_71_3_with_pipes():
    text = ("Decision on motion to extend time, CJ, | UPON REQUEST by the intervener, Progress Alberta Communications "
            "Limited, for an order extending the time to file its factum, and for permission to present oral "
            "argument at the hearing of the appeal pursuant to Rule 71(3); | IT IS HEREBY ORDERED THAT: | "
            "The motion is granted. | Granted")
    state, _ = oral_rulings([{"date": "2020-03-03", "text": text}],
                            {"PA": ["Progress Alberta Communications Limited"]})
    assert state["PA"]["status"] == "oral"


# --- Count checks and looser name matching (December 2026 review of 38376 and others) -------------
from scc_orders import fuzzy_missing, name_variants, other_dockets, stated_count  # noqa: E402


def test_stated_count_and_joined_appeals():
    assert stated_count("The said ten (10) interveners or groups of interveners are each granted ...") == 10
    assert stated_count("The eleven (11) interveners are each granted ...") == 11
    assert stated_count("The said interveners are each granted ...") is None
    text = "in the appeals Maia Bent, et al. v. Howard Platnick (38374) and 1704604 Ontario Limited (38376);"
    assert other_dockets(text, "38376") == ["38374"]


def test_name_variants():
    assert "canadian council of muslim women" in name_variants("Canadian Council of Muslim Women (CCMW)")
    assert "defence for children international" in name_variants("Defence for Children International - Canada")
    assert "egale canada human rights trust" in name_variants("Egale Canada Human Rights Trusts")
    assert "sylvie gabriel" in name_variants("Gabriel, Sylvie")
    assert "women s legal education and action fund" in name_variants("Women's Legal Education and Action Fund Inc.")


def test_line_break_inside_a_name():
    text = ("Decision on the motion for leave to intervene, Row, UPON APPLICATION by the Director of Public "
            "Prosecutions, the Attorney General of | Ontario, the Canadian Civil Liberties Association for leave to "
            "intervene in the above appeal; | IT IS HEREBY ORDERED THAT: | The motions for leave to intervene are "
            "granted. | The three (3) interveners are granted permission to each present oral arguments not "
            "exceeding five (5) minutes at the hearing of the appeal. | Granted")
    roster = {"DPP": ["Director of Public Prosecutions"], "AGO": ["Attorney General of Ontario"],
              "CCLA": ["Canadian Civil Liberties Association"]}
    state, audit = oral_rulings([{"date": "2022-11-09", "text": text}], roster)
    assert set(state) == {"DPP", "AGO", "CCLA"} and audit[0]["stated"] == 3


def test_said_interveners_are_the_applicants_not_the_ags_named_later():
    # 39438 (2021): the AGs are given ten minutes in a later sentence; "the said two" are the applicants
    text = ("Decision on the motion for leave to intervene, Br, UPON APPLICATIONS by the Canadian Civil Liberties "
            "Association and the Canadian Bar Association for leave to intervene in the above appeal; | IT IS HEREBY "
            "ORDERED THAT: | The motions for leave to intervene are granted and the said two (2) interveners shall "
            "be entitled to each serve and file a single factum. | The said two (2) interveners are each granted "
            "permission to present oral argument not exceeding five (5) minutes at the hearing of the appeal. | AND IT "
            "IS HEREBY FURTHER ORDERED THAT: | The Director of Public Prosecutions and the Attorney General of "
            "Ontario are each granted permission to present oral argument not exceeding ten (10) minutes at the "
            "hearing of the appeal. | Granted")
    roster = {"CCLA": ["Canadian Civil Liberties Association"], "CBA": ["Canadian Bar Association"],
              "DPP": ["Director of Public Prosecutions"], "AGO": ["Attorney General of Ontario"]}
    state, audit = oral_rulings([{"date": "2021-07-21", "text": text}], roster)
    assert audit[0]["filings"] == ["CBA", "CCLA"]
    assert {k: v["minutes"] for k, v in state.items()} == {"CCLA": 5, "CBA": 5, "DPP": 10, "AGO": 10}


def test_said_refers_to_the_nearest_grant():
    # 37273 (2017): two groups granted in separate sentences, each followed by its own oral-argument ruling
    text = ("Decision on the motion for leave to intervene, Mo, UPON APPLICATIONS by the Canadian Council of Christian "
            "Charities, the World Sikh Organization of Canada and the Seventh-Day Adventist Church in Canada for leave "
            "to intervene in the above appeal; | IT IS HEREBY ORDERED THAT: | The motions for leave to intervene by "
            "the Seventh-Day Adventist Church in Canada are granted and the said one (1) intervener shall be entitled "
            "to serve and file a factum. | Furthermore, the said intervener is granted permission to present oral "
            "argument not exceeding ten (10) minutes at the hearing of the appeal. | The motions for leave to "
            "intervene by the Canadian Council of Christian Charities and the World Sikh Organization of Canada are "
            "granted. | The said two (2) interveners are each granted permission to present oral argument not "
            "exceeding five (5) minutes at the hearing of the appeal. | Granted")
    roster = {"SDA": ["Seventh-Day Adventist Church in Canada"], "CCCC": ["Canadian Council of Christian Charities"],
              "WSO": ["World Sikh Organization of Canada"]}
    state, _ = oral_rulings([{"date": "2017-08-24", "text": text}], roster)
    assert {k: v["minutes"] for k, v in state.items()} == {"SDA": 10, "CCCC": 5, "WSO": 5}


def test_fuzzy_missing_only_when_the_count_adds_up():
    clause = ("UPON APPLICATION by the Attorney General of Ontario, the Canadian Civil Liberties Association, the "
              "Criminal Lawyers’ Association and the British Columbia Civil Liberties Association for leave to intervene")
    roster = {"CLA": ["Criminal Lawyers' Association of Ontario"], "AGBC": ["Attorney General of British Columbia"],
              "X": ["Some Other Society"]}
    assert fuzzy_missing(clause, roster, {"CLA", "AGBC", "X"}, 1) == {"CLA"}      # never an AG
    assert fuzzy_missing(clause, roster, {"CLA", "AGBC", "X"}, 2) == set()        # count does not add up
