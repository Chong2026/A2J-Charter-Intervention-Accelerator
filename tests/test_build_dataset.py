import importlib.util
from collections import Counter
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bd = _load("build_dataset")
cmp = _load("compare_old_dataset")


# ---- names -------------------------------------------------------------------

def test_name_key_ignores_accents_punctuation_and_suffixes():
    assert bd.name_key("The Writers’ Union of Canada") == bd.name_key("Writers Union of Canada")
    assert bd.name_key("Egale Canada Inc.") == "egale canada"
    assert bd.name_key("Attorney General of Québec") == "attorney general of quebec"


def test_compact_key_treats_brackets_like_of():
    assert bd.compact_key("Criminal Lawyers' Association (Ontario)") == \
        bd.compact_key("Criminal Lawyers' Association of Ontario")


def test_compact_key_drops_inc_and_bracketed_acronyms_only():
    assert bd.compact_key("Women's Legal Education and Action Fund Inc. (LEAF)") == \
        bd.compact_key("Women's Legal Education and Action Fund (LEAF)") == \
        bd.compact_key("Women's Legal Education and Action Fund")
    assert bd.compact_key("Criminal Lawyers' Association (Ontario)") != bd.compact_key("Criminal Lawyers' Association")


def test_clean_member_drops_leading_articles():
    assert bd.clean_member("la Fédération des parents francophones") == "Fédération des parents francophones"
    assert bd.clean_member("de l'Association des avocats de la défense") == "Association des avocats de la défense"
    assert bd.clean_member("the Canadian Centre for International Justice") == "Canadian Centre for International Justice"
    assert bd.clean_member("Law Society of Ontario") == "Law Society of Ontario"


def test_group_key_ignores_word_order():
    assert bd.group_key("ARPA Canada (Association for Reformed Political Action)") == \
        bd.group_key("Association for Reformed Political Action (ARPA) Canada")


def test_rule_canonical_attorneys_general_and_prosecutors():
    assert bd.rule_canonical("Attorney General for the Province of British Columbia")[0] == \
        "Attorney General of British Columbia"
    assert bd.rule_canonical("Attorney General  for Saskatchewan")[0] == "Attorney General of Saskatchewan"
    assert bd.rule_canonical("Attorney General of Yukon Territory")[0] == "Attorney General of Yukon"
    assert bd.rule_canonical("Attorney General of Northwest Territories")[0] == \
        "Attorney General of the Northwest Territories"
    assert bd.rule_canonical("Procureur général du Québec")[0] == "Attorney General of Quebec"
    assert bd.rule_canonical("Directeur des poursuites criminelles et pénales du Québec")[0] == \
        "Director of Criminal and Penal Prosecutions (Quebec)"
    assert bd.rule_canonical("Director of Public Prosecution")[0] == "Director of Public Prosecutions (Canada)"
    assert bd.rule_canonical("Canadian Civil Liberties Association") is None


# ---- joint filings -------------------------------------------------------------

KNOWN = {bd.name_key(x) for x in ("Justice for Children and Youth", "Bell Canada")}


def test_single_names_with_and_are_kept_whole():
    for name in ("Women's Legal Education and Action Fund Inc.",
                 "West Coast Women's Legal Education and Action Fund",
                 "Samuelson-Glushko Canadian Internet Policy and Public Interest Clinic",
                 "Canadian Association of Insolvency and Restructuring Professionals",
                 "Information and Privacy Commissioner of Ontario",
                 "First Nations Child and Family Caring Society of Canada",
                 "Faith, Fealty and Creed Society",
                 "Society of Composers, Authors and Music Publishers of Canada",
                 "Canadian Union of Public Employees, Local 675",
                 "Amnesty International (Canadian Section, English Branch)"):
        assert bd.split_joint(name, KNOWN) == [name], name


def test_joint_filings_are_split():
    assert bd.split_joint("Canadian Association of Crown Counsel and Ontario Crown Attorneys' Association",
                          KNOWN) == ["Canadian Association of Crown Counsel", "Ontario Crown Attorneys' Association"]
    assert bd.split_joint("Canadian Coalition for the Rights of Children and Justice for Children and Youth",
                          KNOWN) == ["Canadian Coalition for the Rights of Children", "Justice for Children and Youth"]
    assert bd.split_joint("Blood Tribe, Beaver Lake Cree Nation and Whitefish Lake First Nation #128", KNOWN) == \
        ["Blood Tribe", "Beaver Lake Cree Nation", "Whitefish Lake First Nation #128"]
    assert bd.split_joint("Federation of Asian Canadian Lawyers and the Chinese and Southeast Asian Legal Clinic",
                          KNOWN) == ["Federation of Asian Canadian Lawyers", "the Chinese and Southeast Asian Legal Clinic"]


def test_lowercase_continuations_are_not_members():
    name = "CTV, a Division of Bell Media Inc., and Postmedia Network Inc."
    assert bd.split_joint(name, KNOWN) == ["CTV, a Division of Bell Media Inc.", "Postmedia Network Inc."]


# ---- merging -------------------------------------------------------------------

