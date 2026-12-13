"""T-17: HTML/PDF renderer."""

import json
import re
from datetime import date
from pathlib import Path

import pytest
from weasyprint import HTML

from bizintel.cli import EXIT_ERROR, EXIT_OK, main
from bizintel.render import FONTS
from bizintel.research_plan import previous_finished_run
from bizintel.runs import read_log, write_json
from bizintel.verify import signals_hash
from reference_run import build_reference_run

STEM = "BizIntel_Pharma_Roche_IT_Finance_Zuerich_2026-12-06"
ISSUER = {"name": "ISA", "footer": "Innovationsverband Schweizer Arbeitsmarkt (ISA)"}


@pytest.fixture
def run(tmp_path, monkeypatch, capsys) -> Path:
    return build_reference_run(tmp_path, monkeypatch, capsys)


def render(run, capsys, *extra) -> tuple[int, str]:
    code = main(["render", str(run), *extra])
    return code, capsys.readouterr().out


def html(run) -> str:
    return (run / f"{STEM}.html").read_text("utf-8")


def text(run) -> str:
    """The HTML as plain text: tags out, entities back."""
    plain = re.sub(r"<style>.*?</style>", " ", html(run), flags=re.S)
    plain = re.sub(r"<[^>]+>", " ", plain)
    plain = plain.replace("&#39;", "'").replace("&amp;", "&").replace("&#34;", '"')
    return re.sub(r"\s+", " ", plain)


def load(run, name):
    return json.loads((run / name).read_text("utf-8"))


# --------------------------------------------------------------------------- output


def test_render_writes_pdf_and_html(run, capsys):
    code, out = render(run, capsys)
    assert code == EXIT_OK, out
    assert f"OK pdf: {STEM}.pdf" in out
    pdf = (run / f"{STEM}.pdf").read_bytes()
    assert pdf.startswith(b"%PDF")
    pages = HTML(string=html(run), base_url=str(FONTS.parent)).render().pages
    assert len(pages) == 9  # as the sample, without its back page (no issuer by default)
    logged = [e for e in read_log(run) if e["step"] == "render"]
    assert logged[-1]["status"] == "ok" and logged[-1]["pdf"] == f"{STEM}.pdf"


def test_every_quelle_line_and_register_entry_is_printed_as_is(run, capsys):
    assert render(run, capsys, "--no-pdf")[0] == EXIT_OK
    page = text(run)
    register = load(run, "register.json")
    for block, q in register["quelle"].items():
        assert q["line"] in page, block
    for entry in register["entries"]:
        assert re.sub(r"\s+", " ", entry["entry"]) in page, entry["id"]
    assert page.count("Quelle:") == len(register["quelle"])


def test_every_signal_claim_reaches_the_report_and_nothing_else(run, capsys):
    render(run, capsys, "--no-pdf")
    page = text(run)
    signals = load(run, "signals.json")["signals"]
    for s in signals:
        assert s["headline"] in page
        for claim in [*s["facts"], s["job_implication"]]:
            assert claim["text"] in page
    assert page.count('class="card"') == 0  # tags are gone in the text view
    assert html(run).count('class="card"') == len(signals)


def test_cover_counters_and_sections(run, capsys):
    render(run, capsys, "--no-pdf")
    page = text(run)
    assert "Pharma Schweiz: Roche" in page
    assert "Fokus IT und Finance · Zielregion Zürich, Radius 10 km" in page
    assert "Berichtsdatum: 06.12.2026" in page
    assert (
        "Watchlist: 2 Unternehmen (Roche (inkl. Genentech, Foundation Medicine); Novartis)" in page
    )
    assert "Erster Lauf: alle Signale der letzten zwölf Monate gelten als neu" in page
    assert "15 neue Signale · 3 HOCH · 5 MITTEL · 7 TIEF" in page
    for heading in (
        "Executive Summary",
        "Top 5 Job Opportunity Leads",
        "Industry Mood",
        "Roche: Signale im Detail",
        "Funding, M&A, Finanzen",
        "Branchentrends",
        "Job Opportunity Prioritäten",
        "Methodik und Quellen",
        "Quellenverzeichnis",
    ):
        assert heading in page, heading
    assert "Hinweis: Takeda und Novo Nordisk stehen nicht auf der Watchlist." in page
    assert "'/bizintel add Takeda' und '/bizintel add Novo Nordisk'" in page


