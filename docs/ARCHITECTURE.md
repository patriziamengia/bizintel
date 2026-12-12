# Architecture

This note confirms or adjusts BACKLOG.md Section 3 (T-01). It will be updated as tickets land.

## Decisions

| Area | Backlog proposal | Decision |
|---|---|---|
| Language | Python 3.12, `uv` | **Confirmed.** `requires-python = ">=3.12,<3.13"`, src layout, hatchling build. |
| Lint/test | ruff + pytest + pre-commit | **Confirmed.** |
| UI | FastAPI + one HTML page | **Confirmed.** Plain JS plus polling of `/runs/{id}/status`: simpler to test than SSE and enough for runs of a few minutes. Runs execute as background tasks (T-19). |
| Research engine | Anthropic Messages API with server-side web search and web fetch | **Confirmed, with current tool versions:** `web_search_20260318` and `web_fetch_20260318`. These need Claude 4.6 or later. They return errors as result blocks with HTTP 200, not as exceptions, so the collector checks every result block (T-07). Web fetch only fetches URLs that already appear in the conversation, so fetches follow searches or a known URL. |
| Models | Sonnet by default, Opus as option | **Confirmed:** default `claude-sonnet-5-5`, option `claude-opus-5-5`, set in config (T-03). Adaptive thinking (the default); effort set explicitly per step (low for parsing, higher for extraction and verification). A refusal raises `LLMRefusal`; server-side refusal fallbacks are added with the research calls (T-07). |
| Structured LLM output | "one LLM call returning JSON" | **Adjusted:** use structured outputs (`output_config.format` / `client.messages.parse()` with Pydantic models) for the request parser (T-04), signal extraction (T-09) and the LLM verifier check (T-10). Forced `tool_choice` is rejected by current models, and assistant prefill is gone, so neither is used. |
| Citations | API citation metadata | Web search/fetch results carry `cited_text` and URL per citation. We keep our own evidence IDs; API citations are only one input to source dating (T-08) and the verifier (T-10). |
| Pipeline | 9 steps, one module each | **Confirmed:** `request_parser → job_ad → research_plan → evidence → signals → verify → scoring → compose → render`, each a module under `src/bizintel/` with its own tests. LLM calls sit behind a small client interface so tests run with recorded fixtures and no network (T-22). |
| Data model | `Claim` tied to `Source`; render only verified claims | **Confirmed** (T-02). The model never writes prose that goes straight into the report; composed text is assembled from claim IDs. |
| Rendering | Jinja2 → WeasyPrint | **Confirmed.** WeasyPrint needs Pango installed on the system (README step 4). |
| State | `bizintel_config.json` + `seen_signals` (SQLite or JSON) | **Confirmed, SQLite** (`seen_signals.db`, stdlib `sqlite3`) for the seen-signal store; the config stays JSON. Both are git-ignored. |
| Report language | German default, English option | **Changed (owner decision 12.12.2026): English by default**, German as an option per run or in config. Research queries still run in DE/EN/FR as relevant (T-06). Swiss conventions in both languages: dates `DD.MM.YYYY`, `'` as thousands separator; German text uses `ss`, not `ß`. |
| Issuer branding | "ISA / GAT" in the sample | **No branding** (owner decision 12.12.2026). Issuer name and footer stay optional config values; empty by default, and the header/cover then omit them. |
| Secrets | `ANTHROPIC_API_KEY` in `.env` | **Confirmed.** `.env` is git-ignored; `.env.example` is committed. MCP OAuth tokens go to the OS keychain via `keyring` (T-05a). |
| Run output | — | `runs/<YYYY-MM-DD>_<company>/` holds `plan.json`, `evidence.jsonl`, `run_log.jsonl`, the HTML and the PDF. |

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
- Answered 12.12.2026: model `claude-sonnet-5-5` by default; hard limits per run of 2,000,000 input
  tokens, 200,000 output tokens and 40 searches (config values, enforced in T-24).
