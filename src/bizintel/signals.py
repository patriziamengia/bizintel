"""Signal extraction check (T-09).

The skill reads the evidence and writes `signals.json`:

    {"signals": [{"id": "G1", "category": "funding_ma_finance", "company": "Roche",
                  "headline": "...", "event_date": "2026-12-09", "locations": ["Basel"],
                  "facts": [{"text": "...", "evidence": ["E4", "E7"]}],
                  "job_implication": {"text": "...", "evidence": ["E4"]},
                  "window_days": {"min_days": 0, "max_days": 90}}]}

`check_signals` validates it against the schema and the evidence store and lists every problem:

* a claim (fact or job implication) without evidence ids, or citing an id that is not stored;
* an event older than the run's window (or in the future);
* a malformed signal (missing fields, more than 3 facts, unknown category, duplicate id).

On the first failed check the skill fixes the file and checks again. From the second failure on,
the toolbox drops what is still invalid (a claim, or the whole signal when no fact or no job
implication is left) and logs each drop with its reason. Priority (HOCH/MITTEL/TIEF) is set
later by scoring (T-12), not here.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from bizintel.models import Category, PartialDate, Window

SIGNALS_FILE = "signals.json"
SIGNAL_ID = r"^G\d+$"


class ClaimIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=10, max_length=700)
    evidence: list[str] = Field(default_factory=list)

    @field_validator("evidence")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(x.strip() for x in v if x and x.strip()))


class SignalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(pattern=SIGNAL_ID)
    category: Category
    company: str = Field(min_length=1)
    headline: str = Field(min_length=5, max_length=200)
    event_date: PartialDate
    locations: list[str] = Field(default_factory=list)
    facts: list[ClaimIn] = Field(min_length=1, max_length=3)
    job_implication: ClaimIn
    window_days: Window


class Problem(BaseModel):
    signal: str  # signal id, or "#3" when the id itself is unusable
    where: str  # "signal", "facts[1]", "job_implication", "window"
    message: str

    def line(self) -> str:
        return f"{self.signal} {self.where}: {self.message}"


def _latest_day(d: PartialDate) -> date:
    if d.day:
        return d.earliest()
    if d.month:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        return date.fromordinal(nxt.toordinal() - 1)
    return date(d.year, 12, 31)


def check_signals(
    data: Any, evidence_ids: set[str], since: date, today: date
) -> tuple[list[SignalIn], list[Problem], list[dict[str, Any]]]:
    """Returns (valid signals as submitted, problems, raw signals that failed the schema)."""
    problems: list[Problem] = []
    if not isinstance(data, dict) or not isinstance(data.get("signals"), list):
        problems.append(
            Problem(signal="(file)", where="signals", message='must be {"signals": [ ... ]}')
        )
        return [], problems, []

    signals: list[SignalIn] = []
    broken: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for n, raw in enumerate(data["signals"], 1):
        label = raw.get("id") if isinstance(raw, dict) and raw.get("id") else f"#{n}"
        try:
            sig = SignalIn.model_validate(raw)
        except ValidationError as e:
            for err in e.errors():
                loc = ".".join(str(p) for p in err["loc"]) or "signal"
                problems.append(Problem(signal=str(label), where=loc, message=err["msg"]))
            broken.append(raw if isinstance(raw, dict) else {"id": label})
            continue
        if sig.id in seen_ids:
            problems.append(
                Problem(
                    signal=f"{sig.id} (2nd)",
                    where="id",
                    message="duplicate signal id; the second one is not used",
                )
            )
            continue
        seen_ids.add(sig.id)

        if _latest_day(sig.event_date) < since:
            problems.append(
                Problem(
                    signal=sig.id,
                    where="event_date",
                    message=f"event {sig.event_date} is older than the window "
                    f"(since {since:%d.%m.%Y})",
                )
            )
        if sig.event_date.earliest() > today:
            problems.append(
                Problem(
                    signal=sig.id,
                    where="event_date",
                    message=f"event {sig.event_date} is in the future",
                )
            )
        claims = [(f"facts[{i}]", c) for i, c in enumerate(sig.facts)]
        claims.append(("job_implication", sig.job_implication))
        for where, claim in claims:
            if not claim.evidence:
                problems.append(
                    Problem(
                        signal=sig.id,
                        where=where,
                        message="no evidence ids; every claim needs a source",
                    )
                )
            unknown = [x for x in claim.evidence if x not in evidence_ids]
            if unknown:
                problems.append(
                    Problem(
                        signal=sig.id,
                        where=where,
                        message=f"unknown evidence ids: {', '.join(unknown)}",
                    )
                )
        signals.append(sig)
    return signals, problems, broken


def drop_invalid(
    signals: list[SignalIn], problems: list[Problem], broken: list[dict[str, Any]]
) -> tuple[list[SignalIn], list[dict[str, str]]]:
    """Remove what is still invalid; returns (kept signals, dropped items with reasons)."""
    dropped: list[dict[str, str]] = []
    for raw in broken:
        reasons = [p.line() for p in problems if p.signal == str(raw.get("id"))]
        dropped.append(
            {
                "what": f"signal {raw.get('id')}",
                "reason": "; ".join(reasons) or "does not match the schema",
            }
        )

    for p in problems:
        if p.where == "id":
            dropped.append({"what": f"signal {p.signal}", "reason": p.message})

    by_signal: dict[str, list[Problem]] = {}
    for p in problems:
        by_signal.setdefault(p.signal, []).append(p)

    kept: list[SignalIn] = []
    for sig in signals:
        mine = by_signal.get(sig.id, [])
        fatal = [p for p in mine if p.where in ("event_date", "job_implication")]
        if fatal:
            dropped.append(
                {"what": f"signal {sig.id}", "reason": "; ".join(p.line() for p in fatal)}
            )
            continue
        bad_facts = {p.where for p in mine if p.where.startswith("facts[")}
        facts = [f for i, f in enumerate(sig.facts) if f"facts[{i}]" not in bad_facts]
        for where in sorted(bad_facts):
            reasons = "; ".join(p.message for p in mine if p.where == where)
            dropped.append({"what": f"{sig.id} {where}", "reason": reasons})
        if not facts:
            dropped.append({"what": f"signal {sig.id}", "reason": "no valid fact left"})
            continue
        kept.append(sig.model_copy(update={"facts": facts}))
    return kept, dropped
