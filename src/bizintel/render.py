"""HTML/PDF renderer (T-17).

`bizintel render <run>` turns the checked hand-over files into the briefing, as HTML and as
PDF (WeasyPrint), laid out like the sample in `docs/reference`:

cover · Executive Summary (counters, key insight, Top 5 leads, Industry Mood) · signals in
detail by category (badge, facts, job implication, `Quelle:`) · Branchentrends · Job Opportunity
Prioritäten · Methodik und Quellen (register) · back cover with the issuer (only if one is
configured; no issuer branding by default).

The renderer invents nothing and numbers nothing: every text comes from a checked file, every
`Quelle:` line and register entry from `register.json`. It refuses to render when a file is
missing or was changed after its check:

* `signals.json` must have a `verified` block whose hash matches the signals (T-10), and the
  `ranked` (T-11) and `scored` (T-12) blocks;
* `narrative_checked.json` must belong to the current `narrative.json` (hash);
* `register.json` must cover exactly the blocks of the current files (T-16).

Swiss conventions: dates `TT.MM.JJJJ`, thousands separator `'` for numbers the renderer
formats, and in German `ss` for `ß` throughout.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, PackageLoader, select_autoescape
from markupsafe import Markup, escape

from bizintel.models import format_date_ch
from bizintel.narrative import NARRATIVE_CHECKED_FILE, NARRATIVE_FILE, narrative_hash
from bizintel.region import REGION_FILE
from bizintel.register import CATEGORY_ORDER, REGISTER_FILE, report_blocks
from bizintel.signals import SIGNALS_FILE
from bizintel.table import TABLE_CHECKED_FILE
from bizintel.verify import signals_hash

TEMPLATE = "briefing.html.j2"
STYLES = "briefing.css"

TEXT: dict[str, dict[str, Any]] = {
    "de": {
        "title": "Business Intelligence Briefing",
        "country": "Schweiz",
        "focus": "Fokus",
        "target": "Zielregion",
        "radius": "Radius",
        "report_date": "Berichtsdatum",
        "watchlist": "Watchlist",
        "companies": ("Unternehmen", "Unternehmen"),
        "incl": "inkl.",
        "first_run": "Erster Lauf: alle Signale der letzten zwölf Monate gelten als neu",
        "follow_up": "Folgelauf: nur Signale seit dem Lauf vom {date}",
        "summary": "Executive Summary",
        "counter": {
            "HOCH": "HOCH · 0 bis 90 Tage",
            "MITTEL": "MITTEL · 90 bis 180 Tage",
            "TIEF": "TIEF · Information",
            "total": "Signale total",
        },
        "key_insight": "Wichtigste Erkenntnis für die Zielregion",
        "leads": "Top 5 Job Opportunity Leads",
        "mood": "Industry Mood",
        "signals": "{company}: Signale im Detail",
        "signals_line": "{n} {new}Signale · {h} HOCH · {m} MITTEL · {t} TIEF",
        "new": "neue ",
        "categories": {
            "funding_ma_finance": "Funding, M&A, Finanzen",
            "leadership_hiring": "Leadership und Hiring",
            "products_expansion": "Produkte und Expansion",
            "regulatory_market": "Regulatorik und Markt",
        },
        "implication": "Job Implikation",
        "single_voice": "Einzelstimme",
        "trends": "Branchentrends",
        "table": "Job Opportunity Prioritäten",
        "columns": ["Priorität", "Firma", "Signal", "Wahrscheinliche Rollen", "Fenster", "Aktion"],
        "plan_b_note": (
            "Hinweis: {names} {verb} nicht auf der Watchlist. {pronoun} als Ausweichoptionen "
            "innerhalb des {radius} km Radius aufgeführt. Mit {commands} {verb2} sich aufnehmen."
        ),
        "methodik": "Methodik und Quellen",
        "register": "Quellenverzeichnis",
        "page": "Seite",
        "and": "und",
    },
    "en": {
        "title": "Business Intelligence Briefing",
        "country": "Switzerland",
        "focus": "Focus",
        "target": "target region",
        "radius": "radius",
        "report_date": "Report date",
        "watchlist": "Watchlist",
        "companies": ("company", "companies"),
        "incl": "incl.",
        "first_run": "First run: all signals of the last twelve months count as new",
        "follow_up": "Follow-up run: only signals since the run of {date}",
        "summary": "Executive Summary",
        "counter": {
            "HOCH": "HOCH · 0 to 90 days",
            "MITTEL": "MITTEL · 90 to 180 days",
            "TIEF": "TIEF · information",
            "total": "signals in total",
        },
        "key_insight": "Key insight for the target region",
        "leads": "Top 5 Job Opportunity Leads",
        "mood": "Industry Mood",
        "signals": "{company}: Signals in Detail",
        "signals_line": "{n} {new}signals · {h} HOCH · {m} MITTEL · {t} TIEF",
        "new": "new ",
        "categories": {
            "funding_ma_finance": "Funding, M&A, Finance",
            "leadership_hiring": "Leadership and Hiring",
            "products_expansion": "Products and Expansion",
            "regulatory_market": "Regulatory and Market",
        },
        "implication": "Job implication",
        "single_voice": "single voice",
        "trends": "Industry Trends",
        "table": "Job Opportunity Priorities",
        "columns": ["Priority", "Company", "Signal", "Likely roles", "Window", "Action"],
        "plan_b_note": (
            "Note: {names} {verb} not on the watchlist. {pronoun} listed as alternatives within "
            "the {radius} km radius. Add {obj} with {commands}."
        ),
        "methodik": "Method and Sources",
        "register": "Sources",
        "page": "Page",
        "and": "and",
    },
}


class RenderError(Exception):
    """A checked file is missing or was changed after its check."""


# --------------------------------------------------------------------------- conventions


def swiss(text: str, lang: str) -> str:
    """Swiss German spelling: `ss` for `ß` (German reports)."""
    return text.replace("ß", "ss").replace("ẞ", "SS") if lang == "de" else text


def thousands(n: int) -> str:
    """`15000` → `15'000`."""
    return f"{n:,}".replace(",", "'")


def _ascii(text: str) -> str:
    text = text.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    text = text.replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue").replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")


def file_name(sector: str | None, company: str, focus: list[str], region: str, day: date) -> str:
    """`BizIntel_<Sector>_<Company>_<Focus>_<Region>_<YYYY-MM-DD>.pdf`."""
    words = [w for f in focus for w in re.split(r"\s+(?:und|and|et|&)\s+|\s*,\s*", f) if w]
    parts = [sector or "", company, "_".join(_ascii(w) for w in words), region]
    stem = "_".join(p for p in (_ascii(x) for x in parts) if p)
    return f"BizIntel_{stem}_{day.isoformat()}.pdf"


def _join(items: list[str], word: str) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {word} " + items[-1]


# --------------------------------------------------------------------------- guards


def _load(run: Path, name: str) -> Any:
    path = run / name
    if not path.exists():
        raise RenderError(f"{name} is missing")
    return json.loads(path.read_text(encoding="utf-8"))


def load_inputs(run: Path) -> dict[str, Any]:
    data = _load(run, SIGNALS_FILE)
    verified = data.get("verified") or {}
    if verified.get("hash") != signals_hash(data.get("signals", [])):
        raise RenderError(
            "signals.json is not verified, or changed after verification; "
            "run check signals, verify, verify --apply, rank and score again"
        )
    for block, step in (("ranked", "rank"), ("scored", "score")):
        if not data.get(block):
            raise RenderError(f"signals.json is not {block}; run `bizintel {step}`")
    narrative = _load(run, NARRATIVE_CHECKED_FILE)
    raw_path = run / NARRATIVE_FILE
    raw = raw_path.read_text(encoding="utf-8") if raw_path.exists() else ""
    if narrative.get("verified", {}).get("narrative_hash") != narrative_hash(raw):
        raise RenderError("narrative.json changed after its check; run `check narrative` again")
    table = _load(run, TABLE_CHECKED_FILE)
    register = _load(run, REGISTER_FILE)
    blocks = report_blocks(narrative, data["signals"], table)
    current = {b: [register["numbers"].get(e) for e in dict.fromkeys(ids)] for b, ids in blocks}
    stored = {b: q["numbers"] for b, q in register.get("quelle", {}).items()}
    if current != stored:
        raise RenderError("register.json does not match the checked files; run `register` again")
    region_path = run / REGION_FILE
    region = json.loads(region_path.read_text("utf-8")) if region_path.exists() else {}
    return {
        "signals": data["signals"],
        "narrative": narrative,
        "table": table,
        "register": register,
        "region": region,
    }


# --------------------------------------------------------------------------- context


def register_line(entry: dict[str, Any], lang: str) -> dict[str, str]:
    """Split a register entry for layout only (bold head, URL in colour). The words are
    register.json's: head + ": " + text + " " + url is the entry."""
    line = swiss(entry["entry"], lang)
    head, _, rest = line.partition(": ")
    url = entry.get("url") or ""
    if url and rest.endswith(" " + url):
        return {"head": head, "text": rest[: -len(url) - 1], "url": url}
    return {"head": head, "text": rest, "url": ""}


