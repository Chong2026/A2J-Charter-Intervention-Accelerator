"""Draw the network map, heatmap and dashboards from the cleaned dataset (data/clean/).

Run scripts/build_dataset.py first. Outputs (visualizations/):

  A2J_Counsel_NGO_Map.html          interactive map of interveners and their counsel; switch
                                    between the Charter layer and Charter + constitutional,
                                    show or hide government interveners and Ottawa agents
  A2J_NGO_All_Sections_Heatmap.png  non-government interveners x Charter sections (Charter layer)
  A2J_Dashboard_NGOs.png            top non-government interveners in the ten most litigated sections
  A2J_Dashboard_Counsel.png         top counsel of non-government interveners, same sections
  data/section_matrix.csv           the numbers behind the heatmap
  data/case_sections.csv            the Charter sections assigned to each Charter-layer case

Charter sections of a case come from two sources: the SCC Registry keywords and summary
(charter_tags.py) and the Charter sections listed under "Statutes and Regulations Cited"
in the judgment. Subsections are grouped where the distinction rarely matters for
intervention work (s. 10(a)-(c) -> s. 10, s. 11(a)-(i) -> s. 11, ss. 16-23 -> language
rights); s. 2 and s. 24 keep their subsections. Section 1 is left out of the dashboards
(it is the limits clause, raised whenever a right is infringed) but kept in the heatmap.

How to run (PowerShell, from the repo root; no internet needed):
    uv run --python 3.12 --with matplotlib python scripts/build_visualizations.py
"""
import csv
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLEAN = ROOT / "data" / "clean"
OUT = ROOT / "visualizations"
MAP_HTML = OUT / "A2J_Counsel_NGO_Map.html"
HEATMAP_PNG = OUT / "A2J_NGO_All_Sections_Heatmap.png"
DASH_NGO_PNG = OUT / "A2J_Dashboard_NGOs.png"
DASH_COUNSEL_PNG = OUT / "A2J_Dashboard_Counsel.png"
MATRIX_CSV = OUT / "data" / "section_matrix.csv"
CASE_SECTIONS_CSV = OUT / "data" / "case_sections.csv"

YEARS = "2011–2025"
SITE_URL = "https://chong2026.github.io/A2J-Charter-Intervention-Accelerator/"   # the Monitor's GitHub Pages site
HEATMAP_ROWS = 40          # interveners shown in the heatmap
HEATMAP_MIN_CASES = 3      # a section needs this many Charter-layer cases to get a column
DASH_SECTIONS = 10
DASH_TOP = 10
DASH_MIN = 2           # an intervener or lawyer needs this many cases in a section to be listed

# ---- palette (dataviz reference palette) ------------------------------------------
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
BAR = "#257de0"
SEQUENTIAL = ["#ffffff", "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]


# =============================================================================
# Charter sections
# =============================================================================

SECTION_ORDER = ["s. 1", "s. 2(a)", "s. 2(b)", "s. 2(c)", "s. 2(d)", "s. 2", "s. 3", "s. 6", "s. 7", "s. 8",
                 "s. 9", "s. 10", "s. 11", "s. 12", "s. 13", "s. 14", "s. 15", "s. 16–23", "s. 24(1)",
                 "s. 24(2)", "s. 24", "s. 25", "s. 27", "s. 28", "s. 32", "s. 33"]
SECTION_NAMES = {
    "s. 1": "reasonable limits", "s. 2(a)": "religion", "s. 2(b)": "expression", "s. 2(c)": "assembly",
    "s. 2(d)": "association", "s. 2": "fundamental freedoms", "s. 3": "voting", "s. 6": "mobility",
    "s. 7": "life, liberty, security", "s. 8": "search and seizure", "s. 9": "arbitrary detention",
    "s. 10": "arrest or detention", "s. 11": "persons charged", "s. 12": "cruel and unusual",
    "s. 13": "self-incrimination", "s. 14": "interpreter", "s. 15": "equality", "s. 16–23": "language rights",
    "s. 24(1)": "remedies", "s. 24(2)": "exclusion of evidence", "s. 24": "remedies", "s. 25": "Aboriginal rights",
    "s. 27": "multicultural heritage", "s. 28": "gender equality", "s. 32": "application", "s. 33": "notwithstanding",
}
_TAG = re.compile(r"s\.\s*(\d+)(\([a-z0-9]+\))?(?:\s*[–-]\s*(\d+))?")


def section_group(tag: str):
    """'s. 7 – overbreadth' -> 's. 7'; 's. 11(b)' -> 's. 11'; 's. 16–22' -> 's. 16–23'."""
    t = re.split(r"\s+[–-]\s+", tag.strip())[0]
    m = _TAG.match(t)
    if not m:
        return None
    num, sub, upto = int(m.group(1)), m.group(2) or "", m.group(3)
    if upto or 16 <= num <= 23:
        return "s. 16–23"
    if num == 2:
        return f"s. 2{sub}" if sub in ("(a)", "(b)", "(c)", "(d)") else "s. 2"
    if num == 24:
        return f"s. 24{sub}" if sub in ("(1)", "(2)") else "s. 24"
    g = f"s. {num}"
    return g if g in SECTION_ORDER else None


def case_sections(docket_tags: str, cited_tags: str) -> list[str]:
    groups = {g for t in (docket_tags + "," + cited_tags).split(",") if t.strip()
              for g in [section_group(t)] if g}
    if any(g.startswith("s. 2(") for g in groups):
        groups.discard("s. 2")
    if any(g.startswith("s. 24(") for g in groups):
        groups.discard("s. 24")
    return sorted(groups, key=SECTION_ORDER.index)


def label(section: str) -> str:
    return f"{section} {SECTION_NAMES.get(section, '')}".strip()


# =============================================================================
# Data
# =============================================================================

def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def lawyer_key(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^\w\s-]", " ", s).split())


def load():
    for p in ("cases.csv", "interveners.csv", "counsel.csv"):
        if not (CLEAN / p).exists():
            raise SystemExit(f"data/clean/{p} not found: run scripts/build_dataset.py first.")
    cases = {r["docket"]: r for r in read(CLEAN / "cases.csv")}
    interveners = read(CLEAN / "interveners.csv")
    counsel = [r for r in read(CLEAN / "counsel.csv") if r["filing_id"]]
    for c in cases.values():
        c["sections"] = case_sections(c["charter_sections_docket"], c["charter_sections_cited"])
    # display name per lawyer: the most common spelling
    spell = defaultdict(Counter)
    for r in counsel:
        spell[lawyer_key(r["lawyer"])][r["lawyer"]] += 1
    display = {k: v.most_common(1)[0][0] for k, v in spell.items()}
    for r in counsel:
        r["lawyer_key"] = lawyer_key(r["lawyer"])
        r["lawyer_name"] = display[r["lawyer_key"]]
    return cases, interveners, counsel


# =============================================================================
# Static charts
# =============================================================================

def _style(plt):
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "text.color": INK,
                         "axes.edgecolor": AXIS, "axes.labelcolor": INK_2, "xtick.color": INK_2,
                         "ytick.color": INK, "axes.titlecolor": INK, "figure.facecolor": "white"})


