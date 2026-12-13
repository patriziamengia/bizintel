"""T-16: source register and citation numbering."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.evidence import Evidence
from bizintel.geo import resolve_target
from bizintel.register import build_register, register_problems, report_blocks
from bizintel.runs import write_json
from bizintel.scoring import load_rules, score_signals

FX = Path(__file__).parent / "fixtures"
DAY = date(2026, 12, 6)
ZURICH = {"name": "Zürich", "origin": "request", "lat": None, "lon": None, "radius_km": 10}


def evidence():
    lines = (FX / "reference" / "evidence.jsonl").read_text("utf-8").splitlines()
    return [Evidence.model_validate_json(line) for line in lines]


def signals():
    doc = json.loads((FX / "scoring" / "reference_signals.json").read_text("utf-8"))
    sig = [{k: v for k, v in s.items() if k != "expected"} for s in doc["signals"]]
    return score_signals(
        sig, ["IT", "Finance"], "Zürich", DAY, load_rules(), resolve_target(ZURICH)
    )


def block(*ids):
    return {"sources": list(ids), "sentences": []}


NARRATIVE = {
    "language": "de",
    "key_insight": block("E23", "E24", "E16"),
    "leads": [
        {"lead": "G9", **block("E14", "E16")},
        {"lead": "G6", **block("E9", "E11")},
        {"lead": "G1", **block("E2", "E3")},
        {"lead": "G11", **block("E18")},
        {"lead": "plan_b", **block("E25", "E26")},
    ],
    "industry_mood": block("E1", "E5", "E27", "E19"),
    "trends": [{"title": "Muster über die Signale hinweg", **block("E14", "E9", "E2")}],
}
TABLE = {"sources": ["E16", "E11", "E2", "E17", "E18", "E19", "E25", "E26"], "rows": []}


def build(lang="de"):
    blocks = report_blocks(NARRATIVE, signals(), TABLE)
    register, problems = build_register(blocks, evidence(), lang)
    assert problems == []
    return register, blocks


def test_numbered_in_order_of_first_appearance():
    register, blocks = build()
    order = list(dict.fromkeys(e for _, ids in blocks for e in ids))
    assert [e["id"] for e in register["entries"]] == order
    assert [e["n"] for e in register["entries"]] == list(range(1, len(order) + 1))
    assert order[:4] == ["E23", "E24", "E16", "E14"]  # key insight comes first


def test_no_unused_sources_and_no_citation_without_entry():
    register, blocks = build()
    assert register_problems(register, blocks) == []
    cited = {e for _, ids in blocks for e in ids}
    assert {e["id"] for e in register["entries"]} == cited
    assert "E31" not in register["numbers"]  # collected but never cited: not in the register
    for block_id, ids in blocks:  # every number in a Quelle: line has an entry
        numbers = register["quelle"][block_id]["numbers"]
        assert numbers == [register["numbers"][e] for e in dict.fromkeys(ids)]
        assert all(1 <= n <= len(register["entries"]) for n in numbers)


def test_guard_finds_unused_and_unlisted():
    register, blocks = build()
    extra = {**register, "entries": [*register["entries"], {"id": "E31", "n": 99}]}
    problems = register_problems(extra, blocks)
    assert "E31 is in the register but cited nowhere" in problems
    short = {**register, "entries": register["entries"][1:]}
    assert "E23 is cited but has no register entry" in register_problems(short, blocks)


def test_citation_of_unknown_source_is_refused():
    blocks = [("key_insight", ["E1", "E99"])]
    register, problems = build_register(blocks, evidence(), "de")
    assert register is None
    assert problems == ["E99 is cited (key_insight) but not in the evidence store"]


def test_entry_and_inline_format_as_in_the_sample():
    register, _ = build()
    entry = {e["id"]: e for e in register["entries"]}
    assert entry["E1"]["entry"].endswith(
        "Roche (Ad hoc Mitteilung): Q3 2026: Konzernverkäufe +6% CER in neun Monaten, "
        "Ausblick bestätigt (22.10.2026). https://www.roche.com/media/releases/med-cor-2026-10-22"
    )
    assert entry["E3"]["inline"].endswith("Davis Polk, 05.2026")  # month precision kept
    assert entry["E9"]["inline"].endswith("CIO.com, 2026")  # year only
    assert entry["E23"]["inline"].endswith("Roche, abgerufen 06.12.2026")  # no date: retrieved
    assert entry["E5"]["inline"].endswith("cash.ch (AWP), 28.09.2026")
    first = register["quelle"]["key_insight"]["line"]
    assert first == (
        "Quelle: [1] Roche, abgerufen 06.12.2026; [2] Roche, abgerufen 06.12.2026; "
        "[3] JobScout24, 2026"
    )  # the sample's key-insight Quelle line, numbered by first appearance


def test_english_labels():
    register, _ = build("en")
    entry = {e["id"]: e for e in register["entries"]}
    assert entry["E1"]["inline"].endswith("Roche (ad hoc announcement), 22.10.2026")
    assert entry["E23"]["inline"].endswith("Roche, retrieved 06.12.2026")
    assert register["quelle"]["leads.G11"]["line"].startswith("Source: [")
    assert register["quelle"]["key_insight"]["line"].startswith("Sources: [1]")


def test_signal_blocks_follow_category_order():
    _, blocks = build()
    sig_blocks = [b for b, _ in blocks if b.startswith("signals.")]
    by_id = {s["id"]: s for s in signals()}
    cats = [by_id[b.split(".")[1]]["category"] for b in sig_blocks]
    order = ["funding_ma_finance", "leadership_hiring", "products_expansion", "regulatory_market"]
    assert cats == sorted(cats, key=order.index)
    assert len(sig_blocks) == 15


# --------------------------------------------------------------------------- command


@pytest.fixture
def run(tmp_path, capsys, monkeypatch) -> Path:
    write_json(tmp_path / "cfg.json", {"language": "de"})
    monkeypatch.setenv("BIZINTEL_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setattr(cli, "now_date", lambda: DAY)
    assert main(["new-run", "Roche", "--runs-dir", str(tmp_path / "runs")]) == EXIT_OK
    path = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    shutil.copy(FX / "reference" / "evidence.jsonl", path / "evidence.jsonl")
    write_json(
        path / "signals.json",
        {
            "verified": {"hash": "x"},
            "ranked": {"merged": 0},
            "scored": {"HOCH": 3},
            "signals": signals(),
        },
    )
    write_json(path / "narrative_checked.json", NARRATIVE)
    write_json(path / "table_checked.json", TABLE)
    return path


def test_register_command(run, capsys):
    assert main(["register", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    data = json.loads((run / "register.json").read_text("utf-8"))
    n = len(data["entries"])
    assert f"OK register: {n} sources numbered; {32 - n} collected sources are not cited" in out
    assert data["quelle"]["table"]["line"].startswith("Quelle: [3] JobScout24, 2026; [")


def test_register_needs_narrative_and_table(run, capsys):
    (run / "table_checked.json").unlink()
    assert main(["register", str(run)]) == EXIT_ERROR
    assert "missing table_checked.json" in capsys.readouterr().out


def test_register_refuses_unknown_citation(run, capsys):
    write_json(run / "table_checked.json", {"sources": ["E77"], "rows": []})
    assert main(["register", str(run)]) == EXIT_ERROR
    assert "E77 is cited (table) but not in the evidence store" in capsys.readouterr().out
    assert not (run / "register.json").exists()
