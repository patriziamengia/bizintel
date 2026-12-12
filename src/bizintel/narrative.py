"""Executive summary, industry mood and trends (T-14).

**Computed by the toolbox** (`bizintel summary`, `summary.json`): the counters (HOCH, MITTEL, TIEF,
total) and the Top 5 job opportunity leads: the HOCH and MITTEL signals with the most points
(`scoring.points`), and, when there are Plan B employers in the radius, a Plan B lead (last, as
in the sample; `leads.plan_b_last` in the rules file).

**Written by the skill** (`narrative.json`): the key insight, a text for each lead, Industry
Mood and the trend paragraphs, as sentences. Every sentence lists the claim ids it rests on:

* `G6.facts[0]`, `G6.job_implication`: verified signal claims (`signals.json`);
* `R1`…: the key-insight sentences from `region.json`; `S1`…: its sites; `P1`…: its Plan B;
* `N1`…: context claims the skill adds in `narrative.json` itself (industry and market facts
  that are not part of a signal), each with evidence ids; they are checked like signal facts.

**Checked by the toolbox** (`bizintel check narrative`): figures, dates and names in every
sentence must be in the claims it cites or their sources; what can't be checked automatically
goes to the skill's reading check (`narrative_verdicts.json`), as in T-10. The `Quelle:` line of
each paragraph is computed from the sources of its sentences' claims, never written by hand.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from bizintel.evidence import Evidence
from bizintel.scoring import ORDER, ScoringRules
from bizintel.verify import ClaimResult, Verdict, check_claim

SUMMARY_FILE = "summary.json"
NARRATIVE_FILE = "narrative.json"
NARRATIVE_VERDICTS_FILE = "narrative_verdicts.json"
NARRATIVE_CHECKED_FILE = "narrative_checked.json"
PLAN_B_LEAD = "plan_b"

SIGNAL_CLAIM = re.compile(r"^(G\d+)\.(facts\[(\d+)\]|job_implication)$")


# --------------------------------------------------------------------------- summary


def summarize(
    signals: list[dict[str, Any]], region: dict[str, Any] | None, rules: ScoringRules
) -> dict[str, Any]:
    counters = {str(p): sum(s.get("priority") == p for s in signals) for p in ORDER}
    counters["total"] = len(signals)
    wanted = {str(p) for p in rules.leads.priorities}
    candidates = [s for s in signals if s.get("priority") in wanted]
    candidates.sort(
        key=lambda s: (
            -s["score"]["points"],
            ORDER.index(s["priority"]),
            int(s["id"][1:]) if s["id"][1:].isdigit() else 0,
        )
    )
    leads: list[dict[str, Any]] = [
        {
            "lead": s["id"],
            "kind": "signal",
            "priority": s["priority"],
            "points": s["score"]["points"],
            "headline": s["headline"],
        }
        for s in candidates
    ]
    plan_b = (region or {}).get("plan_b") or []
    count = rules.leads.count
    if plan_b and rules.leads.plan_b_last:
        lead = {
            "lead": PLAN_B_LEAD,
            "kind": "plan_b",
            "companies": [b["company"] for b in plan_b],
            "headline": "Plan B: " + ", ".join(f"{b['company']} ({b['place']})" for b in plan_b),
        }
        leads = [*leads[: count - 1], lead]
    leads = leads[:count]
    for n, lead in enumerate(leads, 1):
        lead["rank"] = n
    return {"counters": counters, "leads": leads}


# --------------------------------------------------------------------------- narrative in


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SentenceIn(_In):
    text: str = Field(min_length=10, max_length=600)
    claims: list[str] = Field(default_factory=list)


class LeadIn(_In):
    lead: str
    sentences: list[SentenceIn] = Field(min_length=1, max_length=4)


class TrendIn(_In):
    title: str = Field(min_length=3, max_length=80)
    sentences: list[SentenceIn] = Field(min_length=1, max_length=6)


class ContextClaimIn(_In):
    id: str = Field(pattern=r"^N\d+$")
    text: str = Field(min_length=10, max_length=600)
    evidence: list[str] = Field(min_length=1)


class NarrativeIn(_In):
    language: Literal["de", "en"]
    claims: list[ContextClaimIn] = Field(default_factory=list, max_length=15)
    key_insight: list[SentenceIn] = Field(default_factory=list, max_length=5)
    leads: list[LeadIn] = Field(default_factory=list)
    industry_mood: list[SentenceIn] = Field(default_factory=list, max_length=8)
    trends: list[TrendIn] = Field(default_factory=list, max_length=5)


def narrative_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- claims


def claim_table(
    nar: NarrativeIn, signals: list[dict[str, Any]], region: dict[str, Any] | None
) -> dict[str, dict[str, Any]]:
    """Every claim a sentence may cite: id → {text, evidence}."""
    table: dict[str, dict[str, Any]] = {}
    for s in signals:
        for i, f in enumerate(s["facts"]):
            table[f"{s['id']}.facts[{i}]"] = {"text": f["text"], "evidence": f["evidence"]}
        impl = s["job_implication"]
        table[f"{s['id']}.job_implication"] = {"text": impl["text"], "evidence": impl["evidence"]}
    region = region or {}
    for n, c in enumerate((region.get("key_insight") or {}).get(nar.language, []), 1):
        table[f"R{n}"] = {"text": c["text"], "evidence": c["evidence"]}
    for n, site in enumerate(region.get("sites", []), 1):
        extra = [f"{site['employees']} employees"] if site.get("employees") else []
        text = ", ".join([f"{site['name']} in {site['place']}", *extra, *site["functions"]])
        table[f"S{n}"] = {"text": text, "evidence": site["evidence"]}
    for n, b in enumerate(region.get("plan_b", []), 1):
        text = f"{b['company']} in {b['place']}: {', '.join(b['roles'])}"
        table[f"P{n}"] = {"text": text, "evidence": b["evidence"]}
    for c in nar.claims:
        table[c.id] = {"text": c.text, "evidence": c.evidence, "context": True}
    return table


def sentence_claims(nar: NarrativeIn) -> dict[str, list[str]]:
    """Sentence id (`leads.G9[0]`) → the claim ids it cites."""
    return {
        f"{prefix}[{i}]": sent.claims
        for _, prefix, sentences in paragraphs(nar)
        for i, sent in enumerate(sentences)
    }


def paragraphs(nar: NarrativeIn) -> list[tuple[str, str, list[SentenceIn]]]:
    """(paragraph id, sentence id prefix, sentences) in report order."""
    out: list[tuple[str, str, list[SentenceIn]]] = [("key_insight", "key_insight", nar.key_insight)]
    out += [(f"leads.{lead.lead}", f"leads.{lead.lead}", lead.sentences) for lead in nar.leads]
    out.append(("industry_mood", "industry_mood", nar.industry_mood))
    out += [(f"trends[{i}]", f"trends[{i}]", t.sentences) for i, t in enumerate(nar.trends)]
    return out


def structure_problems(
    nar: NarrativeIn, table: dict[str, dict[str, Any]], summary: dict[str, Any], ids: set[str]
) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for c in nar.claims:
        if c.id in seen:
            problems.append(f"{c.id}: duplicate claim id")
        seen.add(c.id)
        missing = [e for e in c.evidence if e not in ids]
        if missing:
            problems.append(f"{c.id}: unknown evidence ids: {', '.join(missing)}")
    for _, prefix, sentences in paragraphs(nar):
        for i, sent in enumerate(sentences):
            if not sent.claims:
                problems.append(f"{prefix}[{i}]: no claim ids; every sentence needs a claim")
            unknown = [c for c in sent.claims if c not in table]
            if unknown:
                problems.append(f"{prefix}[{i}]: unknown claim ids: {', '.join(unknown)}")
    expected = [lead["lead"] for lead in summary["leads"]]
    written = [lead.lead for lead in nar.leads]
    for lead in expected:
        if lead not in written:
            problems.append(f"leads: no text for lead {lead} (from summary.json)")
    for lead in written:
        if lead not in expected:
            problems.append(f"leads: {lead} is not one of the top leads in summary.json")
    if len(set(written)) != len(written):
        problems.append("leads: a lead is written twice")
    return problems


def check_items(
    nar: NarrativeIn,
    table: dict[str, dict[str, Any]],
    evidence: list[Evidence],
    known: set[str],
) -> list[ClaimResult]:
    """Automatic check of the context claims and of every sentence."""
    by_id = {e.id: e for e in evidence}
    results: list[ClaimResult] = []
    for c in nar.claims:
        cited = [by_id[e] for e in c.evidence if e in by_id]
        results.append(check_claim(c.id, "narrative", "fact", c.text, cited, known))
    for _, prefix, sentences in paragraphs(nar):
        for i, sent in enumerate(sentences):
            refs = [table[c] for c in sent.claims if c in table]
            ev_ids = list(dict.fromkeys(e for r in refs for e in r["evidence"]))
            cited = [by_id[e] for e in ev_ids if e in by_id]
            extra = " \n ".join(r["text"] for r in refs)
            result = check_claim(
                f"{prefix}[{i}]", prefix, "sentence", sent.text, cited, known, extra
            )
            results.append(result.model_copy(update={"evidence": ev_ids}))
    return results


# --------------------------------------------------------------------------- apply


def _sources(sentences: list[dict[str, Any]], table: dict[str, dict[str, Any]]) -> list[str]:
    return list(
        dict.fromkeys(e for s in sentences for c in s["claims"] for e in table[c]["evidence"])
    )


def build_checked(
    nar: NarrativeIn,
    table: dict[str, dict[str, Any]],
    results: list[ClaimResult],
    verdicts: list[Verdict],
    summary: dict[str, Any],
    signals: list[dict[str, Any]],
    raw_hash: str,
    today: date,
) -> tuple[dict[str, Any], list[dict[str, str]], list[str]]:
    """Returns (narrative_checked document, removed items with reasons, items missing a
    verdict). Removed context claims are taken out of the sentences that cite them; a sentence
    left without claims is removed too."""
    by_item = {v.claim: v for v in verdicts}
    missing = [r.claim for r in results if r.status == "read" and r.claim not in by_item]
    if missing:
        return {}, [], missing
    bad: dict[str, str] = {}
    for r in results:
        if r.status == "fail":
            bad[r.claim] = "; ".join(r.reasons)
        elif r.status == "read" and by_item[r.claim].verdict == "not_supported":
            bad[r.claim] = f"reading check: {by_item[r.claim].reason}"
    removed = [
        {"item": c.id, "text": c.text, "reason": bad[c.id]} for c in nar.claims if c.id in bad
    ]

    def keep(prefix: str, sentences: list[SentenceIn]) -> list[dict[str, Any]]:
        kept = []
        for i, sent in enumerate(sentences):
            item = f"{prefix}[{i}]"
            claims = [c for c in sent.claims if c in table and c not in bad]
            if item in bad:
                removed.append({"item": item, "text": sent.text, "reason": bad[item]})
            elif not claims:
                removed.append(
                    {"item": item, "text": sent.text, "reason": "its claims were removed"}
                )
            else:
                kept.append({"text": sent.text, "claims": claims})
        return kept

    def block(sentences: list[dict[str, Any]], fallback: bool = False) -> dict[str, Any]:
        return {"sentences": sentences, "sources": _sources(sentences, table), "fallback": fallback}

    key = keep("key_insight", nar.key_insight)
    if not key:  # the toolbox's own sourced sentences from region.json
        key = [{"text": table[c]["text"], "claims": [c]} for c in table if re.match(r"^R\d+$", c)]
        key_block = block(key, fallback=bool(key))
    else:
        key_block = block(key)

    by_signal = {s["id"]: s for s in signals}
    written = {lead.lead: lead for lead in nar.leads}
    leads = []
    for lead in summary["leads"]:
        lid = lead["lead"]
        sentences = keep(f"leads.{lid}", written[lid].sentences) if lid in written else []
        fallback = False
        if not sentences:
            fallback = True
            if lid == PLAN_B_LEAD:
                claims = [c for c in table if re.match(r"^P\d+$", c)]
            else:
                sig = by_signal[lid]
                claims = [f"{lid}.facts[0]", f"{lid}.job_implication"] if sig["facts"] else []
            sentences = [{"text": table[c]["text"], "claims": [c]} for c in claims]
        leads.append({**lead, **block(sentences, fallback)})

    mood = keep("industry_mood", nar.industry_mood)
    trends = []
    for i, t in enumerate(nar.trends):
        sentences = keep(f"trends[{i}]", t.sentences)
        if sentences:
            trends.append({"title": t.title, **block(sentences)})
        else:
            removed.append({"item": f"trends[{i}]", "text": t.title, "reason": "no sentence left"})

    doc = {
        "verified": {
            "date": today.isoformat(),
            "narrative_hash": raw_hash,
            "items_checked": len(results),
            "items_removed": len(removed),
        },
        "language": nar.language,
        "counters": summary["counters"],
        "key_insight": key_block,
        "leads": leads,
        "industry_mood": block(mood),
        "trends": trends,
        "claims": {c: table[c] for c in _used_claims(key_block, leads, mood, trends)},
    }
    return doc, removed, []


def _used_claims(
    key_block: dict[str, Any],
    leads: list[dict[str, Any]],
    mood: list[dict[str, Any]],
    trends: list[dict[str, Any]],
) -> list[str]:
    sentences = [*key_block["sentences"], *mood]
    for block in [*leads, *trends]:
        sentences += block["sentences"]
    return list(dict.fromkeys(c for s in sentences for c in s["claims"]))