# Short names used in the dashboards (the heatmap and the map keep full names).
ABBREV = {
    "Canadian Civil Liberties Association": "CCLA",
    "British Columbia Civil Liberties Association": "BCCLA",
    "Criminal Lawyers' Association (Ontario)": "Criminal Lawyers' Association (Ont.)",
    "Women's Legal Education and Action Fund": "LEAF",
    "West Coast Women's Legal Education and Action Fund": "West Coast LEAF",
    "Association québécoise des avocats et avocates de la défense": "AQAAD",
    "Association des avocats de la défense de Montréal-Laval-Longueuil": "AADMLL",
    "Samuelson-Glushko Canadian Internet Policy and Public Interest Clinic": "CIPPIC",
    "David Asper Centre for Constitutional Rights": "Asper Centre for Constitutional Rights",
    "Canadian Association of Refugee Lawyers": "Cdn Association of Refugee Lawyers",
    "Canadian Association of Chiefs of Police": "Cdn Association of Chiefs of Police",
    "Canadian Journalists for Free Expression": "Cdn Journalists for Free Expression",
    "Ad IDEM/Canadian Media Lawyers Association": "Ad IDEM/Cdn Media Lawyers Assn",
    "Global News, a division of Corus Television Limited Partnership": "Global News (Corus)",
    "Independent Criminal Defence Advocacy Society": "Independent Criminal Defence Advocacy",
    "Canadian Association of Elizabeth Fry Societies": "Elizabeth Fry Societies (CAEFS)",
}
ABBREV_KEY = ("CCLA = Canadian Civil Liberties Association; BCCLA = British Columbia Civil Liberties Association; "
              "LEAF = Women's Legal Education and Action Fund; AQAAD = Association québécoise des avocats et avocates "
              "de la défense;\nAADMLL = Association des avocats de la défense de Montréal-Laval-Longueuil; "
              "CIPPIC = Samuelson-Glushko Canadian Internet Policy and Public Interest Clinic. ")


def short(name: str, n: int = 48) -> str:
    return name if len(name) <= n else name[: n - 1].rstrip() + "…"


