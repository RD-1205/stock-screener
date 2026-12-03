"""
Breakdowns: revenue by product / segment / region, and the same for the other
figures companies break down (operating income by segment, long-lived assets
by country, ...).

Why this needs its own fetch: the SEC's companyfacts feed (edgar.py) only
carries company-wide numbers. A breakdown is a "dimensional" fact -- the same
tag, e.g. RevenueFromContractWithCustomerExcludingAssessedTax, qualified by an
axis and a member (srt:ProductOrServiceAxis = aapl:IPhoneMember) -- and those
are only in each filing's own XBRL instance. So per company we read its recent
10-Ks: the instance (~1-2 MB) and its label file, which carries the company's
own wording for every member ("iPhone", "Wearables, Home and Accessories").

Three groups, from the three axes companies actually use:
  product  srt:ProductOrServiceAxis          what was sold (iPhone, Services)
  segment  us-gaap:StatementBusinessSegmentsAxis  how management runs it
  region   srt:StatementGeographicalAxis     where (United States, China)

Members nest (Apple reports "Product" AND iPhone/Mac/iPad/Wearables, which
sum to it), so reading picks the finest set of members that adds up to the
company total for that period -- see `_leaves`.
"""

import html
import re
import xml.etree.ElementTree as ET
from datetime import date
from itertools import combinations

from screener import edgar

GROUPS = {
    "srt:ProductOrServiceAxis": "product",
    "us-gaap:StatementBusinessSegmentsAxis": "segment",
    "srt:StatementGeographicalAxis": "region",
}
# Shown as two views. "Type" is the product axis; a company that doesn't tag
# products falls back to its business segments (Microsoft-style divisions).
VIEWS = (("type", "By product / type", ("product", "segment")),
         ("region", "By region", ("region",)))
# Facts that also carry this are segment-level figures (ASU 2023-07 style);
# any other second axis means a finer cut we don't show.
SEGMENT_QUALIFIER = ("srt:ConsolidationItemsAxis", "us-gaap:OperatingSegmentsMember")

# metric -> candidate tags, first that has a breakdown wins (per filing).
# Revenue only for now: other breakdowns (segment profit, assets by country)
# aren't reported widely or consistently enough to show for every company.
METRICS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "Revenues",
                "SalesRevenueNet", "RevenuesNetOfInterestExpense"),
}
INSTANT = set()          # balance-sheet metrics, should any be added

XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://xbrl.org/2006/xbrldi}"
LINK = "{http://www.xbrl.org/2003/linkbase}"
XL = "{http://www.w3.org/1999/xlink}"
TOTAL = "__total__"


# ------------------------------------------------------------------ storage

SCHEMA = """
CREATE TABLE IF NOT EXISTS segment_facts (
    cik           INTEGER NOT NULL,
    metric        TEXT    NOT NULL,   -- revenue, operating_income, ... (METRICS)
    grp           TEXT    NOT NULL,   -- product | segment | region
    member        TEXT    NOT NULL,   -- e.g. aapl:IPhoneMember; __total__ = company total
    label         TEXT,               -- the company's own wording, cleaned
    period_start  TEXT    NOT NULL,   -- '' for instants
    period_end    TEXT    NOT NULL,
    val           REAL,
    accn          TEXT    NOT NULL,   -- filing it came from (latest filing wins)
    PRIMARY KEY (cik, metric, grp, member, period_start, period_end)
);
CREATE TABLE IF NOT EXISTS segment_filings (
    cik        INTEGER NOT NULL,
    accn       TEXT    NOT NULL,
    form       TEXT,
    filed      TEXT,
    facts      INTEGER,
    fetched_at TEXT,
    PRIMARY KEY (cik, accn)
);
"""


def ensure(conn):
    conn.executescript(SCHEMA)


# ------------------------------------------------------------------ fetching

