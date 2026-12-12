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

## LLM layer and request parser (T-04)

- *(API parts removed in T-04b; the rules below stay and move to `bizintel check intent`.)*
- `src/bizintel/llm.py`: the `LLMClient` interface, `AnthropicLLM` (real) and `FakeLLM` (tests).
  `structured()` sends a JSON schema through `output_config.format` and returns the parsed object
  plus token usage. Refusals, cut-off answers and invalid JSON raise `LLMError`.
- `src/bizintel/request_parser.py`: one low-effort call turns the request (and up to 6,000
  characters of a pasted ad, marked as data) into an `Intent`. An invalid answer is retried once.
- Decided in code, not by the model: the job-ad source (job portal mention > pasted text > URL >
  none), the URL (copied exactly from the request), and whether to ask. If the company is unknown
  and no ad can name it, the parser returns a `clarification_question` (fallback text in DE/EN/FR)
  and the run waits for an answer. An empty request asks without calling the model.
- The parser returns only what the request says; config defaults (region, focus) are applied later.
- Live tests: `uv run pytest -m live` (needs `ANTHROPIC_API_KEY`, costs a few cents).

## job portal / portal connector MCP (T-05a)

- Client: official `mcp` Python SDK, Streamable HTTP. Read-only allow-list:
  `list_opportunities`, `get_opportunity`, `get_company_signals`, `list_watches`. Everything else is
  blocked in code.
- **To verify in T-05a:** the backlog names `https://portal.example.com/mcp`, but the environment this
  skeleton was built in only reaches `job.portal.me`. The URL is a config value (`PORTAL_MCP_URL`);
  T-05a confirms the correct host and the auth method (OAuth vs. static token) and records it here.

## Open items

- Reference PDF is in `docs/reference/` (used by T-17 and T-22).
- Answered 12.12.2026: no branding; English reports; default region Basel.
- Answered 12.12.2026: delivery is automatic email to the owner (new ticket T-25). The recipient
  address is kept in the local config only, not in the repo.
- Superseded 12.12.2026 (no API): limits become 40 searches and 20 fetches per run (T-24). Earlier answer: model `claude-sonnet-5-5` by default; hard limits per run of 2,000,000 input
  tokens, 200,000 output tokens and 40 searches (config values, enforced in T-24).
