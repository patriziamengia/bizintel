"""T-05: `bizintel check job-ad` (one fixture per source type) and `bizintel fetch-ad`."""

import json
from datetime import date
from pathlib import Path

import pytest

from bizintel import cli
from bizintel.cli import EXIT_ERROR, EXIT_OK, EXIT_QUESTION, main
from bizintel.job_ad import extract_job_ad, same_company
from bizintel.runs import read_log, write_json

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "job_ad"
FIXTURES = sorted(FIXTURE_DIR.glob("*.json"))
TODAY = date(2026, 12, 12)


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BIZINTEL_CONFIG", str(tmp_path / "bizintel_config.json"))
    monkeypatch.setattr(cli, "now_date", lambda: TODAY)


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def make_run(tmp_path, capsys, fx: dict) -> Path:
    """A run folder as it stands after `check intent` passed."""
    args = ["new-run", fx["request"], "--runs-dir", str(tmp_path / "runs")]
    if fx.get("pasted"):
        paste = tmp_path / "ad.txt"
        paste.write_text(fx["pasted"], encoding="utf-8")
        args += ["--paste", str(paste)]
    assert main(args) == EXIT_OK
    run = Path(capsys.readouterr().out.split("RUN ", 1)[1].strip())
    write_json(run / "intent.json", fx["intent"])
    return run


def run_from(out: str) -> Path:
    return Path([ln for ln in out.splitlines() if ln.startswith("RUN ")][-1][4:])


