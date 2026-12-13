"""Source register and citation numbering (T-16).

`bizintel register <run>` walks the report in the order it is printed and numbers every source
by its first appearance, `[1]`, `[2]`, …:

1. Executive summary: key insight, the Top 5 leads, Industry Mood (`narrative_checked.json`);
2. signals in detail, by category (Funding/M&A/Finance, Leadership/Hiring,
   Products/Expansion, Regulatory/Market), in the order of `signals.json` (priority, then newest);
3. Branchentrends (`narrative_checked.json`);
4. the opportunity table (`table_checked.json`);
5. blocks added later (Methodik, T-18), passed in as extra blocks.

`register.json` holds the numbered entries, `[n] Publisher (Type): Title (date). URL`, and
the inline `Quelle:` line of every block, `[n] Publisher (Type), date`. The date is the
publication date at its real precision, else `abgerufen TT.MM.JJJJ` / `retrieved …`.
Only cited sources are in the register; a citation of an id that is not in the evidence store
is an error, so neither unused sources nor citations without an entry can occur.
"""

from __future__ import annotations

from typing import Any

from bizintel.evidence import Evidence, to_source
from bizintel.models import Category, SourceType

REGISTER_FILE = "register.json"

CATEGORY_ORDER = [
    Category.FUNDING_MA_FINANCE,
    Category.LEADERSHIP_HIRING,
    Category.PRODUCTS_EXPANSION,
    Category.REGULATORY_MARKET,
]

TYPE_LABEL = {
    "de": {
        SourceType.PRESS_RELEASE: "Medienmitteilung",
        SourceType.AD_HOC: "Ad hoc Mitteilung",
        SourceType.COMMERCIAL_REGISTER: "Handelsregister",
        SourceType.REVIEW_SITE: "Bewertungsportal",
    },
    "en": {
        SourceType.PRESS_RELEASE: "press release",
        SourceType.AD_HOC: "ad hoc announcement",
        SourceType.COMMERCIAL_REGISTER: "commercial register",
        SourceType.REVIEW_SITE: "review site",
    },
}
QUELLE = {"de": ("Quelle", "Quelle"), "en": ("Source", "Sources")}


def report_blocks(
    narrative: dict[str, Any],
    signals: list[dict[str, Any]],
    table: dict[str, Any],
    extra: list[tuple[str, list[str]]] | None = None,
) -> list[tuple[str, list[str]]]:
    """(block id, evidence ids) for every block with a `Quelle:` line, in report order."""
    blocks: list[tuple[str, list[str]]] = [("key_insight", narrative["key_insight"]["sources"])]
    blocks += [(f"leads.{lead['lead']}", lead["sources"]) for lead in narrative["leads"]]
    blocks.append(("industry_mood", narrative["industry_mood"]["sources"]))
    for cat in CATEGORY_ORDER:
        for s in signals:
            if s["category"] != cat:
                continue
            ids = [e for f in s["facts"] for e in f["evidence"]]
            ids += s["job_implication"]["evidence"]
            blocks.append((f"signals.{s['id']}", list(dict.fromkeys(ids))))
    blocks += [(f"trends[{i}]", t["sources"]) for i, t in enumerate(narrative["trends"])]
    blocks.append(("table", table["sources"]))
    blocks += extra or []
    return [(b, ids) for b, ids in blocks if ids]


def _type(ev: Evidence, lang: str) -> str:
    label = TYPE_LABEL[lang].get(ev.source_type)
    return f" ({label})" if label else ""


def build_register(
    blocks: list[tuple[str, list[str]]], evidence: list[Evidence], lang: str
) -> tuple[dict[str, Any] | None, list[str]]:
    """Returns (register document or None, problems)."""
    by_id = {e.id: e for e in evidence}
    missing = sorted(
        {e for _, ids in blocks for e in ids if e not in by_id}, key=lambda x: (len(x), x)
    )
    if missing:
        where = {e: [b for b, ids in blocks if e in ids] for e in missing}
        return None, [
            f"{e} is cited ({', '.join(where[e])}) but not in the evidence store" for e in missing
        ]

    number: dict[str, int] = {}
    for _, ids in blocks:
        for e in ids:
            number.setdefault(e, len(number) + 1)

    entries = []
    for eid, n in number.items():
        ev = by_id[eid]
        src = to_source(ev, str(n))
        date = src.date_label(lang)
        entries.append(
            {
                "n": n,
                "id": eid,
                "publisher": ev.publisher,
                "type": _type(ev, lang).strip(" ()") or None,
                "title": ev.title,
                "date": date,
                "url": ev.url,
                "single_voice": src.is_single_voice,
                "entry": f"[{n}] {ev.publisher}{_type(ev, lang)}: {ev.title} ({date}). {ev.url}",
                "inline": f"[{n}] {ev.publisher}{_type(ev, lang)}, {date}",
            }
        )
    inline = {e["id"]: e["inline"] for e in entries}
    one, many = QUELLE[lang]
    quelle = {}
    for block, ids in blocks:
        ordered = list(dict.fromkeys(ids))
        word = one if len(ordered) == 1 else many
        quelle[block] = {
            "numbers": [number[e] for e in ordered],
            "line": f"{word}: " + "; ".join(inline[e] for e in ordered),
        }
    return {
        "language": lang,
        "numbers": number,
        "entries": entries,
        "quelle": quelle,
    }, []


def register_problems(register: dict[str, Any], blocks: list[tuple[str, list[str]]]) -> list[str]:
    """The acceptance check: no unused entry, no citation without an entry."""
    cited = {e for _, ids in blocks for e in ids}
    listed = {e["id"] for e in register["entries"]}
    problems = [f"{e} is in the register but cited nowhere" for e in sorted(listed - cited)]
    problems += [f"{e} is cited but has no register entry" for e in sorted(cited - listed)]
    numbers = [e["n"] for e in register["entries"]]
    if numbers != list(range(1, len(numbers) + 1)):
        problems.append("register numbers are not 1..n")
    return problems
