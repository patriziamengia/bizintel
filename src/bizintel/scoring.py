"""Priority scoring and time windows (T-12).

`bizintel score <run>` gives every ranked signal a priority, HOCH / MITTEL / TIEF, and stores
the reasons. The rules are in a JSON file, not in the skill's prompt: `scoring_rules.json` in
this package, or the file named by `scoring_rules` in `bizintel_config.json`.

How a priority is set (the sample's split):

1. **Hiring window** gives the starting level: the window ends within 90 days → HOCH; it starts
   before day 180 → MITTEL; otherwise TIEF (information).
2. **Caps** can only lower it, never raise it:
   * function focus: no focus keyword in the signal → TIEF; only one → at most MITTEL;
   * the job implication says there is no hiring effect ("keine Hiring Wirkung") → TIEF;
   * location: every named place is abroad (no Swiss place, no remote role) → TIEF;
     a Swiss place outside the target region is allowed by default (`home_country_cap`), as
     in the sample, where Basel roles score HOCH for a Zürich search; T-13 adds distances;
   * recency: event older than 270 days → at most MITTEL;
   * single voice: every fact rests only on review sites → at most MITTEL.

Every step that matters is written to the signal's `score.reasons`.
"""

from __future__ import annotations

import json
import re
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from bizintel.geo import locate
from bizintel.models import PartialDate, Priority
from bizintel.verify import fold

RULES_FILE = "scoring_rules.json"
LONG_TERM = 6  # keywords this long also match inside words
ORDER = [Priority.HOCH, Priority.MITTEL, Priority.TIEF]


