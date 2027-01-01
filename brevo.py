"""Send subscriber alerts through Brevo (https://www.brevo.com), so this project never keeps
subscribers' email addresses itself.

Subscribers sign up on a Brevo form, where they tick the Charter sections they want. Each
choice is a Brevo contact list, plus one list for "every Charter case". Brevo keeps the
addresses, sends the email, adds the unsubscribe link and handles unsubscribes. This module
only knows the list ids, set in the BREVO_LISTS repository variable:

    all=2, s. 2=3, s. 7=4, s. 8-14=5, s. 15=6

For each run, the cases (or factum updates) are grouped by which lists should hear about them,
and each group goes out as one Brevo email campaign to those lists. Brevo sends a contact who
is on several of those lists a single copy. Once there are section lists, each email links to
the subscriber's own Brevo profile update form, where they can tick different sections.

Network code (send_campaign) is kept apart from the pure planning and formatting functions so
those can be unit-tested without a network.
"""
import html
import re
from datetime import date

import requests

from charter_tags import matches_filter, parse_filter

API_URL = "https://api.brevo.com/v3"
SENDER_NAME = "SCC Charter Intervention Monitor"


_RANGE = re.compile(r"s\. (\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})", re.I)


def _expand_range(section: str) -> list[str]:
    """'s. 8-14' -> ['s. 8', 's. 9', ... 's. 14']; anything else comes back as it is. The range
    itself is kept too ('s. 16–22'), because charter_tags uses that one as a tag."""
    m = _RANGE.fullmatch(section)
    if not m:
        return [section]
    first, last = int(m.group(1)), int(m.group(2))
    if first >= last:
        raise ValueError(f"BREVO_LISTS range '{section}' should go from a lower to a higher section")
    return [f"s. {n}" for n in range(first, last + 1)] + [f"s. {first}–{last}"]


def parse_list_map(raw: str | None) -> list[tuple[list[str], int]]:
    """BREVO_LISTS -> [(sections, list id)]. Entries are separated by commas, semicolons or new
    lines, each "sections=list id"; "all" (or "every") means every Charter case, and
    "s. 8-14" means any section from 8 to 14.

        "all=2, s. 7=3, s.15=4"  ->  [([], 2), (["s. 7"], 3), (["s. 15"], 4)]

    Raises ValueError naming the first entry that is not "something=number"."""
    out = []
    for entry in re.split(r"[,;\n]", raw or ""):
        entry = entry.strip()
        if not entry or entry.startswith("#"):
            continue
        name, sep, lid = entry.rpartition("=")
        name, lid = name.strip(), lid.strip()
        if not sep or not name or not lid.isdigit():
            raise ValueError(f"BREVO_LISTS entry '{entry}' is not 'section=list id' (e.g. 's. 7=3')")
        sections = [] if name.lower() in ("all", "every") else [
            s for section in parse_filter(name) for s in _expand_range(section)]
        out.append((sections, int(lid)))
    return out


def has_section_lists(list_map: list[tuple[list[str], int]]) -> bool:
    """True if subscribers can choose sections, i.e. some list is for less than every case."""
    return any(sections for sections, _ in list_map)


def recipients_for(tags: list[str], list_map: list[tuple[list[str], int]]) -> tuple[int, ...]:
    """The Brevo list ids that should hear about a case with these Charter tags: the "all" list
    and every section list the tags match ("s. 7" matches "s. 7 – arbitrariness")."""
    return tuple(sorted({lid for sections, lid in list_map if matches_filter(tags, sections)}))


def group_by_lists(items: list[dict], list_map: list[tuple[list[str], int]]) -> list[tuple[tuple[int, ...], list[dict]]]:
    """[(list ids, items)]: items (cases or factum events, each with "tags") that go to exactly
    the same lists share one campaign. Items no list wants are left out. Keeps the input order."""
    groups: dict[tuple[int, ...], list[dict]] = {}
    for item in items:
        ids = recipients_for(item.get("tags") or [], list_map)
        if ids:
            groups.setdefault(ids, []).append(item)
    return list(groups.items())


_URL = re.compile(r"https?://[^\s<>\"]+")


def to_html(body: str, choose_sections: bool = False) -> str:
    """The plain-text alert as simple HTML (Brevo campaigns need HTML), with links made clickable
    and a footer that says why the reader gets it and how to stop. choose_sections adds a link to
    change sections: Brevo turns {{ update_profile }} into the reader's own profile update form
    (the account's default one), already filled in with the lists they are on.
    Braces are escaped so text from the SCC can never be read as Brevo template code."""
    def esc(text: str) -> str:
        return html.escape(text).replace("{", "&#123;").replace("}", "&#125;")

    parts, last = [], 0
    for m in _URL.finditer(body):
        url = m.group(0).rstrip(".,);")
        end = m.start() + len(url)
        parts.append(esc(body[last:m.start()]))
        parts.append(f'<a href="{esc(url)}">{esc(url)}</a>')
        last = end
    parts.append(esc(body[last:]))
    text = "".join(parts)

    change = '<a href="{{ update_profile }}">Change your Charter sections</a>. ' if choose_sections else ""
    footer = ("You are receiving this because you signed up for alerts from the SCC Charter Intervention Monitor. "
              f'{change}<a href="{{{{ unsubscribe }}}}">Unsubscribe</a>.')
    return ('<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;white-space:pre-wrap">'
            f"{text}</div>\n"
            f'<p style="font-family:Arial,Helvetica,sans-serif;font-size:12px;color:#555">{footer}</p>')


def campaign_name(kind: str, list_ids: tuple[int, ...], today: date | None = None) -> str:
    """A name for Brevo's campaign list (subscribers never see it)."""
    return f"Monitor {kind} {(today or date.today()).isoformat()} lists {'-'.join(map(str, list_ids))}"


def _error_text(resp) -> str:
    try:
        data = resp.json()
        return f"{resp.status_code} {data.get('code', '')} {data.get('message', '')}".strip()
    except ValueError:
        return f"{resp.status_code} {resp.text[:200]}"


def send_campaign(*, api_key: str, sender_email: str, name: str, subject: str, html_body: str,
                  list_ids: tuple[int, ...] | list[int], session=requests) -> int:
    """Create a Brevo email campaign to these lists and send it now. Returns the campaign id.
    Raises RuntimeError with Brevo's status and message (never the API key) on failure."""
    headers = {"api-key": api_key, "accept": "application/json", "content-type": "application/json"}
    payload = {
        "name": name,
        "subject": subject,
        "sender": {"name": SENDER_NAME, "email": sender_email},
        "htmlContent": html_body,
        "recipients": {"listIds": list(list_ids)},
    }
    resp = session.post(f"{API_URL}/emailCampaigns", json=payload, headers=headers, timeout=30)
    if resp.status_code != 201:
        raise RuntimeError(f"Brevo refused the campaign: {_error_text(resp)}")
    campaign_id = resp.json()["id"]
    resp = session.post(f"{API_URL}/emailCampaigns/{campaign_id}/sendNow", headers=headers, timeout=30)
    if resp.status_code != 204:
        raise RuntimeError(f"Brevo created campaign {campaign_id} but did not send it: {_error_text(resp)}")
    return campaign_id
