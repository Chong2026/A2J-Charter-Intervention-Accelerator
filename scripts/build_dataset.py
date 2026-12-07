"""Build the cleaned SCC dataset (2011-2025): cases, interveners and counsel.

Inputs
------
  data/reclassify/scc_charter_review.csv     tiers and layers (scripts/reclassify_scc.py)
  data/reclassify/cache/docket_pages.jsonl   parties and counsel read from the SCC docket pages
  data/clean/review_names.xlsx               your corrections, if any (kept across runs)

Outputs (data/clean/)
---------------------
  cases.csv         one row per case (primary docket)
  interveners.csv   one row per intervener per case; joint filings are split into members
  counsel.csv       one row per lawyer per party per case, counsel and Ottawa agents
  review_names.xlsx three sheets to check by hand:
      joint_filings  how each joint filing was split into member organisations
      names          which spellings were merged under one canonical name
      types          the intervener_type of each canonical name

Checking review_names.xlsx
--------------------------
Fill in the yellow column only where you disagree; leave it blank to accept. Save the
file (keep .xlsx) and run the script again: your entries are kept on every run.

  joint_filings / split      "no" keeps the filing as one intervener; otherwise type the
                             members separated by " | "
  names / canonical          the name this spelling should be counted under; "yes"
                             accepts the name in the suggestion column, "no" rejects it
                             (the automatic result is kept)
  types / type               AG, government, Indigenous government, NGO, union, company,
                             individual or other
  "delete" in names/canonical or types/type leaves that intervener out of every table.
  Anonymous interveners (named only "A", "X", "K.W." ...) are always left out.

intervener_type
---------------
  AG          attorneys general (and a government appearing through its Minister of Justice)
  government  other public bodies: prosecution services, human rights and privacy
              commissions, ombudsmen, regulators, municipalities, school boards, tribunals
  Indigenous government
              First Nations, bands, tribal councils, Métis and Inuit governments
  NGO         associations, clinics, advocacy, professional and Indigenous representative
              organisations (Assembly of First Nations, Chiefs of Ontario ...)
  union       trade unions and bargaining agents
  company     businesses, including media companies and their subsidiaries
  individual  people intervening in their own name
  other       universities, and anything that fits nowhere else

The first three are government interveners (column `government` = 1); the count of
non-government interveners per case (`n_interveners_nongov`) leaves them all out.

How to run (PowerShell, from the repo root; no internet needed)
---------------------------------------------------------------
    uv run --python 3.12 --with openpyxl python scripts/build_dataset.py

See docs/CLEAN_DATASET.md.
"""
import csv
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVIEW_CSV = ROOT / "data" / "reclassify" / "scc_charter_review.csv"
DOCKET_CACHE = ROOT / "data" / "reclassify" / "cache" / "docket_pages.jsonl"
OUT_DIR = ROOT / "data" / "clean"
CASES_CSV = OUT_DIR / "cases.csv"
INTERVENERS_CSV = OUT_DIR / "interveners.csv"
COUNSEL_CSV = OUT_DIR / "counsel.csv"
NAMES_XLSX = OUT_DIR / "review_names.xlsx"

TYPES = ("AG", "government", "Indigenous government", "NGO", "union", "company", "individual", "other")
GOVERNMENT_TYPES = {"AG", "government", "Indigenous government"}
TYPE_ALIASES = {"indigenous": "Indigenous government", "gov": "government", "individuals": "individual",
                "companies": "company", "person": "individual"}

# Interveners granted anonymity ("A", "B", "X", "K.W."): no use for analysis, left out of every
# table. A name can also be dropped by typing "delete" in the names/canonical or types/type column.
ANONYMOUS = re.compile(r"[A-Z]\.?|(?:[A-Z]\.\s?){2,3}")      # "A", "X.", "K.W." (not "CBC")
DELETE = "delete"
AUTO_MERGE_MIN = 0.93     # similarity at which two spellings are merged without asking
SUGGEST_MIN = 0.82        # similarity at which a possible match is shown, not applied


# =============================================================================
# Names: cleaning and comparison keys
# =============================================================================

_TRANSLATE = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'", "“": '"',
                            "”": '"', "–": "-", "—": "-", " ": " "})


def clean_name(s) -> str:
    """Display form: one space, straight quotes, no stray commas."""
    s = str(s or "").translate(_TRANSLATE)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+,", ",", s)
    s = re.sub(r",(?:\s*,)+", ",", s)
    return s.strip(" ,;")


def fold(s: str) -> str:
    """Lower case without accents (Québec -> quebec)."""
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


_LEGAL_SUFFIX = {"inc", "ltd", "limited", "llp", "incorporated", "ltee"}


def name_key(s) -> str:
    """Comparison key: no accents, punctuation, leading 'The' or trailing 'Inc.'."""
    s = fold(clean_name(s)).replace("&", " and ").replace("'", "")
    s = re.sub(r"[^\w\s]|_", " ", s)
    toks = s.split()
    if toks[:1] == ["the"]:
        toks = toks[1:]
    while len(toks) > 1 and toks[-1] in _LEGAL_SUFFIX:
        toks.pop()
    return " ".join(toks)


