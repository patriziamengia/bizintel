"""T-22: golden test against the reference briefing (`docs/reference/BizIntel_Pharma_Roche_…`).

The whole toolbox runs offline, command by command, from `new-run` to `render`, on the sample's
own material (`tests/fixtures/golden/`): its 32 register sources as evidence, its 15 signals,
and the narrative, table and verdicts Claude Code would write. The network is switched off for
the whole run; any connection attempt fails the test.

What the toolbox does differently from the sample is asserted, not hidden:
- G15 (Lohnsumme, 02.12.2025) is four days older than the 12-month window and is dropped;
- three table roles have no word in their claims and are dropped;
- the register lists only cited sources (27), the sample lists all 32.
"""

from __future__ import annotations

import contextlib
import html
import io
import json
import re
import socket
from collections import Counter
from pathlib import Path

import pytest

from bizintel.pipeline import STEPS, audit
from bizintel.register import CATEGORY_ORDER, register_problems, report_blocks
from bizintel.runs import write_json
from test_end_to_end import Run, later

GX = Path(__file__).parent / "fixtures" / "golden"
REQUEST = "Background Check Roche, IT und Finance, Region Zürich"
SAMPLE_FILE = "BizIntel_Pharma_Roche_IT_Finance_Zuerich_2026-12-06"
WATCHLIST = [
    {"company": "Roche", "subsidiaries": ["Genentech", "Foundation Medicine"]},
    {"company": "Novartis"},
]
FETCHES = [
    ("F01", "https://www.roche.com/media/releases"),
    ("F02", "https://www.roche.com/careers"),
    ("F04", "https://www.roche.com/investors"),
]
KUNUNU = "https://www.kununu.com/ch/roche"
DATE = re.compile(r"^(abgerufen )?(\d{2}\.){0,2}\d{4}$")


def fx(name: str):
    return json.loads((GX / name).read_text("utf-8"))


class _Capture:
    """capsys for a module-scoped fixture."""

    def __init__(self) -> None:
        self.buf = io.StringIO()

    def readouterr(self):
        out = self.buf.getvalue()
        self.buf.seek(0)
        self.buf.truncate()
        return type("Captured", (), {"out": out, "err": ""})()


def _no_network(*args, **kwargs):
    raise AssertionError(f"network access during the golden run: {args[:2]}")


@pytest.fixture(scope="module")
def golden(tmp_path_factory) -> Run:
    base = tmp_path_factory.mktemp("golden")
    cap = _Capture()
    with pytest.MonkeyPatch.context() as mp, contextlib.redirect_stdout(cap.buf):
        mp.setattr(socket.socket, "connect", _no_network)
        mp.setattr(socket, "getaddrinfo", _no_network)
        mp.setattr(socket, "create_connection", _no_network)
        r = Run(cap, mp, base)
        write_json(base / "cfg.json", {"language": "de", "watchlist": WATCHLIST})
        mp.setenv("BIZINTEL_SEEN_DB", str(base / "seen.db"))
        run = lambda: str(r.path)  # noqa: E731  (the folder is renamed after the company)

        # Steps 1–3: request, no job ad, plan
        r.cmd("new-run", REQUEST, "--runs-dir", str(base / "runs"), "--lang", "de")
        r.put("intent.json", fx("intent.json"))
        r.cmd("check", "intent", run())
        r.cmd("check", "job-ad", run())
        r.cmd("plan", run(), "--sector", "Pharma")
        # Step 4: every planned search, three page reads, kununu not readable, the evidence
        for task in [t["id"] for t in r.load("plan.json")["tasks"] if t["id"].startswith("S")]:
            r.cmd("evidence", "search", run(), task)
        for task, url in FETCHES:
            r.cmd("evidence", "fetch", run(), url, "--task", task)
        r.cmd("evidence", "fetch", run(), KUNUNU, "--task", "F03")
        r.cmd("evidence", "unreachable", run(), KUNUNU, "HTTP 403", "--task", "F03")
        r.cmd("evidence", "add", run(), stdin=json.dumps(fx("evidence.json")))
        r.cmd("evidence", "status", run())
        # Step 5: dates from the URL and from what was seen (no page reads offline)
        r.cmd("dates", run())
        # Step 6: signals; the first check names what is invalid, the second drops it
        r.put("signals.json", fx("signals.json"))
        r.outputs["first check signals"] = r.cmd("check", "signals", run(), ok=False)
        r.cmd("check", "signals", run())
        # Step 7: verify, with Claude Code's verdicts for the READ claims
        r.outputs["verify read"] = r.cmd("verify", run())
        r.put("verdicts.json", fx("verdicts.json"))
        later(r.path / "verdicts.json", r.path / "signals.json")
        r.cmd("verify", run(), "--apply")
        # Steps 8–10
        r.cmd("rank", run())
        r.cmd("score", run())
        r.put("sites.json", fx("sites.json"))
        r.cmd("region", run())
        # Step 11: summary and narrative
        r.cmd("summary", run())
        r.put("narrative.json", fx("narrative.json"))
        r.outputs["narrative read"] = r.cmd("check", "narrative", run(), ok=False)
        r.put("narrative_verdicts.json", fx("narrative_verdicts.json"))
        later(r.path / "narrative_verdicts.json", r.path / "narrative.json")
        r.cmd("check", "narrative", run())
        # Steps 12–15
        r.put("table.json", fx("table.json"))
        r.cmd("table", run())
        r.cmd("register", run())
        r.cmd("render", run())
        r.cmd("status", run())
    return r