def test_merge_names_rules_same_words_and_typos():
    counts = Counter({"Criminal Lawyers' Association (Ontario)": 68, "Criminal Lawyers' Association of Ontario": 44,
                      "Criminal Lawyers' Associaton (Ontario)": 1, "Attorney General for Ontario": 3,
                      "Attorney General of Ontario": 211, "Alberta Human Rights Commission": 3,
                      "Ontario Human Rights Commission": 6,
                      "West Coast Women's Legal Education and Action Fund": 6,
                      "Women's Legal Education and Action Fund": 6})
    m = bd.merge_names(counts)
    cla = "Criminal Lawyers' Association (Ontario)"
    assert m["Criminal Lawyers' Association of Ontario"]["canonical"] == cla
    assert m["Criminal Lawyers' Associaton (Ontario)"]["canonical"] == cla
    assert m["Attorney General for Ontario"]["canonical"] == "Attorney General of Ontario"
    # different organisations stay apart (at most a suggestion)
    assert m["Alberta Human Rights Commission"]["canonical"] == "Alberta Human Rights Commission"
    assert m["West Coast Women's Legal Education and Action Fund"]["canonical"] == \
        "West Coast Women's Legal Education and Action Fund"


# ---- types ---------------------------------------------------------------------

def test_classify():
    assert bd.classify("Attorney General of Canada")[0] == "AG"
    assert bd.classify("Director of Public Prosecutions (Canada)")[0] == "government"
    assert bd.classify("Ontario Human Rights Commission")[0] == "government"
    assert bd.classify("Law Society of British Columbia")[:2] == ("government", "professional regulator")
    assert bd.classify("Canadian Civil Liberties Association")[0] == "NGO"
    assert bd.classify("Women's Legal Education and Action Fund Inc.")[0] == "NGO"
    assert bd.classify("Federation of Law Societies of Canada")[0] == "NGO"
    assert bd.classify("Canadian Labour Congress")[0] == "union"
    assert bd.classify("Union of British Columbia Indian Chiefs")[0] == "NGO"
    assert bd.classify("Canadian Nurses Association")[0] == "NGO"
    assert bd.classify("Ontario Crown Attorneys' Association")[0] == "union"
    assert bd.classify("Assembly of First Nations")[0] == "NGO"
    assert bd.classify("Beaver Lake Cree Nation")[0] == "Indigenous government"
    assert bd.classify("Cree Nation Government")[0] == "Indigenous government"
    assert bd.classify("Métis Nation of Ontario")[0] == "Indigenous government"
    assert bd.classify("Métis National Council")[0] == "NGO"
    assert bd.classify("Inuit Tapiriit Kanatami")[0] == "NGO"
    assert bd.classify("Listuguj Mi'Gmaq Government")[0] == "Indigenous government"
    assert bd.classify("Canada's Ecofiscal Commission")[0] == "NGO" or \
        bd.classify("Canada's Ecofiscal Commission")[0] == "other"
    assert bd.classify("Manitoba Ombudsman")[0] == "government"
    assert bd.classify("Privacy Commissioner of Canada")[0] == "government"
    assert bd.classify("Bell Canada Inc.")[0] == "company"
    assert bd.classify("Angers, Guy")[0] == "individual"


def test_anonymous_interveners():
    for n in ("A", "B", "X", "K.W.", "K.B.", "J. J."):
        assert bd.ANONYMOUS.fullmatch(n), n
    for n in ("CBC", "ARCH", "Ad IDEM", "Angers, Guy"):
        assert not bd.ANONYMOUS.fullmatch(n), n


# ---- counsel -------------------------------------------------------------------

def test_split_honorifics():
    assert bd.split_honorifics("Palbinder K. Shergill, Q.C.") == ("Palbinder K. Shergill", "Q.C.")
    assert bd.split_honorifics("Arthur B.C. Drache, C.M., Q.C.") == ("Arthur B.C. Drache", "C.M., Q.C.")
    assert bd.split_honorifics("Jean Tremblay, Ad.E.") == ("Jean Tremblay", "Ad. E.")
    assert bd.split_honorifics("Monique Pongracic-Speier (Ethos Law Group LLP)") == ("Monique Pongracic-Speier", "")
    assert bd.split_honorifics("Represented [Redacted] Représenté(e) [caviardé(e)]") == ("", "")


def test_clean_firm_drops_bare_addresses():
    assert bd.clean_firm("1-43 Howard Avenue") == ""
    assert bd.clean_firm("1980, Sherbrooke W, Suite 900") == ""
    assert bd.clean_firm("Borden Ladner Gervais LLP") == "Borden Ladner Gervais LLP"


def test_city_display_prefers_common_spelling():
    m = bd.city_display(Counter({"Montréal": 50, "Montreal": 3, "Ottawa": 9}))
    assert m["Montreal"] == "Montréal" and m["Ottawa"] == "Ottawa"


# ---- comparison with the old dataset ---------------------------------------------

def test_parse_old_and_counsel_honorifics():
    cell = ("[Intervener] World Sikh Organization of Canada -> Palbinder K. Shergill, Q.C., Balpreet Singh Boparai\n"
            "[Intervener] Canadian Civil Liberties Association")
    assert cmp.parse_old(cell) == [("World Sikh Organization of Canada",
                                    ["Palbinder K. Shergill", "Balpreet Singh Boparai"]),
                                   ("Canadian Civil Liberties Association", [])]


def test_match_lists():
    old = ["Attorney General for Saskatchewan", "ARPA Canada (Association for Reformed Political Action)", "X Society"]
    new = ["Attorney General of Saskatchewan", "Association for Reformed Political Action (ARPA) Canada",
           "Canadian Bar Association"]
    pairs, old_only, new_only = cmp.match_lists(old, new)
    assert len(pairs) == 2 and old_only == ["X Society"] and new_only == ["Canadian Bar Association"]


def test_person_key():
    assert cmp.person_key("Palbinder K. Shergill") == cmp.person_key("P. Shergill") == "shergill p"
