"""Core data model (T-02).

Every fact in a briefing is a `Claim` tied to one or more `Source` records. The report is rendered
only from these objects, never from free model text. Two rules are enforced here:

* a `Claim` has at least one source id;
* a `Source` has a publication date or a retrieval date (or both).

A `Briefing` additionally checks that every claim cites a source that is in its source list.
"""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --------------------------------------------------------------------------- enums


class SourceType(StrEnum):
    PRESS_RELEASE = "press_release"
    AD_HOC = "ad_hoc"
    TRADE_MEDIA = "trade_media"
    BUSINESS_MEDIA = "business_media"
    JOB_PORTAL = "job_portal"
    COMPANY_PAGE = "company_page"
    REVIEW_SITE = "review_site"
    COMMERCIAL_REGISTER = "commercial_register"  # SHAB / Handelsregister
    OTHER = "other"


class Category(StrEnum):
    FUNDING_MA_FINANCE = "funding_ma_finance"
    LEADERSHIP_HIRING = "leadership_hiring"
    PRODUCTS_EXPANSION = "products_expansion"
    REGULATORY_MARKET = "regulatory_market"


class Priority(StrEnum):
    HOCH = "HOCH"  # hiring effect within 0-90 days, relevant to the function focus
    MITTEL = "MITTEL"  # 90-180 days, or relevant with a limit (see scoring_rules.json)
    TIEF = "TIEF"  # information: no hiring effect, not about the focus, or abroad only


class RunType(StrEnum):
    FIRST = "first"
    FOLLOW_UP = "follow_up"


# --------------------------------------------------------------------------- dates

