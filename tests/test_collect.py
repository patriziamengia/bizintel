"""T-07: `bizintel evidence search|fetch|add|unreachable|status`."""

import io
import json
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_LIMIT, EXIT_OK, main
from bizintel.evidence import load_evidence
from bizintel.research_plan import build_plan
from bizintel.runs import read_log, write_json

TODAY = date(2026, 12, 12)
INTENT = {
    "company": "Roche",
    "role_title": "S&OP",
    "function_focus": ["Supply Chain Planning"],
    "region": "Basel",
    "job_ad_source": "url",
    "ad_reference": "https://careers.roche.com/job/1",
    "request_language": "en",
    "clarification_question": None,
}
TARGET = {"name": "Basel", "origin": "request", "lat": None, "lon": None, "radius_km": 10}


@pytest.fixture
def run(tmp_path, capsys, monkeypatch) -> Path:
    monkeypatch.setenv("BIZINTEL_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(cli, "now_date", lambda: TODAY)
    assert main(["new-run", "Roche S&OP", "--runs-dir", str(tmp_path / "runs")]) == EXIT_OK
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    write_json(path / "intent.json", INTENT)
    write_json(path / "job_ad.json", {"url": "https://careers.roche.com/job/1"})
    plan = build_plan(
        intent=INTENT,
        job_ad=None,
        target=TARGET,
        names=[],
        sector="Pharma",
        limits={"searches": 8, "fetches": 3},
        today=TODAY,
        previous_run=None,
    )
    write_json(path / "plan.json", plan)
    return path


def item(task="S01", url="https://www.cash.ch/news/roche-progentos-991631", **kw):
    base = {
        "task_id": task,
        "url": url,
        "title": "Roche übernimmt Progentos",
        "publisher": "cash",
        "source_type": "business_media",
        "kind": "news",
        "excerpt": "Der Pharmakonzern Roche übernimmt das US-Biotechnologieunternehmen "
        "Progentos Therapeutics.",
        "published_date": "2026-12-09",
        "language": "de",
    }
    return {**base, **kw}


def add(run, monkeypatch, capsys, payload):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    code = main(["evidence", "add", str(run)])
    return code, capsys.readouterr().out


# --------------------------------------------------------------------------- search & fetch limits


def test_search_is_counted(run, capsys):
    assert main(["evidence", "search", str(run), "S01"]) == EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("OK search S01 (1/8 used): Roche acquisition OR merger 2026")


def test_search_limit_refuses_more(run, capsys):
    for _ in range(8):
        assert main(["evidence", "search", str(run), "S01"]) == EXIT_OK
    assert main(["evidence", "search", str(run), "S02"]) == EXIT_LIMIT
    out = capsys.readouterr().out
    assert "LIMIT search limit reached (8/8)" in out
    assert read_log(run)[-1]["status"] == "limit"
    assert (
        main(["evidence", "search", str(run), "new", "--query", "x y z", "--scope", "region"])
        == EXIT_LIMIT
    )


def test_fetch_limit_counts_fetch_ad_too(run, capsys):
    from bizintel.runs import log_event

    log_event(run, "fetch-ad", "ok", url="https://careers.roche.com/job/1")
    assert main(["evidence", "fetch", str(run), "https://www.roche.com/media"]) == EXIT_OK
    assert "(2/3 used)" in capsys.readouterr().out
    assert main(["evidence", "fetch", str(run), "https://www.roche.com/a", "--task", "F01"]) == 0
    assert main(["evidence", "fetch", str(run), "https://www.roche.com/b"]) == EXIT_LIMIT


def test_follow_up_search_gets_its_own_id(run, capsys):
    args = [
        "evidence",
        "search",
        str(run),
        "new",
        "--query",
        "Roche Progentos Basel jobs",
        "--scope",
        "leadership_hiring",
    ]
    assert main(args) == EXIT_OK
    assert "OK search X01" in capsys.readouterr().out
    assert main(args) == EXIT_OK
    assert "OK search X02" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["S99"], "not in plan.json"),
        (["F01"], "is a page fetch"),
        (["new", "--query", "abc"], "needs --query and --scope"),
        (["new", "--query", "abc", "--scope", "gossip"], "--scope must be one of"),
    ],
)
def test_bad_search_requests(run, capsys, args, message):
    assert main(["evidence", "search", str(run), *args]) == EXIT_ERROR
    assert message in capsys.readouterr().out


def test_search_needs_a_plan(run, capsys):
    (run / "plan.json").unlink()
    assert main(["evidence", "search", str(run), "S01"]) == EXIT_ERROR
    assert "run `bizintel plan` first" in capsys.readouterr().out


# --------------------------------------------------------------------------- add


def test_evidence_jsonl_is_produced(run, capsys, monkeypatch):
    main(["evidence", "search", str(run), "S01"])
    code, out = add(run, monkeypatch, capsys, item())
    assert code == EXIT_OK
    assert "1 added: E1 (cash, 09.12.2026)" in out
    [ev] = load_evidence(run)
    assert ev.retrieved_at == TODAY  # stamped by the toolbox
    assert ev.scope == "funding_ma_finance" and ev.task_id == "S01"
    assert (run / "evidence.jsonl").exists()


