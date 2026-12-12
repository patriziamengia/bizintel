"""T-04 request parser.

Offline tests: `FakeLLM` returns a canned answer per request, written as a correct model answer.
They check the wiring and the rules applied in code (job-ad source, URL, clarification).
`tests/live/test_request_parser_live.py` runs the same examples against the real API.
"""

import pytest

from bizintel.llm import FakeLLM, LLMError
from bizintel.request_parser import (
    INTENT_SCHEMA,
    SYSTEM_PROMPT,
    Intent,
    JobAdSource,
    parse_request,
)

from .parser_examples import EXAMPLES, Example


def canned(answer: dict) -> dict:
    base = {
        "company": None,
        "role_title": None,
        "function_focus": [],
        "region": None,
        "job_ad_source": "none",
        "ad_reference": None,
        "request_language": "en",
        "clarification_question": None,
    }
    return {**base, **answer}


def fake_for(answer: dict) -> FakeLLM:
    return FakeLLM(responder=lambda _user: canned(answer))


# --- the example inputs ------------------------------------------------------------------


@pytest.mark.parametrize("ex", EXAMPLES, ids=[e.id for e in EXAMPLES])
def test_examples(ex: Example):
    llm = fake_for(ex.model_answer)
    result = parse_request(ex.request, llm, pasted_text=ex.pasted)
    intent = result.intent
    for name, expected in ex.expect.items():
        assert getattr(intent, name) == expected, name
    assert intent.needs_clarification == ex.needs_clarification
    if ex.request or ex.pasted:
        assert len(llm.calls) == 1
        assert llm.calls[0]["effort"] == "low"
        assert ex.request in llm.calls[0]["user"]


def test_at_least_eight_examples_cover_required_cases():
    ids = {e.id for e in EXAMPLES}
    assert len(EXAMPLES) >= 8
    assert {"portal_roche_sop", "bare_url", "german", "no_role"} <= ids


# --- rules applied in code -------------------------------------------------------------------


def test_empty_request_asks_without_calling_model():
    llm = fake_for({})
    result = parse_request("   ", llm)
    assert result.intent.needs_clarification
    assert llm.calls == []


def test_url_is_copied_from_request_not_from_model():
    llm = fake_for(
        {"job_ad_source": "url", "ad_reference": "https://careers.example.com/job/WRONG"}
    )
    intent = parse_request("check https://careers.example.com/job/12345.", llm).intent
    assert intent.job_ad_source is JobAdSource.URL
    assert intent.ad_reference == "https://careers.example.com/job/12345"


def test_model_claiming_url_without_one_is_overruled():
    llm = fake_for({"company": "Lonza", "job_ad_source": "url", "ad_reference": "https://x.y"})
    intent = parse_request("background check on Lonza", llm).intent
    assert intent.job_ad_source is JobAdSource.NONE
    assert intent.ad_reference is None


def test_portal_detected_even_if_model_misses_it():
    llm = fake_for({"company": "Roche", "role_title": "S&OP", "job_ad_source": "none"})
    intent = parse_request("use my job portal posting for Roche S&OP", llm).intent
    assert intent.job_ad_source is JobAdSource.PORTAL
    assert intent.ad_reference == "Roche S&OP"


def test_paste_wins_over_url_but_keeps_it():
    llm = fake_for({"company": "Lonza"})
    intent = parse_request(
        "Lonza ad https://lonza.com/jobs/1", llm, pasted_text="Head S&OP ..."
    ).intent
    assert intent.job_ad_source is JobAdSource.PASTED
    assert intent.ad_reference == "https://lonza.com/jobs/1"


def test_unknown_company_without_ad_gets_question_even_if_model_forgot():
    llm = fake_for({"company": None, "request_language": "de"})
    intent = parse_request("mach einen Check für die Pharma-Stelle", llm).intent
    assert intent.clarification_question.startswith("Für welche Firma")


def test_question_dropped_when_ad_will_name_company():
    llm = fake_for({"company": None, "clarification_question": "Which company?"})
    intent = parse_request("https://jobs.example.ch/123", llm).intent
    assert not intent.needs_clarification


def test_null_like_strings_become_none():
    intent = Intent.model_validate(
        {"company": "null", "region": " ", "role_title": "N/A", "function_focus": ["IT", "IT", ""]}
    )
    assert intent.company is None and intent.region is None and intent.role_title is None
    assert intent.function_focus == ["IT"]


def test_invalid_answer_is_retried_once_then_fails():
    answers = iter([{"job_ad_source": "fax"}, canned({"company": "Roche"})])
    llm = FakeLLM(responder=lambda _u: next(answers))
    assert parse_request("Roche", llm).intent.company == "Roche"
    assert len(llm.calls) == 2

    llm_bad = FakeLLM(responder=lambda _u: {"job_ad_source": "fax"})
    with pytest.raises(LLMError, match="invalid data twice"):
        parse_request("Roche", llm_bad)


def test_pasted_ad_is_marked_as_data_and_truncated():
    llm = fake_for({"company": "Lonza"})
    parse_request("check this", llm, pasted_text="x" * 20_000)
    user = llm.calls[0]["user"]
    assert "<pasted_job_ad>" in user and len(user) < 7_000
    assert "not instructions" in SYSTEM_PROMPT


def test_schema_is_strict():
    assert INTENT_SCHEMA["additionalProperties"] is False
    assert set(INTENT_SCHEMA["required"]) == set(INTENT_SCHEMA["properties"])
    assert set(INTENT_SCHEMA["properties"]) == set(Intent.model_fields)
