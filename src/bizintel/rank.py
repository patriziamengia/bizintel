"""Source quality ranking and deduplication (T-11).

Runs after `verify --apply`, on verified claims only:

* **Source hierarchy** (the sample's): company press releases, ad hoc notices and official
  register notices > trade and business media > job portals and aggregators > review sites.
  Every claim's evidence list is put in that order, best first; within a tier the source with
  the earliest publication date (the original report) comes first.
* **Single voices**: a claim whose sources are all review sites gets `single_voice: true`; the
  report labels it "Einzelstimme" / "single voice".
* **Duplicates**: signals about the same event from several outlets are merged into one. Two
  signals are the same event when they are about the same company, in the same category,
  within `SAME_EVENT_DAYS` of each other, and either cite a common source or share at least
  half of their distinctive names and figures (`Progentos`, `1.45 billion`). The signal with
  the best source is kept; the others' facts move into it (best sourced first, at most 3), and
  their ids are listed in `merged_from`.

Merging only moves claims that already passed the verifier, so the merged signals stay
verified; `signals.json` keeps its `verified` block with the hash of the ranked signals.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from bizintel.evidence import Evidence
from bizintel.models import PartialDate, SourceType
from bizintel.verify import extract_names, extract_numbers, fold

SAME_EVENT_DAYS = 7
MAX_FACTS = 3

SOURCE_TIER: dict[SourceType, int] = {
    SourceType.PRESS_RELEASE: 1,
    SourceType.AD_HOC: 1,
    SourceType.COMMERCIAL_REGISTER: 1,
    SourceType.COMPANY_PAGE: 1,
    SourceType.TRADE_MEDIA: 2,
    SourceType.BUSINESS_MEDIA: 2,
    SourceType.JOB_PORTAL: 3,
    SourceType.OTHER: 3,
    SourceType.REVIEW_SITE: 4,
}

SINGLE_VOICE_LABEL = {"de": "Einzelstimme", "en": "single voice", "fr": "voix isolée"}

_UNKNOWN = (9, date.max, 10**9)


def _num(eid: str) -> int:
    return int(eid[1:]) if eid[1:].isdigit() else 10**9


def source_key(ev: Evidence | None) -> tuple[int, date, int]:
    """Lower is better: tier, then earliest publication (the original), then id."""
    if ev is None:
        return _UNKNOWN
    published = ev.published_date.earliest() if ev.published_date else date.max
    return (SOURCE_TIER[ev.source_type], published, _num(ev.id))


def order_evidence(ids: list[str], by_id: dict[str, Evidence]) -> list[str]:
    return sorted(dict.fromkeys(ids), key=lambda i: source_key(by_id.get(i)))


def is_single_voice(ids: list[str], by_id: dict[str, Evidence]) -> bool:
    known = [by_id[i] for i in ids if i in by_id]
    return bool(known) and all(e.source_type == SourceType.REVIEW_SITE for e in known)


def _best(ids: list[str], by_id: dict[str, Evidence]) -> tuple[int, date, int]:
    return min((source_key(by_id.get(i)) for i in ids), default=_UNKNOWN)


def _claims(sig: dict[str, Any]) -> list[dict[str, Any]]:
    return [*sig["facts"], sig["job_implication"]]


def _cited(sig: dict[str, Any]) -> set[str]:
    return {i for c in _claims(sig) for i in c["evidence"]}


def _span(value: Any) -> tuple[date, date]:
    d = PartialDate.model_validate(value)
    start = d.earliest()
    if d.day:
        return start, start
    if d.month:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        return start, nxt - timedelta(days=1)
    return start, date(d.year, 12, 31)


def _days_apart(a: Any, b: Any) -> int:
    (a0, a1), (b0, b1) = _span(a), _span(b)
    if a1 < b0:
        return (b0 - a1).days
    if b1 < a0:
        return (a0 - b1).days
    return 0


_YEAR = re.compile(r"^(19|20)\d\d$")


def event_tokens(sig: dict[str, Any], known: set[str]) -> set[str]:
    """Distinctive names and figures in the headline and facts (not the company or region)."""
    tokens: set[str] = set()
    for text in [sig["headline"], *(f["text"] for f in sig["facts"])]:
        for name in extract_names(text, known):
            tokens.update(w for w in fold(name).split() if w not in known and len(w) > 2)
        for raw, (value, unit) in extract_numbers(text):
            if unit == "num" and _YEAR.match(raw):
                continue
            tokens.add(f"{unit}:{value:.4g}")
    return tokens


def same_event(a: dict[str, Any], b: dict[str, Any], known: set[str]) -> tuple[bool, str]:
    if fold(a["company"]) != fold(b["company"]) or a["category"] != b["category"]:
        return False, ""
    gap = _days_apart(a["event_date"], b["event_date"])
    if gap > SAME_EVENT_DAYS:
        return False, ""
    shared_sources = sorted(_cited(a) & _cited(b), key=_num)
    if shared_sources:
        return True, f"same sources {', '.join(shared_sources)}"
    ta, tb = event_tokens(a, known), event_tokens(b, known)
    common = ta & tb
    if common and len(common) * 2 >= min(len(ta), len(tb)):
        shown = sorted(t.split(":", 1)[-1] for t in common)
        return True, f"same event: {', '.join(shown)}"
    return False, ""


def _groups(signals: list[dict[str, Any]], known: set[str]) -> list[tuple[list[int], str]]:
    """Index groups of signals about the same event (transitively), in file order."""
    parent = list(range(len(signals)))
    reasons: dict[int, list[str]] = {}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(signals)):
        for j in range(i + 1, len(signals)):
            same, why = same_event(signals[i], signals[j], known)
            if same and root(i) != root(j):
                ri, rj = root(i), root(j)
                parent[rj] = ri
                reasons.setdefault(ri, []).extend(reasons.pop(rj, []))
                reasons[ri].append(f"{signals[i]['id']} = {signals[j]['id']}: {why}")
    groups: dict[int, list[int]] = {}
    for i in range(len(signals)):
        groups.setdefault(root(i), []).append(i)
    return [(g, "; ".join(reasons.get(r, []))) for r, g in sorted(groups.items())]


def _with_order(claim: dict[str, Any], by_id: dict[str, Evidence]) -> dict[str, Any]:
    ids = order_evidence(claim["evidence"], by_id)
    return {**claim, "evidence": ids, "single_voice": is_single_voice(ids, by_id)}


def rank_signals(
    signals: list[dict[str, Any]], evidence: list[Evidence], known: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Returns (ranked signals, merges, trimmed facts). Signal order is kept (priority comes
    in T-12); a merged signal takes the place of its first member."""
    by_id = {e.id: e for e in evidence}
    ranked: list[dict[str, Any]] = []
    merges: list[dict[str, Any]] = []
    trimmed: list[dict[str, Any]] = []
    for members, reason in _groups(signals, known):
        group = [signals[i] for i in members]
        base = min(
            group,
            key=lambda s: (_best(sorted(_cited(s)), by_id), _num(s["id"])),
        )
        facts: dict[str, dict[str, Any]] = {}
        origin: dict[str, tuple[int, int]] = {}
        for pos, sig in enumerate([base, *(s for s in group if s is not base)]):
            for k, fact in enumerate(sig["facts"]):
                key = fold(fact["text"])
                if key in facts:
                    facts[key] = {
                        **facts[key],
                        "evidence": [*facts[key]["evidence"], *fact["evidence"]],
                    }
                else:
                    facts[key] = {**fact, "from": sig["id"]}
                    origin[key] = (pos, k)
        ordered = sorted(
            facts,
            key=lambda key: (_best(facts[key]["evidence"], by_id), origin[key]),
        )
        kept_facts = []
        for key in ordered:
            fact = dict(facts[key])
            from_id = fact.pop("from")
            if len(kept_facts) < MAX_FACTS:
                kept_facts.append(_with_order(fact, by_id))
            else:
                trimmed.append({"signal": base["id"], "from": from_id, "text": fact["text"]})
        others = [s["id"] for s in group if s is not base]
        locations = list(dict.fromkeys(loc for s in [base, *group] for loc in s["locations"]))
        merged = {
            **base,
            "locations": locations,
            "facts": kept_facts,
            "job_implication": _with_order(base["job_implication"], by_id),
        }
        if others:
            previous = [x for s in group for x in s.get("merged_from", [])]
            merged["merged_from"] = list(dict.fromkeys([*previous, *others]))
            merges.append({"into": base["id"], "merged": others, "reason": reason})
        ranked.append(merged)
    return ranked, merges, trimmed
