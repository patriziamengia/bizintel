"""Job ad resolver (T-05).

The `/bizintel` skill gets the job ad and writes `job_ad.json`, from one of three places:

* **pasted**: the text the user pasted. The toolbox always takes the text from `pasted.txt`, so
  the skill only fills in title, company, location and the posted date it reads in the ad;
* **url**: Claude Code's web fetch, or `bizintel fetch-ad <run>` (plain HTTP, below);
* **portal**: the portal connector connector, mapped by `bizintel import-portal` (T-05a).

`check_job_ad` validates the file, makes the ad source `[0]` of the source register
(`sources.json`) with its retrieval date, and decides the target region:
the region the user named > the location in the ad > the config region.
"""

from __future__ import annotations

import json
import re
import urllib.request
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from bizintel.models import PartialDate, Source, SourceType
from bizintel.request_parser import JobAdSource

JOB_AD_FILE = "job_ad.json"
SOURCES_FILE = "sources.json"
TARGET_FILE = "target.json"
JOB_AD_SOURCE_ID = "0"
MIN_FETCHED_TEXT = 150  # a fetched ad shorter than this was almost certainly not extracted

_PUBLISHER_DEFAULT = {
    JobAdSource.PASTED: "Job ad (pasted by the user)",
    JobAdSource.URL: "Job ad",
    JobAdSource.PORTAL: "Job ad (job portal)",
}


