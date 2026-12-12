import json

import pytest

from bizintel.config import (
    CONFIG_ENV_VAR,
    DEFAULT_MODEL,
    Config,
    ConfigError,
    Issuer,
    load_config,
    save_config,
)
from bizintel.models import Region, WatchlistEntry


def test_missing_config_writes_defaults(tmp_path):
    p = tmp_path / "bizintel_config.json"
    cfg = load_config(p)
    assert p.exists()
    assert cfg.radius_km == 10
    assert cfg.language == "en"
    assert cfg.model == DEFAULT_MODEL
    assert cfg.max_searches_per_run == 40
    assert cfg.max_fetches_per_run == 20
    assert cfg.max_input_tokens_per_run == 2_000_000
    assert cfg.max_output_tokens_per_run == 200_000
    assert cfg.watchlist == []
    assert cfg.issuer.name is None  # no branding by default
    assert (cfg.region.name, cfg.region.lat, cfg.region.lon) == ("Basel", 47.5596, 7.5886)
    assert json.loads(p.read_text(encoding="utf-8"))["region"]["name"] == "Basel"


def test_umlauts_written_as_utf8(tmp_path):
    p = tmp_path / "cfg.json"
    save_config(Config(region=Region(name="Zürich")), p)
    assert '"Zürich"' in p.read_text(encoding="utf-8")  # not \u00fc escapes


def test_missing_config_in_new_folder(tmp_path):
    p = tmp_path / "nested" / "dir" / "cfg.json"
    load_config(p)
    assert p.exists()


def test_env_var_selects_path(tmp_path, monkeypatch):
    p = tmp_path / "from_env.json"
    monkeypatch.setenv(CONFIG_ENV_VAR, str(p))
    load_config()
    assert p.exists()


def test_round_trip(tmp_path):
    p = tmp_path / "cfg.json"
    cfg = Config(
        watchlist=[
            WatchlistEntry(
                company="Roche",
                subsidiaries=["Genentech", "Foundation Medicine"],
                aliases=["F. Hoffmann-La Roche AG"],
            ),
            WatchlistEntry(company="Lonza"),
        ],
        region=Region(name="Basel", lat=47.5596, lon=7.5886, radius_km=25),
        function_focus=["Supply Chain Planning", "Operations"],
        language="en",
        issuer=Issuer(name="ISA", footer="Innovationsverband Schweizer Arbeitsmarkt (ISA)"),
        model="claude-opus-5-5",
        max_searches_per_run=40,
    )
    save_config(cfg, p)
    assert load_config(p) == cfg
    # saving what we loaded gives the same bytes
    before = p.read_bytes()
    save_config(load_config(p), p)
    assert p.read_bytes() == before


def test_no_temp_files_left(tmp_path):
    save_config(Config(), tmp_path / "cfg.json")
    assert [f.name for f in tmp_path.iterdir()] == ["cfg.json"]


def test_partial_config_fills_defaults(tmp_path):
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps({"function_focus": ["IT", "Finance"]}), encoding="utf-8")
    cfg = load_config(p)
    assert cfg.function_focus == ["IT", "Finance"]
    assert cfg.radius_km == 10


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("{not json", "not valid JSON: .* line 1, column 2"),
        ("[]", "must contain a JSON object"),
        ('{"region": {"name": "Basel", "radius_km": 0}}', r"region\.radius_km: .*greater than 0"),
        ('{"language": "fr"}', r"language: Input should be 'de' or 'en'"),
        ('{"model": "gpt-4"}', r"model: expected a Claude model id"),
        ('{"max_searches_per_run": -1}', r"max_searches_per_run"),
        ('{"watchlist": [{"subsidiaries": []}]}', r"watchlist\.0\.company: Field required"),
        (
            '{"watchlist": [{"company": "Roche"}, {"company": "roche"}]}',
            r"watchlist: company 'roche' is on the watchlist twice",
        ),
        ('{"radius": 10}', r"radius: Extra inputs are not permitted"),
    ],
)
def test_invalid_config_gives_clear_error(tmp_path, content, expected):
    p = tmp_path / "cfg.json"
    p.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match=expected) as exc:
        load_config(p)
    assert str(p) in str(exc.value)
    assert p.read_text(encoding="utf-8") == content  # an invalid file is never overwritten


def test_find_watch_matches_subsidiary_and_alias():
    cfg = Config(
        watchlist=[WatchlistEntry(company="Roche", subsidiaries=["Genentech"], aliases=["ROG"])]
    )
    assert cfg.find_watch("genentech").company == "Roche"
    assert cfg.find_watch(" rog ").company == "Roche"
    assert cfg.find_watch("Novartis") is None
