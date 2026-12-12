# BizIntel Background Check

A Claude Code skill for researching the company behind a job ad. Type, for example:

```
/bizintel do a background check for the job portal ad for Roche S&OP position
```

Claude Code works out the company, role, function focus and region, researches the company on the
web and hands its findings to the `bizintel` Python toolbox. The toolbox checks every claim against
its sources and builds a **Business Intelligence Briefing** (PDF + HTML). Every statement in it has
a numbered, dated source. No API key is needed: the research runs on your Claude plan.

Status: early development. The build follows the tickets in [`BACKLOG.md`](BACKLOG.md); the design
is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Today `/bizintel` does step 1 only:
understanding the request and asking if the company is unclear.

## Setup

1. Install [Claude Code](https://code.claude.com) and sign in with your Claude account.
2. Install [uv](https://docs.astral.sh/uv/): `curl -LsSf https://astral.sh/uv/install.sh | sh`
3. Clone this repo and `cd` into it.
4. Install Python 3.12 and the dependencies: `uv sync`
5. For PDF output (from T-17), install the WeasyPrint system libraries (Pango). On macOS: `brew install pango`. On Debian/Ubuntu: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0`.
6. For job portal ads and email delivery, connect the portal connector and Gmail connectors to your Claude account.
7. Check that it works: `uv run pytest` and `uv run bizintel --help`.

## Usage

Start Claude Code in the repo folder (or open a Claude app session with this repo) and type:

```
/bizintel <your request>
```

You can paste a job ad text into the same message. Run folders are written to `runs/`.

## Development

```bash
uv run pytest                # tests
uv run ruff check .          # lint
uv run ruff format .         # format
```

`.claude/settings.json` lists the toolbox commands and connector tools Claude Code may use; every
portal connector tool that changes data is blocked. Run outputs in `runs/` are git-ignored.
