"""Request parsing (T-04, reworked in T-04b).

Claude Code reads the request and writes `intent.json` (schema: `INTENT_SCHEMA`). This module
validates it and applies the rules that are decided in code, not by the model:

* where the job ad comes from (job portal mention > pasted text > URL in the request > none);
* the URL itself, copied exactly from the request;
* whether a clarification question is needed. If the company can't be identified and no job ad
  can tell us, the run asks instead of guessing.

The intent holds only what the request says; config defaults (region, focus) are applied later,
so `None` here means "not stated".
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class JobAdSource(StrEnum):
    PORTAL = "portal"
    URL = "url"
    PASTED = "pasted"
    NONE = "none"


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    company: str | None = None
    role_title: str | None = None
    function_focus: list[str] = Field(default_factory=list)
    region: str | None = None
    job_ad_source: JobAdSource = JobAdSource.NONE
    ad_reference: str | None = None
    request_language: str | None = None
    clarification_question: str | None = None

    @field_validator(
        "company", "role_title", "region", "ad_reference", "clarification_question", mode="before"
    )
    @classmethod
    def _blank_to_none(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip().lower() in ("", "null", "none", "n/a", "unknown"):
            return None
        return v

    @field_validator("function_focus")
    @classmethod
    def _clean_focus(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(f.strip() for f in v if f and f.strip()))

    @property
    def needs_clarification(self) -> bool:
        return self.clarification_question is not None


_NULLABLE_STR = {"type": ["string", "null"]}

# Documented for the skill (SKILL.md); `check intent` validates against `Intent`.
INTENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "company": _NULLABLE_STR,
        "role_title": _NULLABLE_STR,
        "function_focus": {"type": "array", "items": {"type": "string"}},
        "region": _NULLABLE_STR,
        "job_ad_source": {"type": "string", "enum": [s.value for s in JobAdSource]},
        "ad_reference": _NULLABLE_STR,
        "request_language": _NULLABLE_STR,
        "clarification_question": _NULLABLE_STR,
    },
    "additionalProperties": False,
}

_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_PORTAL_RE = re.compile(r"\bjob\s*-?\s*portal\b|\bportal_connector\b", re.IGNORECASE)


def fallback_question(lang: str | None) -> str:
    if lang == "de":
        return "Für welche Firma (und welche Stelle) soll ich den Hintergrundcheck machen?"
    if lang == "fr":
        return "Pour quelle entreprise (et quel poste) dois-je faire la vérification ?"
    return "Which company (and which role) should I run the background check for?"


def finalize_intent(data: dict[str, Any], request: str, pasted_text: str | None) -> Intent:
    """Validate Claude's `intent.json` and apply the rules. Raises `ValidationError`."""
    request = (request or "").strip()
    pasted_text = (pasted_text or "").strip() or None
    if not request and not pasted_text:
        return Intent(clarification_question=fallback_question(None))
    return _apply_rules(Intent.model_validate(data), request, pasted_text)


def _apply_rules(intent: Intent, request: str, pasted_text: str | None) -> Intent:
    urls = _URL_RE.findall(request)
    url = urls[0].rstrip(".,;:") if urls else None
    update: dict[str, Any] = {}

    if _PORTAL_RE.search(request):
        update["job_ad_source"] = JobAdSource.PORTAL
        ref = intent.ad_reference if intent.job_ad_source is JobAdSource.PORTAL else None
        fallback = " ".join(p for p in (intent.company, intent.role_title) if p)
        update["ad_reference"] = ref or fallback or None
    elif pasted_text:
        update["job_ad_source"] = JobAdSource.PASTED
        update["ad_reference"] = url
    elif url:
        update["job_ad_source"] = JobAdSource.URL
        update["ad_reference"] = url
    else:
        update["job_ad_source"] = JobAdSource.NONE
        update["ad_reference"] = None

    source = update["job_ad_source"]
    question = intent.clarification_question
    if source in (JobAdSource.URL, JobAdSource.PASTED) and intent.company is None:
        question = None  # the ad itself will name the company (T-05)
    elif intent.company is None and source is JobAdSource.NONE and question is None:
        question = fallback_question(intent.request_language)
    update["clarification_question"] = question

    return intent.model_copy(update=update)
