"""Read what the SCC decided about each intervener's oral argument, from a docket.

Pure functions (no network, no database). Input is the docket's list of proceedings as
returned by scc_tracker.parse_proceedings ([{"date", "text"}], oldest first) plus a
"roster" of the case's interveners: {filing_key: [name, other spelling, ...]}.

Where the rulings are on the docket
-----------------------------------
The Court's orders are copied in full into the docket entries, e.g.

  "Decision on the motion for leave to intervene, Côt, UPON APPLICATIONS by ... IT IS HEREBY
   ORDERED THAT: ... The Attorney General of Canada, ... are each granted permission to present
   oral argument not exceeding ten (10) minutes at the hearing of the appeal.All other
   interveners or groups of interveners are each granted permission to present oral argument
   not exceeding five (5) minutes ..."                                       (41979, 2026)
  "Order by, CJ, FURTHER TO THE ORDER dated ... IT IS HEREBY FURTHER ORDERED THAT: ...
   4. The factums of the SEIU-West, ... will be considered without the need for oral argument."
                                                                            (35423, 2014)
  "... The decision with respect to the requests to present oral argument is deferred to a
   date following receipt and consideration of the written arguments ..."  (37748, 2018)

Before about 2019 the Court usually deferred the oral-argument question at the leave stage
and decided it in a later "Order by"; since then it is mostly decided in the leave order.
A later ruling replaces an earlier one (e.g. 38663: 5 minutes, varied to 15).

Interveners also file a "Notice of appearance" saying who will argue ("... will present oral
argument" / "... rely on written submissions only"), with the filer's name after the last
" | ". That is used as a second source when no ruling is found.

The SCC's intervention pilot (hearings after 12 April 2027) makes oral argument something
an intervener must ask for and justify, at 5-10 minutes, with an optional in-person
appearance. Wording that mentions in-person or video appearance is kept (kind "mode") so
that the new orders can be read as soon as they appear.
"""
import re
import unicodedata

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "twenty-five": 25, "thirty": 30, "forty": 40, "forty-five": 45, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}


def minutes_in(text: str):
    """First number of minutes in the text: 'ten (10) minutes' / '10 minutes' / 'ten minutes'."""
    m = re.search(r"\((\d{1,3})\)\s*minutes", text, re.I)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(\d{1,3})\s*minutes", text, re.I)
    if m:
        return int(m.group(1))
    m = re.search(r"\b([a-z]+(?:-[a-z]+)?)\s+minutes", text, re.I)
    if m and m.group(1).lower() in _WORD_NUMBERS:
        return _WORD_NUMBERS[m.group(1).lower()]
    return None


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------
def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


def name_key(s) -> str:
    """Comparison form: no accents, punctuation, '(jointly)' or leading 'the';
    'Attorney General for X' = 'Attorney General of X'."""
    s = _fold(str(s or "")).replace("&", " and ")
    s = re.sub(r"[’‘'`´]", " ", s)   # "l’Association" -> "l Association"; "Lawyers’" -> "Lawyers"
    s = re.sub(r"\(\s*jointly\s*\)|\bjointly\b", " ", s)
    s = re.sub(r"[^\w\s]|_", " ", s)
    s = re.sub(r"\battorney general for\b", "attorney general of", " ".join(s.split()))
    s = re.sub(r"^the ", "", s)
    return s.strip()