def heatmap(cases, interveners):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    _style(plt)

    charter = {d for d, c in cases.items() if c["layer"] == "charter"}
    sec_cases = Counter(s for d in charter for s in cases[d]["sections"])
    cols = [s for s in SECTION_ORDER if sec_cases[s] >= HEATMAP_MIN_CASES]
    per = defaultdict(set)                  # intervener -> dockets
    for r in interveners:
        if r["docket"] in charter and r["government"] == "0":
            per[r["intervener"]].add(r["docket"])
    rows = sorted(per, key=lambda n: (-len(per[n]), n))[:HEATMAP_ROWS]
    M = [[sum(1 for d in per[n] if s in cases[d]["sections"]) for s in cols] for n in rows]

    MATRIX_CSV.parent.mkdir(parents=True, exist_ok=True)
    with MATRIX_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["intervener", "charter_cases"] + cols)
        for n, vals in zip(rows, M):
            w.writerow([n, len(per[n])] + vals)

    vmax = max(max(v) for v in M)
    bounds = [0, 1, 3, 6, 10, 15, 25, 40, max(vmax + 1, 41)]
    cmap = ListedColormap(SEQUENTIAL)
    norm = BoundaryNorm(bounds, cmap.N)
    fig, ax = plt.subplots(figsize=(15, 15.5), dpi=180)
    ax.imshow(M, cmap=cmap, norm=norm, aspect="auto")
    ax.xaxis.set_ticks_position("top")
    ax.xaxis.set_label_position("top")
    ax.set_xticks(range(len(cols)), [label(s) for s in cols], rotation=45, ha="left", rotation_mode="anchor")
    ax.set_yticks(range(len(rows)), [f"{short(n)}  ({len(per[n])})" for n in rows])
    for i, vals in enumerate(M):
        for j, v in enumerate(vals):
            if v:
                ax.text(j, i, str(v), ha="center", va="center", fontsize=7.5,
                        color="white" if v >= 10 else INK)
    ax.set_xticks([x - 0.5 for x in range(1, len(cols))], minor=True)
    ax.set_yticks([y - 0.5 for y in range(1, len(rows))], minor=True)
    ax.grid(which="minor", color="white", linewidth=1.5)
    ax.tick_params(which="both", length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    fig.text(0.01, 0.99, f"Non-government interveners × Charter sections, SCC Charter cases {YEARS}",
             ha="left", va="top", fontsize=15, fontweight="bold")
    fig.text(0.01, 0.968,
             f"Number of cases in which the intervener appeared and the case raised the section. Top {HEATMAP_ROWS} "
             f"non-government interveners by Charter cases (total in brackets);\nsections with at least "
             f"{HEATMAP_MIN_CASES} cases. Source: SCC Registry docket pages; A2J Charter Intervention Accelerator.",
             ha="left", va="top", fontsize=9, color=INK_2, linespacing=1.4)
    cax = fig.add_axes([0.955, 0.25, 0.012, 0.4])
    cb = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, ticks=bounds[1:-1])
    cb.set_label("cases", color=INK_2)
    cb.outline.set_visible(False)
    fig.subplots_adjust(left=0.27, right=0.94, top=0.84, bottom=0.015)
    fig.savefig(HEATMAP_PNG)
    plt.close(fig)
    return rows, cols


def _top_sections(cases):
    charter = [c for c in cases.values() if c["layer"] == "charter"]
    cnt = Counter(s for c in charter for s in c["sections"] if s not in ("s. 1", "s. 2", "s. 24"))
    return [s for s, _ in sorted(cnt.items(), key=lambda kv: (-kv[1], SECTION_ORDER.index(kv[0])))][:DASH_SECTIONS], cnt


