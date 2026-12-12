"""Rules applied in code to Claude Code's intent.json (T-04, kept in T-04b)."""

import pytest
from pydantic import ValidationError

from bizintel.request_parser import INTENT_SCHEMA, Intent, JobAdSource, finalize_intent


def test_empty_request_asks():
    assert finalize_intent({}, "  ", None).needs_clarification


def test_url_is_copied_from_request_not_from_model():
    data = {"job_ad_source": "url", "ad_reference": "https://careers.example.com/job/WRONG"}
    intent = finalize_intent(data, "check https://careers.example.com/job/12345.", None)
    assert intent.job_ad_source is JobAdSource.URL
    assert intent.ad_reference == "https://careers.example.com/job/12345"


def test_claimed_url_without_one_is_overruled():
    data = {"company": "Lonza", "job_ad_source": "url", "ad_reference": "https://x.y"}
    intent = finalize_intent(data, "background check on Lonza", None)
    assert intent.job_ad_source is JobAdSource.NONE and intent.ad_reference is None


def test_portal_detected_even_if_missed():
    data = {"company": "Roche", "role_title": "S&OP", "job_ad_source": "none"}
    intent = finalize_intent(data, "use my job portal posting for Roche S&OP", None)
    assert intent.job_ad_source is JobAdSource.PORTAL
    assert intent.ad_reference == "Roche S&OP"


def test_paste_wins_over_url_but_keeps_it():
    intent = finalize_intent({"company": "Lonza"}, "Lonza https://lonza.com/jobs/1", "Head S&OP")
    assert intent.job_ad_source is JobAdSource.PASTED
    assert intent.ad_reference == "https://lonza.com/jobs/1"


def test_unknown_company_gets_question_in_request_language():
    intent = finalize_intent({"request_language": "de"}, "Check für die Pharma-Stelle", None)
    assert intent.clarification_question.startswith("Für welche Firma")


def test_question_dropped_when_ad_will_name_company():
    data = {"clarification_question": "Which company?"}
    assert not finalize_intent(data, "https://jobs.example.ch/123", None).needs_clarification


def test_null_like_strings_become_none():
    intent = Intent.model_validate(
        {"company": "null", "region": " ", "role_title": "N/A", "function_focus": ["IT", "IT", ""]}
    )
    assert intent.company is None and intent.region is None and intent.role_title is None
    assert intent.function_focus == ["IT"]


@pytest.mark.parametrize("bad", [{"job_ad_source": "fax"}, {"salary": 1}, {"function_focus": "IT"}])
def test_invalid_data_rejected(bad):
    with pytest.raises(ValidationError):
        finalize_intent(bad, "background check on Lonza", None)


def test_documented_schema_matches_model():
    assert INTENT_SCHEMA["additionalProperties"] is False
    assert set(INTENT_SCHEMA["properties"]) == set(Intent.model_fields)
