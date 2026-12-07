"""Follow each Charter appeal on its SCC docket after leave is granted.

Pure functions (no network, no database) that read the visible text lines of an SCC
docket page (see scc_parse.html_to_lines) and return:

  * parse_proceedings -> every entry of the "List of proceedings", oldest first
  * parse_parties     -> parties with their role and status (e.g. interveners: Pending / Active)
  * summarise         -> the case's stage, hearing date, judgment date and intervener lists

Wording matched here was taken from real dockets, e.g. 40990 (R. v. Wilson, decided
2025) and 41818 (Sutherland, 2026):
  "Appeal hearing scheduled, 2025-01-14"
  "Hearing of the appeal, 2025-01-14, CJ Ka Côt ..."
  "Judgment reserved OR rendered with reasons to follow" / "Decision reserved"
  "Judgment on the appeal rendered, CJ ..."
  "Motion for leave to intervene, (Book Form), Completed on: ..."
  "Order on motion for leave to intervene, By JUSTICE CÔTÉ"
"""
import re

_DATE_LINE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO = r"(\d{4}-\d{2}-\d{2})"
ROLES = {"Appellant", "Appellants", "Respondent", "Respondents", "Intervener", "Interveners",
         "Applicant", "Applicants", "Intervenor", "Intervenors"}
STATUSES = {"Active", "Pending", "Inactive", "Withdrawn", "Denied", "Refused", "Dismissed",
            "Discontinued", "Granted"}

STAGES = [  # in order; the label is what the site shows
    ("leave_granted", "Leave granted"),
    ("motions_open", "Intervention motions open"),
    ("motions_closed", "Intervention motions closed"),
    ("interveners_decided", "Interveners decided"),
    ("hearing_scheduled", "Hearing scheduled"),
    ("heard", "Heard, judgment reserved"),
    ("decided", "Decided"),
]
STAGE_LABELS = dict(STAGES)
STAGE_ORDER = {k: i for i, (k, _) in enumerate(STAGES)}


def _section(lines: list[str], start: str, stops: tuple[str, ...]) -> list[str]:
    """Lines after the LAST occurrence of `start` (the page repeats its menu) until a stop line."""
    idx = [i for i, ln in enumerate(lines) if ln == start]
    if not idx:
        return []
    out = []
    for ln in lines[idx[-1] + 1:]:
        if ln in stops:
            break
        out.append(ln)
    return out


def parse_proceedings(lines: list[str]) -> list[dict]:
    """[{"date": "2025-01-14", "text": "Hearing of the appeal, ... | Filed by ..."}], oldest first."""
    body = _section(lines, "List of proceedings", ("Parties", "Main parties", "Counsel", "Summary"))
    entries, current = [], None
    for ln in body:
        if _DATE_LINE.match(ln):
            current = {"date": ln, "parts": []}
            entries.append(current)
        elif current is not None:
            current["parts"].append(ln)
    out = [{"date": e["date"], "text": " | ".join(e["parts"])} for e in entries if e["parts"]]
    out.sort(key=lambda e: e["date"])  # stable: same-day entries keep page order
    return out


def parse_parties(lines: list[str]) -> list[dict]:
    """[{"name", "role", "status"}] from the Parties section (name / role / status on separate lines)."""
    body = _section(lines, "Main parties", ("Counsel", "Summary", "Filed documents", "Webcasts"))
    if not body:
        body = _section(lines, "Parties", ("Counsel", "Summary", "Filed documents", "Webcasts"))
    out = []
    for i, ln in enumerate(body):
        if ln in ROLES and i > 0:
            name = body[i - 1]
            if name in ROLES or name in STATUSES or name.lower() in ("name", "role", "status", "other parties"):
                continue
            status = body[i + 1] if i + 1 < len(body) and body[i + 1] in STATUSES else ""
            role = ln[:-1] if ln.endswith("s") else ln          # Interveners -> Intervener
            role = "Intervener" if role == "Intervenor" else role
            out.append({"name": name.strip().rstrip(",;"), "role": role, "status": status})
    return out


_PROVINCES = ("Alberta|British Columbia|Manitoba|New Brunswick|Newfoundland and Labrador|Nova Scotia|"
              "Ontario|Prince Edward Island|Quebec|Québec|Saskatchewan|Northwest Territories|Nunavut|Yukon")
_CITY = re.compile(rf"^(.+?),\s*(?:{_PROVINCES})\b")
_CONTACT = re.compile(r"^(?:Telephone|Tel\.?|FAX|Fax|Email|E-mail|Courriel|Téléphone|Télécopieur)\s*:", re.I)


def parse_counsel(lines: list[str]) -> list[dict]:
    """Counsel and agents per party from the docket's Counsel section.

    Returns [{"party", "role" ("Counsel"/"Agent"), "names": [...], "firm", "city"}].
    Telephone, fax and e-mail lines are deliberately not kept: the site links to the
    SCC docket for contact details instead of republishing them.
    """
    start = next((i for i, ln in enumerate(lines) if ln.startswith("Party: ")), None)
    if start is None:
        return []
    out, party, cur, mode = [], None, None, None
    for ln in lines[start:]:
        if ln in ("Summary", "Keywords", "Filed documents", "Webcasts", "Lower court rulings"):
            break
        if ln.startswith("Party: "):
            party, cur, mode = ln[len("Party: "):].strip(), None, None
            continue
        if party is None:
            continue
        if ln in ("Counsel", "Agent"):
            cur = {"party": party, "role": ln, "names": [], "firm": "", "city": ""}
            out.append(cur)
            mode = "role"
        elif cur is None:
            continue
        elif ln in ("Name", "Names"):
            mode = "names"
        elif ln == "Contact information":
            mode = "firm"
        elif mode == "names":
            cur["names"].append(ln)
        elif mode == "firm":
            cur["firm"], mode = ln, "address"
        elif mode == "address" and not cur["city"] and not _CONTACT.match(ln):
            m = _CITY.match(ln)
            if m:
                cur["city"] = m.group(1).strip()
    return [c for c in out if c["names"]]


