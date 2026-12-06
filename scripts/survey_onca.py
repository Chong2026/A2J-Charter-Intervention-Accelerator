"""Survey the latest ~100 ONCA decisions to design the Charter classifier.

Put this file in your repo's scripts/ folder and run from the repo root:
    $env:SCC_MONITOR_CONTACT = "you@example.com"
    uv run --with requests --with beautifulsoup4 --with lxml --with pandas python scripts/survey_onca.py

Takes about 2-3 minutes (1-second pause between pages). Writes data/onca_survey.csv with,
for each decision: subject, Charter mention counts, Charter sections cited explicitly,
counsel/intervener lines, and short snippets around the first Charter mentions.
"""
import os
import re
import sys
import time
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from charter_tags import explicit_sections, tag_charter_case  # noqa: E402

FEED = "https://coadecisions.ontariocourts.ca/coa/coa/en/rss.do"
S = requests.Session()
S.headers["User-Agent"] = (f"a2aj-charter-accelerator/0.1 (research; contact: "
                           f"{os.environ.get('SCC_MONITOR_CONTACT', 'unknown')})")


def get(url):
    time.sleep(1)
    r = S.get(url, timeout=30)
    r.raise_for_status()
    return r


def lines_of(html):
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style"]):
        t.decompose()
    return [re.sub(r"\s+", " ", ln).strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]


def field(ls, label):
    return ls[ls.index(label) + 1] if label in ls and ls.index(label) + 1 < len(ls) else ""


def counsel_block(ls):
    """Lines like 'A and B, for the intervener X' between the parties and 'Heard:'."""
    out = []
    for ln in ls[:150]:
        if re.match(r"^(Heard|On appeal from|Released|Endorsement|Reasons for)", ln):
            if out:
                break
        if re.search(r",? for the (?:appellants?|respondents?|applicants?|interveners?|intervenors?|"
                     r"Attorney|Crown|moving|responding|proposed)", ln, re.I) and len(ln) < 400:
            out.append(ln)
    return out


def snippets(text, n=3, width=140):
    out = []
    for m in list(re.finditer(r"\bCharter\b", text))[:n]:
        out.append(text[max(0, m.start() - width):m.end() + width].replace("\n", " "))
    return " ||| ".join(out)


xml = BeautifulSoup(get(FEED).content, "xml")
items = []
for it in xml.find_all("item"):
    title = re.sub(r"\s+", " ", it.title.get_text(" ", strip=True))
    desc = BeautifulSoup(it.description.get_text(), "lxml").get_text(" ", strip=True)
    items.append({"title": title, "category": desc.split(" New document")[0].strip(),
                  "link": it.link.get_text(strip=True).split("?")[0]})
print(f"{len(items)} decisions in the feed")

rows = []
for i, it in enumerate(items, 1):
    row = {"title": it["title"], "feed_category": it["category"], "url": it["link"]}
    try:
        ls = lines_of(get(it["link"] + "?iframe=true").text)
        text = "\n".join(ls)
        counsel = counsel_block(ls)
        row.update({
            "citation": field(ls, "Neutral citation"), "date": field(ls, "Date"),
            "docket": field(ls, "Docket numbers"), "subject": field(ls, "Subject"),
            "words": len(text.split()),
            "charter_mentions": len(re.findall(r"\bCharter\b", text)),
            "full_name_mentions": text.count("Charter of Rights and Freedoms"),
            "quebec_or_other_charter": len(re.findall(r"(?:Quebec|Québec|human rights and freedoms)", text, re.I)),
            "explicit_sections": ", ".join(sorted(explicit_sections(text))),
            "tags": ", ".join(tag_charter_case("", text)),
            "has_intervener": any(re.search(r"for the interven", c, re.I) for c in counsel),
            "counsel_lines": " | ".join(counsel),
            "charter_snippets": snippets(text),
        })
    except Exception as e:
        row["error"] = str(e)[:200]
    rows.append(row)
    print(f"[{i}/{len(items)}] {row.get('citation', '?'):16} {row.get('subject', ''):10} "
          f"Charter x{row.get('charter_mentions', '?')}  {row.get('explicit_sections', '')}")

out = ROOT / "data" / "onca_survey.csv"
pd.DataFrame(rows).to_csv(out, index=False, encoding="utf-8-sig")
df = pd.DataFrame(rows)
print(f"\nWrote {out}")
print("subjects:", df["subject"].value_counts().to_dict())
print("decisions mentioning the Charter at least once:", int((df["charter_mentions"] > 0).sum()))
print("decisions citing a Charter section explicitly:", int((df["explicit_sections"] != "").sum()))
print("decisions with an intervener:", int(df["has_intervener"].sum()))
