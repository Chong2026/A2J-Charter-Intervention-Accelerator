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
            out.append({"name": name, "role": role, "status": status})
    return out


def summarise(proceedings: list[dict], parties: list[dict], deadlines: list[dict], today_iso: str) -> dict:
    """Derive the tracking fields shown on the site.

    deadlines: [{"kind", "due_date"}] from scc_parse.parse_schedule (the Registrar's letter).
    """
    hearing = judgment = None
    reserved = interveners_decided = False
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
        if re.search(r"Order on motion for leave to intervene|Decision on the motion for leave to intervene", t):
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
