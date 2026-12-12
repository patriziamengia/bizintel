# BizIntel Background Check

A small local web app with one entry field. Type a request such as
`do a background check for the job portal ad for Roche S&OP position`. The app finds the company,
role, function focus and region, researches the company on the web and writes a
**Business Intelligence Briefing** (PDF + HTML). Every statement in it has a numbered, dated source.

Status: early development. The build follows the tickets in [`BACKLOG.md`](BACKLOG.md);
the design is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Setup

1. Install [uv](https://docs.astral.sh/uv/): `curl -LsSf https://astral.sh/uv/install.sh | sh`
2. Clone this repo and `cd` into it.
3. Install Python 3.12 and the dependencies: `uv sync`
4. For PDF output (from T-17), install the WeasyPrint system libraries (Pango). On macOS: `brew install pango`. On Debian/Ubuntu: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0`.
5. Copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY`.
6. Optional: install the git hooks with `uv run pre-commit install`.
7. Check that it works: `uv run pytest` and `uv run bizintel --help`.

## Usage (planned, see T-19 and T-21)

```bash
uv run bizintel run "do a background check for the job portal ad for Roche S&OP position"
uv run bizintel add Lonza
uv run bizintel list-runs
uv run bizintel serve        # web UI on http://localhost:8000
```

## Development

```bash
uv run pytest                # tests
uv run ruff check .          # lint
uv run ruff format .         # format
```

Secrets live only in `.env`, which is git-ignored. Run outputs go to `runs/`, which is also ignored.