def _sentences(block: dict[str, Any]) -> str:
    return " ".join(s["text"] for s in block["sentences"])


def _lead_html(lead: dict[str, Any], lang: str) -> Markup:
    """Bold the label before the first colon, as in the sample ("ASPIRE (SAP S/4HANA): …")."""
    text = swiss(_sentences(lead), lang)
    head, sep, rest = text.partition(": ")
    if sep and len(head) <= 70:
        return Markup("<strong>{}:</strong> {}").format(head, rest)
    if lead.get("fallback"):
        return Markup("<strong>{}:</strong> {}").format(swiss(lead["headline"], lang), text)
    return Markup(escape(text))


def _claim_html(claim: dict[str, Any], t: dict[str, Any], lang: str) -> Markup:
    text = escape(swiss(claim["text"], lang))
    if claim.get("single_voice"):
        return Markup('{} <span class="voice">({})</span>').format(text, t["single_voice"])
    return Markup(text)


def build_context(
    inputs: dict[str, Any],
    *,
    plan: dict[str, Any],
    cfg: dict[str, Any],
    today: date,
    methodik: list[str] | None = None,
) -> dict[str, Any]:
    lang = inputs["register"].get("language") or cfg.get("language", "en")
    window = plan.get("window") or {}
    first = window.get("kind", "first_run") == "first_run"
    t = TEXT[lang]
    narrative, register = inputs["narrative"], inputs["register"]
    quelle = {b: swiss(q["line"], lang) for b, q in register["quelle"].items()}
    company = plan["company"]
    sector = plan.get("sector")
    focus = plan.get("function_focus") or []
    focus_text = _join(focus, t["and"]) if focus else ""
    region = plan.get("region") or {}
    region_name, radius = region.get("name", ""), region.get("radius_km", 10)

    watch = cfg.get("watchlist") or []
    names = []
    for w in watch:
        extra = [*w.get("subsidiaries", [])]
        names.append(w["company"] + (f" ({t['incl']} {', '.join(extra)})" if extra else ""))
    word = t["companies"][0] if len(watch) == 1 else t["companies"][1]
    watch_line = f"{t['watchlist']}: {len(watch)} {word}" + (
        f" ({'; '.join(names)})" if names else ""
    )

    signals = inputs["signals"]
    counters = narrative["counters"]
    cats = []
    for cat in CATEGORY_ORDER:
        cards = []
        for s in signals:
            if s["category"] != cat:
                continue
            cards.append(
                {
                    "priority": s["priority"],
                    "headline": swiss(s["headline"], lang),
                    "facts": Markup(" ").join(_claim_html(f, t, lang) for f in s["facts"]),
                    "implication": _claim_html(s["job_implication"], t, lang),
                    "quelle": quelle.get(f"signals.{s['id']}", ""),
                }
            )
        if cards:
            cats.append({"title": t["categories"][cat], "cards": cards})

    plan_b = inputs["region"].get("plan_b") or []
    plan_b_note = ""
    if plan_b:
        companies = [b["company"] for b in plan_b]
        commands = [f"'/bizintel add {c}'" for c in companies]
        many = len(companies) > 1
        if lang == "de":
            plan_b_note = t["plan_b_note"].format(
                names=_join(companies, t["and"]),
                verb="stehen" if many else "steht",
                pronoun="Sie sind" if many else "Es ist",
                radius=radius,
                commands=_join(commands, t["and"]),
                verb2="lassen" if many else "lässt",
            )
        else:
            plan_b_note = t["plan_b_note"].format(
                names=_join(companies, t["and"]),
                verb="are" if many else "is",
                pronoun="They are" if many else "It is",
                radius=radius,
                obj="them" if many else "it",
                commands=_join(commands, t["and"]),
            )

    header = " · ".join(
        p
        for p in [
            (cfg.get("issuer") or {}).get("name"),
            t["title"],
            company,
            focus_text,
            f"{region_name} +{radius} km" if region_name else "",
        ]
        if p
    )
    run_line = (
        t["first_run"]
        if first
        else t["follow_up"].format(date=format_date_ch(date.fromisoformat(window["since"])))
    )
    issuer = cfg.get("issuer") or {}
    return {
        "lang": lang,
        "t": t,
        "header": swiss(header, lang),
        "cover": {
            "sector_line": f"{sector} {t['country']}: {company}" if sector else company,
            "focus_line": " · ".join(
                p
                for p in [
                    f"{t['focus']} {focus_text}" if focus_text else "",
                    f"{t['target']} {region_name}, {t['radius']} {radius} km"
                    if region_name
                    else "",
                ]
                if p
            ),
            "date_line": f"{t['report_date']}: {format_date_ch(today)}",
            "watch_line": watch_line,
            "run_line": run_line,
            "issuer": issuer.get("footer"),
        },
        "counters": [
            {"key": k, "value": thousands(counters[k]), "label": t["counter"][k]}
            for k in ("HOCH", "MITTEL", "TIEF", "total")
        ],
        "key_insight": swiss(_sentences(narrative["key_insight"]), lang),
        "key_quelle": quelle.get("key_insight", ""),
        "leads": [
            {
                "rank": lead["rank"],
                "html": _lead_html(lead, lang),
                "quelle": quelle.get(f"leads.{lead['lead']}", ""),
            }
            for lead in narrative["leads"]
        ],
        "mood": swiss(_sentences(narrative["industry_mood"]), lang),
        "mood_quelle": quelle.get("industry_mood", ""),
        "signals_title": t["signals"].format(company=company),
        "signals_line": t["signals_line"].format(
            n=thousands(counters["total"]),
            new=t["new"],
            h=counters["HOCH"],
            m=counters["MITTEL"],
            t=counters["TIEF"],
        ),
        "categories": cats,
        "trends": [
            {
                "title": swiss(tr["title"], lang),
                "text": swiss(_sentences(tr), lang),
                "quelle": quelle.get(f"trends[{i}]", ""),
            }
            for i, tr in enumerate(narrative["trends"])
        ],
        "rows": [
            {
                **r,
                "label": swiss(r["label"], lang),
                "roles": swiss(", ".join(r["roles"]), lang),
                "action": swiss(r["action"], lang),
            }
            for r in inputs["table"]["rows"]
        ],
        "plan_b_note": plan_b_note,
        "table_quelle": quelle.get("table", ""),
        "methodik": [swiss(p, lang) for p in (methodik or [])],
        "register": [register_line(e, lang) for e in register["entries"]],
        "issuer": issuer if issuer.get("name") or issuer.get("footer") else None,
    }


