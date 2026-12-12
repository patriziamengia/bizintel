"""Evidence store (`evidence.jsonl`), filled by `bizintel evidence add` (T-07).

One JSON line per piece of evidence: what a source says (a quoted excerpt, not a summary), where
it is, and its dates. Later steps cite evidence ids; the source register is built from them.
A URL is stored only once.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bizintel.models import PartialDate, Source, SourceType

EVIDENCE_FILE = "evidence.jsonl"


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(pattern=r"^E\d+$")
    url: str = Field(pattern=r"^https?://\S+$")
    title: str = Field(min_length=1)
    publisher: str = Field(min_length=1)
    source_type: SourceType = SourceType.OTHER
    excerpt: str = Field(min_length=1)
    published_date: PartialDate | None = None
    retrieved_at: date
    language: str | None = None
    task_id: str | None = None
    scope: str | None = None  # plan scope of the task that found it
    published_date_seen: PartialDate | None = None  # as Claude Code passed it (T-08 input)
    date_method: Literal["metadata", "url", "text", "seen"] | None = None
    date_note: str | None = None
    kind: Literal["news", "commercial_register", "page", "review"] = "page"
    important: bool = False

    @field_validator("language")
    @classmethod
    def _lang(cls, v: str | None) -> str | None:
        return v.lower()[:2] if v else None

    @model_validator(mode="after")
    def _not_after_retrieval(self) -> Evidence:
        if self.published_date and self.published_date.earliest() > self.retrieved_at:
            raise ValueError(
                f"published {self.published_date} is after retrieval {self.retrieved_at}"
            )
        return self


def to_source(ev: Evidence, source_id: str) -> Source:
    """The register entry for a piece of evidence (numbered by the renderer, T-17)."""
    return Source(
        id=source_id,
        publisher=ev.publisher,
        source_type=ev.source_type,
        title=ev.title,
        url=ev.url,
        published_date=ev.published_date,
        retrieved_at=ev.retrieved_at,
        language=ev.language or "en",
    )


def save_evidence(run: Path, items: list[Evidence]) -> None:
    """Rewrite the whole store atomically (used by `bizintel dates`)."""
    path = run / EVIDENCE_FILE
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_text(
        "".join(ev.model_dump_json(exclude_none=True) + "\n" for ev in items), encoding="utf-8"
    )
    tmp.replace(path)


def normalize_url(url: str) -> str:
    """Key for de-duplication. The same page under small variations gives the same key:
    http/https, `www.`, a trailing slash, `.htm`/`.html`/`index.html`, tracking parameters
    (`utm_*`, `fbclid`, `gclid`) and a `#` fragment (except `#!/` app routes)."""
    u = url.strip()
    if "#" in u and "#!/" not in u:
        u = u.split("#", 1)[0]
    parts = urlsplit(u)
    host = parts.netloc.lower().removeprefix("www.")
    path = re.sub(r"(/index)?\.html?$", "", parts.path).rstrip("/")
    query = "&".join(
        q
        for q in parts.query.split("&")
        if q and not re.match(r"(utm_[a-z]+|fbclid|gclid|mc_[a-z]+)=", q, re.IGNORECASE)
    )
    key = f"{host}{path}"
    if query:
        key += f"?{query}"
    if parts.fragment.startswith("!/"):
        key += f"#{parts.fragment}"
    return key


def load_evidence(run: Path) -> list[Evidence]:
    p = run / EVIDENCE_FILE
    if not p.exists():
        return []
    return [
        Evidence.model_validate_json(line)
        for line in p.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def add_evidence(run: Path, items: list[dict]) -> tuple[list[Evidence], int]:
    """Append items not stored yet (by URL); returns (added, skipped as duplicates)."""
    existing = load_evidence(run)
    seen = {normalize_url(e.url) for e in existing}
    next_no = max((int(e.id[1:]) for e in existing), default=0) + 1
    added: list[Evidence] = []
    skipped = 0
    for item in items:
        key = normalize_url(item["url"])
        if key in seen:
            skipped += 1
            continue
        ev = Evidence.model_validate({**item, "id": f"E{next_no}"})
        seen.add(key)
        next_no += 1
        added.append(ev)
    if added:
        with (run / EVIDENCE_FILE).open("a", encoding="utf-8") as f:
            for ev in added:
                f.write(ev.model_dump_json(exclude_none=True) + "\n")
    return added, skipped