_FILLER = {"of", "the", "for", "in", "and", "de", "du", "des", "la", "le", "l", "d", "et", "a", "on"}


_ACRONYM_PARENS = re.compile(r"\s*\([A-Z0-9][A-Z0-9&\-]{1,9}\)")


def compact_key(s) -> str:
    """name_key without small words, 'Inc.' or a bracketed acronym:
    'X (Ontario)' = 'X of Ontario'; 'Women's Legal Education and Action Fund Inc. (LEAF)' =
    'Women's Legal Education and Action Fund'."""
    s = _ACRONYM_PARENS.sub("", clean_name(s))
    return " ".join(t for t in name_key(s).split() if t not in _FILLER and t not in _LEGAL_SUFFIX)


_LEADING_ARTICLE = re.compile(r"^(?:the|la|le|les|l'|de l'|de la|du|des|et|and)\s*(?=[A-ZÀ-Ý])")


def clean_member(s) -> str:
    """A member cut out of a joint filing: no leading lower-case article
    ('la Fédération ...' -> 'Fédération ...', 'the Canadian Centre ...' -> 'Canadian Centre ...')."""
    return clean_name(_LEADING_ARTICLE.sub("", clean_name(s)))


def group_key(s) -> str:
    """compact_key with the words sorted: 'ARPA Canada (Association for Reformed Political
    Action)' and 'Association for Reformed Political Action (ARPA) Canada' coincide."""
    toks = set(compact_key(s).split())
    if "(" in str(s):          # an acronym spelt out in brackets: drop the acronym everywhere
        rest = toks - {fold(a) for a in re.findall(r"\b[A-Z]{2,}\b", str(s))}
        if len(rest) >= 3:
            toks = rest
    return " ".join(sorted(toks)) or name_key(s)


_JURIS = {"canada": "Canada", "ontario": "Ontario", "quebec": "Quebec",
          "british columbia": "British Columbia", "alberta": "Alberta", "saskatchewan": "Saskatchewan",
          "manitoba": "Manitoba", "new brunswick": "New Brunswick", "nova scotia": "Nova Scotia",
          "prince edward island": "Prince Edward Island", "newfoundland and labrador":
          "Newfoundland and Labrador", "newfoundland": "Newfoundland and Labrador",
          "northwest territories": "the Northwest Territories", "yukon": "Yukon", "nunavut": "Nunavut"}
_AG_RX = re.compile(r"^attorney general (?:of|for) (?:the )?(?:province of )?(.+?)(?: territory)?$")
_PG_RX = re.compile(r"^procureure? generale? (?:du|de la|de l|de) (.+)$")
_DPP_RX = re.compile(r"(?:director of public prosecutions?|public prosecution service)(?: of canada)?")
_DPCP_RX = re.compile(r"(?:director of criminal and penal prosecutions|directeur des poursuites criminelles"
                      r" et penales)(?: of quebec| du quebec)?")


def rule_canonical(name):
    """Fixed spellings for attorneys general and prosecution services, else None."""
    k = name_key(name)
    m = _AG_RX.match(k) or _PG_RX.match(k)
    if m and m.group(1) in _JURIS:
        return f"Attorney General of {_JURIS[m.group(1)]}", "attorney general"
    if _DPP_RX.fullmatch(k):
        return "Director of Public Prosecutions (Canada)", "federal prosecution service"
    if _DPCP_RX.fullmatch(k):
        return "Director of Criminal and Penal Prosecutions (Quebec)", "Quebec prosecution service"
    return None


# =============================================================================
# Joint filings: "A, B and C" -> [A, B, C]
# =============================================================================

# Head nouns that let a piece stand alone as an organisation. Place names and adjectives
# ("Canadian", "Legal") are deliberately absent: "Women's Legal Education and Action Fund"
# must not become "Women's Legal Education" + "Action Fund".
_ORG_WORDS = set("""association associations society societe societies council conseil clinic clinique
 centre center network reseau fund foundation fondation coalition league ligue alliance institute institut
 federation committee comite organization organisation services lawyers advocates avocats fellowship
 church eglise congress congres forum initiative watch union syndicat syndicats commission commissioner
 commissaire board tribunal agency office ministry government gouvernement assembly bar barreau inc ltd
 limited llp corporation corp company group groupe trust university universite college school ecole
 schools conference guild chamber project collective program programme bureau authority tribe tribes
 band journalists farmers producers workers employers publishers bishops nurses teachers senc
 congregation""".split())
_SPLIT_RX = re.compile(r"(,\s*and\s+|,\s*et\s+|,\s*|\s+and\s+|\s+et\s+)")
_ACRONYM = re.compile(r"\b[A-Z]{3,}\b")


# Single organisations whose names look like lists; never cut inside them.
_PROTECTED = re.compile(r"Society of Composers, Authors and Music Publishers of Canada|"
                        r"Communications, Energy and Paperworkers Union(?: of Canada)?|"
                        r"Centre for Innovation Law and Policy|"
                        r"Council of Canadians: Prairie and Northwest Territories Region|"
                        r"Alliance of Canadian Cinema, Television and Radio Artists|"
                        r"Fédération des femmes du Québec", re.I)