def annual_filings(submissions, limit=4):
    """[(accn, filed, report_date)] for the latest 10-Ks, newest first.
    Each 10-K covers three years of flows, so four reach back ~6 years."""
    rec = (submissions or {}).get("filings", {}).get("recent", {})
    out = []
    for i, form in enumerate(rec.get("form", [])):
        if form == "10-K":
            out.append((rec["accessionNumber"][i], rec["filingDate"][i], rec["reportDate"][i]))
            if len(out) >= limit:
                break
    return out


def fetch_filing(cik, accn, ua):
    """(instance_xml, label_xml or None) for one filing, or (None, None)."""
    folder = f"{edgar.BASE_SEC}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}"
    idx = edgar.get_json(f"{folder}/index.json", ua)
    if not idx:
        return None, None
    names = [f["name"] for f in idx.get("directory", {}).get("item", [])]
    inst = next((n for n in names if n.endswith("_htm.xml")), None) or \
        next((n for n in names if re.fullmatch(r"[a-z0-9-]+-\d{8}\.xml", n)), None)
    if not inst:
        return None, None
    # Newer filings embed the label linkbase in the .xsd instead of a _lab.xml.
    lab = next((n for n in names if n.endswith("_lab.xml")), None) or         next((n for n in names if n.endswith(".xsd")), None)
    return (edgar.get_bytes(f"{folder}/{inst}", ua),
            edgar.get_bytes(f"{folder}/{lab}", ua) if lab else None)


# ------------------------------------------------------------------ parsing

def member_labels(label_xml):
    """{'aapl_IPhoneMember': 'iPhone [Member]', ...} from a label linkbase."""
    out = {}
    if not label_xml:
        return out
    root = ET.fromstring(label_xml)
    for ll in root.iter(LINK + "labelLink"):
        locs = {l.get(XL + "label"): l.get(XL + "href", "").split("#")[-1]
                for l in ll.iter(LINK + "loc")}
        texts = {}
        for lb in ll.iter(LINK + "label"):
            role = lb.get(XL + "role", "")
            if role.endswith("/label") or (role.endswith("terseLabel") and lb.get(XL + "label") not in texts):
                texts[lb.get(XL + "label")] = (lb.text or "").strip()
        for arc in ll.iter(LINK + "labelArc"):
            src, dst = arc.get(XL + "from"), arc.get(XL + "to")
            if src in locs and dst in texts and locs[src] not in out:
                out[locs[src]] = texts[dst]
    return out


_ACRONYMS = {"US", "USA", "UK", "EMEA", "APAC", "AWS", "LATAM", "IT"}
_DIGIT_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
_DIGITS = "|".join(w.capitalize() for w in _DIGIT_WORDS)