def test_swiss_conventions(run, capsys):
    render(run, capsys, "--no-pdf")
    page = text(run)
    assert "ß" not in page
    shown = re.sub(r"https?://\S+", "", page)  # URLs keep their own spelling
    assert not re.search(r"\b20\d\d-\d\d-\d\d\b", shown)  # dates as TT.MM.JJJJ
    assert "15'000 Mitarbeitende" in page


def test_no_issuer_branding_by_default(run, capsys):
    render(run, capsys, "--no-pdf")
    assert 'class="back"' not in html(run)
    assert "ISA" not in text(run)


def test_issuer_on_cover_footer_and_back_page(tmp_path, monkeypatch, capsys):
    run = build_reference_run(tmp_path, monkeypatch, capsys, issuer=ISSUER)
    render(run, capsys, "--no-pdf")
    page = html(run)
    assert 'class="back"' in page
    assert "ISA · Business Intelligence Briefing · Roche · IT und Finance · Zürich +10 km" in page
    assert page.count("Innovationsverband Schweizer Arbeitsmarkt (ISA)") == 2  # cover and back


def test_single_voice_is_marked(run, capsys):
    data = load(run, "signals.json")
    data["signals"][0]["facts"][0]["single_voice"] = True
    data["verified"]["hash"] = signals_hash(data["signals"])
    write_json(run / "signals.json", data)
    render(run, capsys, "--no-pdf")
    claim = data["signals"][0]["facts"][0]["text"]
    assert f"{claim} (Einzelstimme)" in text(run)


def test_english_report(tmp_path, monkeypatch, capsys):
    run = build_reference_run(tmp_path, monkeypatch, capsys, language="en")
    assert render(run, capsys, "--no-pdf")[0] == EXIT_OK
    page = text(run)
    assert "Pharma Switzerland: Roche" in page
    assert "Report date: 06.12.2026" in page
    assert "Roche: Signals in Detail" in page
    assert "Job implication:" in page
    assert "Sources: [1]" in page
    assert "Seite" not in html(run) and '"Page " counter(page)' in html(run)


# --------------------------------------------------------------------------- guards


def refused(run, capsys, message):
    code, out = render(run, capsys)
    assert code == EXIT_ERROR
    assert message in out
    assert not list(run.glob("BizIntel_*"))
    assert read_log(run)[-1]["status"] == "refused"


def test_refuses_signals_changed_after_verification(run, capsys):
    data = load(run, "signals.json")
    data["signals"][0]["facts"][0]["text"] += " Und noch mehr."
    write_json(run / "signals.json", data)
    refused(run, capsys, "signals.json is not verified, or changed after verification")


def test_refuses_unverified_signals(run, capsys):
    data = load(run, "signals.json")
    del data["verified"]
    write_json(run / "signals.json", data)
    refused(run, capsys, "signals.json is not verified")


def test_refuses_unranked_signals(run, capsys):
    data = load(run, "signals.json")
    del data["ranked"]
    write_json(run / "signals.json", data)
    refused(run, capsys, "signals.json is not ranked; run `bizintel rank`")


def test_refuses_narrative_changed_after_its_check(run, capsys):
    data = load(run, "narrative.json")
    data["industry_mood"][0]["text"] += " Ungeprüft."
    write_json(run / "narrative.json", data)
    refused(run, capsys, "narrative.json changed after its check")


def test_refuses_stale_register(run, capsys):
    table = load(run, "table_checked.json")
    table["sources"] = table["sources"][:-1]
    write_json(run / "table_checked.json", table)
    refused(run, capsys, "register.json does not match the checked files")


def test_refuses_missing_register(run, capsys):
    (run / "register.json").unlink()
    refused(run, capsys, "step 13 register is missing (missing register.json)")


# --------------------------------------------------------------------------- follow-up runs


def test_rendered_run_counts_as_previous_run(run, capsys):
    write_json(run / "intent.json", {"company": "Roche"})
    later = run.parent / "2026-12-20_Roche"
    later.mkdir()
    assert previous_finished_run(later, "Roche") is None  # not rendered yet
    render(run, capsys, "--no-pdf")
    assert previous_finished_run(later, "Roche") == date.fromisoformat(run.name[:10])
