"""Configuration and watchlist (T-03).

`bizintel_config.json` holds the watchlist, target region and radius, function focus, report
language, issuer, model and run limits. If the file is missing, defaults are written. If it is
invalid, `ConfigError` explains which field is wrong.

The file location is `./bizintel_config.json`, or the path in `BIZINTEL_CONFIG`.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from bizintel.models import NonEmptyStr, Region, WatchlistEntry

CONFIG_FILENAME = "bizintel_config.json"
CONFIG_ENV_VAR = "BIZINTEL_CONFIG"

DEFAULT_MODEL = "claude-sonnet-5-5"
MODEL_OPTIONS = ("claude-sonnet-5-5", "claude-opus-5-5")


class ConfigError(Exception):
    """Raised when the config file can't be read or doesn't validate."""


class Issuer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = None  # short name for the running header, e.g. "ISA"
    footer: str | None = None  # full issuer line on the cover and back page


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    version: Literal[1] = 1
    watchlist: list[WatchlistEntry] = Field(default_factory=list)
    region: Region = Field(
        default_factory=lambda: Region(name="Basel", lat=47.5596, lon=7.5886, radius_km=10)
    )
    function_focus: list[NonEmptyStr] = Field(default_factory=list)
    language: Literal["de", "en"] = "en"
    issuer: Issuer = Field(default_factory=Issuer)
    model: NonEmptyStr = DEFAULT_MODEL
    # Hard limits per run (owner decision 12.12.2026): worst case about $6.40 on Sonnet 5.5.
    max_searches_per_run: int = Field(default=40, ge=1, le=200)
    max_fetches_per_run: int = Field(default=20, ge=1, le=100)  # page reads (T-06, T-24)
    # Priority rules (T-12): path to a JSON rules file; empty = the rules shipped with bizintel.
    scoring_rules: str | None = None
    max_input_tokens_per_run: int = Field(default=2_000_000, ge=10_000)
    max_output_tokens_per_run: int = Field(default=200_000, ge=1_000)

    @field_validator("model")
    @classmethod
    def _claude_model(cls, v: str) -> str:
        if not v.startswith("claude-"):
            raise ValueError(f"expected a Claude model id such as {DEFAULT_MODEL!r}, got {v!r}")
        return v

    @field_validator("watchlist")
    @classmethod
    def _unique_companies(cls, v: list[WatchlistEntry]) -> list[WatchlistEntry]:
        seen: set[str] = set()
        for entry in v:
            key = entry.company.casefold()
            if key in seen:
                raise ValueError(f"company {entry.company!r} is on the watchlist twice")
            seen.add(key)
        return v

    @property
    def radius_km(self) -> int:
        return self.region.radius_km

    def find_watch(self, name: str) -> WatchlistEntry | None:
        """Watchlist entry whose company, subsidiary or alias matches `name` (case-insensitive)."""
        needle = name.strip().casefold()
        for entry in self.watchlist:
            if any(n.casefold() == needle for n in entry.names()):
                return entry
        return None


def config_path(path: str | os.PathLike[str] | None = None) -> Path:
    if path is not None:
        return Path(path)
    return Path(os.environ.get(CONFIG_ENV_VAR, CONFIG_FILENAME))


def _format_validation_error(path: Path, err: ValidationError) -> str:
    lines = [f"{path} is invalid:"]
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"]) or "(top level)"
        msg = e["msg"].removeprefix("Value error, ")
        lines.append(f"  - {loc}: {msg}")
    return "\n".join(lines)


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Load the config. A missing file is created with defaults."""
    p = config_path(path)
    if not p.exists():
        cfg = Config()
        save_config(cfg, p)
        return cfg
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"cannot read {p}: {e.strerror}") from e
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"{p} is not valid JSON: {e.msg} at line {e.lineno}, column {e.colno}"
        ) from e
    if not isinstance(data, dict):
        raise ConfigError(f"{p} must contain a JSON object, not {type(data).__name__}")
    try:
        return Config.model_validate(data)
    except ValidationError as e:
        raise ConfigError(_format_validation_error(p, e)) from e


def save_config(cfg: Config, path: str | os.PathLike[str] | None = None) -> Path:
    """Write the config atomically (temp file + rename), so a crash never leaves half a file."""
    p = config_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(cfg.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return p
