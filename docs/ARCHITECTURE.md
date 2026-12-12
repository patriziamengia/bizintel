# Architecture

This note confirms or adjusts BACKLOG.md Section 3 (T-01). It will be updated as tickets land.

**12.12.2026: switched to Claude Code instead of the Anthropic API (owner decision).** Rows and
sections below are marked where this changed them. Code still using the API is removed in T-04b.

## Decisions

| Area | Backlog proposal | Decision |
|---|---|---|
| Language | Python 3.12, `uv` | **Confirmed.** `requires-python = ">=3.12,<3.13"`, src layout, hatchling build. |
| Lint/test | ruff + pytest + pre-commit | **Confirmed.** |
| UI | FastAPI + one HTML page | **Replaced 12.12.:** the Claude Code skill `/bizintel` is the entry point (Claude Code or the Claude app). No web server. |
| Research engine | Anthropic Messages API with server-side web search and web fetch | **Replaced 12.12.:** Claude Code itself, with its built-in web search and fetch, on the owner's Claude plan. No API key, no per-token cost. |
| Models | Sonnet by default, Opus as option | **Replaced 12.12.:** whatever model the owner's Claude Code session uses. The report's Methodik says "researched with Claude Code". |
| Structured LLM output | "one LLM call returning JSON" | **Replaced 12.12.:** the skill writes JSON files into the run folder (`intent.json`, `job_ad.json`, `evidence.jsonl`, `signals.json`, `verdicts.json`, `narrative.json`). `bizintel check <step>` validates each against the Pydantic models and applies the rules in code; invalid files are fixed and re-submitted by the skill, never passed on. |
| Citations | API citation metadata | Evidence records hold quoted excerpts from the pages Claude Code read. The deterministic verifier checks numbers, dates and names against those excerpts; the skill does the reading check for the rest (T-10). |
| Pipeline | 9 steps, one module each | **Confirmed**, with a hand-over file per step: `request_parser → job_ad → research_plan → evidence → signals → verify → scoring → compose → render → mail`. Steps that need reading and judgement run in the skill; the rest run in Python. |
| Data model | `Claim` tied to `Source`; render only verified claims | **Confirmed** (T-02). The model never writes prose that goes straight into the report; composed text is assembled from claim IDs. |
| Rendering | Jinja2 → WeasyPrint | **Confirmed.** WeasyPrint needs Pango installed on the system (README step 4). |
| State | `bizintel_config.json` + `seen_signals` (SQLite or JSON) | **Confirmed, SQLite** (`seen_signals.db`, stdlib `sqlite3`) for the seen-signal store; the config stays JSON. Both are git-ignored. |
| Report language | German default, English option | **Changed (owner decision 12.12.2026): English by default**, German as an option per run or in config. Research queries still run in DE/EN/FR as relevant (T-06). Swiss conventions in both languages: dates `DD.MM.YYYY`, `'` as thousands separator; German text uses `ss`, not `ß`. |
| Issuer branding | "ISA / GAT" in the sample | **No branding** (owner decision 12.12.2026). Issuer name and footer stay optional config values; empty by default, and the header/cover then omit them. |
| Secrets | `ANTHROPIC_API_KEY` in `.env` | **Changed 12.12.:** no secrets needed. portal connector and Gmail come through the owner's Claude connectors. The recipient email address is kept only in the git-ignored config. |
| Run output | — | `runs/<YYYY-MM-DD>_<company>/` holds the hand-over files above, `plan.json`, `run_log.jsonl`, the HTML and the PDF. |

## Data model (T-02)

`src/bizintel/models.py`. Notes on choices beyond the backlog text:

- `Source.retrieved_at` is optional in the model, so that the rule "publication date **or**
  retrieval date" is the only date check. The evidence collector always sets it (T-07/T-08).
- `PartialDate` keeps the precision of a publication date (day / month / year) and formats it the
  Swiss way: `22.10.2026`, `05.2026`, `2026`. Undated sources render as `abgerufen TT.MM.JJJJ`.
- Source ids are internal strings (`S1`, …). The printed numbers `[n]` are assigned at render time
  in order of first appearance (T-16).
- `Briefing` checks that every claim cites a source in its list and every opportunity links to a
  signal in it. So a briefing with a dangling citation can't even be built.
- Summary paragraphs and trends are lists of `Claim`s, not free text, so every sentence has sources.
- A signal has 1–3 fact claims plus one job-implication claim; `priority_reasons` stores why it got
  its score (T-12).
- `RunMeta` holds the Methodik values; a follow-up run must carry the previous run date.
- Unknown fields are rejected everywhere (`extra="forbid"`), so the model can't slip in extra text.

## Configuration (T-03)

`src/bizintel/config.py`. File: `./bizintel_config.json`, or the path in `BIZINTEL_CONFIG`.

- Defaults when the file is missing: empty watchlist, region Basel (47.5596, 7.5886) with
  radius 10 km, no function focus, English, no issuer branding, `claude-sonnet-5-5`,
  40 searches, 2,000,000 input and 200,000 output tokens per run.
- Fields may be left out; missing ones take the default. Unknown fields are an error, which
  catches typos such as `radius` for `region.radius_km`.
