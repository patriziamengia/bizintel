"""Citation verifier, the quality gate (T-10).

Every claim in `signals.json` is checked against the excerpts of the evidence it cites.

`bizintel verify <run>` runs the deterministic checks and writes `verification.json`:

* **numbers and amounts** in the claim must appear in a cited excerpt or title. Scale words are
  understood, so `USD 1.45 billion` matches `1,450 million` or `1.45 Mrd.`; separators (`1'000`,
  `1,000`, `1 000`) and decimal commas are normalised;
* **dates** in the claim must match a date in a cited excerpt or title, or the publication date
  of a cited source (at the claim's precision);
* **names** (capitalised words other than the company, the region and common words) must appear
  in a cited excerpt or title.

A claim is `fail` when a number or date is not found, `pass` when every number, date and name is
found, and `read` otherwise: no checkable detail, a name not found, or a job implication (an
inference). The skill reads the `read` claims against their excerpts and writes `verdicts.json`.
`bizintel verify <run> --apply` then removes every `fail` and `not_supported` claim (and a signal
with no fact or no job implication left), logs each removal with its reason, and marks
`signals.json` as verified. Nothing unverified reaches the report.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from bizintel.dates import _MONTH_RE, MONTHS
from bizintel.evidence import Evidence

VERIFICATION_FILE = "verification.json"
VERDICTS_FILE = "verdicts.json"

Status = Literal["pass", "fail", "read"]


# --------------------------------------------------------------------------- text helpers


def fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    return re.sub(r"\s+", " ", t)


_DATE_PATTERNS = (
    (re.compile(r"(?<![\d.])(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})(?!\d)"), "dmy"),
    (re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)"), "ymd"),
    (re.compile(rf"(?<!\d)(\d{{1,2}})\.?\s+({_MONTH_RE})\.?,?\s+(\d{{4}})", re.I), "dMy"),
    (re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})", re.I), "Mdy"),
    (re.compile(r"(?<![\d.])(\d{1,2})\.(\d{4})(?!\d)"), "my"),
    (re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{4}})\b", re.I), "My"),
    (re.compile(r"(?<![\d.,'’])((?:19|20)\d{2})(?![\d.,'’]\d)"), "y"),
)

DateKey = tuple[int, int | None, int | None]


def _to_key(groups: tuple[str, ...], order: str) -> DateKey | None:
    try:
        if order == "dmy":
            d, m, y = int(groups[0]), int(groups[1]), int(groups[2])
        elif order == "ymd":
            y, m, d = int(groups[0]), int(groups[1]), int(groups[2])
        elif order == "dMy":
            d, m, y = int(groups[0]), MONTHS[groups[1].lower()], int(groups[2])
        elif order == "Mdy":
            m, d, y = MONTHS[groups[0].lower()], int(groups[1]), int(groups[2])
        elif order == "my":
            d, m, y = None, int(groups[0]), int(groups[1])
        elif order == "My":
            d, m, y = None, MONTHS[groups[0].lower()], int(groups[1])
        else:
            d, m, y = None, None, int(groups[0])
    except (KeyError, ValueError):
        return None
    if not 1900 <= y <= 2100 or (m is not None and not 1 <= m <= 12):
        return None
    if d is not None:
        try:
            date(y, m or 1, d)
        except ValueError:
            return None
    return (y, m, d)


def extract_dates(text: str, years: bool = True) -> tuple[list[DateKey], str]:
    """Dates in the text, most precise first; returns them and the text with dates removed.
    With `years=False` a bare year is kept in the text (so `2000 Stellen` stays a number)."""
    found: list[DateKey] = []
    rest = text
    for pattern, order in _DATE_PATTERNS:
        if order == "y" and not years:
            for m in pattern.finditer(rest):
                if (key := _to_key(m.groups(), order)) is not None:
                    found.append(key)
            continue

        def _take(m: re.Match[str], order: str = order) -> str:
            key = _to_key(m.groups(), order)
            if key is None:
                return m.group(0)
            found.append(key)
            return " "

        rest = pattern.sub(_take, rest)
    return found, rest


_SCALES = {
    "billion": 1e9,
    "billions": 1e9,
    "bn": 1e9,
    "bln": 1e9,
    "mrd": 1e9,
    "milliarde": 1e9,
    "milliarden": 1e9,
    "milliard": 1e9,
    "milliards": 1e9,
    "million": 1e6,
    "millions": 1e6,
    "mn": 1e6,
    "mio": 1e6,
    "millionen": 1e6,
    "m": 1e6,
    "thousand": 1e3,
    "tausend": 1e3,
    "k": 1e3,
}
_NUMBER = re.compile(
    r"(?<![\w.])(\d{1,3}(?:[’' ,.]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"(?:\s*(%|(?:percent|prozent|pour\s?cent|"
    + "|".join(sorted(_SCALES, key=len, reverse=True))
    + r")\b)\.?)?",
    re.IGNORECASE,
)


def _parse_number(raw: str) -> float | None:
    s = raw.replace("’", "'")
    if re.fullmatch(r"\d{1,3}(?:[' ]\d{3})+(?:[.,]\d+)?", s):  # 1'000 / 1 000 (Swiss)
        s = re.sub(r"[' ]", "", s).replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):  # 1,000.5
        s = s.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", s):  # 1.000,5 (German)
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


Number = tuple[float, str]  # (value with scale applied, kind: "pct" or "num")


def extract_numbers(text: str) -> list[tuple[str, Number]]:
    out: list[tuple[str, Number]] = []
    for m in _NUMBER.finditer(text):
        value = _parse_number(m.group(1))
        if value is None:
            continue
        unit = (m.group(2) or "").lower().replace(" ", "")
        if unit in ("%", "percent", "prozent", "pourcent"):
            out.append((m.group(0).strip().rstrip("."), (value, "pct")))
        else:
            raw = m.group(0).strip().rstrip(".")
            out.append((raw, (value * _SCALES.get(unit, 1), "num")))
    return out


def _same_number(a: Number, b: Number) -> bool:
    if a[1] != b[1]:
        return False
    if a[0] == b[0]:
        return True
    big = max(abs(a[0]), abs(b[0]))
    return big > 0 and abs(a[0] - b[0]) / big < 0.005


_COMMON_WORDS = """
    a an and the this that these those it its their they he she his her we our in on at of for
    to from by with as or but not no new also after before since until about over under
    between into per via than more most less up down out year years month months week weeks
    day days today job jobs role roles team teams site sites plan plans head chief ceo cfo coo
    cio cto chro md vp svp evp hr it r&d usd chf eur gbp us eu uk swiss switzerland europe
    european american global group holding ag sa se ltd inc plc gmbh co corp company companies
    der die das und ein eine im am zum zur mit von für bei auf neu neue neuer le la les des du
    et en un une pour avec sur ist sind wird werden hat haben will would could should may
    might can integration q1 q2 q3 q4 h1 h2 fy ipo m&a ai erp ibp s&op sap opex capex ebitda
    gmp fda ema swissmedic monday tuesday wednesday thursday friday saturday sunday
    """
_COMMON = set(_COMMON_WORDS.split()) | set(MONTHS) | set(_SCALES)


_GERMAN_WORDS = """
    der die das den dem des und mit von für ist sind wird werden im zu auf bei nach eine ein
    einen sich nicht auch rund bis über unter seit