def test_duplicate_urls_rejected(run, capsys, monkeypatch):
    main(["evidence", "search", str(run), "S01"])
    add(run, monkeypatch, capsys, item())
    code, out = add(
        run,
        monkeypatch,
        capsys,
        [
            item(url="https://www.cash.ch/news/roche-progentos-991631/"),
            item(url="https://www.cash.ch/news/roche-progentos-991631#comments"),
        ],
    )
    assert code == EXIT_OK
    assert "0 added; 2 already stored" in out
    assert len(load_evidence(run)) == 1


def test_job_ad_url_is_not_stored_again(run, capsys, monkeypatch):
    main(["evidence", "search", str(run), "S01"])
    code, out = add(run, monkeypatch, capsys, item(url="https://careers.roche.com/job/1"))
    assert "0 added; 1 already stored" in out


def test_evidence_needs_a_recorded_search(run, capsys, monkeypatch):
    code, out = add(run, monkeypatch, capsys, item(task="S02"))
    assert code == EXIT_ERROR
    assert "no search or fetch was recorded for task S02" in out
    assert not load_evidence(run)


def test_follow_up_evidence(run, capsys, monkeypatch):
    main(
        [
            "evidence",
            "search",
            str(run),
            "new",
            "--query",
            "Roche Progentos",
            "--scope",
            "funding_ma_finance",
        ]
    )
    code, _ = add(run, monkeypatch, capsys, item(task="X01"))
    assert code == EXIT_OK
    assert load_evidence(run)[0].scope == "funding_ma_finance"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"excerpt": "short"}, "evidence.excerpt"),
        ({"excerpt": "x" * 1600}, "evidence.excerpt"),
        ({"url": "www.cash.ch/a"}, "evidence.url"),
        ({"published_date": "2027-01"}, "in the future"),
        ({"published_date": "yesterday"}, "evidence.published_date"),
        ({"source_type": "blog"}, "evidence.source_type"),
        ({"summary": "nice"}, "evidence.summary"),
        ({"task_id": "S77"}, "not in the plan"),
    ],
)
def test_invalid_evidence_rejected(run, capsys, monkeypatch, change, message):
    main(["evidence", "search", str(run), "S01"])
    code, out = add(run, monkeypatch, capsys, item(**change))
    assert code == EXIT_ERROR
    assert message in out
    assert not load_evidence(run)


def test_old_evidence_gets_a_note(run, capsys, monkeypatch):
    main(["evidence", "search", str(run), "S01"])
    code, out = add(run, monkeypatch, capsys, item(published_date="2025-06"))
    assert code == EXIT_OK
    assert "NOTE E1 was published 06.2025, before the window (12.12.2025)" in out


def test_month_inside_window_gets_no_note(run, capsys, monkeypatch):
    main(["evidence", "search", str(run), "S01"])
    _, out = add(run, monkeypatch, capsys, item(published_date="2025-12"))
    assert "NOTE" not in out


def test_review_sites_are_marked(run, capsys, monkeypatch):
    main(["evidence", "search", str(run), "S01"])
    add(
        run,
        monkeypatch,
        capsys,
        item(
            url="https://www.kununu.com/ch/roche",
            kind="page",
            source_type="review_site",
            published_date=None,
        ),
    )
    assert load_evidence(run)[0].kind == "review"


def test_add_from_file(run, capsys, tmp_path):
    main(["evidence", "search", str(run), "S01"])
    f = tmp_path / "ev.json"
    f.write_text(json.dumps([item()]), encoding="utf-8")
    assert main(["evidence", "add", str(run), "--file", str(f)]) == EXIT_OK


def test_broken_json(run, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("{not json"))
    assert main(["evidence", "add", str(run)]) == EXIT_ERROR
    assert "not valid JSON" in capsys.readouterr().out


# --------------------------------------------------------------------------- unreachable & status


def test_unreachable_is_logged_for_methodik(run, capsys):
    url = "https://www.kununu.com/ch/roche"
    assert main(["evidence", "fetch", str(run), url, "--task", "F02"]) == EXIT_OK
    assert main(["evidence", "unreachable", str(run), url, "HTTP 403 (blocked)"]) == EXIT_OK
    entry = read_log(run)[-1]
    assert (entry["step"], entry["url"], entry["reason"]) == (
        "evidence-unreachable",
        url,
        "HTTP 403 (blocked)",
    )
    capsys.readouterr()
    assert main(["evidence", "status", str(run)]) == EXIT_OK
    assert f"unreachable: {url} (HTTP 403 (blocked))" in capsys.readouterr().out


def test_status(run, capsys, monkeypatch):
    main(["evidence", "search", str(run), "S01"])
    add(run, monkeypatch, capsys, item())
    assert main(["evidence", "status", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "searches 1/8, fetches 0/3, evidence 1" in out
    assert "funding_ma_finance 1" in out
    assert "open tasks: S02" in out and "S01," not in out
