"""T-18: Methodik section and run metadata."""

import json
from datetime import UTC, datetime
from html import escape
from pathlib import Path

import pytest

from bizintel.cli import EXIT_OK, main
from bizintel.evidence import Evidence
from bizintel.methodik import hierarchy, paragraphs
from bizintel.runs import write_json
from reference_run import build_reference_run


@pytest.fixture
def run(tmp_path, monkeypatch, capsys) -> Path:
    return build_reference_run(tmp_path, monkeypatch, capsys)


def render(run, capsys) -> dict:
    code = main(["render", str(run), "--no-pdf"])
    out = capsys.readouterr().out
    assert code == EXIT_OK, out
    return json.loads((run / "methodik.json").read_text("utf-8"))


def html(run) -> str:
    return next(run.glob("BizIntel_*.html")).read_text("utf-8")


def test_values_come_from_the_run_log(run, capsys):
    doc = render(run, capsys)
    facts = doc["facts"]
    assert facts["searches"] == 30 and facts["fetches"] == 3
    assert facts["scan_from"] == facts["scan_to"] == "2026-12-06"
    assert facts["signal_scopes"] == 4 and facts["industry_scan"] and facts["region_scan"]
    assert facts["collected"] == 33 and facts["cited"] == 27
    assert facts["unreachable"][0]["host"] == "kununu.com"
    assert facts["run_type"] == "first_run" and facts["distances"] is True
    text = doc["paragraphs"]
    assert text[0] == (
        "Scan vom 06.12.2026: 30 Websuchen und 3 Seitenabrufe über alle vier Signalkategorien "
        "plus Branchen- und Regionalscan. Gesammelt wurden 33 Quellen, davon 27 im Bericht zitiert."
    )
    assert text[1].startswith("Quellenhierarchie: Unternehmensquellen (Roche, ")
    assert "Erster Lauf: alle Signale seit 06.12.2025 gelten als neu." in text[2]
    assert "keine Aussage musste entfernt werden" in text[3]
    assert (
        text[4] == "Distanzangaben zu Standorten sind Näherungswerte. Nicht abrufbar: kununu.com."
    )
    assert text[5].startswith("Recherchiert mit Claude Code")
    page = html(run)
    for p in text:
        assert escape(p) in page


def insert_before(run, step, entries):
    """Put log entries where a real run writes them: just before `step`'s passing entry."""
    path = run / "run_log.jsonl"
    lines = path.read_text("utf-8").splitlines()
    at = next(i for i, line in enumerate(lines) if json.loads(line)["step"] == step)
    ts = json.loads(lines[at])["ts"]
    new = [json.dumps({"ts": e.pop("ts", ts), **e}, ensure_ascii=False) for e in entries]
    path.write_text("\n".join([*lines[:at], *new, *lines[at:]]) + "\n", encoding="utf-8")


