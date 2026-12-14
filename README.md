# BizIntel Background Check

A Claude Code skill for researching the company behind a job ad. Type, for example:

```
/bizintel background check on Roche, S&OP role in Basel
/bizintel https://careers.example.com/job/12345
```

Claude Code works out the company, role, function focus and region, researches the company on the
web and hands its findings to the `bizintel` Python toolbox. The toolbox checks every claim against
its sources and builds a **Business Intelligence Briefing** (PDF + HTML). Every statement in it has
a numbered, dated source. No API key is needed: the research runs on your Claude plan.

Status: early development. The build follows the tickets in [`BACKLOG.md`](BACKLOG.md); the design
is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Today `/bizintel` runs from the
request to the rendered briefing (PDF + HTML in the run folder); email delivery (T-25) is still
to come.

## Setup

1. Install [Claude Code](https://code.claude.com) and sign in with your Claude account.
2. Install [uv](https://docs.astral.sh/uv/): `curl -LsSf https://astral.sh/uv/install.sh | sh`
3. Clone this repo and `cd` into it.
4. Install Python 3.12 and the dependencies: `uv sync`
5. For PDF output (from T-17), install the WeasyPrint system libraries (Pango). On macOS: `brew install pango`. On Debian/Ubuntu: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0`.
6. For email delivery (T-25), connect the Gmail connector to your Claude account.
7. Check that it works: `uv run pytest` and `uv run bizintel --help`.

## Usage

Start Claude Code in the repo folder (or open a Claude app session with this repo) and type:

```
/bizintel <your request>
```

Give a company name (with role and place if you like) or a link to the job ad. You can also paste a job ad text into the same message. Run folders are written to `runs/`.

Each run ends with the briefing as PDF and HTML in its run folder. `uv run bizintel list-runs`
lists past runs and writes `runs/index.html`, an overview with links to every report.
`uv run bizintel status <run>` shows which steps of a run are done.
A later run for the same company reports only signals that no earlier briefing reported
(`seen_signals.db`, next to your config). `uv run bizintel add '<Company>'` puts a company on
the watchlist.

## Development

```bash
uv run pytest                # tests
uv run ruff check .          # lint
uv run ruff format .         # format
```

The tests run offline. `tests/test_golden.py` runs the whole toolbox on the sample briefing's
own material (`tests/fixtures/golden/`) and fails on any network access. GitHub Actions
(`.github/workflows/ci.yml`) runs lint and all tests on every push to `main`.

`.claude/settings.json` lets Claude Code run the toolbox commands without asking. Run outputs in `runs/` are git-ignored.