def clean_label(member, raw=None):
    """Readable member name: the company's label without '[Member]', or the
    tag name split into words. ALL-CAPS country names become Title Case."""
    text = html.unescape((raw or "").strip())           # "GFCI&rsquo;s" -> "GFCI's"
    if not text:
        text = re.sub(r"(Member|Segment)$", "", member.split(":")[-1])
    if " " not in text:                                 # a tag name used as its own label
        # word breaks, but a lone lowercase lead is a brand: iPhone, eBay
        text = re.sub(r"(?<=[a-z]{2})(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    # "[Member]", and the odd typo'd "[Member}" / "[Member)"
    text = re.sub(r"\s*\[(Member|Domain|Axis)[\]\})]\s*$", "", text).strip()
    text = re.sub(r"\s+(Segment|Member)$", "", text)
    text = re.sub(r"\bMember\b\s*", "", text)          # "Reportable Segments Member Credit"
    text = re.sub(r"\s+", " ", text.replace("_", " ")).strip()
    if text.isupper() and len(text) > 4:
        text = " ".join(w if w in _ACRONYMS else w.capitalize() for w in text.split())
    # Digits spelled out in tag names leak into labels: "Microsoft Three Six
    # Five Commercial" is Microsoft 365.
    text = re.sub(r"\b(?:(?:%s)\s+)+(?:%s)\b" % (_DIGITS, _DIGITS),
                  lambda m: "".join(str(_DIGIT_WORDS.index(w.lower())) for w in m.group(0).split()),
                  text)
    text = re.sub(r"(?<=\w) (And|Of|For|The)(?= )", lambda m: " " + m.group(1).lower(), text)
    return text


def _years(start, end):
    try:
        return (date.fromisoformat(end) - date.fromisoformat(start)).days / 365.25
    except ValueError:
        return 0


def parse_instance(instance_xml, label_xml=None):
    """Breakdown rows from one filing: dicts with metric, grp, member, label,
    period_start, period_end, val. Annual durations and instants only. Also
    one __total__ row per (metric, grp, period): the filing's own company-wide
    figure, used to tell leaves from subtotals when reading."""
    root = ET.fromstring(instance_xml)
    labels = member_labels(label_xml)
    contexts = {}
    for c in root.iter(XBRLI + "context"):
        dims = [(m.get("dimension"), (m.text or "").strip())
                for m in c.iter(XBRLDI + "explicitMember")]
        typed = any(True for _ in c.iter(XBRLDI + "typedMember"))
        p = c.find(XBRLI + "period")
        if p is None or typed:
            continue
        s, e, i = (p.find(XBRLI + t) for t in ("startDate", "endDate", "instant"))
        start = s.text.strip() if s is not None and s.text else ""
        end = (e if e is not None else i)
        if end is None or not end.text:
            continue
        contexts[c.get("id")] = (dims, start, end.text.strip())

    want = {}
    for metric, tags in METRICS.items():
        for rank, tag in enumerate(tags):
            want.setdefault(tag, []).append((metric, rank))

    # (metric, tag) -> rows, so the best-ranked tag with a breakdown wins
    found = {}
    for el in root:
        tag = el.tag.split("}")[-1]
        if tag not in want or el.get("contextRef") not in contexts or not el.text:
            continue
        try:
            val = float(el.text)
        except ValueError:
            continue
        dims, start, end = contexts[el.get("contextRef")]
        for metric, rank in want[tag]:
            instant = metric in INSTANT
            if instant != (start == ""):
                continue
            if not instant and not 0.9 <= _years(start, end) <= 1.1:
                continue                         # quarters, nine-month YTD...
            if not dims:
                found.setdefault((metric, rank), []).append(
                    {"grp": None, "member": TOTAL, "start": start, "end": end, "val": val})
                continue
            axes = [d for d in dims if d != SEGMENT_QUALIFIER]
            if len(axes) != 1 or axes[0][0] not in GROUPS:
                continue
            axis, member = axes[0]
            found.setdefault((metric, rank), []).append(
                {"grp": GROUPS[axis], "member": member, "start": start, "end": end, "val": val,
                 "label": clean_label(member, labels.get(member.replace(":", "_")))})

    rows = []
    for metric in METRICS:
        ranked = sorted((rank, rs) for (m, rank), rs in found.items() if m == metric)
        # Company total per period: the best-ranked tag that has one. A
        # filing may total under one revenue tag and break down under
        # another (Alphabet: Revenues vs RevenueFromContract...).
        # Every tag's own company-wide figure per period, best-ranked first.
        by_tag = []                              # [(rank, {(start, end): val})]
        for rank, rs in ranked:
            t = {}
            for r in rs:
                if r["grp"] is None:
                    t.setdefault((r["start"], r["end"]), r["val"])
            if t:
                by_tag.append((rank, t))
        periods = {p for _r, t in by_tag for p in t}
        # Per group, the best-ranked tag that is broken down that way --
        # products and segments can sit on different tags in one filing.
        for grp in GROUPS.values():
            brank, broken = next(((rank, [r for r in rs if r["grp"] == grp]) for rank, rs in ranked
                                  if any(r["grp"] == grp for r in rs)), (None, []))
            # The group's total: its own tag's figure when it has one, then
            # the others by rank -- but never one smaller than a single line
            # it is meant to contain. Charter's contract-revenue tag totals
            # $0.9B while its lines run to $43B; its Revenues total ($55B)
            # is the real one.
            totals = {}
            for p in periods:
                biggest = max((r["val"] for r in broken if (r["start"], r["end"]) == p), default=None)
                cands = [t[p] for rank, t in sorted(by_tag, key=lambda x: x[0] != brank) if p in t]
                fit = [v for v in cands if biggest is None or v >= biggest / 1.02]
                if fit:
                    totals[p] = fit[0]
            seen = set()
            for r in broken:
                key = (r["member"], r["start"], r["end"])
                if key in seen:
                    continue
                seen.add(key)
                rows.append({"metric": metric, "grp": grp, "member": r["member"],
                             "label": r["label"], "period_start": r["start"],
                             "period_end": r["end"], "val": r["val"]})
            for (start, end), v in totals.items():
                if any(r["end"] == end for r in broken):
                    rows.append({"metric": metric, "grp": grp, "member": TOTAL,
                                 "label": "Total", "period_start": start,
                                 "period_end": end, "val": v})
    return rows


def store(conn, cik, accn, rows):
    conn.executemany(
        "INSERT OR REPLACE INTO segment_facts (cik, metric, grp, member, label, period_start, "
        "period_end, val, accn) VALUES (?,?,?,?,?,?,?,?,?)",
        [(cik, r["metric"], r["grp"], r["member"], r["label"], r["period_start"],
          r["period_end"], r["val"], accn) for r in rows])


def inconsistent_ciks(conn):
    """Companies with a stored total smaller than one of the lines it should
    hold -- read before parse_instance checked for that -- biggest first."""
    return [r[0] for r in conn.execute(
        "SELECT f.cik FROM segment_facts f "
        "JOIN segment_facts t ON t.cik = f.cik AND t.metric = f.metric AND t.grp = f.grp "
        "  AND t.period_end = f.period_end AND t.member = ? "
        "LEFT JOIN snapshot s ON s.cik = f.cik "
        "WHERE f.member != ? AND f.val > t.val * 1.02 "
        "GROUP BY f.cik ORDER BY MAX(s.market_cap) DESC", (TOTAL, TOTAL))]


def ingest_company(conn, cik, ua, limit=4, log=print, redo=False):
    """Fetch and store breakdowns from a company's latest 10-Ks. Filings
    already read are skipped (unless `redo`, which clears the company's
    breakdowns and reads them again); older filings are applied first so the
    newest (restated) figures win. Returns the number of facts stored."""
    ensure(conn)
    if redo:
        conn.execute("DELETE FROM segment_facts WHERE cik = ?", (cik,))
        conn.execute("DELETE FROM segment_filings WHERE cik = ?", (cik,))
        conn.commit()
    sub = edgar.fetch_submissions(cik, ua)
    done = {r[0] for r in conn.execute("SELECT accn FROM segment_filings WHERE cik=?", (cik,))}
    total = 0
    for accn, filed, _report in reversed(annual_filings(sub, limit)):
        if accn in done:
            continue
        inst, lab = fetch_filing(cik, accn, ua)
        rows = parse_instance(inst, lab) if inst else []
        store(conn, cik, accn, rows)
        conn.execute("INSERT OR REPLACE INTO segment_filings VALUES (?,?,?,?,?,datetime('now'))",
                     (cik, accn, "10-K", filed, len(rows)))
        conn.commit()
        total += len(rows)
        log(f"  {cik} {accn} ({filed}): {len(rows)} breakdown facts")
    return total


# ------------------------------------------------------------------ reading

def _sums_to(target, values, max_parts=6):
    """True when some 2+ of `values` add up to `target` (within 0.5%)."""
    tol = abs(target) * 0.005 + 1
    return any(abs(sum(combo) - target) <= tol
               for n in range(2, min(len(values), max_parts) + 1)
               for combo in combinations(values, n))


def _leaves(by_col):
    """Members to show for one breakdown, and whether they add up.

    by_col: {col: {member: val}} (col 0 = newest), each col possibly with a
    TOTAL entry. Filings list parents next to children (Apple's "Product" is
    iPhone + Mac + iPad + Wearables), so showing everything double counts.

    One set of members for every column, taken from the newest period that
    has a match: the largest set summing to the company total there. Older
    columns show those same lines (a line renamed since shows a gap rather
    than mixing levels). Where no period sums to the total -- some companies
    report only their big lines -- drop a member only if it equals a sum of
    others in every period it appears in; one year's coincidence is not a
    hierarchy."""
    for col in sorted(by_col):
        members = by_col[col]
        total = members.get(TOTAL)
        items = [(k, v) for k, v in members.items() if k != TOTAL and v is not None]
        if not total or len(items) > 16:
            continue
        tol = abs(total) * 0.005 + 1
        for size in range(len(items), 1, -1):
            match = next((c for c in combinations(items, size)
                          if abs(sum(v for _, v in c) - total) <= tol), None)
            if match:
                return {k for k, _ in match}, True
    loose = {c: {k: v for k, v in m.items() if k != TOTAL and v is not None}
             for c, m in by_col.items()}
    picked = set()
    for k in {k for m in loose.values() for k in m}:
        cols = [c for c, m in loose.items() if k in m]
        parent = all(len(loose[c]) <= 13 and
                     _sums_to(loose[c][k], [v for o, v in loose[c].items() if o != k])
                     for c in cols)
        if not parent:
            picked.add(k)
    return picked, False


def breakdown(conn, cik, period_ends, metric="revenue"):
    """Two views of one metric for the given table columns (newest first):

        [{"key": "type"|"region", "title", "complete", "rows": [{label, vals, shares}]}]

    A stored period lands in the column whose date is within 10 days.
    Shares are % of the company total for that period. Empty when the
    company reports no breakdown (or fewer than two lines of one)."""
    try:
        rows = conn.execute(
            "SELECT grp, member, label, period_end, val FROM segment_facts "
            "WHERE cik=? AND metric=?", (cik, metric)).fetchall()
    except Exception:                                    # table not created yet
        return []
    if not rows or not period_ends:
        return []
    dates = [date.fromisoformat(p) for p in period_ends]

    def column(end):
        d = date.fromisoformat(end)
        return next((i for i, p in enumerate(dates) if abs((p - d).days) <= 10), None)

    data, names = {}, {}                 # grp -> {col: {member: val}}
    for grp, member, label, end, val in rows:
        col = column(end)
        if col is None:
            continue
        data.setdefault(grp, {}).setdefault(col, {})[member] = val
        if member != TOTAL:
            names[member] = label

    n = len(period_ends)
    out = []
    for key, title, grps in VIEWS:
        for grp in grps:
            by_col = data.get(grp)
            if not by_col:
                continue
            keep, complete = _leaves(by_col)
            if len(keep) < 2:
                continue                                 # one line isn't a breakdown
            totals = [by_col.get(i, {}).get(TOTAL) for i in range(n)]
            lines = []
            for member in keep:
                v = [by_col.get(i, {}).get(member) for i in range(n)]
                lines.append({"label": clean_label(member, names.get(member)), "vals": v,
                              "shares": [100.0 * v[i] / totals[i] if v[i] is not None and totals[i]
                                         else None for i in range(n)]})
            newest = next((i for i in range(n) if any(l["vals"][i] is not None for l in lines)), 0)
            # Lines that don't add up are fine (a company may list only its
            # big ones); lines adding to MORE than the total overlap, and
            # showing them would double count.
            if not complete and any(sum(l["shares"][i] or 0 for l in lines) > 102
                                    for i in range(n)):
                continue
            lines.sort(key=lambda l: -(l["vals"][newest] or 0))
            out.append({"key": key, "title": title, "complete": complete, "rows": lines})
            break                                        # first available axis for this view
    return out