def small_multiples(path, title, subtitle, panels, sec_cnt):
    """panels: [(section, [(name, value), ...])]"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _style(plt)
    xmax = max((v for _, items in panels for _, v in items), default=1)
    fig, axes = plt.subplots(2, 5, figsize=(26, 11), dpi=150)
    for ax, (sec, items) in zip(axes.flat, panels):
        names = [short(ABBREV.get(n, n), 38) for n, _ in items]
        vals = [v for _, v in items]
        ys = [DASH_TOP - 1 - k for k in range(len(vals))]      # rank 1 at the top, gaps at the bottom
        ax.barh(ys, vals, height=0.62, color=BAR, linewidth=0)
        for y, v in zip(ys, vals):
            ax.text(v + xmax * 0.02, y, str(v), va="center", fontsize=8.5, color=INK)
        ax.set_yticks(ys, names, fontsize=8.5)
        ax.set_ylim(-0.6, DASH_TOP - 0.4)
        ax.set_xlim(0, xmax * 1.18)
        ax.set_title(f"{label(sec)}\n{sec_cnt[sec]} Charter cases", loc="left", fontsize=10.5,
                     fontweight="bold", pad=6, linespacing=1.3)
        ax.xaxis.grid(True, color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(length=0)
        for s in ("top", "right", "bottom"):
            ax.spines[s].set_visible(False)
        ax.spines["left"].set_color(AXIS)
    for ax in list(axes.flat)[len(panels):]:
        ax.axis("off")
    fig.text(0.01, 0.985, title, ha="left", va="top", fontsize=16, fontweight="bold")
    fig.text(0.01, 0.945, subtitle, ha="left", va="top", fontsize=9.5, color=INK_2, linespacing=1.5)
    fig.subplots_adjust(left=0.105, right=0.985, top=0.81, bottom=0.04, wspace=1.25, hspace=0.42)
    fig.savefig(path)
    plt.close(fig)


def dashboards(cases, interveners, counsel):
    secs, sec_cnt = _top_sections(cases)
    charter = {d for d, c in cases.items() if c["layer"] == "charter"}

    per_int = defaultdict(set)
    for r in interveners:
        if r["docket"] in charter and r["government"] == "0":
            per_int[r["intervener"]].add(r["docket"])
    panels = []
    for s in secs:
        cnt = {n: sum(1 for d in ds if s in cases[d]["sections"]) for n, ds in per_int.items()}
        panels.append((s, sorted(((n, v) for n, v in cnt.items() if v >= DASH_MIN), key=lambda kv: (-kv[1], kv[0]))[:DASH_TOP]))
    small_multiples(DASH_NGO_PNG,
                    f"Most active non-government interveners in the ten most litigated Charter sections, {YEARS}",
                    "Cases per intervener (at least 2), SCC Charter layer. Non-government = not an attorney general, other "
                    "public body or Indigenous government. Section 1 (limits clause) left out.\n" + ABBREV_KEY +
                    "Source: SCC Registry docket pages; A2J Charter Intervention Accelerator.", panels, sec_cnt)

    nongov_filings = {r["filing_id"] for r in interveners if r["government"] == "0"}
    per_law = defaultdict(set)
    names = {}
    for r in counsel:
        if r["docket"] in charter and r["role"] == "Counsel" and r["filing_id"] in nongov_filings:
            per_law[r["lawyer_key"]].add(r["docket"])
            names[r["lawyer_key"]] = r["lawyer_name"]
    panels = []
    for s in secs:
        cnt = {names[k]: sum(1 for d in ds if s in cases[d]["sections"]) for k, ds in per_law.items()}
        panels.append((s, sorted(((n, v) for n, v in cnt.items() if v >= DASH_MIN), key=lambda kv: (-kv[1], kv[0]))[:DASH_TOP]))
    small_multiples(DASH_COUNSEL_PNG,
                    f"Counsel most often acting for non-government interveners, ten most litigated Charter sections, {YEARS}",
                    "Cases per lawyer as counsel of record (at least 2; Ottawa agents not counted), SCC Charter layer. "
                    "Section 1 left out. Source: SCC Registry docket pages; A2J Charter Intervention Accelerator.",
                    panels, sec_cnt)
    return secs


def write_case_sections(cases):
    CASE_SECTIONS_CSV.parent.mkdir(parents=True, exist_ok=True)
    with CASE_SECTIONS_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["docket", "citation", "case_name", "year", "sections"])
        for c in sorted(cases.values(), key=lambda c: c["decision_date"]):
            if c["layer"] == "charter":
                w.writerow([c["docket"], c["citation"], c["case_name"], c["year"], "; ".join(c["sections"])])


# =============================================================================
# Network map
# =============================================================================

def network_data(cases, interveners, counsel):
    """Compact JSON for the map: cases, interveners, lawyers and the links between them."""
    keep = {d for d, c in cases.items() if c["layer"] in ("charter", "constitutional")}
    case_ids, case_list = {}, []
    for d in sorted(keep, key=lambda d: cases[d]["decision_date"]):
        c = cases[d]
        case_ids[d] = len(case_list)
        case_list.append([c["citation"], c["case_name"], c["year"], 1 if c["layer"] == "charter" else 2,
                          c["docket_url"], "; ".join(c["sections"])])
    int_ids, int_list = {}, []
    member = defaultdict(list)              # filing_id -> intervener ids
    for r in interveners:
        if r["docket"] not in keep:
            continue
        if r["intervener"] not in int_ids:
            int_ids[r["intervener"]] = len(int_list)
            int_list.append([r["intervener"], r["intervener_type"], int(r["government"])])
        member[r["filing_id"]].append(int_ids[r["intervener"]])
    law_ids, law_list = {}, []
    firms, cities = defaultdict(Counter), defaultdict(Counter)
    links = set()
    for r in counsel:
        if r["docket"] not in keep or r["filing_id"] not in member:
            continue
        k = r["lawyer_key"]
        if k not in law_ids:
            law_ids[k] = len(law_list)
            law_list.append([r["lawyer_name"], "", ""])
        if r["firm"]:
            firms[k][r["firm"]] += 1
        if r["city"]:
            cities[k][r["city"]] += 1
        for i in member[r["filing_id"]]:
            links.add((case_ids[r["docket"]], i, law_ids[k], 1 if r["role"] == "Agent" else 0))
    for k, i in law_ids.items():
        law_list[i][1] = "; ".join(f for f, _ in firms[k].most_common(3))
        law_list[i][2] = "; ".join(c for c, _ in cities[k].most_common(2))
    return {"cases": case_list, "interveners": int_list, "lawyers": law_list, "links": sorted(links)}


MAP_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SCC Charter interveners and their counsel, __YEARS__</title>
<script src="https://cdn.jsdelivr.net/npm/vis-network@9.1.9/standalone/umd/vis-network.min.js"></script>
<style>
  :root { --surface:#ffffff; --plane:#f9f9f9; --ink:#191919; --ink2:#666666; --grid:#e7e7e7; --line:#c2c2c2;
          --ngo:#257de0; --union:#f47230; --other:#00b894; --gov:#b0b0b0; --lawyer:#666666; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; color:var(--ink); background:var(--plane); }
  header { padding:16px 20px 8px; }
  h1 { font-size:20px; margin:0 0 4px; }
  .sub { color:var(--ink2); font-size:13px; margin:0; max-width:1100px; }
  .controls { display:flex; flex-wrap:wrap; gap:16px; align-items:center; padding:10px 20px; font-size:13px;
              border-top:1px solid var(--grid); border-bottom:1px solid var(--grid); background:var(--surface); }
  .controls label { display:flex; align-items:center; gap:6px; color:var(--ink); }
  .controls select, .controls input[type=search] { font:inherit; padding:3px 6px; border:1px solid var(--line); border-radius:4px; }
  .controls input[type=number] { width:52px; font:inherit; padding:2px 4px; border:1px solid var(--line); border-radius:4px; }
  #stats { color:var(--ink2); margin-left:auto; }
  main { display:flex; height:calc(100vh - 175px); min-height:520px; }
  #net { background:var(--surface); }
  aside { width:360px; overflow:auto; padding:14px 16px; background:var(--surface); border-left:1px solid var(--grid); font-size:13px; }
  aside h2 { font-size:15px; margin:0 0 4px; }
  aside .meta { color:var(--ink2); margin:0 0 10px; }
  aside ul { padding-left:18px; margin:6px 0; } aside li { margin:3px 0; }
  aside a { color:#1b64be; }
  .legend { display:flex; gap:14px; flex-wrap:wrap; padding:8px 20px; font-size:12px; color:var(--ink2); }
  .sw { display:inline-block; width:11px; height:11px; border-radius:50%; margin-right:5px; vertical-align:-1px; }
  .dash { display:inline-block; width:22px; border-top:2px dashed #7a7a7a; margin-right:5px; vertical-align:3px; }
  .sq { display:inline-block; width:8px; height:8px; background:var(--lawyer); margin:0 6px 0 2px; }
  .dia { display:inline-block; width:9px; height:9px; background:#191919; transform:rotate(45deg); margin:0 6px 0 2px; }
  #busy { position:absolute; inset:0; display:none; align-items:center; justify-content:center; font-size:14px;
          color:var(--ink2); background:rgba(255,255,255,0.75); }
  #netwrap { flex:1; position:relative; }
  section.tables { display:flex; gap:24px; padding:16px 20px; flex-wrap:wrap; }
  table { border-collapse:collapse; font-size:12px; background:var(--surface); }
  th, td { text-align:left; padding:4px 8px; border-bottom:1px solid var(--grid); }
  td.n { text-align:right; font-variant-numeric:tabular-nums; }
  details { background:var(--surface); padding:8px 12px; border:1px solid var(--grid); border-radius:6px; }
  summary { cursor:pointer; font-weight:600; font-size:13px; }
</style>
</head>
<body>
<header>
  <h1>Who intervenes in SCC Charter cases, and who acts for them (__YEARS__)</h1>
  <p class="sub">Each circle is an intervener, sized by the number of cases; small grey squares are lawyers. A line joins an
  intervener to a lawyer who acted for it. Tick "Ottawa agents" to add the agents (black diamonds, dashed links). Click a node for its cases. Source: SCC Registry
  docket pages; A2J Charter Intervention Accelerator (Access to Algorithmic Justice, Osgoode Hall Law School).
  <a href="__SITE_URL__analysis.html">Charts</a> · <a href="__SITE_URL__">Open Charter cases (Monitor)</a></p>
</header>
<div class="controls">
  <label>Cases <select id="layer">
    <option value="1">Charter cases (__N1__)</option>
    <option value="2">Charter + other constitutional and Aboriginal law (__N2__)</option></select></label>
  <label><input type="checkbox" id="gov"> Government interveners</label>
  <label><input type="checkbox" id="agents"> Ottawa agents</label>
  <label>Interveners with at least <input type="number" id="minInt" min="1" value="3"> cases</label>
  <label>Lawyers with at least <input type="number" id="minLaw" min="1" value="2"> cases</label>
  <label><input type="search" id="search" placeholder="Find a name…" list="names"></label>
  <datalist id="names"></datalist>
  <span id="stats"></span>
</div>
<div class="legend">
  <span><span class="sw" style="background:var(--ngo)"></span>NGO</span>
  <span><span class="sw" style="background:var(--union)"></span>Union</span>
  <span><span class="sw" style="background:var(--other)"></span>Company, individual or other</span>
  <span><span class="sw" style="background:var(--gov)"></span>Government (AG, public body, Indigenous government)</span>
  <span><span class="sq"></span>Lawyer (counsel of record)</span>
  <span><span class="sw" style="background:#e0362c;box-shadow:0 0 0 3px rgba(224,54,44,0.3)"></span>Selected (search or click; click empty space to clear)</span>
  <span><span class="dia"></span>Ottawa agent</span>
  <span><span class="dash"></span>link as Ottawa agent</span>
</div>
<main>
  <div id="netwrap"><div id="net" role="img" aria-label="Network of interveners and their counsel" style="height:100%"></div>
  <div id="busy">Arranging the map…</div></div>
  <aside id="panel"><h2>Select a node</h2><p class="meta">Click an intervener or a lawyer to list the cases behind the
  links. Use the tables below the map for the same data in text.</p></aside>
</main>
<section class="tables">
  <details open><summary>Interveners shown</summary><table id="tInt"></table></details>
  <details><summary>Lawyers shown</summary><table id="tLaw"></table></details>
</section>
<script>
const DATA = __DATA__;
const COLORS = {NGO:"#257de0", union:"#f47230", gov:"#b0b0b0", other:"#00b894"};
const TYPE_LABEL = {"AG":"Attorney general","government":"Government body","Indigenous government":"Indigenous government",
  "NGO":"NGO","union":"Union","company":"Company","individual":"Individual","other":"Other"};
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
let net = null, view = null;

function colorOf(i) {
  const [, type, gov] = DATA.interveners[i];
  if (gov) return COLORS.gov;
  if (type === "NGO") return COLORS.NGO;
  if (type === "union") return COLORS.union;
  return COLORS.other;
}

function compute() {
  const layer = +$("layer").value, gov = $("gov").checked, agents = $("agents").checked;
  const minInt = Math.max(1, +$("minInt").value || 1), minLaw = Math.max(1, +$("minLaw").value || 1);
  const intCases = new Map(), lawCases = new Map(), edge = new Map(), roles = new Map();
  const add = (m, k, v) => { if (!m.has(k)) m.set(k, new Set()); m.get(k).add(v); };
  for (const [c, i, l, agent] of DATA.links) {
    if (DATA.cases[c][3] > layer) continue;
    if (!gov && DATA.interveners[i][2]) continue;
    if (!agents && agent) continue;
    add(intCases, i, c); add(lawCases, l, c); add(edge, i + ":" + l, c);
    roles.set(i + ":" + l, (roles.get(i + ":" + l) || 0) | (agent ? 2 : 1));
  }
  const ints = [...intCases.keys()].filter(i => intCases.get(i).size >= minInt);
  const intSet = new Set(ints);
  const lawShown = new Map();
  for (const [k, cs] of edge) {
    const [i, l] = k.split(":").map(Number);
    if (intSet.has(i) && lawCases.get(l).size >= minLaw) add(lawShown, l, i);
  }
  const lawRole = new Map(), lawAgentCases = new Map(), lawCounselCases = new Map();
  for (const [c, i, l, agent] of DATA.links) {
    if (DATA.cases[c][3] > layer || (!gov && DATA.interveners[i][2]) || (!agents && agent)) continue;
    add(agent ? lawAgentCases : lawCounselCases, l, c);
  }
  for (const l of lawCases.keys()) {
    const a = (lawAgentCases.get(l) || new Set()).size, k = (lawCounselCases.get(l) || new Set()).size;
    lawRole.set(l, (k ? 1 : 0) | (a ? 2 : 0) | (a > k ? 4 : 0));   // 4 = mostly an Ottawa agent
  }
  return {layer, ints, intCases, lawCases, edge, roles, lawRole, laws: [...lawShown.keys()]};
}

function draw() {
  view = compute();
  const nodes = [], edges = [];
  for (const i of view.ints) {
    const [name, type, gov] = DATA.interveners[i], n = view.intCases.get(i).size;
    nodes.push({id: "i" + i, label: name.length > 38 ? name.slice(0, 37) + "…" : name, value: n, shape: "dot",
      color: {background: colorOf(i), border: "#ffffff", highlight: {background: colorOf(i), border: "#191919"}},
      borderWidth: 2, font: {size: 13, color: "#191919", strokeWidth: 3, strokeColor: "#ffffff"}, scaling: SCALE_INT,
      title: `${name}\n${TYPE_LABEL[type] || type} · ${n} case${n > 1 ? "s" : ""}`});
  }
  const lawSet = new Set(view.laws);
  for (const l of view.laws) {
    const [name, firm, city] = DATA.lawyers[l], n = view.lawCases.get(l).size;
    const agent = (view.lawRole.get(l) & 4) > 0;      // mostly an Ottawa agent
    nodes.push(agent ? {id: "l" + l, label: name, value: Math.min(n, 40), shape: "diamond",
      color: {background: "#191919", border: "#ffffff", highlight: {background: "#191919", border: "#191919"}},
      borderWidth: 1, font: {size: 12, color: "#191919", strokeWidth: 3, strokeColor: "#ffffff"}, scaling: SCALE_INT,
      title: `${name} (Ottawa agent)\n${firm || "—"}${city ? " · " + city : ""}\n${n} case${n > 1 ? "s" : ""}`}
    : {id: "l" + l, label: name, value: Math.min(n, 6), shape: "square", color: {background: "#666666",
      border: "#ffffff", highlight: {background: "#191919", border: "#191919"}}, borderWidth: 1,
      font: {size: 10, color: "#666666"}, scaling: SCALE_LAW,
      title: `${name}\n${firm || "—"}${city ? " · " + city : ""}\n${n} case${n > 1 ? "s" : ""}`});
  }
  const intSet = new Set(view.ints);
  for (const [k, cs] of view.edge) {
    const [i, l] = k.split(":").map(Number);
    if (!intSet.has(i) || !lawSet.has(l)) continue;
    const agentOnly = view.roles.get(k) === 2;
    edges.push({id: "e" + edges.length, from: "i" + i, to: "l" + l, value: cs.size, dashes: agentOnly ? [6, 4] : false,
      color: {color: agentOnly ? "rgba(25,25,25,0.45)" : "rgba(102,102,102,0.35)", highlight: "#191919"}, title: `${cs.size} case${cs.size > 1 ? "s" : ""}`});
  }
  const data = {nodes: new vis.DataSet(nodes), edges: new vis.DataSet(edges)};
  const options = {
    nodes: {scaling: {min: 12, max: 60, label: {enabled: true, min: 12, max: 26, drawThreshold: 5, maxVisible: 26}}},
    edges: {smooth: false, scaling: {min: 1, max: 6}, selectionWidth: 1},
    layout: {improvedLayout: false, randomSeed: 7},
    physics: {solver: "forceAtlas2Based", forceAtlas2Based: {gravitationalConstant: -45, centralGravity: 0.02,
      springLength: 55, avoidOverlap: 0.5}, stabilization: {iterations: 350, updateInterval: 25}},
    interaction: {hover: true, tooltipDelay: 120, hideEdgesOnDrag: true}};
  if (net) net.destroy();
  lit = null;
  $("busy").style.display = "flex";
  $("busy").textContent = "Arranging the map…";
  net = new vis.Network($("net"), data, options);
  net.on("stabilizationProgress", p => { $("busy").textContent = `Arranging the map… ${Math.round(100 * p.iterations / p.total)}%`; });
  net.once("stabilizationIterationsDone", () => {
    net.setOptions({physics: false}); net.fit({animation: false}); $("busy").style.display = "none"; });
  base = new Map(nodes.map(n => [n.id, {id: n.id, color: n.color, font: n.font, borderWidth: n.borderWidth,
    shadow: false, scaling: n.scaling}]));
  baseEdges = new Map(edges.map(e => [e.id, e.color]));
  net.on("click", p => { if (p.nodes.length) { spotlight(p.nodes[0]); show(p.nodes[0]); } else clearSpotlight(); });
  $("stats").textContent = `${view.ints.length} interveners · ${view.laws.length} lawyers · ${edges.length} links`;
  $("names").innerHTML = nodes.map(n => `<option value="${esc(n.title.split("\n")[0])}">`).join("");
  tables();
}

function caseLine(c, extra) {
  const [cit, name, year, , url, secs] = DATA.cases[c];
  return `<li><a href="${esc(url)}" target="_blank" rel="noopener">${esc(cit)}</a> ${esc(name)}` +
    (secs ? ` <span class="meta">(${esc(secs)})</span>` : "") + (extra ? `<br><span class="meta">${extra}</span>` : "") + "</li>";
}

// ---- spotlight: the selected node in red, its links and neighbours clear, everything else faded
const RED = "#e0362c";
const LABEL_SCALE = {enabled: true, min: 12, max: 26, drawThreshold: 5, maxVisible: 26};
const SCALE_INT = {min: 12, max: 60, label: LABEL_SCALE}, SCALE_LAW = {min: 3, max: 9, label: LABEL_SCALE};
let base = new Map(), baseEdges = new Map(), lit = null;
function clearSpotlight() {
  if (!net || !lit) return;
  net.body.data.nodes.update([...base.values()]);
  net.body.data.edges.update([...baseEdges].map(([id, color]) => ({id, color})));
  lit = null;
}
function spotlight(id, zoom) {
  clearSpotlight();
  const N = net.body.data.nodes, E = net.body.data.edges;
  const near = new Set(net.getConnectedNodes(id)); near.add(id);
  const linked = new Set(net.getConnectedEdges(id));
  N.update(N.getIds().map(nid => nid === id
    ? {id: nid, color: {background: RED, border: "#7a1410", highlight: {background: RED, border: "#7a1410"},
         hover: {background: RED, border: "#7a1410"}}, borderWidth: 3,
       shadow: {enabled: true, color: "rgba(224,54,44,0.55)", size: 28, x: 0, y: 0},
       scaling: {min: Math.max(22, base.get(nid).scaling.min), max: Math.max(22, base.get(nid).scaling.max),
                 label: {enabled: false}},
       font: {size: 24, color: "#b3170f", strokeWidth: 6, strokeColor: "#ffffff"}}
    : near.has(nid)
      ? {id: nid, font: Object.assign({}, base.get(nid).font, {color: "#191919", size: 15})}
      : {id: nid, color: {background: "#ececec", border: "#ffffff"}, font: {color: "rgba(25,25,25,0.15)"}}));
  E.update(E.getIds().map(eid => ({id: eid, color: linked.has(eid)
    ? {color: RED, highlight: RED, opacity: 0.9} : {color: "rgba(25,25,25,0.05)", highlight: "#191919"}})));
  lit = id;
  if (zoom) net.fit({nodes: [...near], animation: {duration: 600}});
}

function show(id) {
  const k = +id.slice(1), byCase = new Map();
  if (id[0] === "i") {
    const [name, type] = DATA.interveners[k];
    for (const [c, i, l, agent] of DATA.links) if (i === k && view.intCases.get(k).has(c)) {
      if (!byCase.has(c)) byCase.set(c, []);
      if ($("agents").checked || !agent) byCase.get(c).push(esc(DATA.lawyers[l][0]) + (agent ? " (agent)" : ""));
    }
    const cs = [...byCase.keys()].sort((a, b) => b - a);
    $("panel").innerHTML = `<h2>${esc(name)}</h2><p class="meta">${TYPE_LABEL[type] || type} · ${cs.length} cases</p><ul>` +
      cs.map(c => caseLine(c, [...new Set(byCase.get(c))].join(", "))).join("") + "</ul>";
  } else {
    const [name, firm, city] = DATA.lawyers[k];
    for (const [c, i, l, agent] of DATA.links) if (l === k && view.lawCases.get(k).has(c) &&
        ($("gov").checked || !DATA.interveners[i][2]) && ($("agents").checked || !agent)) {
      if (!byCase.has(c)) byCase.set(c, []);
      byCase.get(c).push(esc(DATA.interveners[i][0]) + (agent ? " (as agent)" : ""));
    }
    const cs = [...byCase.keys()].sort((a, b) => b - a);
    $("panel").innerHTML = `<h2>${esc(name)}</h2><p class="meta">${esc(firm || "—")}${city ? " · " + esc(city) : ""} · ${cs.length} cases</p><ul>` +
      cs.map(c => caseLine(c, [...new Set(byCase.get(c))].join(", "))).join("") + "</ul>";
  }
}

function tables() {
  const ints = [...view.ints].sort((a, b) => view.intCases.get(b).size - view.intCases.get(a).size);
  $("tInt").innerHTML = "<tr><th>Intervener</th><th>Type</th><th>Cases</th></tr>" + ints.map(i =>
    `<tr><td>${esc(DATA.interveners[i][0])}</td><td>${TYPE_LABEL[DATA.interveners[i][1]] || ""}</td><td class="n">${view.intCases.get(i).size}</td></tr>`).join("");
  const laws = [...view.laws].sort((a, b) => view.lawCases.get(b).size - view.lawCases.get(a).size);
  const ROLE = {1: "Counsel", 2: "Ottawa agent", 3: "Counsel; sometimes agent", 6: "Ottawa agent", 7: "Ottawa agent; sometimes counsel"};
  $("tLaw").innerHTML = "<tr><th>Lawyer</th><th>Role</th><th>Firm</th><th>City</th><th>Cases</th></tr>" + laws.map(l =>
    `<tr><td>${esc(DATA.lawyers[l][0])}</td><td>${ROLE[view.lawRole.get(l)] || ""}</td><td>${esc(DATA.lawyers[l][1])}</td><td>${esc(DATA.lawyers[l][2])}</td><td class="n">${view.lawCases.get(l).size}</td></tr>`).join("");
}

$("search").addEventListener("change", e => {
  const q = e.target.value.trim().toLowerCase(); if (!q || !net) return;
  const hit = net.body.data.nodes.get().find(n => n.title.split("\n")[0].toLowerCase() === q) ||
              net.body.data.nodes.get().find(n => n.title.toLowerCase().includes(q));
  if (hit) { spotlight(hit.id, true); show(hit.id); }
});
for (const id of ["layer", "gov", "agents", "minInt", "minLaw"]) $(id).addEventListener("change", draw);
draw();
</script>
</body>
</html>
"""


