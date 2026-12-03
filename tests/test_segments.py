"""
Revenue breakdowns from a filing's XBRL instance (screener/segments.py).
Run: python tests/test_segments.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from screener import db, segments                              # noqa: E402

FY = ("2025-09-28", "2026-09-26")
PRIOR = ("2024-09-29", "2025-09-27")


def _instance():
    """A trimmed 10-K instance shaped like Apple's: a "Product" parent next to
    its children, services, a segment axis and a region axis, plus noise that
    must be ignored (a quarter, a two-axis fact, an unrelated tag)."""
    ctx, facts = [], []

    def add(cid, period, dims, tag, val):
        members = "".join(f'<xbrldi:explicitMember dimension="{a}">{m}</xbrldi:explicitMember>'
                          for a, m in dims)
        seg = f"<xbrli:segment>{members}</xbrli:segment>" if dims else ""
        ctx.append(f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier>'
                   f'{seg}</xbrli:entity><xbrli:period><xbrli:startDate>{period[0]}</xbrli:startDate>'
                   f'<xbrli:endDate>{period[1]}</xbrli:endDate></xbrli:period></xbrli:context>')
        facts.append(f'<us-gaap:{tag} contextRef="{cid}" unitRef="usd" decimals="-6">{val}</us-gaap:{tag}>')

    rev = "RevenueFromContractWithCustomerExcludingAssessedTax"
    P, G, S = "srt:ProductOrServiceAxis", "srt:StatementGeographicalAxis", "us-gaap:StatementBusinessSegmentsAxis"
    for n, (period, scale) in enumerate(((FY, 1.0), (PRIOR, 0.9))):
        add(f"t{n}", period, [], rev, 1000 * scale)
        add(f"p{n}", period, [(P, "us-gaap:ProductMember")], rev, 700 * scale)
        add(f"ph{n}", period, [(P, "acme:PhoneMember")], rev, 500 * scale)
        add(f"pc{n}", period, [(P, "acme:ComputerMember")], rev, 200 * scale)
        add(f"sv{n}", period, [(P, "us-gaap:ServiceMember")], rev, 300 * scale)
        add(f"us{n}", period, [(G, "country:US")], rev, 600 * scale)
        add(f"cn{n}", period, [(G, "country:CN")], rev, 400 * scale)
        q = (SEGMENT_Q := ("srt:ConsolidationItemsAxis", "us-gaap:OperatingSegmentsMember"))
        add(f"am{n}", period, [(S, "acme:AmericasSegmentMember"), q], rev, 550 * scale)
        add(f"eu{n}", period, [(S, "acme:EuropeSegmentMember"), q], rev, 450 * scale)
    add("q1", ("2026-06-28", "2026-09-26"), [(P, "acme:PhoneMember")], rev, 999)       # a quarter
    add("two", FY, [(P, "acme:PhoneMember"), (G, "country:US")], rev, 123)           # finer cut
    add("ppe", FY, [(P, "acme:PhoneMember")], "SellingGeneralAndAdministrativeExpense", 5)
    assert SEGMENT_Q == segments.SEGMENT_QUALIFIER
    return ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" '
            'xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
            'xmlns:us-gaap="http://fasb.org/us-gaap/2025">'
            + "".join(ctx) + "".join(facts) + "</xbrli:xbrl>").encode()


LABELS = b'''<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
<link:labelLink>
  <link:loc xlink:label="a" xlink:href="acme.xsd#acme_PhoneMember"/>
  <link:label xlink:label="la" xlink:role="http://www.xbrl.org/2003/role/label">Smart Phones [Member]</link:label>
  <link:labelArc xlink:from="a" xlink:to="la"/>
  <link:loc xlink:label="b" xlink:href="x.xsd#country_US"/>
  <link:label xlink:label="lb" xlink:role="http://www.xbrl.org/2003/role/label">UNITED STATES</link:label>
  <link:labelArc xlink:from="b" xlink:to="lb"/>
</link:labelLink></link:linkbase>'''


def test_parse_keeps_annual_single_axis_revenue_with_labels():
    rows = segments.parse_instance(_instance(), LABELS)
    fy = [r for r in rows if r["period_end"] == FY[1]]
    members = {(r["grp"], r["member"]) for r in fy}
    assert ("product", "acme:PhoneMember") in members
    assert ("segment", "acme:AmericasSegmentMember") in members, "segment qualifier is allowed"
    assert ("region", "country:CN") in members
    assert all(r["val"] != 999 for r in rows), "quarters are left out"
    assert all(r["val"] != 123 for r in rows), "two-axis facts are left out"
    assert {r["metric"] for r in rows} == {"revenue"}
    label = {r["member"]: r["label"] for r in fy}
    assert label["acme:PhoneMember"] == "Smart Phones"
    assert label["country:US"] == "United States"
    assert label["country:CN"] == "CN" and label["acme:ComputerMember"] == "Computer"
    assert {r["val"] for r in fy if r["member"] == segments.TOTAL} == {1000.0}
    print("  OK  annual, one-axis revenue facts with the company's own labels")


def test_clean_label():
    c = segments.clean_label
    assert c("msft:X", "Microsoft Three Six Five Commercial Products And Cloud Services [Member]") \
        == "Microsoft 365 Commercial Products and Cloud Services"
    assert c("x:Y", "LinkedIn Corporation [Member]") == "LinkedIn Corporation"
    assert c("acme:WearablesHomeAndAccessoriesMember") == "Wearables Home and Accessories"
    # seen in real filings: HTML entities, a typo'd bracket, underscores,
    # a tag name used as the label
    assert c("x:Y", "Sales of GFCI&rsquo;s") == "Sales of GFCI’s"
    assert c("x:Y", "Video Service [Member}") == "Video Service"
    assert c("x:Y", "International Countries_ Other") == "International Countries Other"
    assert c("x:Y", "ReportableSegmentsMemberCredit") == "Reportable Segments Credit"
    assert c("aapl:IPhoneMember", "iPhone") == "iPhone" and c("aapl:IPadMember", "iPad") == "iPad"
    print("  OK  labels: [Member] gone, spelled digits, Title Case for ALL CAPS")


def test_breakdown_picks_children_not_parents_and_two_views():
    conn = db.connect(":memory:")
    segments.ensure(conn)
    segments.store(conn, 1, "a-1", segments.parse_instance(_instance(), LABELS))
    views = segments.breakdown(conn, 1, ["2026-09-26", "2025-09-27", "2024-09-28"])
    assert [v["key"] for v in views] == ["type", "region"]
    typ = views[0]
    assert typ["complete"]
    assert [l["label"] for l in typ["rows"]] == ["Smart Phones", "Service", "Computer"], \
        "Product is the sum of phones + computers, so it is not shown"
    phones = typ["rows"][0]
    assert phones["vals"][:2] == [500.0, 450.0] and phones["vals"][2] is None
    assert round(phones["shares"][0]) == 50
    assert [l["label"] for l in views[1]["rows"]] == ["United States", "CN"]
    print("  OK  finest lines that add up; product/type first, then region")


def test_type_falls_back_to_segments_and_single_line_is_not_a_breakdown():
    conn = db.connect(":memory:")
    segments.ensure(conn)
    rows = [r for r in segments.parse_instance(_instance(), LABELS) if r["grp"] != "product"]
    rows = [r for r in rows if not (r["grp"] == "region" and r["member"] == "country:CN")]
    segments.store(conn, 1, "a-1", rows)
    views = segments.breakdown(conn, 1, ["2026-09-26"])
    assert [v["key"] for v in views] == ["type"], "one region line alone is not shown"
    assert [l["label"] for l in views[0]["rows"]] == ["Americas", "Europe"]
    assert segments.breakdown(conn, 2, ["2026-09-26"]) == []
    print("  OK  no product tags -> business segments; one line -> nothing shown")


def test_total_is_never_smaller_than_a_line_it_holds():
    """Charter: the tag with the breakdown also carries a small company-wide
    figure ($0.9B); the real total ($55B) sits on Revenues."""
    def fact(cid, dims, tag, val):
        seg = "".join(f'<xbrldi:explicitMember dimension="{a}">{m}</xbrldi:explicitMember>' for a, m in dims)
        ctx = (f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier>'
               f'{"<xbrli:segment>" + seg + "</xbrli:segment>" if dims else ""}</xbrli:entity>'
               f'<xbrli:period><xbrli:startDate>{FY[0]}</xbrli:startDate>'
               f'<xbrli:endDate>{FY[1]}</xbrli:endDate></xbrli:period></xbrli:context>')
        return ctx, f'<us-gaap:{tag} contextRef="{cid}" unitRef="usd" decimals="-6">{val}</us-gaap:{tag}>'
    P, rev = "srt:ProductOrServiceAxis", "RevenueFromContractWithCustomerExcludingAssessedTax"
    parts = [fact("a", [], rev, 889), fact("b", [], "Revenues", 55000),
             fact("c", [(P, "x:ResidentialMember")], rev, 42000),
             fact("d", [(P, "x:CommercialMember")], rev, 13000)]
    xml = ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" '
           'xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:us-gaap="http://fasb.org/us-gaap/2025">'
           + "".join(c for c, _ in parts) + "".join(f for _, f in parts) + "</xbrli:xbrl>").encode()
    rows = segments.parse_instance(xml)
    assert {r["val"] for r in rows if r["member"] == segments.TOTAL} == {55000.0}
    conn = db.connect(":memory:")
    segments.ensure(conn)
    segments.store(conn, 1, "a-1", rows)
    v = segments.breakdown(conn, 1, [FY[1]])
    assert v and [l["label"] for l in v[0]["rows"]] == ["Residential", "Commercial"]
    print("  OK  a too-small total is passed over for the filing's real one")


def test_newest_filing_wins():
    conn = db.connect(":memory:")
    segments.ensure(conn)
    old = segments.parse_instance(_instance(), LABELS)
    segments.store(conn, 1, "old", old)
    restated = [dict(r, val=r["val"] * 2) for r in old]
    segments.store(conn, 1, "new", restated)
    v = segments.breakdown(conn, 1, ["2026-09-26"])[0]
    assert v["rows"][0]["vals"][0] == 1000.0
    print("  OK  a later filing's restated figures replace the earlier ones")


if __name__ == "__main__":
    failed = 0
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        print(f"{t.__name__}:")
        try:
            t()
        except AssertionError as e:
            failed += 1
            print(f"  FAIL  {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