def _mask_parens(s: str):
    """Hide text inside brackets so 'Amnesty International (Canadian Section, English Branch)'
    is never cut at the comma (likewise the names in _PROTECTED)."""
    saved = []

    def keep(m):
        saved.append(m.group(0))
        return f"\x00{len(saved) - 1}\x00"
    s = _PROTECTED.sub(keep, s)
    return re.sub(r"\([^()]*\)", keep, s), saved


def _unmask(s: str, saved) -> str:
    while "\x00" in s:
        s = re.sub(r"\x00(\d+)\x00", lambda m: saved[int(m.group(1))], s)
    return s


def valid_member(piece: str, known: set) -> bool:
    """Could this piece stand alone as an intervener's name?"""
    p = re.sub(r"^the\s+", "", piece.strip(), flags=re.I)
    if not p or not (p[0].isupper() or p[0].isdigit()):
        return False
    k = name_key(p)
    if k in known or rule_canonical(p):
        return True
    words = re.sub(r"[^\w\s]|_", " ", fold(p).replace(".", "").replace("'", "")).split()
    if len(words) < 2:
        return bool(_ACRONYM.fullmatch(p))
    while len(words) > 2 and (words[-1].isdigit() or words[-1] == "no"):   # "First Nation #128"
        words.pop()
    if words[-1] in ("nation", "nations"):          # "Beaver Lake Cree Nation", not "First Nations Child"
        return True
    return bool(set(words) & _ORG_WORDS)


def split_joint(name: str, known: set) -> list[str]:
    """Split a joint filing into its members, choosing the cut that yields the most pieces
    that can each stand alone (ties: more pieces already seen alone in other cases).
    A name that cannot be cut that way is returned whole."""
    masked, saved = _mask_parens(clean_name(name))
    parts = _SPLIT_RX.split(masked)
    toks, delims = parts[0::2], parts[1::2]
    n = len(toks)
    if n == 1:
        return [clean_name(name)]

    def seg(i, j):
        s = toks[i]
        for t in range(i + 1, j):
            s += delims[t - 1] + toks[t]
        return _unmask(s, saved).strip()

    best = [None] * (n + 1)
    best[0] = (0, 0, [])
    for j in range(1, n + 1):
        for i in range(j):
            if best[i] is None:
                continue
            s = seg(i, j)
            if not valid_member(s, known):
                continue
            cand = (best[i][0] + 1, best[i][1] + (name_key(s) in known), best[i][2] + [s])
            if best[j] is None or cand[:2] > best[j][:2]:
                best[j] = cand
    if best[n] is None:
        return [clean_name(name)]
    return [clean_name(s) for s in best[n][2]]


def has_delimiter(name: str) -> bool:
    masked, _ = _mask_parens(name)
    return bool(re.search(r",|\s(?:and|et)\s", masked))


# =============================================================================
# Merging spellings
# =============================================================================

_PLACE = set("""canada canadian ontario quebec british columbia alberta saskatchewan manitoba brunswick
 nova scotia prince edward island newfoundland labrador northwest territories yukon nunavut toronto
 montreal vancouver ottawa winnipeg calgary edmonton halifax regina victoria west east north south coast
 national international bc local""".split())


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _places_differ(a: str, b: str) -> bool:
    """Both names mention a place the other lacks ('Alberta ... Commission' vs 'Ontario ...')."""
    ta, tb = set(a.split()), set(b.split())
    return bool((ta - tb) & _PLACE) and bool((tb - ta) & _PLACE) or \
        bool(((ta - tb) | (tb - ta)) & {"west", "east", "north", "south", "coast", "local", "national"})