def name_variants(name) -> list[str]:
    """name_key plus looser forms that orders often use: without a bracketed acronym or branch
    ('Canadian Council of Muslim Women (CCMW)', 'Amnesty International Canada (English Branch)'),
    without a trailing ' - Canada' ('Defence for Children International - Canada'), and without
    a final plural 's' ('Egale Canada Human Rights Trusts')."""
    raw = str(name or "")
    forms = {name_key(raw), name_key(re.sub(r"\([^)]*\)", " ", raw))}
    m = re.fullmatch(r"\s*([^,]+),\s*([^,]+?)\s*", raw)   # an individual: "Gabriel, Sylvie" -> "Sylvie Gabriel"
    if m and len(m.group(1).split()) <= 3 and len(m.group(2).split()) <= 3:
        forms.add(name_key(f"{m.group(2)} {m.group(1)}"))
    forms.add(name_key(re.sub(r"\s+[-–—]\s*canada\s*$", "", re.sub(r"\([^)]*\)", " ", raw), flags=re.I)))
    for f in list(forms):
        if f.endswith("s") and len(f.split()[-1]) > 4:
            forms.add(f[:-1])
        trimmed = re.sub(r"\s+(?:inc|ltd|limited|incorporated|ltee)$", "", f)
        if trimmed != f:
            forms.add(trimmed)
    return [f for f in forms if len(f) >= 4]


def find_named(text: str, keys: dict) -> set:
    """Filing keys whose name appears in the text. keys: {filing_key: [name_key, ...]}.
    Where one matched name lies inside a longer matched name (e.g. a member inside its
    group's name), only the longer one counts."""
    hay = f" {name_key(text)} "
    spans = []
    for fk, names in keys.items():
        for nk in names:
            if len(nk) < 4:
                continue
            start = hay.find(f" {nk} ")
            while start != -1:
                spans.append((start, start + len(nk) + 2, fk))
                start = hay.find(f" {nk} ", start + 1)
    spans.sort(key=lambda x: x[0] - x[1])  # longest first
    taken, found = [], set()
    for a, b, fk in spans:
        if any(a >= x and b <= y and fk != f for x, y, f in taken):
            continue
        taken.append((a, b, fk))
        found.add(fk)
    return found


# ---------------------------------------------------------------------------
# Rulings
# ---------------------------------------------------------------------------
_RULING_HEAD = re.compile(r"^(?:Decision on|Order by|Order on|Order\b)")
_SPLIT = re.compile(r"(?<=[.:])(?=[A-Z0-9(])|(?<=\.)(?<![\s.]\d\.)(?<!^\d\.)\s+(?=(?:The|All|IT|AND|Pursuant|Interveners?|Leave|"
                    r"Furthermore|To the extent|In addition|\d+\.)\s)")


def split_sentences(text: str) -> list[str]:
    """Docket orders run sentences together ('...dismissed.Interveners shall ...'); on newer
    pages each paragraph is a separate line, joined with ' | ' by scc_tracker.parse_proceedings."""
    out = []
    # a ' | ' that falls mid-sentence ("the Attorney General of | Ontario") is only a line break
    text = re.sub(r"(?<![.;:])\s+\|\s+(?=[a-z(]|[A-Z][a-z]+\b(?! THE\b))", " ", text)
    for part in text.split(" | "):
        out += [s.strip() for s in _SPLIT.split(part) if s and s.strip()]
    return out


_WRITTEN = re.compile(r"without the need for oral argument|consider the written submissions|"
                      r"written submissions only|requests? (?:to|for permission to) present oral argument "
                      r"(?:is|are) (?:denied|dismissed|refused)|not (?:be )?(?:granted|permitted) "
                      r"(?:permission )?to present oral argument", re.I)
_GRANT = re.compile(r"\b(?:granted|permitted|allowed|given)\b[^.;]{0,80}?\boral (?:argument|submission)s?|"
                    r"additional[^.;]{0,30}minutes of oral argument|granted leave, to make oral argument", re.I)
_DEFERRED = re.compile(r"oral argument[^.]{0,80}\bdeferred|deferred[^.]{0,120}oral argument", re.I)
_MODE = re.compile(r"\bin[- ]person\b|videoconferenc|\bvirtual(?:ly)?\b|\bzoom\b|\bremotely\b", re.I)
_MOTION_HEARING = re.compile(r"hearing of the (?:\w+ ){0,3}motion", re.I)
_ALL_OTHER = re.compile(r"\ball (?:the )?other\b", re.I)
_IMPLICIT = re.compile(r"\bsaid\b|\bthe interveners?\b|\bgroups? of interveners\b|\binterveners? (?:is|are)\b|"
                       r"\beach of the interveners\b|\bthe two interveners\b", re.I)