def summarise(proceedings: list[dict], parties: list[dict], deadlines: list[dict], today_iso: str) -> dict:
    """Derive the tracking fields shown on the site.

    deadlines: [{"kind", "due_date"}] from scc_parse.parse_schedule (the Registrar's letter).
    """
    hearing = judgment = None
    reserved = interveners_decided = False
    # Motions to intervene can also be decided at the leave stage; only orders made after
    # leave was granted are about intervening in the appeal itself.
    leave_date = next((e["date"] for e in proceedings
                       if "Judgment of the Court on the application for leave to appeal" in e["text"]), "")
    for e in proceedings:
        t = e["text"]
        m = re.search(rf"Appeal hearing scheduled,\s*{_ISO}", t)
        if m:
            hearing = m.group(1)
        m = re.search(rf"Hearing of the appeal,\s*{_ISO}", t)
        if m:
            hearing = m.group(1)
            reserved = reserved or bool(re.search(r"reserved", t, re.I))
        if re.search(r"Judgment reserved|Decision reserved", t) and hearing and e["date"] >= hearing:
            reserved = True
        if re.search(r"Judgment on the appeal rendered|Judgment on appeal and notice of deposit", t):
            judgment = judgment or e["date"]
        if (re.search(r"Order on motion for leave to intervene|Decision on (?:the )?motion for leave to intervene", t)
                and e["date"] > leave_date):
            interveners_decided = True

    interveners = [p for p in parties if p["role"] == "Intervener"]
    by_status = lambda s: [p["name"] for p in interveners if p["status"] == s]  # noqa: E731
    motion = next((d["due_date"] for d in deadlines if d["kind"] == "intervention_motion"), None)

    if judgment:
        stage = "decided"
    elif hearing and hearing <= today_iso:
        stage = "heard"
    elif hearing:
        stage = "hearing_scheduled"
    elif interveners_decided:
        stage = "interveners_decided"
    elif motion and motion < today_iso:
        stage = "motions_closed"
    elif motion:
        stage = "motions_open"
    else:
        stage = "leave_granted"

    return {
        "stage": stage,
        "stage_label": STAGE_LABELS[stage],
        "hearing_date": hearing,
        "judgment_date": judgment,
        "interveners_active": by_status("Active") + by_status("Granted"),
        "interveners_pending": by_status("Pending"),
        "interveners_other": [f"{p['name']} ({p['status'].lower()})" for p in interveners
                              if p["status"] not in ("Active", "Granted", "Pending")],
    }


# ---------------------------------------------------------------------------
# Materials: what has been filed (from the list of proceedings) and what the SCC
# has made public (from the docket's "Filed documents" section)
# ---------------------------------------------------------------------------
FILING_KINDS = [  # (key, label, docket wording at the start of the entry)
    ("appellant_factum", "Appellant's factum", "Appellant's factum"),
    ("respondent_factum", "Respondent's factum", "Respondent's factum"),
    ("intervener_factum", "Intervener's factum", "Intervener's factum"),
    ("condensed_book", "Condensed book", "Condensed book"),
]
PUBLIC_SECTIONS = [  # (key, heading on the docket page)
    ("memorandums", "Memorandums of argument on application for leave to appeal"),
    ("factums", "Factums on appeal"),
    ("condensed_books", "Condensed books"),
]


def parse_filings(proceedings: list[dict]) -> list[dict]:
    """Factums and condensed books filed with the Registry, oldest first.

    -> [{"kind", "label", "filed", "by", "complete": "YYYY-MM-DD" or "", "incomplete": bool}]
    """
    out = []
    for e in proceedings:
        head, _, rest = e["text"].partition(" | ")
        for key, label, wording in FILING_KINDS:
            if head.startswith(wording):
                done = re.search(rf"Completed on:\s*{_ISO}", e["text"])
                by = rest.split(" | ")[-1].strip().rstrip(",") if rest else ""
                out.append({"kind": key, "label": label, "filed": e["date"], "by": by,
                            "complete": done.group(1) if done else "",
                            "incomplete": not done and bool(re.search(r"Incomplete|Missing", e["text"]))})
                break
    return out


def parse_public_documents(lines: list[str]) -> dict:
    """{"memorandums"|"factums"|"condensed_books": True (posted) / False ("Not available") / None (unknown)}.

    Reads the docket's "Filed documents" section, where each heading is followed by
    "Not available" until the SCC posts the PDFs (factums: at least 2 weeks before the hearing).
    """
    try:
        start = max(i for i, ln in enumerate(lines) if ln == "Filed documents")
    except ValueError:
        return {k: None for k, _ in PUBLIC_SECTIONS}
    body = lines[start + 1:]
    heads = {h: k for k, h in PUBLIC_SECTIONS}
    out, current, seen = {k: None for k, _ in PUBLIC_SECTIONS}, None, {}
    for ln in body:
        if ln == "Webcasts":  # the next section; each sub-section has its own "Related links", so not that
            break
        if ln in heads:
            current = heads[ln]
            seen[current] = []
            continue
        if current:
            seen[current].append(ln)
    for k, block in seen.items():
        out[k] = not any(ln.strip().rstrip(".") == "Not available" for ln in block)
    return out