class _Rules(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WindowRules(_Rules):
    hoch_if_max_days_at_most: int = Field(ge=0)
    mittel_if_min_days_below: int = Field(ge=0)


class FocusRules(_Rules):
    strong_hits: int = Field(ge=1)
    none_cap: Priority | None
    weak_cap: Priority | None
    keywords: dict[str, list[str]]


class NoEffectRules(_Rules):
    cap: Priority | None
    phrases: list[str]


class LocationRules(_Rules):
    abroad_only_cap: Priority | None
    home_country_cap: Priority | None
    remote_markers: list[str]
    home_markers: list[str]
    abroad_markers: list[str]


class RecencyRules(_Rules):
    stale_after_days: int = Field(ge=1)
    stale_cap: Priority | None


class PointsRules(_Rules):
    priority: dict[Priority, int]
    location: dict[Literal["region", "remote", "home", "unknown", "none", "abroad"], int]
    per_focus_hit: int = Field(ge=0)
    max_focus_hits: int = Field(ge=0)
    window_horizon_days: int = Field(ge=1)
    window_max: int = Field(ge=0)


class LeadRules(_Rules):
    count: int = Field(ge=1, le=10)
    priorities: list[Priority]
    plan_b_last: bool


class ScoringRules(_Rules):
    version: Literal[1]
    window: WindowRules
    focus: FocusRules
    no_effect: NoEffectRules
    location: LocationRules
    recency: RecencyRules
    single_voice_cap: Priority | None
    points: PointsRules
    leads: LeadRules


def load_rules(path: str | Path | None = None) -> ScoringRules:
    if path:
        text = Path(path).read_text(encoding="utf-8")
    else:
        text = resources.files("bizintel").joinpath(RULES_FILE).read_text(encoding="utf-8")
    return ScoringRules.model_validate(json.loads(text))


# --------------------------------------------------------------------------- matching


def _case_sensitive(term: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", term)
    return bool(letters) and letters.isupper() and len(letters) <= 4


def _pattern(term: str) -> re.Pattern[str]:
    if _case_sensitive(term):
        return re.compile(rf"(?<![\w/&]){re.escape(term)}(?![\w/&])")
    if len(term) >= LONG_TERM:  # also inside German compounds: "Projektcontrolling"
        return re.compile(re.escape(fold(term)))
    return re.compile(rf"(?<!\w){re.escape(fold(term))}")


def find_terms(text: str, terms: list[str]) -> list[str]:
    """Terms that occur in `text`: short all-caps terms (IT, AI, US) as written, the rest
    case- and accent-insensitive at a word start ("Daten" also finds "Datenplattform"), and
    terms of 6 letters or more anywhere in a word ("Buchhaltung" in "Anlagenbuchhaltung")."""
    folded = fold(text)
    found = []
    for term in terms:
        hay = text if _case_sensitive(term) else folded
        if _pattern(term).search(hay):
            found.append(term)
    return found


def _focus_terms(focus: list[str], rules: FocusRules) -> tuple[list[str], list[str]]:
    """Keywords for the run's focus, and notes for focus names without a keyword list."""
    lists = {fold(k): v for k, v in rules.keywords.items()}
    terms: list[str] = []
    notes: list[str] = []
    for name in focus:
        key = fold(name)
        match = lists.get(key) or next((v for k, v in lists.items() if k in key or key in k), None)
        if match:
            terms.extend(match)
        else:
            words = [w for w in re.findall(r"[\w&/]+", name) if len(w) > 2 or w.isupper()]
            terms.extend([name, *words])
            notes.append(f"no keyword list for focus '{name}'; using its own words")
    return list(dict.fromkeys(terms)), notes


def classify_place(
    place: str, rules: LocationRules, target: dict[str, Any] | None = None
) -> tuple[str, str]:
    """(kind, label): kind is remote, region (within the radius), home, abroad or unknown.
    Listed places (`places.json`) are measured; others fall back to the marker lists."""
    if find_terms(place, rules.remote_markers):
        return "remote", place
    if target is not None:
        info = locate(place, target)
        if info["known"]:
            label = place
            if "approx_km" in info:
                label = f"{place} (approx. {info['approx_km']} km)"
                if info["within_radius"]:
                    return "region", label
            return ("home" if info["country"] == "CH" else "abroad"), label
    return _marker_kind(place, rules), place


def _marker_kind(place: str, rules: LocationRules) -> str:
    if find_terms(place, rules.home_markers):
        return "home"
    if find_terms(place, rules.abroad_markers):
        return "abroad"
    return "unknown"


# --------------------------------------------------------------------------- scoring


def _cap(level: Priority, cap: Priority | None) -> Priority:
    if cap is None:
        return level
    return max(level, cap, key=ORDER.index)


def _span_end(d: PartialDate) -> date:
    if d.day:
        return d.earliest()
    if d.month:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        return date.fromordinal(nxt.toordinal() - 1)
    return date(d.year, 12, 31)


def score_signal(
    sig: dict[str, Any],
    focus: list[str],
    region: str,
    today: date,
    rules: ScoringRules,
    target: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """`target` (resolved, with lat/lon/radius_km) lets listed places be measured."""
    reasons: list[str] = []
    w = sig["window_days"]
    lo, hi = w["min_days"], w["max_days"]
    if hi <= rules.window.hoch_if_max_days_at_most:
        level = Priority.HOCH
    elif lo < rules.window.mittel_if_min_days_below:
        level = Priority.MITTEL
    else:
        level = Priority.TIEF
    reasons.append(f"window {lo}–{hi} days → {level}")

    def lower(cap: Priority | None, why: str) -> None:
        nonlocal level
        if cap is None:
            reasons.append(why)
            return
        new = _cap(level, cap)
        reasons.append(f"{why} → {new}" if new != level else f"{why} (at most {cap})")
        level = new

    implication = sig["job_implication"]["text"]
    text = " ".join([sig["headline"], *(f["text"] for f in sig["facts"]), implication])

    terms, notes = _focus_terms(focus, rules.focus)
    reasons.extend(notes)
    hits = find_terms(text, terms)
    if focus:
        if hits:
            reasons.append(f"focus {', '.join(focus)}: {', '.join(hits)}")
        if not hits:
            lower(rules.focus.none_cap, f"nothing about {', '.join(focus)}")
        elif len(hits) < rules.focus.strong_hits:
            lower(rules.focus.weak_cap, f"little about {', '.join(focus)}")
    else:
        reasons.append("no function focus given; focus not scored")

    no_effect = find_terms(implication, rules.no_effect.phrases)
    if no_effect:
        lower(rules.no_effect.cap, f"job implication says '{no_effect[0]}'")

    places = {p: classify_place(p, rules.location, target) for p in sig.get("locations", [])}
    kinds = {k for k, _ in places.values()}
    in_region = [
        lbl
        for p, (k, lbl) in places.items()
        if k == "region" or (region and fold(region) in fold(p))
    ]
    if in_region:
        reasons.append(f"in the target region: {', '.join(in_region)}")
    elif "remote" in kinds:
        reasons.append("location-independent role possible")
    elif places and kinds == {"abroad"}:
        abroad = [lbl for _, lbl in places.values()]
        lower(rules.location.abroad_only_cap, f"abroad only: {', '.join(abroad)}")
    elif "home" in kinds:
        home = [lbl for k, lbl in places.values() if k == "home"]
        lower(rules.location.home_country_cap, f"Swiss location, not {region}: {', '.join(home)}")
    elif not places:
        reasons.append("no location named")
    else:
        unknown = [lbl for k, lbl in places.values() if k == "unknown"]
        reasons.append(f"location not classified: {', '.join(unknown)}")

    event = PartialDate.model_validate(sig["event_date"])
    age = (today - _span_end(event)).days
    if age > rules.recency.stale_after_days:
        lower(rules.recency.stale_cap, f"event {event.format_ch()} is {age} days old")

    facts = sig["facts"]
    if facts and all(f.get("single_voice") for f in facts):
        lower(rules.single_voice_cap, "facts rest on review sites only (single voice)")

    location = _best_location(kinds) if places else "none"
    return {
        "priority": str(level),
        "reasons": reasons,
        "focus_hits": hits,
        "location": location,
        "points": points(level, location, len(hits), sig["window_days"], rules.points),
    }


_LOCATION_ORDER = ["region", "remote", "home", "unknown", "abroad"]


def _best_location(kinds: set[str]) -> str:
    return next(k for k in _LOCATION_ORDER if k in kinds)


def points(
    level: Priority, location: str, focus_hits: int, window: dict[str, int], rules: PointsRules
) -> int:
    """Rank within and across levels, for the Top 5 leads (T-14): level, then place, focus
    and how soon the hiring window opens."""
    horizon = rules.window_horizon_days
    soon = (horizon - min(window["min_days"], horizon)) / horizon * rules.window_max
    return round(
        rules.priority[level]
        + rules.location[location]
        + min(focus_hits, rules.max_focus_hits) * rules.per_focus_hit
        + soon
    )


def score_signals(
    signals: list[dict[str, Any]],
    focus: list[str],
    region: str,
    today: date,
    rules: ScoringRules,
    target: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Scored signals, HOCH first; within a level the newest event first, then by id."""
    scored = []
    for sig in signals:
        score = score_signal(sig, focus, region, today, rules, target)
        scored.append({**sig, "priority": score["priority"], "score": score})

    def key(s: dict[str, Any]) -> tuple[int, int, int]:
        event = PartialDate.model_validate(s["event_date"]).earliest()
        num = int(s["id"][1:]) if s["id"][1:].isdigit() else 0
        return ORDER.index(Priority(s["priority"])), -event.toordinal(), num

    return sorted(scored, key=key)
