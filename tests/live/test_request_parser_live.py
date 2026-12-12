"""Live check of the request parser against the real Claude API.

Skipped unless ANTHROPIC_API_KEY is set. Run with: uv run pytest -m live
Costs a few cents (one small call per example).
"""

import os

import pytest

from bizintel.config import DEFAULT_MODEL
from bizintel.llm import AnthropicLLM
from bizintel.request_parser import parse_request

from ..parser_examples import EXAMPLES

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="no ANTHROPIC_API_KEY"),
]


@pytest.fixture(scope="module")
def llm():
    return AnthropicLLM(model=os.environ.get("BIZINTEL_TEST_MODEL", DEFAULT_MODEL))


@pytest.mark.parametrize("ex", [e for e in EXAMPLES if e.request], ids=lambda e: e.id)
def test_live_example(llm, ex):
    intent = parse_request(ex.request, llm, pasted_text=ex.pasted).intent
    assert intent.needs_clarification == ex.needs_clarification, intent
    for name in ("company", "job_ad_source", "ad_reference", "request_language"):
        if name in ex.expect:
            assert getattr(intent, name) == ex.expect[name], (name, intent)
    if "region" in ex.expect and ex.expect["region"] is not None:
        assert intent.region == ex.expect["region"], intent
    if ex.expect.get("function_focus"):
        assert set(ex.expect["function_focus"]) <= set(intent.function_focus), intent