_PARTY = re.compile(r"\b(?:appellants?|respondents?|applicants?)\b", re.I)
_REFUSED = re.compile(r"\b(?:dismissed|denied|refused)\b", re.I)


def classify(sentence: str):
    """{"kind": grant|written|deferred|mode, "minutes", "additional", "scope": named|all_other|implicit}
    or None when the sentence is not a ruling on an intervener's oral argument."""
    s = sentence
    if _MOTION_HEARING.search(s):
        return None  # time at the hearing of a motion, not of the appeal
    if _WRITTEN.search(s):
        kind = "written"
    elif _DEFERRED.search(s):
        kind = "deferred"
    elif _GRANT.search(s):
        kind = "grant"
    elif _MODE.search(s):
        kind = "mode"
    else:
        return None
    scope = "all_other" if _ALL_OTHER.search(s) else ("implicit" if _IMPLICIT.search(s) else "named")
    return {"kind": kind, "scope": scope,
            "minutes": minutes_in(s) if kind == "grant" else (0 if kind == "written" else None),
            "additional": kind == "grant" and bool(re.search(r"\badditional\b[^.;]{0,40}\bminutes\b", s, re.I))}


_STATED = re.compile(r"\b(?:said|the|these|all)\s+(?:[a-z]+(?:-[a-z]+)?\s+)?\((\d{1,3})\)\s+(?:interveners|intervenors)", re.I)
_DOCKET_NO = re.compile(r"\((\d{5})\)")


def stated_count(sentence: str):
    """Number of interveners the order itself states ('The said ten (10) interveners ...'), or None."""
    m = _STATED.search(sentence)
    return int(m.group(1)) if m else None


def other_dockets(text: str, docket: str) -> list[str]:
    """Other SCC docket numbers named in an order: appeals heard together, whose interveners
    are counted in the order's stated number but are not interveners in this docket."""
    return sorted({d for d in _DOCKET_NO.findall(text) if d != docket})


_FILLER = {"of", "the", "for", "and", "de", "des", "du", "la", "le", "l", "d", "et", "a", "en", "in", "s",
           "inc", "ltd", "limited", "jointly", "canada", "ontario", "quebec"}


def _tokens(s: str) -> set:
    return {t for t in name_key(s).split() if t not in _FILLER}


def fuzzy_missing(clause: str, roster: dict, candidates: set, wanted: int) -> set:
    """When an order says "the said N interveners" and fewer than N were matched by name, look for
    the missing ones among the applicants listed in the order, allowing small spelling differences
    ("Associaton", "Longueil", "the Criminal Lawyers' Association" for "... of Ontario"). Accepted
    only if exactly the number of missing interveners is found; never for Attorneys General."""
    if wanted <= 0:
        return set()
    hay = _tokens(clause)
    hits = set()
    for fk in candidates:
        names = roster.get(fk, [])
        if any(re.search(r"attorney general|procureur", n, re.I) for n in names):
            continue
        for n in names:
            toks = _tokens(n)
            if len(toks) >= 2 and len(toks & hay) / len(toks) >= 0.75:
                hits.add(fk)
                break
    return hits if len(hits) == wanted else set()


def _head(text: str) -> str:
    return text.split(",")[0].strip()