"""
_GERMAN = set(_GERMAN_WORDS.split())


def _is_german(text: str) -> bool:
    words = re.findall(r"[a-zäöüß]+", text.lower())
    return any(w in _GERMAN for w in words)


def _distinctive(word: str) -> bool:
    """`PathAI`, `SHAB`, `S&OP`: capitals beyond the first letter."""
    return any(c.isupper() for c in word[1:])


def extract_names(text: str, known: set[str]) -> list[str]:
    """Capitalised word groups not at the start of a sentence, minus common and known words.
    German capitalises every noun, so there only groups of two or more words and words like
    `PathAI` count as names."""
    german = _is_german(text)
    names: list[str] = []
    words = re.findall(r"[\w&'’.-]+|[.!?:;]", text)
    group: list[str] = []
    sentence_start = True
    for w in words + ["."]:
        if w in ".!?:;":
            _close(group, names, german)
            group, sentence_start = [], True
            continue
        clean = w.strip(".'’-")
        is_cap = bool(clean) and clean[0].isupper() and not clean.isdigit()
        keep = (
            is_cap
            and not sentence_start
            and fold(clean) not in _COMMON
            and fold(clean) not in known
            and len(clean) > 1
        )
        if keep:
            group.append(clean)
        elif group:
            _close(group, names, german)
            group = []
        sentence_start = False
    return list(dict.fromkeys(names))


def _close(group: list[str], names: list[str], german: bool) -> None:
    if not group:
        return
    if german and len(group) == 1 and not _distinctive(group[0]):
        return
    names.append(" ".join(group))


# --------------------------------------------------------------------------- one claim


class ClaimResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str  # "G1.facts[0]" or "G1.job_implication"
    signal: str
    kind: Literal["fact", "job_implication", "sentence"]
    text: str
    evidence: list[str]
    status: Status
    reasons: list[str] = Field(default_factory=list)


# Hiring windows in a job implication ("within 90 days", "0–90 Tage") are estimates, not facts.
_WINDOW = re.compile(
    r"\d+\s*(?:[-–]|to|bis|à)?\s*\d*\s*(?:days?|tage?n?|weeks?|wochen|months?|monaten?|"
    r"jours|semaines|mois)\b",
    re.IGNORECASE,
)


def _date_ok(key: DateKey, haystack: list[DateKey]) -> bool:
    """The claim date is in the sources at the claim's own precision."""
    y, m, d = key
    for hy, hm, hd in haystack:
        if hy == y and (m is None or (hm == m and (d is None or hd == d))):
            return True
    return False