def merge_names(counts: Counter) -> dict:
    """counts: display name -> number of cases.

    Returns {name: {"canonical", "how", "suggestion"}}. Spellings are merged when a rule
    gives the name (attorneys general, prosecution services), when they have the same
    words apart from small words, punctuation and accents, or when they are nearly
    identical (similarity >= AUTO_MERGE_MIN, same places named). Weaker matches are only
    suggested (shown in review_names.xlsx, not applied)."""
    groups = defaultdict(list)          # group key -> names
    how = {}
    for name in counts:
        r = rule_canonical(name)
        if r:
            groups["rule:" + r[0]].append(name)
            how[name] = r[1]
        else:
            groups[group_key(name)].append(name)

    def display(names):
        return max(names, key=lambda n: (counts[n], any(ord(c) > 127 for c in n), len(n), n))

    canon = {}
    for g, names in groups.items():
        canon[g] = g[5:] if g.startswith("rule:") else display(names)
        if not g.startswith("rule:") and len(names) > 1:
            for n in names:
                how.setdefault(n, "same words")
    total = {g: sum(counts[n] for n in names) for g, names in groups.items()}

    # candidate pairs share a distinctive word
    plain = [g for g in groups if not g.startswith("rule:")]
    df = Counter(t for g in plain for t in set(g.split()))
    index = defaultdict(set)
    for g in plain:
        for t in set(g.split()):
            if df[t] <= 40 and t not in _PLACE:
                index[t].add(g)
    pairs = set()
    for gs in index.values():
        gs = sorted(gs)
        for i, a in enumerate(gs):
            for b in gs[i + 1:]:
                pairs.add((a, b))

    parent = {g: g for g in groups}

    def find(g):
        while parent[g] != g:
            parent[g] = parent[parent[g]]
            g = parent[g]
        return g

    suggest = {}                         # smaller group -> (larger group, score)
    for a, b in pairs:
        score = similarity(a, b)
        ta, tb = set(a.split()), set(b.split())
        subset = (ta < tb or tb < ta) and min(len(ta), len(tb)) >= 2
        if score >= AUTO_MERGE_MIN and not _places_differ(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb if total[rb] < total[ra] else ra] = ra if total[rb] < total[ra] else rb
        elif score >= SUGGEST_MIN or (subset and score >= 0.6):
            small, big = (a, b) if total[a] < total[b] else (b, a)
            if small not in suggest or score > suggest[small][1]:
                suggest[small] = (big, score)

    # canonical of a merged cluster: the group with the most cases
    clusters = defaultdict(list)
    for g in groups:
        clusters[find(g)].append(g)
    out = {}
    for root, gs in clusters.items():
        head = max(gs, key=lambda g: (total[g], g))
        for g in gs:
            for n in groups[g]:
                h = how.get(n, "")
                if g != head:
                    h = f"similar ({similarity(g, head):.2f})"
                out[n] = {"canonical": canon[head], "how": h if canon[head] != n or h else "", "suggestion": ""}
    for small, (big, score) in suggest.items():
        if find(small) == find(big):
            continue
        target = canon[max(clusters[find(big)], key=lambda g: (total[g], g))]
        for n in groups[small]:
            if out[n]["canonical"] != target:
                out[n]["suggestion"] = f"{target} ({score:.2f})"
    for n, v in out.items():
        if v["canonical"] == n and v["how"] == "same words" and len(groups[group_key(n)]) == 1:
            v["how"] = ""
    return out


# =============================================================================
# intervener_type
# =============================================================================

def _rx(words: str):
    return re.compile(r"\b(?:" + words + r")\b")


_UNION_NOT = _rx(r"indians?|indian chiefs|civil liberties union|credit union|municipalities|municipalites|"
                 r"european union")
_UNION = _rx(r"union|unions|syndicat|syndicats|unifor|teamsters|labour congress|federation of labour|"
             r"federation des travailleurs|travailleuses|travailleurs|guild|police association|"
             r"police federation|teachers federation|teachers association|nurses union|united nurses|"
             r"public service alliance|professional institute of the public service|"
             r"confederation des syndicats|centrale des syndicats|crown attorneys association|"
             r"crowns attorneys association|federation autonome de l enseignement|federation des enseignants|"
             r"workers of america|seiu|longshore|employees union|general employees")
_GOV_NOT = _rx(r"international commission of jurists|association|federation of law societies|"
               r"commission nationale des parents|legal aid services programme|legal aid services program|"
               r"ecofiscal commission|reproduction rights agency")
_REGULATOR = _rx(r"law society|barreau|chambre des notaires|college of physicians|college of|ordre des")
_GOV = _rx(r"commission|commissioner|commissaire|ombudsman|ombudsperson|ministry|minister|ministere|"
           r"government|gouvernement|city of|ville de|town of|municipality|municipalite|county of|"
           r"board|commission scolaire|centre de services scolaire|tribunal|"
           r"agency|office of the|director of|directeur|directrice|registrar|public guardian|"
           r"childrens lawyer|police service|royal canadian mounted police|"
           r"correctional service|chief electoral officer|elections canada|in right of|his majesty|"
           r"her majesty|childrens aid society|legal aid|public prosecution|prosecution service|"
           r"auditor general|regie|conseil de la magistrature|judicial council|crown in right|"
           r"health authority|speaker of the|chief justice|in (?:his|her) capacity|agence|"
           r"institut national de sante publique|national inquiry")
_INDIGENOUS_NOT = _rx(r"assembly|federation|association|alliance|society|women|chiefs of ontario|union of|"
                      r"police chiefs")
_INDIGENOUS_NATION = _rx(r"first nations?|cree nation|nation government|indian band|band|metis nation|"
                         r"grand council of the crees|tribal council|makivik|nisgaa|metis settlement|"
                         r"metis settlements|tribe|tribes|council of the haida nation|mohawk council|nation|"
                         r"nunatsiavut government|anishinabeg|anishnawbek|nishnaabeg|migmaq|mikmaq|"
                         r"wetsuweten|hereditary chiefs|manitoba metis federation")
_NGO = _rx(r"association|associations|society|societe|societies|council|conseil|clinic|clinique|centre|"
           r"center|network|reseau|fund|foundation|fondation|coalition|league|ligue|alliance|institute|"
           r"institut|federation|committee|comite|organization|organisation|project|collective|services|"
           r"rights|droits|lawyers|advocates|avocats|fellowship|church|eglise|congress|congres|forum|"
           r"initiative|watch|assembly|chiefs|chamber|amnesty|amnistie|ecojustice|greenpeace|egale|"
           r"pen canada|pen international|leaf|women|womens|caucus|movement|mouvement|action|aid|refugees|"
           r"justice for|bureau|conference|conferences|academy|archdiocese|diocese|journalists|jurists|"
           r"accountants|monitoring|observatory|concertation|regroupement|mothers against|"
           r"dying with dignity|secretariat|innocence canada|canada without poverty|animal justice|"
           r"article 19|outlaws|qmunity|without poverty|inuit tapiriit kanatami|tunngavik|"
           r"group|groupe|program|programme|bishops")