def test_one_fixture_per_source_type():
    assert {load(p)["job_ad"]["source"] for p in FIXTURES} == {"pasted", "url", "portal"}


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_job_ad_becomes_source_zero(path, tmp_path, capsys):
    fx = load(path)
    run = make_run(tmp_path, capsys, fx)
    write_json(run / "job_ad.json", fx["job_ad"])

    assert main(["check", "job-ad", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("OK job-ad: source [0]")
    run = run_from(out)
    exp = fx["expect"]

    sources = load(run / "sources.json")
    src = sources[0]
    assert src["id"] == "0"
    assert src["source_type"] == "job_portal"
    assert src["publisher"] == exp["publisher"]
    retrieved = TODAY.isoformat() if exp["retrieved_at"] == "TODAY" else exp["retrieved_at"]
    assert src["retrieved_at"] == retrieved  # the job ad always carries its retrieval date
    assert src["published_date"] == exp["published_date"]
    assert src["url"] == exp["url"]
    assert fx["job_ad"]["title"] in src["title"]

    target = load(run / "target.json")
    assert (target["name"], target["origin"]) == (exp["region"], exp["region_origin"])
    assert target["radius_km"] == 10

    ad = load(run / "job_ad.json")
    if fx["job_ad"]["source"] == "pasted":
        assert ad["text"] == fx["pasted"].strip()  # the user's paste, unchanged
    if "folder_company" in exp:
        assert run.name.endswith(exp["folder_company"])
        assert load(run / "intent.json")["company"] == fx["job_ad"]["company"]
    assert read_log(run)[-1]["step"] == "check-job-ad"
    assert read_log(run)[-1]["status"] == "ok"


def test_ad_location_overrides_config_region(tmp_path, capsys):
    """No region in the request: the ad's location wins over the config default (Basel)."""
    fx = load(FIXTURE_DIR / "pasted_lonza.json")
    run = make_run(tmp_path, capsys, fx)
    write_json(run / "job_ad.json", fx["job_ad"])
    main(["check", "job-ad", str(run)])
    target = load(run_from(capsys.readouterr().out) / "target.json")
    assert target["name"] == "Visp" and target["origin"] == "job_ad"


def test_ad_coordinates_kept_when_request_names_same_place(tmp_path, capsys):
    fx = load(FIXTURE_DIR / "portal_roche_sop.json")
    fx["intent"]["region"] = "Basel"
    run = make_run(tmp_path, capsys, fx)
    write_json(run / "job_ad.json", fx["job_ad"])
    main(["check", "job-ad", str(run)])
    target = load(run_from(capsys.readouterr().out) / "target.json")
    assert (target["lat"], target["lon"]) == (47.5596, 7.6064)


def test_no_job_ad_uses_config_region(tmp_path, capsys):
    fx = {
        "request": "background check on Lonza",
        "intent": {"company": "Lonza", "job_ad_source": "none", "region": None},
    }
    run = make_run(tmp_path, capsys, fx)
    assert main(["check", "job-ad", str(run)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "OK job-ad: none" in out
    assert load(run / "sources.json") == []
    target = load(run / "target.json")
    assert target == {
        "name": "Basel",
        "origin": "config",
        "lat": 47.5596,
        "lon": 7.5886,
        "radius_km": 10,
    }


def test_radius_from_request_is_used(tmp_path, capsys):
    fx = load(FIXTURE_DIR / "pasted_lonza.json")
    paste = tmp_path / "ad.txt"
    paste.write_text(fx["pasted"], encoding="utf-8")
    main(
        [
            "new-run",
            fx["request"],
            "--paste",
            str(paste),
            "--radius",
            "25",
            "--runs-dir",
            str(tmp_path / "runs"),
        ]
    )
    run = run_from(capsys.readouterr().out)
    write_json(run / "intent.json", fx["intent"])
    write_json(run / "job_ad.json", fx["job_ad"])
    main(["check", "job-ad", str(run)])
    assert load(run_from(capsys.readouterr().out) / "target.json")["radius_km"] == 25


def test_other_company_in_ad_asks_the_user(tmp_path, capsys):
    fx = load(FIXTURE_DIR / "portal_roche_sop.json")
    fx["job_ad"]["company"] = "Novartis AG"
    run = make_run(tmp_path, capsys, fx)
    write_json(run / "job_ad.json", fx["job_ad"])
    assert main(["check", "job-ad", str(run)]) == EXIT_QUESTION
    out = capsys.readouterr().out
    assert "QUESTION You asked about Roche, but the job ad is from Novartis AG" in out
    assert not (run / "sources.json").exists()
    assert read_log(run)[-1]["status"] == "question"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"source": "url"}, "but the request asked for 'portal'"),
        ({"text": "Apply now"}, "shorter than 150"),
        ({"retrieved_at": None}, "retrieved_at is missing"),
        ({"retrieved_at": "2027-01-05"}, "in the future"),
        ({"posted_date": "2027-02"}, "in the future"),
        ({"url": "ftp://example.com/ad"}, "must be an http(s) URL"),
        ({"title": ""}, "job_ad.title"),
        ({"unexpected": 1}, "job_ad.unexpected"),
    ],
)
def test_invalid_job_ad_is_rejected(change, message, tmp_path, capsys):
    fx = load(FIXTURE_DIR / "portal_roche_sop.json")
    run = make_run(tmp_path, capsys, fx)
    write_json(run / "job_ad.json", {**fx["job_ad"], **change})
    assert main(["check", "job-ad", str(run)]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert message in out
    assert not (run / "sources.json").exists()


def test_url_ad_without_text_is_rejected(tmp_path, capsys):
    fx = load(FIXTURE_DIR / "url_careers.json")
    run = make_run(tmp_path, capsys, fx)
    write_json(run / "job_ad.json", {**fx["job_ad"], "text": None})
    assert main(["check", "job-ad", str(run)]) == EXIT_ERROR
    assert "was not extracted" in capsys.readouterr().out


def test_missing_job_ad_file(tmp_path, capsys):
    fx = load(FIXTURE_DIR / "url_careers.json")
    run = make_run(tmp_path, capsys, fx)
    assert main(["check", "job-ad", str(run)]) == EXIT_ERROR
    assert "job_ad.json is missing" in capsys.readouterr().out


def test_open_intent_question_blocks_job_ad(tmp_path, capsys):
    fx = load(FIXTURE_DIR / "url_careers.json")
    fx["intent"]["clarification_question"] = "Which company?"
    run = make_run(tmp_path, capsys, fx)
    write_json(run / "job_ad.json", fx["job_ad"])
    assert main(["check", "job-ad", str(run)]) == EXIT_ERROR
    assert "open question" in capsys.readouterr().out


def test_recheck_keeps_other_sources(tmp_path, capsys):
    fx = load(FIXTURE_DIR / "portal_roche_sop.json")
    run = make_run(tmp_path, capsys, fx)
    write_json(run / "job_ad.json", fx["job_ad"])
    other = {
        "id": "1",
        "publisher": "NZZ",
        "source_type": "business_media",
        "title": "x",
        "url": "https://nzz.ch/a",
        "published_date": "2026-10-01",
        "language": "de",
    }
    write_json(run / "sources.json", [other])
    main(["check", "job-ad", str(run)])
    ids = [s["id"] for s in load(run_from(capsys.readouterr().out) / "sources.json")]
    assert ids == ["0", "1"]


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Roche", "F. Hoffmann-La Roche AG", True),
        ("Lonza", "Lonza Group Ltd", True),
        ("Nestlé", "Nestlé S.A.", True),
        ("Lonza", "Novartis AG", False),
        ("Roche", "Roche Diagnostics", True),
    ],
)
def test_same_company(a, b, same):
    assert same_company(a, b) is same


