"""Evidence store (`evidence.jsonl`), started in T-05a and completed in T-07.

One JSON line per piece of evidence: what a source says (a quoted excerpt, not a summary), where
it is, and its dates. Later steps cite evidence ids; the source register is built from them.
A URL is stored only once.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bizintel.models import PartialDate, SourceType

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
    origin: Literal["portal", "web"] = "web"
    kind: Literal["news", "commercial_register", "share", "page"] = "page"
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


def normalize_url(url: str) -> str:
    """Key for de-duplication: no trailing slash, no `#` fragment (except `#!/` app routes)."""
    u = url.strip()
    if "#" in u and "#!/" not in u:
        u = u.split("#", 1)[0]
    return u.rstrip("/")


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