_COMPANY = _rx(r"inc|ltd|limited|llp|corporation|corp|company|bank|banque|ltee|holdings|senc|"
               r"s e n c r l|s e n c|partnership|enterprises|industries")
_ACADEMIC = _rx(r"university|universite|college|faculty of law")
_NGO_STRONG = re.compile(_NGO.pattern.replace(r"group|groupe|", ""))


def classify(name: str) -> tuple[str, str, int]:
    """(intervener_type, rule, check) for a canonical name; check = 1 where the rule is a guess."""
    k = name_key(name)
    if re.match(r"attorney general|procureure? generale?", k) or "as represented by the minister of justice" in k \
            or k.startswith("minister of justice"):
        return "AG", "attorney general", 0
    if _INDIGENOUS_NATION.search(k) and not _INDIGENOUS_NOT.search(k):
        weak = not re.search(r"first nations?|band|tribal council|tribe|tribes|metis nation|metis settlements?|"
                             r"nation government|cree nation|grand council of the crees|mohawk council|"
                             r"government", k)
        return "Indigenous government", "Indigenous nation or government", int(weak)
    if _UNION.search(k) and not _UNION_NOT.search(k):
        return "union", "union words", 0
    if _REGULATOR.search(k) and not _rx(r"association|federation").search(k):
        return "government", "professional regulator", 1
    if _GOV.search(k) and not _GOV_NOT.search(k):
        return "government", "public body words", 0
    if _ACADEMIC.search(k) and not _NGO_STRONG.search(k):
        return "other", "university", 0
    raw = re.sub(r"[^\w\s]|_", " ", fold(clean_name(name)).replace(".", ""))
    if _COMPANY.search(raw) and not _NGO_STRONG.search(k):
        return "company", "company", 0
    if _NGO.search(k):
        return "NGO", "organisation words", 0
    if re.fullmatch(r"[A-Z][\w'\-]+(?: [A-Z][\w'\-]+)?, [A-Z][\w.'\- ]+", clean_name(name)) \
            or re.match(r"(?:the )?honourable ", k):
        return "individual", "individual?", 1
    return "other", "no rule matched", 1


# =============================================================================
# Counsel helpers
# =============================================================================

_HONORIFIC = re.compile(r"^(?:Q\.?\s?C\.?|K\.?\s?C\.?|Ad\.?\s?E\.?|c\.?\s?r\.?|LSM|S\.?C\.?|MSM|O\.?C\.?|"
                        r"C\.?M\.?|IPC|capc|Esq\.?|c\.?j\.?c\.?|Ph\.?\s?D\.?|LL\.?M\.?|Jr\.?|Sr\.?)$", re.I)
_HON_DISPLAY = {"qc": "Q.C.", "kc": "K.C.", "ade": "Ad. E.", "cr": "c.r."}


def split_honorifics(s: str) -> tuple[str, str]:
    """'Palbinder K. Shergill, Q.C.' -> ('Palbinder K. Shergill', 'Q.C.')

    Redacted names give ('', ''); a firm name in brackets after the lawyer is dropped."""
    s = clean_name(s)
    if re.search(r"redacted|caviard", s, re.I):
        return "", ""
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)
    parts = [p.strip() for p in s.split(",")]
    name, hon = parts[0], [p for p in parts[1:] if p]
    rest = [p for p in hon if not _HONORIFIC.match(p)]
    if rest:                              # a comma that is not an honorific: keep the name whole
        return s, ""
    m = re.match(r"^(.*?)\s+((?:Q\.C\.|K\.C\.|Ad\. ?E\.|c\.r\.)\s*)+$", name)
    if m:
        name, hon = m.group(1), hon + [m.group(2).strip()]
    hon = [_HON_DISPLAY.get(re.sub(r"[.\s]", "", h).lower(), h) for h in hon]
    return name.strip(), ", ".join(hon)


_ADDRESS = re.compile(r"^\d|^(?:suite|bureau|p\.?\s?o\.? box|c\.p\.|case postale)\b|"
                      r"\b(?:street|avenue|road|boulevard|blvd|rue|suite|floor|étage)\b", re.I)
_FIRMLIKE = re.compile(r"\b(?:llp|law|avocats|s\.e\.n|inc|associ|barristers|lawyers|legal|counsel|clinic|"
                       r"attorney|ministry|department|justice|commission|chambers|s\.r\.l|lawyer)", re.I)


def clean_firm(firm: str) -> str:
    """The docket shows the first address line where a lawyer has no firm name."""
    f = clean_name(firm)
    if _ADDRESS.search(f) and not _FIRMLIKE.search(f):
        return ""
    return f