def oral_rulings(proceedings: list[dict], roster: dict) -> tuple[dict, list[dict]]:
    """Latest ruling per filing, plus an audit row per ruling sentence.

    Returns (by_filing, audit):
      by_filing: {filing_key: {"status": oral|written_only|deferred, "minutes", "date",
                               "source", "scope", "sentence"}}
      audit:     [{"date", "source", "kind", "scope", "minutes", "filings": [...], "sentence"}]
    """
    keys = {fk: sorted({v for n in names for v in name_variants(n)}) for fk, names in roster.items()}
    state, audit = {}, []

    for e in proceedings:
        text = e["text"]
        head = _head(text)
        if not _RULING_HEAD.match(head):
            continue
        if not re.search(r"oral|written submissions|in[- ]person|videoconferenc", text, re.I):
            continue
        sentences = split_sentences(text)
        refused = set()
        for s in sentences:
            if _REFUSED.search(s) and re.search(r"intervene", s, re.I) and not re.search(r"oral", s, re.I):
                refused |= find_named(s, keys)
        participants = find_named(text, keys) - refused
        # "The said interveners" refers to those whose motions this order grants; others named in the
        # order (e.g. Attorneys General intervening as of right) are not part of it.
        granted = set()
        for s in sentences:
            if (re.search(r"leave to intervene", s, re.I) and re.search(r"\bgranted\b", s, re.I)
                    and not _REFUSED.search(s)):
                granted |= find_named(s, keys)
        granted -= refused
        # the applicants this order deals with: "UPON APPLICATION(S) by X, Y ... for leave to intervene"
        applicants, upon_text = set(), ""
        for s in sentences:
            if re.search(r"UPON (?:APPLICATIONS?|REQUESTS?|MOTIONS?)\b", s) and re.search(r"intervene", s, re.I):
                applicants |= find_named(s, keys)
                upon_text += " " + s
        applicants -= refused
        assigned = set()
        ruled = False
        last_granted = set()   # interveners named in the latest "motion(s) for leave ... granted" sentence

        for s in sentences:
            if (re.search(r"leave to intervene", s, re.I) and re.search(r"\bgranted\b", s, re.I)
                    and not _REFUSED.search(s)):
                last_granted = find_named(s, keys) - refused
            c = classify(s)
            if not c:
                continue
            named = find_named(s, keys)
            if named:
                targets, scope = named, "named"
            elif c["scope"] == "all_other":
                targets, scope = set(keys) - assigned - refused, "all_other"
            elif c["scope"] == "implicit":
                subject = re.split(r"\b(?:granted|permitted|allowed|given|will be considered|deferred)\b", s)[0]
                if _PARTY.search(subject) and not re.search(r"intervener", subject, re.I):
                    continue  # time for the appellant or respondent
                targets = ((last_granted - assigned) or (applicants - assigned) or (granted - assigned)
                           or (participants - assigned))
                scope = "implicit"
                n_stated = stated_count(s)
                if n_stated and len(targets) < n_stated and upon_text:
                    extra = fuzzy_missing(upon_text, roster, set(keys) - targets - assigned - refused - set(state),
                                          n_stated - len(targets))
                    if extra:
                        targets, scope = targets | extra, "implicit+fuzzy"
                if not targets and not participants:
                    targets, scope = {fk for fk in keys if state.get(fk, {}).get("status") in (None, "deferred")}, \
                        "implicit_all"
            else:
                continue  # no intervener named: a ruling for the parties, or a name we could not read

            audit.append({"date": e["date"], "source": head, "kind": c["kind"], "scope": scope,
                          "minutes": c["minutes"], "filings": sorted(targets), "sentence": s[:600],
                          "stated": stated_count(s), "entry_text": text})
            if c["kind"] == "mode":
                continue
            ruled = True
            assigned |= targets
            for fk in targets:
                prev = state.get(fk)
                if c["kind"] == "deferred":
                    if prev is None:
                        state[fk] = {"status": "deferred", "minutes": None, "date": e["date"],
                                     "source": head, "scope": scope, "sentence": s[:600]}
                    continue
                minutes = c["minutes"]
                if c["kind"] == "grant" and c["additional"]:
                    base = prev.get("minutes") if prev and prev.get("status") == "oral" else None
                    minutes = (base + minutes) if (base is not None and minutes is not None) else None
                state[fk] = {"status": "oral" if c["kind"] == "grant" else "written_only",
                             "minutes": minutes, "date": e["date"], "source": head, "scope": scope,
                             "sentence": s[:600]}

        # "UPON REQUEST by the intervener X ... for permission to present oral argument ... pursuant
        #  to Rule 71(3) ...; IT IS HEREBY ORDERED THAT: The motion is granted." (38663, 2020)
        if (not ruled and re.search(r"permission to present oral argument", text, re.I)
                and re.search(r"(?:the )?motion is granted\.?\s*(?:\|\s*)?(?:Granted)?\s*$", text, re.I)
                and not re.search(r"deferred", text, re.I)):
            targets = participants
            for fk in targets:
                state[fk] = {"status": "oral", "minutes": None, "date": e["date"], "source": head,
                             "scope": "motion_granted", "sentence": "Motion (incl. oral argument) granted"}
            if targets:
                audit.append({"date": e["date"], "source": head, "kind": "grant", "scope": "motion_granted",
                              "minutes": None, "filings": sorted(targets),
                              "sentence": "Motion (incl. oral argument) granted", "stated": None,
                              "entry_text": text})
    return state, audit


