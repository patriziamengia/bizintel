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