def test_log_changes_change_the_text(run, capsys):
    day2 = datetime(2026, 12, 7, 10, 0, tzinfo=UTC).isoformat()
    removed = {"status": "removed", "reason": "figure", "text": "x"}
    insert_before(
        run,
        "check-intent",
        [
            {
                "ts": day2,
                "step": "evidence-search",
                "status": "ok",
                "task": "X01",
                "scope": "region",
            },
            {"ts": day2, "step": "evidence-search", "status": "limit", "task": "X02", "used": 31},
        ],
    )
    insert_before(
        run,
        "verify",
        [{"step": "verify", "claim": c, **removed} for c in ("G1.facts[0]", "G2.facts[1]")],
    )
    insert_before(
        run, "check-narrative", [{"step": "check-narrative", "item": "trends[1]", **removed}]
    )
    lines = (run / "run_log.jsonl").read_text("utf-8").splitlines()
    for i, line in enumerate(lines):
        e = json.loads(line)
        if e["step"] == "rank" and e["status"] == "ok":
            lines[i] = json.dumps({**e, "merged": 2, "single_voice": 1})
    (run / "run_log.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    text = render(run, capsys)["paragraphs"]
    assert text[0].startswith("Scan vom 06.12.2026 – 07.12.2026: 31 Websuchen")
    assert "3 Aussagen wurden dabei entfernt." in text[3]
    assert "2 doppelt gemeldete Ereignisse wurden zusammengeführt." in text[3]
    assert "als Einzelstimme markiert" in text[3]
    assert "Das Suchlimit von 40 pro Lauf wurde erreicht." in text[4]


def test_follow_up_run(run, capsys):
    plan = json.loads((run / "plan.json").read_text("utf-8"))
    plan["window"] = {"kind": "since_last_run", "since": "2026-11-29", "until": "2026-12-06"}
    write_json(run / "plan.json", plan)
    text = render(run, capsys)["paragraphs"]
    assert text[2] == "Folgelauf: nur Signale seit dem letzten Lauf vom 29.11.2026."
    assert "Folgelauf: nur neue Signale seit dem Lauf vom 29.11.2026" in html(run)  # cover line


def test_no_distance_note_without_distances(run, capsys):
    region = json.loads((run / "region.json").read_text("utf-8"))
    region["sites"], region["plan_b"] = [], []
    write_json(run / "region.json", region)
    text = render(run, capsys)["paragraphs"]
    assert not any("Näherungswerte" in p for p in text)
    assert "Nicht abrufbar: kununu.com." in text


def test_english(tmp_path, monkeypatch, capsys):
    run = build_reference_run(tmp_path, monkeypatch, capsys, language="en")
    text = render(run, capsys)["paragraphs"]
    assert text[0] == (
        "Scan of 06.12.2026: 30 web searches and 3 page reads across all four signal categories "
        "plus the industry and region scans. 33 sources collected, 27 of them cited in the report."
    )
    assert text[1].startswith("Source hierarchy: company sources (Roche, ")
    assert "Distances to sites are approximate. Could not be read: kununu.com." in text
    assert text[-1].startswith("Researched with Claude Code")


def ev(i, publisher, source_type):
    return Evidence.model_validate(
        {
            "id": f"E{i}",
            "retrieved_at": "2026-12-06",
            "kind": "page",
            "scope": "industry",
            "url": f"https://example.com/{i}",
            "title": "A title for the test",
            "publisher": publisher,
            "excerpt": "An excerpt that is long enough for the model.",
            "source_type": source_type,
        }
    )


def test_hierarchy_orders_groups_and_publishers():
    cited = [
        ev(1, "Glassdoor", "review_site"),
        ev(2, "Fierce Pharma", "trade_media"),
        ev(3, "Roche", "press_release"),
        ev(4, "Fierce Pharma", "trade_media"),
        ev(5, "BioSpace", "trade_media"),
        ev(6, "Reuters", "business_media"),
    ]
    groups = hierarchy(cited)
    assert [g["group"] for g in groups] == ["company", "trade", "business", "reviews"]
    assert groups[1]["publishers"] == ["Fierce Pharma", "BioSpace"]  # most cited first
    facts = {
        "scan_from": None,
        "scan_to": None,
        "searches": 1,
        "fetches": 0,
        "signal_scopes": 1,
        "industry_scan": False,
        "region_scan": False,
        "collected": 6,
        "cited": 6,
        "hierarchy": groups,
        "unreachable": [],
        "run_type": "first_run",
        "window": {"since": "2025-12-06", "until": "2026-12-06"},
        "removed": {"claims": 1, "signals": 0, "narrative": 0},
        "merged": 0,
        "single_voice": 0,
        "distances": False,
        "limits": {},
        "limit_reached": [],
    }
    text = paragraphs(facts, "de")
    assert text[0].startswith("1 Websuche und 0 Seitenabrufe über 1 Signalkategorien.")
    assert text[1] == (
        "Quellenhierarchie: Unternehmensquellen (Roche) > Fachmedien (Fierce Pharma, BioSpace) "
        "und Wirtschaftsmedien (Reuters) > Bewertungsportale (Glassdoor)."
    )
    assert "1 Aussage wurde dabei entfernt." in text[3]
