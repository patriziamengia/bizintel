"""`.claude/settings.json`: only the four job portal read tools may be called (T-04b / T-05a)."""

import json
from pathlib import Path

ROOT = Path(__file__).parents[1]
PREFIX = "mcp__portal connector__"
READ_TOOLS = {"list_opportunities", "get_opportunity", "get_company_signals", "list_watches"}


def settings() -> dict:
    return json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))


def known_tools() -> set[str]:
    lines = (ROOT / "tests" / "fixtures" / "portal_connector_tools.txt").read_text().splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def test_read_tools_allowed_and_not_denied():
    perms = settings()["permissions"]
    assert {PREFIX + t for t in READ_TOOLS} <= set(perms["allow"])
    assert not {PREFIX + t for t in READ_TOOLS} & set(perms["deny"])


def test_every_other_tool_denied():
    deny = set(settings()["permissions"]["deny"])
    missing = sorted(t for t in known_tools() - READ_TOOLS if PREFIX + t not in deny)
    assert not missing, f"not denied: {missing}"


def test_no_other_portal_connector_tool_allowed():
    allowed = {a for a in settings()["permissions"]["allow"] if a.startswith(PREFIX)}
    assert allowed == {PREFIX + t for t in READ_TOOLS}
    assert PREFIX.rstrip("_") not in settings()["permissions"]["allow"]  # no server-wide allow


def test_toolbox_commands_allowed():
    assert "Bash(uv run bizintel:*)" in settings()["permissions"]["allow"]