def city_display(cities: Counter) -> dict:
    """Montreal / Montréal -> the more common spelling."""
    by = defaultdict(Counter)
    for c, n in cities.items():
        by[fold(c)][c] += n
    return {c: max(v, key=lambda x: (v[x], any(ord(ch) > 127 for ch in x)))
            for k, v in by.items() for c in v}


# =============================================================================
# The review workbook
# =============================================================================

SHEETS = {
    "joint_filings": (["filing_name", "n_cases", "auto_split", "split", "notes", "example_docket"],
                      "filing_name", ("split", "notes")),
    "names": (["status", "raw_name", "n_cases", "how", "auto_canonical", "suggestion", "canonical", "notes",
               "example_docket"], "raw_name", ("canonical", "notes")),
    "types": (["check", "canonical", "n_cases", "n_cases_charter", "auto_type", "rule", "type", "notes",
               "example_docket"], "canonical", ("type", "notes")),
}
WIDTHS = {"filing_name": 70, "auto_split": 70, "split": 40, "raw_name": 50, "auto_canonical": 45,
          "suggestion": 45, "canonical": 45, "notes": 30, "how": 16, "rule": 26, "type": 20,
          "auto_type": 20, "status": 11}


def read_manual() -> dict:
    """{sheet: {key: {column: value}}} from an existing review_names.xlsx."""
    out = {s: {} for s in SHEETS}
    if not NAMES_XLSX.exists():
        return out
    from openpyxl import load_workbook
    wb = load_workbook(NAMES_XLSX, read_only=True, data_only=True)
    for sheet, (cols, key, manual) in SHEETS.items():
        if sheet not in wb.sheetnames:
            continue
        rows = wb[sheet].iter_rows(values_only=True)
        header = [str(h or "") for h in next(rows, [])]
        for r in rows:
            d = dict(zip(header, r))
            k = clean_name(d.get(key) or "")
            vals = {c: str(d.get(c) or "").strip() for c in manual}
            if k and any(vals.values()):
                out[sheet][k] = vals
    return out


def write_review(sheets: dict):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    yellow = PatternFill("solid", fgColor="FFF2CC")
    wb = Workbook()
    wb.remove(wb.active)
    for sheet, (cols, key, manual) in SHEETS.items():
        ws = wb.create_sheet(sheet)
        ws.append(cols)
        for r in sheets[sheet]:
            ws.append([r.get(c, "") for c in cols])
        for i, c in enumerate(cols, 1):
            cell = ws.cell(row=1, column=i)
            cell.font = Font(bold=True)
            ws.column_dimensions[get_column_letter(i)].width = WIDTHS.get(c, 10)
            if c in manual:
                cell.fill = yellow
                for row in range(2, ws.max_row + 1):
                    ws.cell(row=row, column=i).fill = yellow
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=cols[cell.column - 1] in
                                           ("filing_name", "auto_split", "split"))
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        wb.save(NAMES_XLSX)
    except PermissionError:
        sys.exit(f"Close {NAMES_XLSX.name} in Excel and run again.")


# =============================================================================
# Build
# =============================================================================

def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def load_inputs():
    for p in (REVIEW_CSV, DOCKET_CACHE):
        if not p.exists():
            sys.exit(f"{_rel(p)} not found: run scripts/reclassify_scc.py first.")
    with REVIEW_CSV.open(encoding="utf-8-sig", newline="") as fh:
        cases = list(csv.DictReader(fh))
    cache = {}
    for line in DOCKET_CACHE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            cache[str(d["docket"])] = d
    return cases, cache


