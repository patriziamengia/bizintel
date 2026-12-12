"""`.claude/settings.json`: the toolbox runs without prompts; no connector tool is pre-allowed."""

import json
from pathlib import Path

ROOT = Path(__file__).parents[1]


def settings() -> dict:
    return json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))


def test_toolbox_commands_allowed():
    assert "Bash(uv run bizintel:*)" in settings()["permissions"]["allow"]


def test_no_connector_tool_allowed():
    """Connector (MCP) tools still ask first; T-25 adds the one Gmail send tool on purpose."""
    allowed = settings()["permissions"]["allow"]
    assert not [a for a in allowed if a.startswith("mcp__")]