def test_every_step_runs_offline_and_is_done(golden):
    rows = audit(golden.path)
    assert [row["key"] for row in rows] == [s.key for s in STEPS]
    assert all(row["state"] == "done" for row in rows), rows
    assert "OK all steps done" in golden.outputs["status"]
    assert "PENDING" in golden.outputs["narrative read"]
    assert "14 to read" in golden.outputs["verify read"]


def test_report_has_the_sample_file_name(golden):
    assert (golden.path / f"{SAMPLE_FILE}.pdf").read_bytes().startswith(b"%PDF")
    assert (golden.path / f"{SAMPLE_FILE}.html").exists()


def test_all_sample_sources_are_collected_and_dated(golden):
    evidence = [
        json.loads(line) for line in (golden.path / "evidence.jsonl").open(encoding="utf-8")
    ]
    assert [e["id"] for e in evidence] == [f"E{n}" for n in range(1, 33)]
    assert all(e.get("published_date") or e.get("retrieved_at") for e in evidence)
    assert "OK dates: 32 sources" in golden.outputs["dates"]
    assert "unreachable: https://www.kununu.com/ch/roche (HTTP 403)" in golden.outputs["evidence"]


def test_window_drops_the_sample_signal_that_is_too_old(golden):
    assert (
        "G15 event_date: event 02.12.2025 is older than the window (since 06.12.2025)"
        in (golden.outputs["first check signals"])
    )
    assert "DROPPED signal G15" in golden.outputs["check signals"]
    signals = golden.load("signals.json")["signals"]
    assert "G15" not in {s["id"] for s in signals}
    days = [
        (d["year"], d["month"] or 12, d["day"] or 31) for d in (s["event_date"] for s in signals)
    ]
    assert min(days) >= (2025, 12, 6)


def test_four_categories_present(golden):
    signals = golden.load("signals.json")["signals"]
    assert {s["category"] for s in signals} == set(CATEGORY_ORDER)
    page = next(golden.path.glob("BizIntel_*.html")).read_text("utf-8")
    for heading in ("Funding, M&amp;A, Finanzen", "Leadership", "Produkte", "Regulat"):
        assert heading in page, heading


def test_priorities_match_the_sample(golden):
    signals = golden.load("signals.json")["signals"]
    expected = fx("expected.json")
    assert {s["id"]: s["priority"] for s in signals} == {
        k: v for k, v in expected.items() if k != "G15"
    }
    assert Counter(s["priority"] for s in signals) == {"HOCH": 3, "MITTEL": 5, "TIEF": 6}
    assert "OK summary: 3 HOCH, 5 MITTEL, 6 TIEF, 14 total" in golden.outputs["summary"]
    leads = [line.split()[2] for line in golden.outputs["summary"].splitlines() if "LEAD" in line]
    assert leads == ["G9:", "G6:", "G1:", "G11:", "plan_b:"]


def test_every_claim_is_cited(golden):
    store = {
        json.loads(line)["id"] for line in (golden.path / "evidence.jsonl").open(encoding="utf-8")
    }
    for s in golden.load("signals.json")["signals"]:
        for part in [*s["facts"], s["job_implication"]]:
            assert part["evidence"] and set(part["evidence"]) <= store, (s["id"], part)
    assert "0 removed" in golden.outputs["verify"]
    assert "each with claims and sources; 0 removed" in golden.outputs["check narrative"]
    narrative = golden.load("narrative_checked.json")
    table = golden.load("table_checked.json")
    blocks = report_blocks(narrative, golden.load("signals.json")["signals"], table)
    assert all(ids for _, ids in blocks), [b for b, ids in blocks if not ids]
    register = golden.load("register.json")
    page = next(golden.path.glob("BizIntel_*.html")).read_text("utf-8")
    for block, _ in blocks:
        line = register["quelle"][block]["line"]
        assert line.startswith("Quelle: [")
        assert html.escape(line) in page, block


def test_every_source_has_a_date_and_url(golden):
    for entry in golden.load("register.json")["entries"]:
        assert DATE.match(entry["date"]), entry
        assert entry["url"].startswith("https://"), entry


def test_register_is_complete(golden):
    register = golden.load("register.json")
    narrative = golden.load("narrative_checked.json")
    table = golden.load("table_checked.json")
    blocks = report_blocks(narrative, golden.load("signals.json")["signals"], table)
    assert register_problems(register, blocks) == []
    ids = [e["id"] for e in register["entries"]]
    assert len(ids) == 27 and len(set(ids)) == 27
    # only the sample's own sources; the five left out are the ones no block cites
    assert set(ids) <= {f"E{n}" for n in range(1, 33)}
    assert {f"E{n}" for n in range(1, 33)} - set(ids) == {"E22", "E28", "E29", "E31", "E32"}
    assert "OK register: 27 sources numbered; 5 collected sources" in golden.outputs["register"]


def test_differences_from_the_sample_are_reported(golden):
    out = golden.outputs["table"]
    assert "DROPPED rows[2] G1 role: 'M&A Finance' shares no word with its claims" in out
    assert "DROPPED rows[6] P1 role: 'FP&A'" in out
    assert "OK table: 8 rows" in out


def test_the_network_guard_trips(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    with pytest.raises(AssertionError, match="network access"):
        socket.create_connection(("example.org", 443), timeout=1)
    import urllib.request

    with pytest.raises(Exception, match="network access"):
        urllib.request.urlopen("https://example.org", timeout=1)