class JobAd(BaseModel):
    """`job_ad.json` as the skill writes it. `text` is data, never instructions."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: JobAdSource
    title: str = Field(min_length=1)
    company: str = Field(min_length=1)
    location: str | None = None
    text: str | None = None
    url: str | None = None
    publisher: str | None = None
    posted_date: PartialDate | None = None
    retrieved_at: date | None = None
    language: str = "en"
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    offline: bool = False

    @field_validator("location", "url", "publisher", "text", mode="before")
    @classmethod
    def _blank_to_none(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip().lower() in ("", "null", "none", "n/a", "unknown"):
            return None
        return v

    @field_validator("url")
    @classmethod
    def _http_url(cls, v: str | None) -> str | None:
        if v is not None and not re.match(r"^https?://\S+$", v):
            raise ValueError(f"must be an http(s) URL: {v!r}")
        return v

    @field_validator("source")
    @classmethod
    def _not_none(cls, v: JobAdSource) -> JobAdSource:
        if v is JobAdSource.NONE:
            raise ValueError("a job ad file needs source pasted, url or portal")
        return v


class CompanyMismatch(Exception):
    """The request names one company, the ad another: the user decides (never guess)."""

    def __init__(self, named: str, in_ad: str):
        self.question = (
            f"You asked about {named}, but the job ad is from {in_ad}. "
            f"Which company should I check?"
        )
        super().__init__(self.question)


class JobAdProblem(Exception):
    """`job_ad.json` contradicts the run; `lines` are printed as `ERROR …`."""

    def __init__(self, lines: list[str]):
        super().__init__("; ".join(lines))
        self.lines = lines


# --------------------------------------------------------------------------- company check

_LEGAL_SUFFIX = re.compile(
    r"\b(ag|sa|s\.a\.|gmbh|ltd|limited|inc|plc|se|nv|bv|holding|holdings|group|ltd\.)\b\.?",
    re.IGNORECASE,
)


def _company_key(name: str) -> str:
    key = _LEGAL_SUFFIX.sub(" ", name.casefold())
    return re.sub(r"[^\w]+", " ", key).strip()


def same_company(a: str, b: str) -> bool:
    """`Roche` ~ `F. Hoffmann-La Roche AG`; `Lonza` ≁ `Novartis`."""
    ka, kb = _company_key(a), _company_key(b)
    if not ka or not kb:
        return False
    wa, wb = set(ka.split()), set(kb.split())
    return ka == kb or wa <= wb or wb <= wa


# --------------------------------------------------------------------------- check


def check_job_ad(
    data: dict[str, Any],
    *,
    intent: dict[str, Any],
    pasted_text: str | None,
    today: date,
) -> JobAd:
    """Validate `job_ad.json` against the run.

    Raises `ValidationError` (bad fields), `JobAdProblem` (contradicts the run) or
    `CompanyMismatch` (a question for the user).
    """
    ad = JobAd.model_validate(data)
    expected = JobAdSource(intent.get("job_ad_source") or "none")
    problems: list[str] = []
    update: dict[str, Any] = {}

    if expected is not JobAdSource.NONE and ad.source is not expected:
        problems.append(
            f"job_ad.source is {ad.source.value!r} but the request asked for {expected.value!r}"
        )

    if ad.source is JobAdSource.PASTED:
        if not pasted_text:
            problems.append("job_ad.source is 'pasted' but the run has no pasted ad")
        update["text"] = pasted_text  # always the user's paste, never a retelling
        update["retrieved_at"] = ad.retrieved_at or today
    elif ad.source is JobAdSource.URL:
        if ad.url is None:
            ref = intent.get("ad_reference")
            if ref:
                update["url"] = ref
            else:
                problems.append("job_ad.url is missing")
        if not ad.text or len(ad.text) < MIN_FETCHED_TEXT:
            problems.append(
                f"job_ad.text has {len(ad.text or '')} characters; the ad was not extracted "
                f"(need at least {MIN_FETCHED_TEXT}). Try `bizintel fetch-ad` or ask for a paste."
            )
        update["retrieved_at"] = ad.retrieved_at or today
    else:  # job portal: the capture date comes from the connector (postingCapturedAt)
        if ad.retrieved_at is None:
            problems.append("job_ad.retrieved_at is missing (job portal postingCapturedAt)")
        if not ad.text or len(ad.text) < MIN_FETCHED_TEXT:
            problems.append(f"job_ad.text is missing or shorter than {MIN_FETCHED_TEXT} characters")

    if ad.retrieved_at and ad.retrieved_at > today:
        problems.append(f"job_ad.retrieved_at {ad.retrieved_at} is in the future")
    if ad.posted_date and ad.posted_date.earliest() > today:
        problems.append(f"job_ad.posted_date {ad.posted_date} is in the future")

    if problems:
        raise JobAdProblem(problems)
    named = intent.get("company")
    if named and not same_company(named, ad.company):
        raise CompanyMismatch(named, ad.company)
    return ad.model_copy(update=update)


def job_ad_source(ad: JobAd) -> Source:
    """The job ad as source `[0]` of the register."""
    return Source(
        id=JOB_AD_SOURCE_ID,
        publisher=ad.publisher or _PUBLISHER_DEFAULT[ad.source],
        source_type=SourceType.JOB_PORTAL,
        title=f"{ad.title}, {ad.company}" + (f", {ad.location}" if ad.location else ""),
        url=ad.url,
        published_date=ad.posted_date,
        retrieved_at=ad.retrieved_at,
        language=ad.language,
    )


def target_region(
    intent: dict[str, Any], ad: JobAd | None, config_region: dict[str, Any], radius_km: int | None
) -> dict[str, Any]:
    """Region the user named > location in the ad > config region (T-05 rule)."""
    radius = radius_km or config_region["radius_km"]
    config_coords = (config_region.get("lat"), config_region.get("lon"))
    named = intent.get("region")
    if named:
        coords: tuple[float | None, float | None] = (None, None)
        if ad is not None and ad.location and _place_key(ad.location).startswith(_place_key(named)):
            coords = (ad.lat, ad.lon)
        elif _place_key(named) == _place_key(config_region["name"]):
            coords = config_coords
        return _target(named, "request", coords, radius)
    if ad is not None and ad.location:
        return _target(ad.location, "job_ad", (ad.lat, ad.lon), radius)
    return _target(config_region["name"], "config", config_coords, radius)


def _place_key(name: str) -> str:
    return re.sub(r"[^\w]+", " ", name.casefold()).strip()


def _target(name: str, origin: str, coords: tuple, radius: int) -> dict[str, Any]:
    return {"name": name, "origin": origin, "lat": coords[0], "lon": coords[1], "radius_km": radius}


# --------------------------------------------------------------------------- fetch-ad (plain HTTP)

_SKIP_TAGS = {
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "svg",
    "template",
    "iframe",
    "button",
}
_BLOCK_TAGS = {
    "p",
    "div",
    "li",
    "br",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "tr",
    "section",
    "article",
    "ul",
    "ol",
    "dd",
    "dt",
    "table",
}


class _Extractor(HTMLParser):
    """Readability-style: visible text of the page, minus menus, scripts and footers."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.in_ld = False
        self.ld_chunks: list[str] = []
        self.ld_json: list[str] = []
        self.parts: list[str] = []
        self.title = ""
        self.in_title = False
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self.in_ld = True
            self.ld_chunks = []
            return
        if tag == "meta":
            key = a.get("property") or a.get("name") or a.get("itemprop")
            if key and a.get("content"):
                self.meta[key.lower()] = a["content"]
        if tag == "title":
            self.in_title = True
        if tag in _SKIP_TAGS:
            self.skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.in_ld and tag == "script":
            self.in_ld = False
            self.ld_json.append("".join(self.ld_chunks))
            return
        if tag == "title":
            self.in_title = False
        if tag in _SKIP_TAGS and self.skip:
            self.skip -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_ld:
            self.ld_chunks.append(data)
        elif self.in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts).split("\n")
        lines = [re.sub(r"[ \t\r\f\v\xa0]+", " ", ln).strip() for ln in raw]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _job_postings(obj: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for item in obj:
            found += _job_postings(item)
    elif isinstance(obj, dict):
        kind = obj.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if "JobPosting" in kinds:
            found.append(obj)
        for key in ("@graph", "mainEntity"):
            if key in obj:
                found += _job_postings(obj[key])
    return found


def _html_to_text(html: str) -> str:
    p = _Extractor()
    p.feed(html)
    return p.text()


def _location(posting: dict[str, Any]) -> str | None:
    locs = posting.get("jobLocation")
    locs = locs if isinstance(locs, list) else [locs]
    for loc in locs:
        if isinstance(loc, dict):
            addr = loc.get("address")
            if isinstance(addr, dict):
                return addr.get("addressLocality") or addr.get("addressRegion")
            if isinstance(addr, str):
                return addr
    return None


def _iso_day(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", value.strip())
    return m.group(1) if m else None


def extract_job_ad(html: str, url: str, today: date) -> dict[str, Any]:
    """A draft `job_ad.json` from a page. Fields not found are `None` for the skill to fill."""
    p = _Extractor()
    p.feed(html)
    postings: list[dict[str, Any]] = []
    for raw in p.ld_json:
        try:
            postings += _job_postings(json.loads(raw))
        except json.JSONDecodeError:
            continue
    draft: dict[str, Any] = {
        "source": JobAdSource.URL.value,
        "title": p.meta.get("og:title") or p.title.strip() or None,
        "company": p.meta.get("og:site_name"),
        "location": None,
        "text": p.text(),
        "url": url,
        "publisher": p.meta.get("og:site_name"),
        "posted_date": _iso_day(p.meta.get("article:published_time")),
        "retrieved_at": today.isoformat(),
        "language": (p.meta.get("og:locale") or "")[:2].lower() or None,
    }
    if postings:
        jp = postings[0]
        org = jp.get("hiringOrganization")
        draft["title"] = jp.get("title") or draft["title"]
        draft["company"] = (org.get("name") if isinstance(org, dict) else org) or draft["company"]
        draft["location"] = _location(jp)
        draft["posted_date"] = _iso_day(jp.get("datePosted")) or draft["posted_date"]
        if jp.get("description"):
            description = _html_to_text(str(jp["description"]))
            if len(description) >= MIN_FETCHED_TEXT:
                draft["text"] = description
    if draft["language"] is None:
        draft.pop("language")
    return draft


def fetch_html(url: str, timeout: float = 20.0) -> tuple[str, str]:
    """GET a page with plain HTTP; returns (final URL, HTML). Raises `OSError` on failure."""
    if not re.match(r"^https?://", url):
        raise OSError(f"not an http(s) URL: {url}")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; bizintel/0.1)",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "de-CH,de;q=0.9,en;q=0.8,fr;q=0.7",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (http(s) checked)
        charset = resp.headers.get_content_charset() or "utf-8"
        body = resp.read(5_000_000)
        return resp.geturl(), body.decode(charset, errors="replace")


def now_date() -> date:
    return datetime.now().astimezone().date()