- An invalid file is never overwritten. The error lists the file and every bad field.
- Writes are atomic (temp file, then rename), as UTF-8 with umlauts kept readable.
- Watchlist entries have `company`, `subsidiaries` and `aliases`; a company can be on it only once.
  `find_watch()` matches any of those names.
- `version: 1` is stored so later format changes can be migrated.

## Request parsing and the skill (T-04, T-04b)

- `.claude/skills/bizintel/SKILL.md`: the `/bizintel` skill. Step 1 is built: create the run
  folder, write `intent.json`, run `bizintel check intent`, ask the question if one comes back.
- `src/bizintel/runs.py`: run folders. A run starts as `runs/<date>_<HHMMSS>/` (the company is not
  known yet) and is renamed once to `runs/<date>_<Company>/` when `check intent` knows it. Holds
  `request.json`, `pasted.txt` and `run_log.jsonl` (one JSON line per step; Methodik values are
  read from here).
- `src/bizintel/request_parser.py`: `finalize_intent()` validates the skill's `intent.json` and
  applies the rules decided in code: job-ad source (job portal mention > pasted text > URL > none),
  the URL copied exactly from the request, and the clarification question when the company is
  unknown and no ad can name it (fallback text in DE/EN/FR).
- Toolbox exit codes: 0 ok, 1 error or invalid file (each problem printed as `ERROR …`),
  3 a question must be asked (`QUESTION …`). Paths are printed as `RUN <path>`.
- The Anthropic API code from T-04 (`llm.py`, the `anthropic` dependency, live API tests) was
  removed in T-04b.

## Job ad (T-05)

- Skill step 2 gets the ad and writes `job_ad.json`: pasted text (the toolbox always takes the
  text from `pasted.txt`, never a retelling), a URL read with Claude Code's web fetch, or
  `bizintel fetch-ad <run>` as a plain-HTTP fallback (`src/bizintel/job_ad.py`: reads
  schema.org `JobPosting` JSON-LD first, else the visible page text without scripts, menus and
  footers, and writes a draft). job portal comes in T-05a.
- `bizintel check job-ad <run>` validates the file and writes:
  - `sources.json`, the source register, with the ad as source `[0]` (type `job_portal`, its
    posted date if the ad shows one, and always a retrieval date: today for a paste or URL, the
    job portal capture date for job portal). Later steps append to it; a re-check replaces only `[0]`.
  - `target.json`: the region for the report. The region named in the request wins, then the
    location in the ad, then the config region (Basel). Coordinates come from the ad (job portal) or
    the config; otherwise they stay empty for T-13.
- Fills `company` / `role_title` in `intent.json` from the ad when the request didn't name them,
  and renames the run folder then. If the request names another company than the ad, it asks
  (exit 3) instead of choosing.
- A fetched ad under 150 characters counts as not extracted; dates in the future are rejected.

## job portal / portal connector connector (T-05a)

- Changed 12.12.: no MCP client code; the skill uses the connector in the owner's Claude account.
  `.claude/settings.json` allows only `list_opportunities`, `get_opportunity`,
  `get_company_signals`, `list_watches` and denies the other 54 tools of the server (list kept in
  `tests/fixtures/portal_connector_tools.txt`; a test fails if a listed tool has no decision).
- **To check in T-23:** the tool names use the prefix `mcp__portal connector__`, as in this
  cloud session. If the connector shows up under another name on the owner's computer, the
  settings must list that name too. The skill's own instructions also forbid the write tools, as a
  second safeguard.
- The server address and sign-in are handled by the connector, so no URL or token is stored here.
- Flow (skill step 2, built in T-05a): `list_opportunities` → `portal_candidates.json` →
  `bizintel pick-portal` (role words must all appear in the title, other companies filtered out;
  one match is taken, several or none give a numbered question, `--choice N` takes the answer) →
  `get_opportunity` → `portal_opportunity.json` → `get_company_signals(refresh=true)` →
  `portal_signals.json` → `bizintel import-portal`.
- `src/bizintel/portal.py` reads only whitelisted fields. It writes `job_ad.json` (retrieval
  date = `postingCapturedAt` as a Swiss calendar day; no publication date, job portal has none),
  `portal.json` (posting link, company id, aliases, website, offline flag, commute, share line)
  and seed evidence. Notes, contacts, salary, CV and folder fields are never copied (tested).
- `src/bizintel/evidence.py`: `evidence.jsonl`, one dated record per source (`E1`, `E2`, …),
  de-duplicated by URL. job portal news become `business_media`, SHAB entries the new source type
  `commercial_register`, and the share line a `share` record dated with the run date and linked
  to the job portal posting. T-07 adds `bizintel evidence add` on top of this.

## Open items

- Reference PDF is in `docs/reference/` (used by T-17 and T-22).
- Answered 12.12.2026: no branding; English reports; default region Basel.
- Answered 12.12.2026: delivery is automatic email to the owner (new ticket T-25). The recipient
  address is kept in the local config only, not in the repo.
- Superseded 12.12.2026 (no API): limits become 40 searches and 20 fetches per run (T-24). Earlier answer: model `claude-sonnet-5-5` by default; hard limits per run of 2,000,000 input
  tokens, 200,000 output tokens and 40 searches (config values, enforced in T-24).