def write_csv(path: Path, rows: list[dict], cols: list[str]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


CASE_COLS = ["docket", "all_dockets", "case_name", "citation", "decision_date", "year", "layer", "tier",
             "charter_sections_docket", "charter_sections_cited", "short_judgment", "in_old_402", "n_filings",
             "n_interveners", "n_interveners_excl_ag", "n_interveners_nongov", "url", "docket_url"]
INTERVENER_COLS = ["docket", "citation", "year", "layer", "filing_id", "filing_name", "joint", "intervener_raw",
                   "intervener", "intervener_type", "government"]
COUNSEL_COLS = ["docket", "citation", "year", "layer", "party", "party_role", "filing_id", "role", "lawyer",
                "honorifics", "firm", "city"]


def build():
    cases, cache = load_inputs()
    manual = read_manual()

    # ---- cases and filings
    case_rows, filings = [], []          # filings: (case, filing_id, name)
    anonymous_filings = []
    for c in cases:
        d = str(c["docket"]).strip()
        tier = (c.get("manual_tier") or "").strip().lower() or c["suggested_tier"]
        row = {
            "docket": d, "all_dockets": c.get("all_dockets", ""), "case_name": c["case_name"],
            "citation": c["citation"], "decision_date": c["decision_date"], "year": c["decision_date"][:4],
            "layer": c["layer"] or "outside", "tier": tier,
            "charter_sections_docket": c.get("sections_docket", ""),
            "charter_sections_cited": c.get("sections_statutes", ""),
            "short_judgment": c.get("short_judgment", ""), "in_old_402": c.get("in_old_402", ""),
            "url": c.get("url", ""), "docket_url": c.get("docket_url", ""),
        }
        case_rows.append(row)
        page = cache.get(d, {})
        names = [clean_name(p["name"]) for p in page.get("parties", [])
                 if p.get("role") == "Intervener" and not p["name"].strip().endswith("-")]
        anonymous_filings.extend((d, n) for n in names if ANONYMOUS.fullmatch(n))
        names = [n for n in names if not ANONYMOUS.fullmatch(n)]
        for i, n in enumerate(names, 1):
            filings.append((row, f"{d}-{i:02d}", n))

    # ---- split joint filings
    known = {name_key(n) for _, _, n in filings if not has_delimiter(n)}
    known |= {name_key(clean_member(x)) for v in manual["joint_filings"].values()
              for x in v.get("split", "").split("|") if x.strip() and v["split"].lower() != "no"}
    filing_cases = Counter(n for _, _, n in filings)
    filing_example = {n: r["docket"] for r, _, n in filings}
    members_of, joint_rows = {}, []
    for n in filing_cases:
        auto = [clean_member(x) for x in split_joint(n, known)]
        m = manual["joint_filings"].get(n, {})
        override = m.get("split", "")
        if override.lower() == "no":
            final = [n]
        elif override:
            final = [clean_member(x) for x in override.split("|") if x.strip()]
        else:
            final = auto
        members_of[n] = final
        if len(auto) > 1 or has_delimiter(n) or override:
            joint_rows.append({"filing_name": n, "n_cases": filing_cases[n],
                               "auto_split": " | ".join(auto) if len(auto) > 1 else "(kept whole)",
                               "split": override, "notes": m.get("notes", ""), "example_docket": filing_example[n]})
    joint_rows.sort(key=lambda r: (r["auto_split"] == "(kept whole)", -r["n_cases"], r["filing_name"]))

    # ---- merge spellings
    member_cases = Counter()
    for r, fid, n in filings:
        for m in set(members_of[n]):
            member_cases[m] += 1
    merged = merge_names(member_cases)
    canonical = {}
    for n, v in merged.items():
        o = manual["names"].get(n, {}).get("canonical", "").strip()
        if o.lower() == "yes" and v["suggestion"]:
            o = re.sub(r"\s\(\d\.\d\d\)$", "", v["suggestion"])
        if o.lower() == DELETE:
            canonical[n] = DELETE
        else:
            canonical[n] = clean_name(o) if o and o.lower() not in ("yes", "no") else v["canonical"]
    example = {}
    for r, fid, n in filings:
        for m in members_of[n]:
            example.setdefault(m, r["docket"])
    groups = defaultdict(list)
    for n in merged:
        groups[canonical[n]].append(n)
    names_rows = []
    for n, v in merged.items():
        o = manual["names"].get(n, {})
        status = ("merged" if len(groups[canonical[n]]) > 1 or canonical[n] != n
                  else "suggestion" if v["suggestion"] else "single")
        names_rows.append({"status": status, "raw_name": n, "n_cases": member_cases[n], "how": v["how"],
                           "auto_canonical": v["canonical"], "suggestion": v["suggestion"],
                           "canonical": o.get("canonical", ""), "notes": o.get("notes", ""),
                           "example_docket": example.get(n, "")})
    order = {"merged": 0, "suggestion": 1, "single": 2}
    names_rows.sort(key=lambda r: (order[r["status"]], canonical[r["raw_name"]].casefold(), -r["n_cases"]))

    # ---- types
    canon_cases, canon_charter = Counter(), Counter()
    for r, fid, n in filings:
        for c in {canonical[m] for m in members_of[n]} - {DELETE}:
            canon_cases[c] += 1
            canon_charter[c] += r["layer"] == "charter"
    type_of, types_rows, bad_types = {}, [], []
    for c in canon_cases:
        auto, rule, check = classify(c)
        o = manual["types"].get(c, {})
        t = o.get("type", "").strip()
        tl = TYPE_ALIASES.get(t.lower(), t).lower()
        tt = next((x for x in TYPES + (DELETE,) if x.lower() == tl), None) if t else None
        if t and not tt:
            bad_types.append(f"{c}: {t}")
        type_of[c] = tt or auto
        types_rows.append({"check": 0 if tt else check, "canonical": c, "n_cases": canon_cases[c],
                           "n_cases_charter": canon_charter[c], "auto_type": auto, "rule": rule,
                           "type": t, "notes": o.get("notes", ""),
                           "example_docket": example.get(groups[c][0], "") if groups.get(c) else ""})
    types_rows.sort(key=lambda r: (-r["check"], -r["n_cases_charter"], -r["n_cases"], r["canonical"]))

    # ---- interveners.csv
    int_rows = []
    per_case = defaultdict(lambda: {"filings": set(), "members": set(), "non_ag": set(), "nongov": set()})
    removed = set()                         # (docket, filing name) with no member left
    for r, fid, n in filings:
        mem = [m for m in members_of[n] if canonical[m] != DELETE and type_of[canonical[m]] != DELETE]
        if not mem:
            removed.add((r["docket"], n))
            continue
        seen = set()
        for m in mem:
            c = canonical[m]
            if c in seen:
                continue                    # the same organisation twice in one filing
            seen.add(c)
            int_rows.append({"docket": r["docket"], "citation": r["citation"], "year": r["year"],
                             "layer": r["layer"], "filing_id": fid, "filing_name": n,
                             "joint": int(len(mem) > 1), "intervener_raw": m, "intervener": c,
                             "intervener_type": type_of[c], "government": int(type_of[c] in GOVERNMENT_TYPES)})
            pc = per_case[r["docket"]]
            pc["filings"].add(fid)
            pc["members"].add(c)
            if type_of[c] != "AG":
                pc["non_ag"].add(c)
            if type_of[c] not in GOVERNMENT_TYPES:
                pc["nongov"].add(c)
    for row in case_rows:
        pc = per_case.get(row["docket"])
        row["n_filings"] = len(pc["filings"]) if pc else 0
        row["n_interveners"] = len(pc["members"]) if pc else 0
        row["n_interveners_excl_ag"] = len(pc["non_ag"]) if pc else 0
        row["n_interveners_nongov"] = len(pc["nongov"]) if pc else 0

    # ---- counsel.csv (every party, so Ottawa agents of appellants and respondents are there too)
    filing_id_of = {(r["docket"], n): fid for r, fid, n in filings if (r["docket"], n) not in removed}
    raw_counsel, unmatched, cities = [], Counter(), Counter()
    for row in case_rows:
        page = cache.get(row["docket"], {})
        roles = {clean_name(p["name"]): p["role"] for p in page.get("parties", [])}
        roles_by_key = {name_key(k): v for k, v in roles.items()}
        for entry in page.get("counsel", []):
            party = clean_name(entry.get("party", ""))
            if (row["docket"], party) in removed or (roles.get(party) == "Intervener" and ANONYMOUS.fullmatch(party)):
                continue
            prole = roles.get(party) or roles_by_key.get(name_key(party), "")
            if not prole:                 # amici curiae, and main parties the page parser missed
                unmatched[row["docket"]] += 1
                prole = "unknown"
            firm = clean_firm(entry.get("firm", ""))
            city = clean_name(entry.get("city", ""))
            if city:
                cities[city] += 1
            for lawyer in entry.get("names", []):
                name, hon = split_honorifics(lawyer)
                if not name:
                    continue
                raw_counsel.append({"docket": row["docket"], "citation": row["citation"], "year": row["year"],
                                    "layer": row["layer"], "party": party, "party_role": prole,
                                    "filing_id": filing_id_of.get((row["docket"], party), ""),
                                    "role": entry.get("role", ""), "lawyer": name, "honorifics": hon,
                                    "firm": firm, "city": city})
    cmap = city_display(cities)
    for r in raw_counsel:
        r["city"] = cmap.get(r["city"], r["city"])

    # ---- write
    write_csv(CASES_CSV, case_rows, CASE_COLS)
    write_csv(INTERVENERS_CSV, int_rows, INTERVENER_COLS)
    write_csv(COUNSEL_CSV, raw_counsel, COUNSEL_COLS)
    write_review({"joint_filings": joint_rows, "names": names_rows, "types": types_rows})

    # ---- report
    print(f"Wrote {_rel(CASES_CSV)} ({len(case_rows)} cases), {_rel(INTERVENERS_CSV)} ({len(int_rows)} rows), "
          f"{_rel(COUNSEL_CSV)} ({len(raw_counsel)} rows)\n")
    split_n = sum(1 for n in filing_cases if len(members_of[n]) > 1)
    print(f"Intervener filings: {len(filings)} ({len(filing_cases)} distinct names); joint filings split: {split_n}")
    print(f"Distinct spellings: {len(merged)} -> canonical names: {len(canon_cases)}")
    print(f"  merged automatically: {sum(1 for r in names_rows if r['status'] == 'merged')} spellings; "
          f"suggestions not applied: {sum(1 for r in names_rows if r['status'] == 'suggestion')}")
    for layer in ("charter", "constitutional"):
        tc = Counter(r["intervener_type"] for r in int_rows if r["layer"] == layer)
        print(f"  {layer} layer by type: " + ", ".join(f"{t} {tc[t]}" for t in TYPES))
    print(f"Types to check (check = 1): {sum(r['check'] for r in types_rows)}")
    if anonymous_filings:
        print(f"Anonymous interveners left out: {len(anonymous_filings)} "
              f"({'; '.join(f'{d} {n}' for d, n in anonymous_filings)})")
    if removed:
        print(f"Filings left out by 'delete': {len(removed)} ({'; '.join(f'{d} {n}' for d, n in sorted(removed))})")
    if bad_types:
        print("Warning: unrecognised type (use " + ", ".join(TYPES) + "): " + "; ".join(bad_types))
    if unmatched:
        print(f"Counsel entries whose party is not in the party list: {sum(unmatched.values())} "
              f"(dockets {', '.join(list(unmatched)[:8])}{'...' if len(unmatched) > 8 else ''})")
    no_party = sum(1 for r in case_rows if r["docket"] not in cache)
    if no_party:
        print(f"Cases without a saved docket page: {no_party}")
    print(f"\nNext: open {_rel(NAMES_XLSX)}, fill in the yellow column only where you disagree, save, run again.")


if __name__ == "__main__":
    build()
