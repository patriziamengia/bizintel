from types import SimpleNamespace as NS

import pytest

from bizintel.llm import AnthropicLLM, LLMError, LLMRefusal, Usage


class StubMessages:
    def __init__(self, resp):
        self.resp = resp
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self.resp


def make(stop_reason="end_turn", text='{"a": 1}'):
    resp = NS(
        stop_reason=stop_reason,
        stop_details=None,
        content=[NS(type="thinking", thinking=""), NS(type="text", text=text)],
        usage=NS(
            input_tokens=120,
            output_tokens=30,
            cache_read_input_tokens=None,
            cache_creation_input_tokens=0,
        ),
    )
    messages = StubMessages(resp)
    return AnthropicLLM("claude-sonnet-5-5", client=NS(messages=messages)), messages


SCHEMA = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}


def test_structured_ok_and_request_shape():
    llm, messages = make()
    data, usage = llm.structured(system="s", user="u", schema=SCHEMA, effort="low")
    assert data == {"a": 1}
    assert (usage.input_tokens, usage.output_tokens, usage.calls) == (120, 30, 1)
    kw = messages.kwargs
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["output_config"] == {
        "effort": "low",
        "format": {"type": "json_schema", "schema": SCHEMA},
    }
    assert "thinking" not in kw and "tool_choice" not in kw


def test_refusal_raises():
    llm, _ = make(stop_reason="refusal")
    with pytest.raises(LLMRefusal):
        llm.structured(system="s", user="u", schema=SCHEMA)


def test_cut_off_raises():
    llm, _ = make(stop_reason="max_tokens", text='{"a":')
    with pytest.raises(LLMError, match="cut off"):
        llm.structured(system="s", user="u", schema=SCHEMA)


@pytest.mark.parametrize("text", ["not json", "[1, 2]"])
def test_bad_json_raises(text):
    llm, _ = make(text=text)
    with pytest.raises(LLMError):
        llm.structured(system="s", user="u", schema=SCHEMA)


def test_usage_add():
    total = Usage()
    total.add(Usage(input_tokens=5, output_tokens=2, calls=1))
    total.add(Usage(input_tokens=1, web_searches=3, calls=1))
    assert (total.input_tokens, total.output_tokens, total.web_searches, total.calls) == (
        6,
        2,
        3,
        2,
    )
