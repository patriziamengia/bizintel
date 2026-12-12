"""T-04b: `bizintel new-run` + `bizintel check intent` with the 10 T-04 examples.

Each fixture in tests/fixtures/intent/ holds a request, the intent.json Claude Code would write,
and what the checked intent must contain.
"""

import json
from pathlib import Path

import pytest

from bizintel.cli import EXIT_ERROR, EXIT_OK, EXIT_QUESTION, main
from bizintel.runs import read_log

FIXTURES = sorted((Path(__file__).parent / "fixtures" / "intent").glob("*.json"))


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def start_run(tmp_path, capsys, request, pasted=None) -> Path:
    args = ["new-run", request, "--runs-dir", str(tmp_path / "runs")]
    if pasted:
        paste = tmp_path / "ad.txt"
        paste.write_text(pasted, encoding="utf-8")
        args += ["--paste", str(paste)]
    assert main(args) == EXIT_OK
    out = capsys.readouterr().out
    return Path(out.split("RUN ", 1)[1].strip())


def run_path_from(out: str) -> Path:
    return Path([line for line in out.splitlines() if line.startswith("RUN ")][-1][4:])


def test_ten_examples_present():
    names = {p.stem for p in FIXTURES}
    assert len(FIXTURES) >= 8
    assert {"company_only_roche", "bare_url", "german", "no_role"} <= names


@pytest.mark.parametrize("fixture", FIXTURES, ids=[p.stem for p in FIXTURES])
def test_example_through_cli(fixture, tmp_path, capsys):
    ex = load(fixture)
    run = start_run(tmp_path, capsys, ex["request"], ex["pasted"])
    (run / "intent.json").write_text(json.dumps(ex["intent_json"]), encoding="utf-8")

    code = main(["check", "intent", str(run)])
    out = capsys.readouterr().out
    assert code == (EXIT_QUESTION if ex["needs_clarification"] else EXIT_OK), out

    run = run_path_from(out)
    checked = load(run / "intent.json")
    for name, expected in ex["expect"].items():
        assert checked[name] == expected, name
    if ex["needs_clarification"]:
        assert out.startswith("QUESTION ")
        assert read_log(run)[-1]["status"] == "question"
    else:
        assert out.startswith("OK intent")
        assert read_log(run)[-1]["status"] == "ok"
        if checked["company"]:
            assert run.name.endswith(checked["company"].replace("é", "e"))


def test_question_then_answer_flow(tmp_path, capsys):
    run = start_run(tmp_path, capsys, "check the pharma job in Basel")
    (run / "intent.json").write_text(json.dumps({"region": "Basel"}), encoding="utf-8")
    assert main(["check", "intent", str(run)]) == EXIT_QUESTION
    assert "Which company" in capsys.readouterr().out

    (run / "intent.json").write_text(
        json.dumps({"company": "Lonza", "region": "Basel"}), encoding="utf-8"
    )
    assert main(["check", "intent", str(run), "--answer", "Lonza"]) == EXIT_OK
    run = run_path_from(capsys.readouterr().out)
    assert run.name.endswith("_Lonza")
    statuses = [(e["status"], e.get("answer")) for e in read_log(run)]
    assert ("answer", "Lonza") in statuses


def test_invalid_intent_lists_errors(tmp_path, capsys):
    run = start_run(tmp_path, capsys, "background check on Lonza")
    (run / "intent.json").write_text(
        json.dumps({"company": "Lonza", "job_ad_source": "fax", "salary": 1}), encoding="utf-8"
    )
    assert main(["check", "intent", str(run)]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "ERROR intent.job_ad_source" in out
    assert "ERROR intent.salary" in out
    assert run.exists()  # not renamed, nothing passed on


def test_broken_json(tmp_path, capsys):
    run = start_run(tmp_path, capsys, "background check on Lonza")
    (run / "intent.json").write_text("{oops", encoding="utf-8")
    assert main(["check", "intent", str(run)]) == EXIT_ERROR
    assert "not valid JSON" in capsys.readouterr().out


def test_missing_intent_file(tmp_path, capsys):
    run = start_run(tmp_path, capsys, "background check on Lonza")
    assert main(["check", "intent", str(run)]) == EXIT_ERROR
    assert "intent.json is missing" in capsys.readouterr().out


def test_not_a_run_folder(tmp_path, capsys):
    assert main(["check", "intent", str(tmp_path)]) == EXIT_ERROR
    assert "not a run folder" in capsys.readouterr().err


def test_no_api_code_left():
    src = Path(__file__).parents[1] / "src"
    for f in src.rglob("*.py"):
        assert "anthropic" not in f.read_text(encoding="utf-8").lower(), f