def network_map(cases, interveners, counsel):
    data = network_data(cases, interveners, counsel)
    n1 = sum(1 for c in cases.values() if c["layer"] == "charter")
    n2 = n1 + sum(1 for c in cases.values() if c["layer"] == "constitutional")
    html = (MAP_TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
            .replace("__YEARS__", YEARS).replace("__N1__", str(n1)).replace("__N2__", str(n2))
            .replace("__SITE_URL__", SITE_URL))
    MAP_HTML.write_text(html, encoding="utf-8")
    return data


def main():
    cases, interveners, counsel = load()
    OUT.mkdir(exist_ok=True)
    write_case_sections(cases)
    rows, cols = heatmap(cases, interveners)
    secs = dashboards(cases, interveners, counsel)
    data = network_map(cases, interveners, counsel)
    charter = [c for c in cases.values() if c["layer"] == "charter"]
    print(f"Charter cases with at least one section: {sum(1 for c in charter if c['sections'])} of {len(charter)}")
    print(f"Wrote {MAP_HTML.name} ({len(data['interveners'])} interveners, {len(data['lawyers'])} lawyers, "
          f"{len(data['links'])} links), {HEATMAP_PNG.name} ({len(rows)} x {len(cols)}), "
          f"{DASH_NGO_PNG.name}, {DASH_COUNSEL_PNG.name}")
    print("Dashboard sections: " + ", ".join(secs))


if __name__ == "__main__":
    main()