# ---------------------------------------------------------------------------
# Notices of appearance
# ---------------------------------------------------------------------------
_WRITTEN_NOTICE = re.compile(r"written submissions only|rely on (?:its |their |the )?written|"
                             r"will not (?:be )?present(?:ing)? (?:any )?oral", re.I)


def appearance_notices(proceedings: list[dict], roster: dict) -> dict:
    """{filing_key: {"notice": oral|written_only|filed, "mode": in_person|virtual|"", "date"}}
    from the interveners' notices of appearance (filer named after the last ' | ')."""
    keys = {fk: sorted({v for n in names for v in name_variants(n)}) for fk, names in roster.items()}
    out = {}
    for e in proceedings:
        text = e["text"]
        if not text.startswith("Notice of appearance") or " | " not in text:
            continue
        body, _, filer = text.rpartition(" | ")
        found = find_named(filer, keys)
        if not found:
            continue
        if _WRITTEN_NOTICE.search(body):
            notice = "written_only"
        elif re.search(r"oral|will (?:be )?present|submissions", body, re.I):
            notice = "oral"
        else:
            notice = "filed"
        mode = ("in_person" if re.search(r"\bin[- ]person\b|in the courtroom", body, re.I) else
                "virtual" if re.search(r"zoom|video|virtual|remote", body, re.I) else "")
        for fk in found:
            out[fk] = {"notice": notice, "mode": mode, "date": e["date"]}
    return out


def hearing_date(proceedings: list[dict]) -> str:
    """Date the appeal was heard (or is scheduled to be), '' if none."""
    found = ""
    for e in proceedings:
        m = re.search(r"Hearing of the appeal,\s*(\d{4}-\d{2}-\d{2})", e["text"])
        if m:
            return m.group(1)
        m = re.search(r"Appeal hearing scheduled,\s*(\d{4}-\d{2}-\d{2})", e["text"])
        if m:
            found = m.group(1)
    return found


def final_status(ruling: dict | None, notice: dict | None) -> dict:
    """Combine the Court's ruling with the intervener's notice of appearance.

    status: oral | written_only | deferred_no_ruling | not_found
    basis:  order | notice | ""
    """
    if ruling and ruling["status"] in ("oral", "written_only"):
        return {"status": ruling["status"], "minutes": ruling["minutes"], "basis": "order"}
    if notice and notice["notice"] in ("oral", "written_only"):
        return {"status": notice["notice"], "minutes": 0 if notice["notice"] == "written_only" else None,
                "basis": "notice"}
    if ruling and ruling["status"] == "deferred":
        return {"status": "deferred_no_ruling", "minutes": None, "basis": ""}
    return {"status": "not_found", "minutes": None, "basis": ""}
