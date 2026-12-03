"""Number and date formatting for templates (registered as Jinja filters)."""

import re
from urllib.parse import quote_plus

from screener import imageproxy
from web.core import templates


def fmt_count(v):
    """Large counts without a currency sign: volume, shares, holders."""
    if v is None:
        return "—"
    a = abs(v)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"{v/div:,.2f}{suf}"
    return f"{v:,.0f}"


def fmt_money(v):
    """Dollar amounts: $5.17T, -$1.20B."""
    if v is None:
        return "—"
    return ("-$" if v < 0 else "$") + fmt_count(abs(v))


def fmt_usd(v, dp=2):
    """A per-share dollar figure: price, EPS, target."""
    if v is None:
        return "—"
    return ("-$" if v < 0 else "$") + f"{abs(v):,.{dp}f}"


def fmt_num(v, dp=2):
    return "—" if v is None else f"{v:,.{dp}f}"


def fmt_pct(v):
    return "—" if v is None else f"{v:,.1f}%"


def fmt_ago(dt, now=None):
    """'13 hours ago' style age for a timezone-aware datetime."""
    if dt is None:
        return ""
    from datetime import datetime, timezone
    now = now or datetime.now(timezone.utc)
    secs = max(0, (now - dt).total_seconds())
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        n = int(secs // size)
        if n >= 1:
            if unit == "day" and n > 6:
                return dt.strftime("%b %d").replace(" 0", " ")
            return f"{n} {unit}{'s' if n > 1 else ''} ago"
    return "just now"


templates.env.filters["ago"] = fmt_ago


def news_img(url):
    """Our own signed URL for a news picture (see screener/imageproxy.py)."""
    if not url:
        return ""
    return f"/news-img?u={quote_plus(url)}&s={imageproxy.sign(url)}"


templates.env.filters["news_img"] = news_img


def et_stamp(ts, with_date=True):
    """A trade time in New York time, the market's own clock:
    'Dec 2, 2026 · 12:14 PM ET'. app.js formats live updates the same way."""
    if not ts:
        return ""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    t = datetime.fromtimestamp(int(ts), ZoneInfo("America/New_York"))
    clock = t.strftime("%I:%M %p").lstrip("0") + " ET"
    return f"{t.strftime('%b')} {t.day}, {t.year} · {clock}" if with_date else clock


templates.env.filters["et_stamp"] = et_stamp


def et_date(iso):
    """'2026-12-02' -> 'Dec 2, 2026'. Anything unparseable comes back as is."""
    from datetime import date
    try:
        d = date.fromisoformat(str(iso)[:10])
    except (TypeError, ValueError):
        return iso or ""
    return f"{d.strftime('%b')} {d.day}, {d.year}"


templates.env.filters["et_date"] = et_date
templates.env.filters["money"] = fmt_money
templates.env.filters["usd"] = fmt_usd
templates.env.filters["qty"] = fmt_count
templates.env.filters["num"] = fmt_num
templates.env.filters["pct"] = fmt_pct


def render_cell(value, kind):
    return {"money": fmt_money, "pct": fmt_pct, "usd": fmt_usd, "count": fmt_count,
            "num": fmt_num, "text": lambda v: v if v else "—"}[kind](value)


templates.env.globals["render_cell"] = render_cell


# ------------------------------------------------------------ people's names

_HONORIFICS = {"MR", "MRS", "MS", "MISS", "DR", "PROF", "SIR", "DAME", "HON", "REV", "MX"}
_SUFFIXES = {"JR", "SR", "II", "III", "IV", "V", "ESQ", "CPA", "CFA", "MD", "PHD", "MBA",
             "JD", "DDS", "RN", "CPA,", "PE"}
_ENTITY = re.compile(r"\b(LLC|L\.L\.C|INC|LP|L\.P|LTD|PLC|CORP|CO|FUND|TRUST|CAPITAL|PARTNERS|"
                     r"GROUP|HOLDINGS?|MANAGEMENT|ADVISORS|ADVISERS|INVESTMENTS?|FOUNDATION|"
                     r"BANK|N\.A|SA|AG|GMBH|LLP)\b", re.I)


def _word_case(w):
    """Title case that survives McBee, O'Brien, Jen-Hsun."""
    w = "-".join(p[:1].upper() + p[1:].lower() for p in w.split("-"))
    w = re.sub(r"^(Mc|O')([a-z])", lambda m: m.group(1) + m.group(2).upper(), w)
    return w


def person_name(raw, sec_order=False):
    """'First Last' for a person: no Mr./Dr., no middle names or initials,
    no Jr./CPA. `sec_order` names come as SEC filings print them, surname
    first ('COOK TIMOTHY D'). A firm ('MAGNETAR FINANCIAL, L.L.C.') is only
    re-cased, never reordered or trimmed."""
    if not raw:
        return raw or ""
    text = re.sub(r"\s+", " ", str(raw)).strip()
    if _ENTITY.search(text):
        if not text.isupper():
            return text
        # keep abbreviations as they are: L.L.C., LLC, CW, JPM
        return " ".join(w if "." in w or len(w.rstrip(",")) <= 3 else _word_case(w)
                        for w in text.split())
    if "," in text and sec_order is False and text.count(",") == 1 and \
            text.split(",")[1].strip().rstrip(".").upper() not in _SUFFIXES:
        last, first = (p.strip() for p in text.split(","))      # "Cook, Timothy D."
        text, sec_order = f"{last} {first}", True
    words = [w for w in text.replace(",", " ").split()]
    clean = [w for w in words if w.rstrip(".").upper().replace(".", "") not in _HONORIFICS | _SUFFIXES]
    names = [w for w in clean if len(w.rstrip(".")) > 1]      # drop initials
    if not names:
        return text
    if sec_order:
        first, last = (names[1] if len(names) > 1 else ""), names[0]
    else:
        first, last = names[0], (names[-1] if len(names) > 1 else "")
    out = " ".join(p for p in (first, last) if p)
    return " ".join(_word_case(w) for w in out.split()) if out.isupper() or out.islower() or sec_order else out


templates.env.filters["person"] = person_name
