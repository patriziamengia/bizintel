"""Source date extraction (T-08).

`published_date` of every evidence record is decided in this order:

1. **metadata** in the page: `article:published_time` and similar meta tags, or JSON-LD
   `datePublished` (read with a plain HTTP request by `bizintel dates --fetch`, no API);
2. **url**: a date in the address (`/2026/12/09/`, `med-cor-2026-05-07`, `/2026/12/`);
3. **text**: a date printed near the headline (`9. Dezember 2026`, `December 9, 2026`,
   `09.12.2026`, a `<time datetime>` tag);
4. **seen**: the date Claude Code saw on the page and passed to `evidence add`.

The precision is kept (day, month or year). `retrieved_at` is always set by `evidence add`, so a
source with no publication date is shown as `abgerufen TT.MM.JJJJ` / `retrieved DD.MM.YYYY`.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from bizintel.job_ad import _Extractor
from bizintel.models import PartialDate

SWISS_TZ = ZoneInfo("Europe/Zurich")
MIN_YEAR = 1990

_META_KEYS = (
    "article:published_time",
    "og:published_time",
    "datepublished",
    "publishdate",
    "publish-date",
    "pubdate",
    "date",
    "dc.date",
    "dc.date.issued",
    "dcterms.created",
    "parsely-pub-date",
    "sailthru.date",
    "cxenseparse:recs:publishtime",
)

MONTHS = {
    # en
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
    # de
    "januar": 1,
    "jänner": 1,
    "februar": 2,
    "märz": 3,
    "maerz": 3,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "oktober": 10,
    "dezember": 12,
    "okt": 10,
    "dez": 12,
    # fr
    "janvier": 1,
    "février": 2,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "juin": 6,
    "juillet": 7,
    "août": 8,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12,
    "decembre": 12,
}
_MONTH_RE = "|".join(sorted((re.escape(m) for m in MONTHS), key=len, reverse=True))


def _valid(y: int, m: int | None = None, d: int | None = None) -> PartialDate | None:
    if not MIN_YEAR <= y <= 2100:
        return None
    try:
        return PartialDate(year=y, month=m, day=d)
    except ValueError:
        return None


# --------------------------------------------------------------------------- 1. metadata


def _from_iso(value: str) -> PartialDate | None:
    """`2026-12-09`, `2026-12-09T23:30:00Z` (→ Swiss calendar day), `2026-12`, `2026`."""
    v = value.strip()
    m = re.match(
        r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2}(:\d{2}(\.\d+)?)?)(Z|[+-]\d{2}:?\d{2})?", v
    )
    if m:
        try:
            ts = datetime.fromisoformat(v.replace("Z", "+00:00").replace(" ", "T", 1))
        except ValueError:
            ts = None
        if ts is not None:
            day = ts.astimezone(SWISS_TZ).date() if ts.tzinfo else ts.date()
            return _valid(day.year, day.month, day.day)
    for pattern in (r"^(\d{4})-(\d{2})-(\d{2})", r"^(\d{4})-(\d{2})$", r"^(\d{4})$"):
        if m := re.match(pattern, v):
            return _valid(*(int(g) for g in m.groups()))
    return None


def _ld_dates(obj: Any) -> list[str]:
    found: list[str] = []
    if isinstance(obj, list):
        for item in obj:
            found += _ld_dates(item)
    elif isinstance(obj, dict):
        if isinstance(obj.get("datePublished"), str):
            found.append(obj["datePublished"])
        for key in ("@graph", "mainEntity", "mainEntityOfPage"):
            if key in obj:
                found += _ld_dates(obj[key])
    return found


def date_from_metadata(html: str) -> PartialDate | None:
    p = _Extractor()
    p.feed(html)
    for key in _META_KEYS:
        if key in p.meta and (d := _from_iso(p.meta[key])):
            return d
    for raw in p.ld_json:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for value in _ld_dates(data):
            if d := _from_iso(value):
                return d
    return None


# --------------------------------------------------------------------------- 2. url

_URL_PATTERNS = (
    (re.compile(r"(?<!\d)(20\d{2}|19\d{2})[/_-](\d{1,2})[/_-](\d{1,2})(?!\d)"), ("y", "m", "d")),
    (re.compile(r"(?<!\d)(\d{1,2})[._-](\d{1,2})[._-](20\d{2})(?!\d)"), ("d", "m", "y")),
    (
        re.compile(r"(?<![\d])(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?![\d])"),
        ("y", "m", "d"),
    ),
    (re.compile(r"/(20\d{2})/(0?[1-9]|1[0-2])(?:/|$)"), ("y", "m")),
)


def date_from_url(url: str) -> PartialDate | None:
    path = re.sub(r"^https?://[^/]+", "", url).split("?")[0]
    for pattern, order in _URL_PATTERNS:
        for m in pattern.finditer(path):
            parts = dict(zip(order, (int(g) for g in m.groups()), strict=True))
            if d := _valid(parts["y"], parts.get("m"), parts.get("d")):
                return d
    return None


# --------------------------------------------------------------------------- 3. text

_TEXT_PATTERNS = (
    # 09.12.2026 / 9.12.2026
    (re.compile(r"(?<![\d.])(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})(?!\d)"), "dmy"),
    # 9. Dezember 2026 / 9 December 2026 / 9 décembre 2026
    (re.compile(rf"(?<!\d)(\d{{1,2}})\.?\s+({_MONTH_RE})\.?\s+(\d{{4}})", re.IGNORECASE), "dMy"),
    # December 9, 2026 / Dec. 9 2026
    (re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})", re.IGNORECASE), "Mdy"),
    # 2026-12-09
    (re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)"), "ymd"),
)
_MONTH_YEAR = re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{4}})\b", re.IGNORECASE)


def _match_to_date(groups: tuple[str, ...], order: str) -> PartialDate | None:
    if order == "dmy":
        return _valid(int(groups[2]), int(groups[1]), int(groups[0]))
    if order == "dMy":
        return _valid(int(groups[2]), MONTHS[groups[1].lower()], int(groups[0]))
    if order == "Mdy":
        return _valid(int(groups[2]), MONTHS[groups[0].lower()], int(groups[1]))
    return _valid(int(groups[0]), int(groups[1]), int(groups[2]))


class _DatePage(_Extractor):
    """Also remembers the first `<time datetime>` and the headline (`<h1>`)."""

    def __init__(self) -> None:
        super().__init__()
        self.time_attr: str | None = None
        self.h1 = ""
        self._in_h1 = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "time" and self.time_attr is None:
            self.time_attr = dict(attrs).get("datetime")
        if tag == "h1" and not self.h1:
            self._in_h1 = True
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag == "h1":
            self._in_h1 = False
        super().handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self._in_h1:
            self.h1 += data
        super().handle_data(data)


def date_from_text(html: str, window: int = 400) -> PartialDate | None:
    """A date printed near the headline: just before or after `<h1>`, or at the top."""
    p = _DatePage()
    p.feed(html)
    if p.time_attr and (d := _from_iso(p.time_attr)):
        return d
    text = p.text()
    head = p.h1.strip()
    pos = text.find(head) if head else -1
    near = text[max(0, pos - 150) : pos + len(head) + window] if pos >= 0 else text[: window * 2]
    best: tuple[int, PartialDate] | None = None
    for pattern, order in _TEXT_PATTERNS:
        for m in pattern.finditer(near):
            d = _match_to_date(m.groups(), order)
            if d and (best is None or m.start() < best[0]):
                best = (m.start(), d)
    if best:
        return best[1]
    if m := _MONTH_YEAR.search(near):
        return _valid(int(m.group(2)), MONTHS[m.group(1).lower()])
    return None


# --------------------------------------------------------------------------- decide


def decide(
    url: str,
    html: str | None,
    seen: PartialDate | None,
    retrieved: date,
) -> tuple[PartialDate | None, str | None, str | None]:
    """(date, method, note). Dates after the retrieval day are ignored as implausible."""
    candidates: list[tuple[str, PartialDate | None]] = []
    if html:
        candidates.append(("metadata", date_from_metadata(html)))
    candidates.append(("url", date_from_url(url)))
    if html:
        candidates.append(("text", date_from_text(html)))
    candidates.append(("seen", seen))

    for method, d in candidates:
        if d is None or d.earliest() > retrieved:
            continue
        note = None
        if method != "seen" and seen is not None and _disagree(d, seen):
            note = f"Claude saw {seen}, the {method} says {d}; the {method} is used"
        return d, method, note
    return None, None, None


def _disagree(a: PartialDate, b: PartialDate) -> bool:
    if a.precision == "day" and b.precision == "day":
        return abs((a.earliest() - b.earliest()).days) > 1
    common = min(a.precision, b.precision, key=["year", "month", "day"].index)
    if common == "year":
        return a.year != b.year
    return (a.year, a.month) != (b.year, b.month)