def check_claim(
    claim_id: str,
    signal_id: str,
    kind: Literal["fact", "job_implication", "sentence"],
    text: str,
    cited: list[Evidence],
    known_words: set[str],
    extra_text: str = "",
) -> ClaimResult:
    """`extra_text`: verified claim texts a summary sentence may also draw on (T-14)."""
    sources_text = " \n ".join(
        [*(f"{e.publisher}: {e.title}. {e.excerpt}" for e in cited), extra_text]
    )
    src_dates, src_rest = extract_dates(sources_text, years=False)
    for e in cited:
        if e.published_date is not None:
            src_dates.append((e.published_date.year, e.published_date.month, e.published_date.day))
    src_numbers = [n for _, n in extract_numbers(src_rest)]
    src_folded = fold(sources_text)

    checked_text = _WINDOW.sub(" ", text) if kind == "job_implication" else text
    claim_dates, claim_rest = extract_dates(checked_text)
    claim_numbers = extract_numbers(claim_rest)
    names = extract_names(claim_rest, known_words)

    reasons: list[str] = []
    failed = False
    for key in claim_dates:
        if not _date_ok(key, src_dates):
            failed = True
            shown = ".".join(
                f"{p:02d}" if i < 2 else str(p)
                for i, p in enumerate(x for x in (key[2], key[1], key[0]) if x is not None)
            )
            reasons.append(f"date {shown} is not in the cited sources")
    for raw, num in claim_numbers:
        if not any(_same_number(num, s) for s in src_numbers):
            failed = True
            reasons.append(f"figure '{raw}' is not in the cited excerpts")
    src_words = set(re.findall(r"[a-z0-9]+", src_folded))
    missing_names = [
        n
        for n in names
        if not all(part in src_words for part in re.findall(r"[a-z0-9]+", fold(n)) if len(part) > 2)
    ]
    for n in missing_names:
        reasons.append(f"name '{n}' is not in the cited excerpts")

    if failed:
        status: Status = "fail"
    elif kind == "job_implication":
        status = "read"
        reasons.append("job implication: an inference, needs a reading check")
    elif missing_names:
        status = "read"
    elif not (claim_dates or claim_numbers or names):
        status = "read"
        reasons.append("no figure, date or name to check automatically")
    else:
        status = "pass"
    return ClaimResult(
        claim=claim_id,
        signal=signal_id,
        kind=kind,
        text=text,
        evidence=[e.id for e in cited],
        status=status,
        reasons=reasons,
    )