_PARTIAL_DATE_PATTERNS = (
    (re.compile(r"^(\d{4})-(\d{2})-(\d{2})$"), ("year", "month", "day")),
    (re.compile(r"^(\d{4})-(\d{2})$"), ("year", "month")),
    (re.compile(r"^(\d{4})$"), ("year",)),
    (re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$"), ("day", "month", "year")),
    (re.compile(r"^(\d{1,2})\.(\d{4})$"), ("month", "year")),
)


class PartialDate(_Model):
    """A publication date with its real precision: day, month or year.

    Accepts ISO strings (`2026-10-22`, `2026-05`, `2026`), Swiss strings (`22.10.2026`,
    `05.2026`), a `date`, or a dict with year/month/day.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    year: int = Field(ge=1900, le=2100)
    month: int | None = Field(default=None, ge=1, le=12)
    day: int | None = Field(default=None, ge=1, le=31)

    @model_validator(mode="before")
    @classmethod
    def _parse(cls, value: object) -> object:
        if isinstance(value, date):
            return {"year": value.year, "month": value.month, "day": value.day}
        if isinstance(value, int):
            return {"year": value}
        if isinstance(value, str):
            text = value.strip()
            for pattern, fields in _PARTIAL_DATE_PATTERNS:
                if m := pattern.match(text):
                    return {f: int(g) for f, g in zip(fields, m.groups(), strict=True)}
            raise ValueError(f"unrecognised date: {value!r}")
        return value

    @model_validator(mode="after")
    def _check(self) -> PartialDate:
        if self.day is not None and self.month is None:
            raise ValueError("a day needs a month")
        if self.day is not None:
            date(self.year, self.month, self.day)  # raises on 31.02. etc.
        return self

    @property
    def precision(self) -> Literal["day", "month", "year"]:
        if self.day is not None:
            return "day"
        return "month" if self.month is not None else "year"

    def earliest(self) -> date:
        """First day the date can refer to; used for time-window checks."""
        return date(self.year, self.month or 1, self.day or 1)

    def format_ch(self) -> str:
        """Swiss format at the stored precision: `22.10.2026`, `05.2026` or `2026`."""
        if self.day is not None:
            return f"{self.day:02d}.{self.month:02d}.{self.year}"
        if self.month is not None:
            return f"{self.month:02d}.{self.year}"
        return str(self.year)

    def __str__(self) -> str:
        return self.format_ch()


def format_date_ch(d: date) -> str:
    return f"{d.day:02d}.{d.month:02d}.{d.year}"


# --------------------------------------------------------------------------- sources & claims


class Source(_Model):
    id: NonEmptyStr
    publisher: NonEmptyStr
    source_type: SourceType
    title: NonEmptyStr
    url: str | None = None
    published_date: PartialDate | None = None
    retrieved_at: date | None = None
    language: NonEmptyStr = "de"

    @field_validator("url")
    @classmethod
    def _http_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not re.match(r"^https?://\S+$", v):
            raise ValueError(f"url must be an http(s) URL: {v!r}")
        return v

    @model_validator(mode="after")
    def _must_be_dated(self) -> Source:
        if self.published_date is None and self.retrieved_at is None:
            raise ValueError(
                f"source {self.id!r} has neither published_date nor retrieved_at; "
                "every source needs a date"
            )
        return self

    @property
    def is_single_voice(self) -> bool:
        """Review sites and forums are labelled as single voices ("Einzelstimme")."""
        return self.source_type is SourceType.REVIEW_SITE

    def date_label(self, lang: str = "en") -> str:
        """`22.10.2026` if published, else `abgerufen 06.12.2026` / `retrieved 06.12.2026`."""
        if self.published_date is not None:
            return self.published_date.format_ch()
        word = "abgerufen" if lang == "de" else "retrieved"
        return f"{word} {format_date_ch(self.retrieved_at)}"  # type: ignore[arg-type]


class Claim(_Model):
    id: NonEmptyStr
    text: NonEmptyStr
    source_ids: list[NonEmptyStr] = Field(min_length=1)
    as_of_date: date
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)

    @field_validator("source_ids")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))


# --------------------------------------------------------------------------- report content


class Window(_Model):
    """Expected hiring window in days from the report date."""

    min_days: int = Field(ge=0)
    max_days: int = Field(ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> Window:
        if self.min_days > self.max_days:
            raise ValueError("min_days must be <= max_days")
        return self


class Signal(_Model):
    id: NonEmptyStr
    category: Category
    priority: Priority
    headline: NonEmptyStr
    facts: list[Claim] = Field(min_length=1, max_length=3)
    job_implication: Claim
    window_days: Window
    locations: list[str] = Field(default_factory=list)
    company: NonEmptyStr
    priority_reasons: list[str] = Field(default_factory=list)

    @property
    def claims(self) -> list[Claim]:
        return [*self.facts, self.job_implication]


class Trend(_Model):
    id: NonEmptyStr
    title: NonEmptyStr
    claims: list[Claim] = Field(min_length=1)


class Opportunity(_Model):
    """One row of the "Job Opportunity Prioritäten" table."""

    priority: Priority
    company: NonEmptyStr
    signal_ids: list[NonEmptyStr] = Field(min_length=1)
    signal_summary: NonEmptyStr
    likely_roles: list[NonEmptyStr] = Field(min_length=1)
    window_days: Window
    action: NonEmptyStr
    on_watchlist: bool = True  # False marks a "Plan B" company inside the radius


class ExecutiveSummary(_Model):
    key_insight: list[Claim] = Field(min_length=1)
    top_leads: list[Opportunity] = Field(default_factory=list, max_length=5)
    industry_mood: list[Claim] = Field(min_length=1)


class WatchlistEntry(_Model):
    company: NonEmptyStr
    subsidiaries: list[NonEmptyStr] = Field(default_factory=list)
    aliases: list[NonEmptyStr] = Field(default_factory=list)  # e.g. "F. Hoffmann-La Roche", "ROG"

    def names(self) -> list[str]:
        """Company, subsidiaries and aliases, without duplicates; used for search queries."""
        return list(dict.fromkeys([self.company, *self.subsidiaries, *self.aliases]))


class Region(_Model):
    name: NonEmptyStr
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    radius_km: int = Field(default=10, gt=0)


class RunMeta(_Model):
    """Methodik values; filled from the run log, never from model text (T-18)."""

    scan_date: date
    run_type: RunType = RunType.FIRST
    previous_run_date: date | None = None
    searches: int = Field(default=0, ge=0)
    fetches: int = Field(default=0, ge=0)
    unreachable: list[str] = Field(default_factory=list)
    model: str | None = None
    partial: bool = False

    @model_validator(mode="after")
    def _follow_up_needs_date(self) -> RunMeta:
        if self.run_type is RunType.FOLLOW_UP and self.previous_run_date is None:
            raise ValueError("a follow-up run needs previous_run_date")
        return self


class Briefing(_Model):
    sector: NonEmptyStr
    company: NonEmptyStr
    function_focus: list[NonEmptyStr] = Field(min_length=1)
    region: Region
    report_date: date
    language: Literal["de", "en"] = "en"
    issuer: str | None = None
    watchlist: list[WatchlistEntry] = Field(min_length=1)
    job_ad_offline_warning: str | None = None

    summary: ExecutiveSummary
    signals: list[Signal] = Field(default_factory=list)
    trends: list[Trend] = Field(default_factory=list)
    opportunities: list[Opportunity] = Field(default_factory=list)
    meta: RunMeta
    sources: list[Source] = Field(default_factory=list)

    def all_claims(self) -> list[Claim]:
        claims = [*self.summary.key_insight, *self.summary.industry_mood]
        for s in self.signals:
            claims.extend(s.claims)
        for t in self.trends:
            claims.extend(t.claims)
        return claims

    def priority_counts(self) -> dict[Priority, int]:
        counts = dict.fromkeys(Priority, 0)
        for s in self.signals:
            counts[s.priority] += 1
        return counts

    @model_validator(mode="after")
    def _referential_integrity(self) -> Briefing:
        source_ids = [s.id for s in self.sources]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("duplicate source ids in briefing")
        known = set(source_ids)
        missing = {
            (c.id, sid) for c in self.all_claims() for sid in c.source_ids if sid not in known
        }
        if missing:
            detail = ", ".join(f"{cid}->{sid}" for cid, sid in sorted(missing))
            raise ValueError(f"claims cite unknown sources: {detail}")

        signal_ids = {s.id for s in self.signals}
        for opp in [*self.opportunities, *self.summary.top_leads]:
            unknown = [sid for sid in opp.signal_ids if sid not in signal_ids]
            if unknown:
                raise ValueError(f"opportunity for {opp.company!r} links unknown signals {unknown}")
        return self