# --------------------------------------------------------------------------- fetch-ad


def test_extract_job_ad_from_html():
    html = (FIXTURE_DIR / "careers_page.html").read_text(encoding="utf-8")
    draft = extract_job_ad(html, "https://careers.example.com/job/12345", TODAY)
    assert draft["title"] == "Senior Controller Global Operations"
    assert draft["company"] == "Example Pharma AG"
    assert draft["location"] == "Basel"
    assert draft["posted_date"] == "2026-11-28"
    assert draft["publisher"] == "Example Pharma Careers"
    assert draft["language"] == "en"
    assert draft["retrieved_at"] == "2026-12-12"
    assert "Kaiseraugst" in draft["text"]
    assert "Monthly forecast" in draft["text"]


def test_extract_without_json_ld_drops_menus_and_scripts():
    html = (FIXTURE_DIR / "careers_page.html").read_text(encoding="utf-8")
    plain = html.split('<script type="application/ld+json">')[0] + html.split("</script>", 1)[1]
    draft = extract_job_ad(plain, "https://careers.example.com/job/12345", TODAY)
    assert "Kaiseraugst" in draft["text"]
    for noise in ("Home | Jobs", "tracking", "font-family", "Cookie settings"):
        assert noise not in draft["text"]
    assert draft["company"] == "Example Pharma Careers"  # og:site_name; the skill corrects it
    assert draft["location"] is None


def test_fetch_ad_writes_a_draft_that_passes_the_check(tmp_path, capsys, monkeypatch):
    fx = load(FIXTURE_DIR / "url_careers.json")
    run = make_run(tmp_path, capsys, fx)
    html = (FIXTURE_DIR / "careers_page.html").read_text(encoding="utf-8")
    monkeypatch.setattr(cli, "fetch_html", lambda url: (url, html))
    assert main(["fetch-ad", str(run)]) == EXIT_OK
    assert "OK draft" in capsys.readouterr().out
    assert main(["check", "job-ad", str(run)]) == EXIT_OK
    run = run_from(capsys.readouterr().out)
    assert load(run / "sources.json")[0]["url"] == "https://careers.example.com/job/12345"
    assert run.name.endswith("Example-Pharma-AG")


def test_fetch_ad_failure_is_logged(tmp_path, capsys, monkeypatch):
    fx = load(FIXTURE_DIR / "url_careers.json")
    run = make_run(tmp_path, capsys, fx)

    def boom(url):
        raise OSError("HTTP Error 403: Forbidden")

    monkeypatch.setattr(cli, "fetch_html", boom)
    assert main(["fetch-ad", str(run)]) == EXIT_ERROR
    assert "could not fetch" in capsys.readouterr().out
    entry = read_log(run)[-1]
    assert (entry["step"], entry["status"]) == ("fetch-ad", "unreachable")