# --------------------------------------------------------------------------- whole run


def signals_hash(signals: list[dict[str, Any]]) -> str:
    raw = json.dumps(signals, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def verify_signals(
    signals: list[dict[str, Any]], evidence: list[Evidence], known_words: set[str]
) -> list[ClaimResult]:
    by_id = {e.id: e for e in evidence}
    results: list[ClaimResult] = []
    for sig in signals:
        claims = [(f"{sig['id']}.facts[{i}]", "fact", f) for i, f in enumerate(sig["facts"])]
        claims.append((f"{sig['id']}.job_implication", "job_implication", sig["job_implication"]))
        for cid, kind, c in claims:
            cited = [by_id[x] for x in c["evidence"] if x in by_id]
            if not cited:
                results.append(
                    ClaimResult(
                        claim=cid,
                        signal=sig["id"],
                        kind=kind,
                        text=c["text"],
                        evidence=c["evidence"],
                        status="fail",
                        reasons=["no known evidence cited"],
                    )
                )
                continue
            results.append(check_claim(cid, sig["id"], kind, c["text"], cited, known_words))
    return results


def known_words_for(plan: dict[str, Any]) -> set[str]:
    words: set[str] = set()
    for text in [
        *plan.get("names", []),
        plan.get("region", {}).get("name", ""),
        plan.get("sector") or "",
        *plan.get("function_focus", []),
    ]:
        words.update(fold(w) for w in re.findall(r"[\w&'’-]+", text))
    return words


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    claim: str
    verdict: Literal["supported", "not_supported"]
    reason: str = Field(min_length=3)


def apply_verdicts(
    signals: list[dict[str, Any]],
    results: list[ClaimResult],
    verdicts: list[Verdict],
) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[str]]:
    """Returns (kept signals, removed claims with reasons, claims still missing a verdict)."""
    by_claim = {v.claim: v for v in verdicts}
    missing = [r.claim for r in results if r.status == "read" and r.claim not in by_claim]
    if missing:
        return signals, [], missing

    removed: list[dict[str, str]] = []
    bad: dict[str, str] = {}
    for r in results:
        if r.status == "fail":
            bad[r.claim] = "; ".join(r.reasons)
        elif r.status == "read" and by_claim[r.claim].verdict == "not_supported":
            bad[r.claim] = f"reading check: {by_claim[r.claim].reason}"

    kept: list[dict[str, Any]] = []
    for sig in signals:
        facts = []
        for i, f in enumerate(sig["facts"]):
            cid = f"{sig['id']}.facts[{i}]"
            if cid in bad:
                removed.append({"claim": cid, "text": f["text"], "reason": bad[cid]})
            else:
                facts.append(f)
        impl_id = f"{sig['id']}.job_implication"
        if impl_id in bad:
            removed.append(
                {"claim": impl_id, "text": sig["job_implication"]["text"], "reason": bad[impl_id]}
            )
            removed.append(
                {
                    "claim": sig["id"],
                    "text": sig["headline"],
                    "reason": "signal removed: its job implication failed",
                }
            )
            continue
        if not facts:
            removed.append(
                {
                    "claim": sig["id"],
                    "text": sig["headline"],
                    "reason": "signal removed: no verified fact left",
                }
            )
            continue
        kept.append({**sig, "facts": facts})
    return kept, removed, []