def basic_methodik(lang: str, window: dict[str, Any], collected: int, cited: int) -> list[str]:
    """The short method note; T-18 adds the full account from the run log."""
    since = format_date_ch(date.fromisoformat(window["since"])) if window.get("since") else ""
    until = format_date_ch(date.fromisoformat(window["until"])) if window.get("until") else ""
    period = f" ({since} – {until})" if since and until else ""
    if lang == "de":
        return [
            f"Ausgewertet wurden öffentlich zugängliche Quellen{period}: {thousands(collected)} "
            f"Quellen gesammelt, davon {thousands(cited)} im Bericht zitiert.",
            "Jede Aussage trägt mindestens eine nummerierte Quelle [n], jede Quelle ein Datum. "
            "Aussagen ohne Beleg wurden nicht aufgenommen. Stützt sich eine Aussage auf eine "
            "einzelne Bewertungs- oder Jobplattform, ist sie als Einzelstimme markiert.",
        ]
    return [
        f"The briefing uses publicly available sources{period}: {thousands(collected)} sources "
        f"collected, {thousands(cited)} of them cited in the report.",
        "Every statement carries at least one numbered source [n], and every source has a date. "
        "Statements without a source were left out. A statement resting on a single review or "
        "job site is marked as a single voice.",
    ]


# --------------------------------------------------------------------------- output


def _env() -> Environment:
    return Environment(
        loader=PackageLoader("bizintel", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )


FONTS = Path(__file__).parent / "templates" / "fonts"


def render_html(context: dict[str, Any]) -> str:
    """The briefing as one self-contained HTML file (styles inline; fonts from the package)."""
    env = _env()
    css = env.get_template(STYLES).render(fonts=FONTS.as_uri(), t=context["t"])
    return env.get_template(TEMPLATE).render(css=Markup(css), **context)


def write_pdf(html: str, out: Path) -> None:
    from weasyprint import HTML  # imported here: slow to load, not needed by other commands

    HTML(string=html, base_url=str(FONTS.parent)).write_pdf(out)
