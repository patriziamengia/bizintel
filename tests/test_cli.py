import subprocess
import sys

import pytest

from bizintel import __version__
from bizintel.cli import main


def test_placeholder():
    assert __version__ == "0.1.0"


def test_help_prints_usage(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "usage: bizintel" in out
    for cmd in ("new-run", "check", "fetch-ad", "add", "list-runs"):
        assert cmd in out


def test_no_command_prints_help(capsys):
    assert main([]) == 0
    assert "usage: bizintel" in capsys.readouterr().out


def test_module_entry_point():
    res = subprocess.run(
        [sys.executable, "-m", "bizintel.cli", "--help"], capture_output=True, text=True
    )
    assert res.returncode == 0
    assert "usage: bizintel" in res.stdout


# --- T-21: the CLI is the only way the skill touches a run folder ---------------------------

import argparse  # noqa: E402
import re  # noqa: E402
from pathlib import Path  # noqa: E402

from bizintel.cli import HANDOVER_FILES, build_parser  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".claude" / "skills" / "bizintel" / "SKILL.md"
TESTS = Path(__file__).resolve().parent


def _subcommands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def _command_paths() -> list[tuple[str, ...]]:
    """Every command, and every action of a command that has actions (evidence add, …)."""
    paths: list[tuple[str, ...]] = []
    for name, sub in _subcommands(build_parser()).items():
        actions = _subcommands(sub)
        if actions:
            paths.extend((name, a) for a in actions)
            continue
        paths.append((name,))
        for action in sub._actions:  # `check <step>` takes its step as a choice
            if action.dest == "step" and action.choices:
                paths[-1:] = [(name, c) for c in action.choices]
    return paths


def test_help_lists_every_command(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    commands = _subcommands(build_parser())
    assert len(commands) >= 17
    for name in commands:
        assert re.search(rf"^\s+{re.escape(name)}\s", out, re.M), name


def test_new_run_takes_radius_and_lang():
    args = build_parser().parse_args(["new-run", "Lonza, Basel", "--radius", "10", "--lang", "de"])
    assert (args.radius, args.lang) == (10, "de")
    with pytest.raises(SystemExit):
        build_parser().parse_args(["new-run", "Lonza", "--lang", "fr"])


def test_every_command_has_a_test():
    text = "\n".join(p.read_text(encoding="utf-8") for p in TESTS.glob("test_*.py"))
    missing = []
    for path in _command_paths():
        pattern = r",\s*".join(f'"{re.escape(part)}"' for part in path)
        # main(["cmd", …]), r.cmd("cmd", …) or a parser call with the command first
        if not re.search(rf"[\[(]\s*{pattern}\s*[,\]]", text):
            missing.append(" ".join(path))
    assert not missing, f"commands without a test: {missing}"


def test_skill_uses_only_existing_commands():
    skill = SKILL.read_text(encoding="utf-8")
    commands = _subcommands(build_parser())
    used = re.findall(r"bizintel ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?", skill)
    assert used
    for name, action in used:
        if name == "or" or (name, action) == ("toolbox", ""):
            continue
        assert name in commands, f"SKILL.md calls `bizintel {name}`, which does not exist"
        actions = _subcommands(commands[name])
        if actions and action:
            assert action in actions, f"SKILL.md calls `bizintel {name} {action}`"


def test_skill_writes_only_hand_over_files():
    skill = SKILL.read_text(encoding="utf-8")
    written = set(re.findall(r"[Ww]rite (?:`<run>/)?`?(?:<run>/)?([a-z_]+\.jsonl?)`", skill))
    assert {"intent.json", "signals.json", "narrative.json", "table.json"} <= written
    assert written <= set(HANDOVER_FILES), written - set(HANDOVER_FILES)
    # no shell writes into the run folder: data goes in through `bizintel` on stdin
    assert not re.search(r">>?\s*['\"]?<run>", skill)
    assert "tee " not in skill
    for heredoc in re.findall(r"^\s*(.*)<<'", skill, re.M):
        assert "bizintel " in heredoc, heredoc


def test_every_hand_over_file_is_checked_by_a_command():
    commands = _subcommands(build_parser())
    for name, checker in HANDOVER_FILES.items():
        assert checker.split()[0] in commands, (name, checker)
