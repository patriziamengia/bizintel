# BizIntel Background Check — Build Backlog for Claude Code

> **How to use:** Save this file in an empty repo as `BACKLOG.md`. Start Claude Code with:
> `Read BACKLOG.md. Work the tickets in order, one at a time. After each ticket: run its tests, tick its acceptance criteria, commit with the ticket ID, then stop and summarise.`
>
> The reference output is the sample briefing *"BizIntel_Pharma_Roche_IT_Finance_Zuerich_2026-12-06.pdf"*. Put a copy in `docs/reference/` so Claude Code can compare layout and tone against it.

---

## 1. Product summary

A small local web app with **one entry field**. The user types a free-text request, for example:

- `do a background check for the job portal ad for Roche S&OP position`
- `Lonza, Head S&OP Integrated Biologics, Basel` + a pasted job ad
- `https://careers.example.com/job/12345`

The app works out the company, the role, the function focus and the target region. It then researches the company on the web and produces a **Business Intelligence Briefing** (PDF + HTML) in the same structure as the reference sample.

**Non-negotiable rule: every statement in the report has at least one numbered source reference `[n]`, and every source has a date.** A source either has a publication date (`22.10.2026`, `05.2026`, `2026`) or a retrieval date (`abgerufen 06.12.2026`). If a statement has no source, it does not go in the report.

## 2. Report specification (derived from the reference PDF)

| # | Section | Content |
|---|---------|---------|
| 1 | **Cover** | Title "Business Intelligence Briefing", sector + company, function focus, target region + radius, report date, watchlist (company + subsidiaries), run type ("Erster Lauf: alle Signale der letzten zwölf Monate gelten als neu" or "Folgelauf: nur neue Signale seit TT.MM.JJJJ"), issuer/footer line (configurable) |
| 2 | **Executive Summary** | Counters: HOCH (0–90 days), MITTEL (90–180 days), TIEF (information), total signals. "Key insight for the target region" paragraph. "Top 5 Job Opportunity Leads". "Industry Mood" paragraph. **Every block ends with a `Quelle:` line** |
| 3 | **Signals in detail** | Grouped into four categories: *Funding, M&A, Finanzen* · *Leadership und Hiring* · *Produkte und Expansion* · *Regulatorik und Markt*. Each signal: priority badge, headline, 1–3 fact sentences with dates and figures, a **"Job Implikation"** paragraph (roles, locations, time window), `Quelle:` line |
| 4 | **Branchentrends** | 3–5 cross-signal themes (e.g. patterns, location logic, regulation/trade, talent flow/labour market), each with `Quelle:` line |
| 5 | **Job Opportunity Prioritäten** | Table: Priorität · Firma · Signal · Wahrscheinliche Rollen · Fenster · Aktion. Can include "Plan B" companies inside the radius, marked as not on the watchlist |
| 6 | **Methodik und Quellen** | Scan date, number of searches/page fetches, source hierarchy, what could not be retrieved (e.g. "Kununu konnte technisch nicht abgerufen werden"), note that distances are approximate |
| 7 | **Quellenverzeichnis** | Numbered list: `[n] Publisher (type): Title (date). URL` |

Priority rules (from the sample):
- **HOCH**: likely hiring effect within 0–90 days, directly relevant to the function focus.
- **MITTEL**: effect within 90–180 days, or relevant but outside the target region.
- **TIEF**: context/information, no direct hiring effect.

Running header on every page: `ISA · Business Intelligence Briefing · <Company> · <Focus> · <Region> +<radius> km · Seite n`. The issuer name is a config value, not hard-coded.

## 3. Architecture decisions (Claude Code: confirm or propose alternatives in T-01)

- **Language:** Python 3.12, `uv` for dependencies.
- **UI:** FastAPI + one HTML page (HTMX or plain JS) with an entry field, an optional paste box for the job ad text, a progress view and a download link. No login; runs on `localhost`.
- **Research engine:** Anthropic Messages API with the server-side **web search** and **web fetch** tools (check docs.claude.com for the current tool versions and citation format). Model configurable; default to the current Sonnet model for cost and the current Opus model as an option.
- **Pipeline (each step a separate module with its own tests):**
  `parse request → resolve job ad → build research plan → collect evidence → extract signals (structured JSON) → verify citations → score & prioritise → compose report → render HTML/PDF`
- **Data model first:** every fact is stored as a `Claim` tied to one or more `Source` records. The report is rendered only from verified claims. The model never writes free text straight into the PDF.
- **Rendering:** Jinja2 HTML template → PDF via WeasyPrint.
- **State:** `bizintel_config.json` (watchlist, region, radius, function focus, language, issuer) and a `seen_signals` store (SQLite or JSON) so follow-up runs report only new signals, as described in the sample's Methodik section.
- **Report language:** German by default (matches the sample), English as an option.
- **Secrets:** `ANTHROPIC_API_KEY` from `.env`, never committed.

---

## 4. Tickets

### Milestone A — Foundation

#### T-01 · Project skeleton and architecture note
Set up the repo: `uv` project, `src/bizintel/`, `tests/`, `docs/reference/`, `.env.example`, `README.md`, ruff + pytest, pre-commit. Write `docs/ARCHITECTURE.md` confirming or adjusting Section 3.
**Acceptance:**
- [x] `uv run pytest` passes with a placeholder test
- [x] `uv run bizintel --help` prints usage
- [x] README explains setup in under 10 steps (7)

#### T-02 · Core data model
Pydantic models:
- `Source(id, publisher, source_type [press_release|ad_hoc|trade_media|business_media|job_portal|company_page|review_site|other], title, url, published_date (date|month|year|None), retrieved_at (date), language)`
- `Claim(id, text, source_ids[≥1], as_of_date, confidence)`
- `Signal(id, category [funding_ma_finance|leadership_hiring|products_expansion|regulatory_market], priority [HOCH|MITTEL|TIEF], headline, facts: list[Claim], job_implication: Claim, window_days (min,max), locations[], company)`
- `Trend`, `Opportunity` (table row), `Briefing` (all sections + metadata)
**Acceptance:**
- [x] Validation fails when a `Claim` has no source (unit tests)
- [x] Validation fails when a `Source` has neither `published_date` nor `retrieved_at` (unit tests)

#### T-03 · Configuration and watchlist
Load/save `bizintel_config.json`: watchlist (company + subsidiaries/aliases), target region (place name + lat/lon), radius km (default 10), function focus (list), language, issuer name/footer, model name, max searches per run.
**Acceptance:**
- [x] Missing config → sensible defaults are written
- [x] Invalid config → clear error message (names the file and each bad field)
- [x] Tests for round-trip

### Milestone B — Understanding the request

#### T-04 · Request parser (free text → structured intent)
Parse the entry-field text with one LLM call returning JSON: `company`, `role_title`, `function_focus` (e.g. "S&OP" → Supply Chain Planning / Operations; "IT Finance" → IT + Finance), `region`, `job_ad_source` (job portal | URL | pasted | none), `ad_reference`.
**Acceptance:**
- [x] Tests with at least 8 example inputs (10), including `do a background check for the job portal ad for Roche S&OP position`, a bare URL, a German-language request and a request with no role. Offline with canned answers; the same examples run live with `uv run pytest -m live` when an API key is set (not yet run).
- [x] Ambiguous fields come back as `null` plus a `clarification_question`
- [ ] The UI shows that question instead of guessing (UI is built in T-19; checked there)

#### T-05 · Job ad resolver (pluggable)
Interface `JobAdProvider.resolve(intent) -> JobAd(title, company, location, text, url, posted_date, retrieved_at)` with three implementations:
1. **PastedTextProvider** — text from the paste box.
2. **UrlProvider** — fetch and extract the ad from a URL (readability-style extraction).
3. **PortalProvider** — reads from the job portal / portal connector **MCP server** (see T-05a). Resolves requests like "the job portal ad for Roche S&OP" by searching the user's saved postings.
**Acceptance:** The job ad becomes source `[0]` in the source register, with its retrieval date. Location from the ad overrides the config region unless the user says otherwise.

#### T-05a · job portal MCP client (read-only)
Connect to the portal connector MCP server with the official `mcp` Python SDK (Streamable HTTP client). Endpoint: **`https://portal.example.com/mcp`** (stored as `PORTAL_MCP_URL` in `.env`, with this as the default). Find out the auth method on first connect:
- Send an MCP `initialize` request. If it returns `401` with a `WWW-Authenticate` header, or `https://portal.example.com/.well-known/oauth-protected-resource` exists, use the MCP SDK's **OAuth client flow**: open the browser for sign-in once, then keep the tokens in a local token store (OS keychain via `keyring`, never in the repo).
- If the server takes a static token instead, read it from `PORTAL_MCP_TOKEN` and send it as `Authorization: Bearer …`.
- Document which method applies in `docs/ARCHITECTURE.md`. **Allow-list only these read tools:** `list_opportunities`, `get_opportunity`, `get_company_signals`, `list_watches`. Every other tool (all `save_*`, `edit_*`, `update_*`, `delete_*`, `set_*`, `add_*`) is blocked in code.
Resolve the request like this:
1. `list_opportunities(query=<company>)` → candidate postings (id, title, company, status, location, link).
2. Match `role_title` against the titles (e.g. "S&OP" → "Head of S&OP Business Operations"). If there are several plausible matches, show them in the UI and let the user pick; never guess.
3. `get_opportunity(id)` → use these fields:
   - `postingText`, `url`, `source`, `postingCapturedAt` → the job ad, source `[0]` (dated with `postingCapturedAt`), plus the original ad URL.
   - `postingOffline`, `postingCheckedAt` → warn on the cover if the ad is offline.
   - `location`, `locLat`, `locLon` → target region for T-13 (no geocoding needed).
   - `commuteMinutes`, `commuteSummary` → optional line in the region insight.
   - `firma.name`, `firma.aliases`, `firma.website`, `companyId` → watchlist entry and search aliases for T-06.
   - `aktuellesZurFirma[]` (title, date, publisher, excerpt, URL, `wichtig` flag) → **pre-dated evidence** for T-07, already in the required source format.
   - `aktie` → one line for the finance section. Its source (`ROP.SW`, as of the run date) goes in the register.
4. `get_company_signals(companyId, max=30, refresh=true)` → more news **plus Swiss commercial register (SHAB) entries** as extra dated evidence.
**Acceptance:** Integration test against a recorded MCP response (fixture of the Roche S&OP posting); a test proves that write tools are rejected; if the MCP server is unreachable, the app falls back to paste/URL with a clear message.

### Milestone C — Research engine

#### T-06 · Research plan builder
From intent + job ad + config, build a list of search tasks across the four signal categories plus an industry scan and a regional scan (sample: about 30 searches + 3 page fetches). Include company subsidiaries, the 12-month window (or "since last run"), local-language queries (DE/EN/FR as relevant) and function-specific queries (e.g. S&OP: supply chain transformation, ERP/IBP rollouts, plant investments, network changes).
**Acceptance:** The plan is a JSON file saved in the run folder; it stays within `max searches per run`; tests check that all four categories plus the industry and region scans are covered.

#### T-07 · Evidence collector
Run the plan through the Anthropic API with web search + web fetch. Store every result as raw evidence: URL, title, publisher, snippet/excerpt, the page's publication date if it can be found, retrieval timestamp. Cache by URL so re-runs don't refetch. Seed the evidence store with the job portal items from T-05a (`aktuellesZurFirma`, SHAB entries) before searching, and skip web searches that would only find the same articles again. Respect rate limits; retry with backoff.
**Acceptance:** A run folder `runs/<date>_<company>/evidence.jsonl` is produced; failures (e.g. blocked sites like Kununu) are logged as `unreachable` and later shown in the Methodik section.

#### T-08 · Source date extraction
Determine `published_date` for each source in this order: structured metadata (`article:published_time`, JSON-LD `datePublished`) → date in URL → date in text near the headline → API citation metadata. Keep the precision (day / month / year). Always set `retrieved_at`.
**Acceptance:** Tests with fixture HTML for each method; a source with no publication date is rendered as `abgerufen TT.MM.JJJJ`.

#### T-09 · Signal extraction (structured)
LLM step that turns evidence into `Signal` objects using a strict JSON schema. The prompt requires: every fact sentence cites evidence IDs; figures and dates are copied exactly; job implications are tied to the user's function focus and region; signals older than the window are dropped.
**Acceptance:** Output validates against the Pydantic schema; any claim without evidence IDs is rejected and retried once, then dropped and logged.

#### T-10 · Citation verifier (quality gate)
For every claim, check that the cited source text actually supports it: numbers, dates, names and amounts must appear in (or be directly derivable from) the cited excerpt. Use deterministic checks first (numbers/dates/names), then one LLM check for the rest. Claims that fail are removed or rewritten to what the source says.
**Acceptance:** A test fixture with a deliberately wrong figure gets caught; the run log lists every removed claim and the reason. **No unverified claim reaches the report.**

#### T-11 · Source quality ranking and deduplication
Apply the sample's source hierarchy: company press releases / ad hoc notices > trade media and business media > job portals and aggregators > review sites (flag as "Einzelstimme"). Merge duplicate stories (same event, several outlets) into one signal with the best sources first.
**Acceptance:** Duplicate events collapse into one signal in tests; review-site-only claims are labelled as single voices.

### Milestone D — Analysis

#### T-12 · Priority scoring and time windows
Score each signal HOCH / MITTEL / TIEF using: relevance to the function focus, location vs. target region + radius, expected hiring window, and recency. Store the reasons for the score.
**Acceptance:** Scoring rules are in a config file (not buried in prompts); tests reproduce the sample's split (e.g. ASPIRE rollout = HOCH, US-only leadership change = TIEF).

#### T-13 · Region and radius logic
Geocode company sites and the target region; compute approximate distances. Produce the "Key insight for the target region" (e.g. "only one site within 10 km; relevant roles are in Basel/Rotkreuz; location-agnostic roles are a realistic path"). Optionally find **Plan B** companies in the same sector within the radius that post roles in the function focus.
**Acceptance:** Distances are marked as approximate in the report; Plan B companies are flagged as not on the watchlist, with a hint on how to add them.

#### T-14 · Executive summary, industry mood and trends
Generate the Executive Summary (counters, key insight, Top 5 leads, Industry Mood) and the Branchentrends section **only from verified claims**, each paragraph ending with its `Quelle:` line.
**Acceptance:** Every sentence maps to at least one claim ID (check by test); the Top 5 leads are the five highest-scored opportunities.

#### T-15 · Opportunity priority table
Build the table rows (Priorität, Firma, Signal, Wahrscheinliche Rollen, Fenster, Aktion). Actions must be concrete (e.g. "filter careers site for 'ASPIRE' and 'location agnostic', apply this week").
**Acceptance:** Every row links back to at least one signal and its sources; the table has a `Quelle:` line.

### Milestone E — Output

#### T-16 · Source register and citation numbering
Number sources in order of first appearance (`[1]`, `[2]`, …). Format: `[n] Publisher (Type): Title (date). URL`. Use `abgerufen TT.MM.JJJJ` when there is no publication date. Inline `Quelle:` lines show `[n] Publisher, date`.
**Acceptance:** No unused sources in the register; no citation without a register entry (test).

#### T-17 · HTML/PDF renderer matching the reference
Jinja2 templates + WeasyPrint. Cover page, running header with page numbers, priority badges (HOCH/MITTEL/TIEF colour-coded), counters on the summary page, signal cards, priority table, Methodik, source register, back-cover issuer block. Swiss German conventions (`ss` not `ß`, dates `TT.MM.JJJJ`, thousands separator `'`).
**Acceptance:** Render a fixture briefing built from the reference PDF's content and compare it with the sample page by page (visual check documented with screenshots in `docs/`). File name: `BizIntel_<Sector>_<Company>_<Focus>_<Region>_<YYYY-MM-DD>.pdf`.

#### T-18 · Methodik section and run metadata
Auto-fill: scan date, number of searches and fetches, source hierarchy, unreachable sources, run type (first run / follow-up), approximate distances note, model used.
**Acceptance:** Values come from the run log, not from the model's text.

### Milestone F — App and follow-up runs

#### T-19 · Web UI
Single page: entry field, optional paste box, "Run" button, live progress (step names + counts), clarification question when T-04 asks for one, result page with HTML preview and PDF download, list of past runs.
**Acceptance:** End-to-end run from the browser on `localhost`; long runs don't time out (background task + polling or SSE).

#### T-20 · Follow-up runs and seen signals
Store reported signal/source fingerprints in `seen_signals`. A follow-up run for the same company reports only new signals and says so on the cover. Command `bizintel add <Company>` (and a UI button) adds a company to the watchlist, as suggested in the sample.
**Acceptance:** Running twice on the same fixture evidence produces 0 new signals on the second run.

#### T-21 · CLI
`bizintel run "<request>" [--paste file.txt] [--url ...] [--radius 10] [--lang de|en]`, `bizintel add <Company>`, `bizintel list-runs`.
**Acceptance:** CLI and UI share the same pipeline code.

### Milestone G — Quality

#### T-22 · Golden test against the reference briefing
Build a fixture evidence set from the 32 sources listed in the reference PDF and run the pipeline offline (mock the API). Check: four categories present, priority counts plausible, every claim cited, every source dated, register complete.
**Acceptance:** Runs in CI without network or API key.

#### T-23 · Live smoke test
One real run for `do a background check for the Lonza Head S&OP and Operational Excellence ad, Basel` (paste ad text). Review the output by hand against the checklist in Section 5.
**Acceptance:** Checklist passed; issues logged as new tickets.

#### T-24 · Cost and run limits
Track tokens and searches per run; show the estimated cost in the UI and the run log; hard stop at a configurable budget.
**Acceptance:** A run that hits the limit stops cleanly and still renders a partial report, marked as partial in Methodik.

---

### Milestone H — Delivery

#### T-25 · Automatic email delivery
After a run finishes, email the PDF (attached) and a short summary (company, focus, region, HOCH/MITTEL/TIEF counts, partial yes/no) to the recipient in config (`delivery.email_to`). Sending method decided in this ticket (e.g. Gmail SMTP with an app password in `.env`). A failed send never loses the report: it stays in `runs/`, the failure is logged and shown in the UI, and the user can resend.
**Acceptance:** Test with a fake mail server: one email per finished run, with the PDF attached; no address or password in the repo; a send failure is reported and the report is still saved.

---

## 5. Definition of done for every report

- [ ] Every sentence in Summary, Signals, Trends and the table ends in or belongs to a block with a `Quelle:` line.
- [ ] Every source in the register has a publication date or an `abgerufen` date, plus a URL.
- [ ] The report date and run type are on the cover.
- [ ] No signal older than the time window (12 months on a first run).
- [ ] Figures and dates match the cited sources (verifier log is clean).
- [ ] Single-voice sources (reviews, forums) are labelled as such.
- [ ] Sources that could not be reached are named in Methodik.

## 6. Open questions (answer before or during T-05)

1. **job portal access (resolved: MCP server at `https://portal.example.com/mcp`).** T-05a determines on first connect whether sign-in is OAuth or a token. Later option, not in scope now: save the finished briefing back to the posting as a link or note, which would need a write tool and your OK each time.
2. **Issuer branding (resolved: no branding).** Issuer name and footer stay optional config values, empty by default.
3. **Default language (resolved: English).** German stays available per run (`--lang de`) or in config. Default region: Basel.
4. **Delivery (resolved: automatic email).** Every finished report is also emailed to the owner. The recipient address lives in the local, git-ignored config, never in the repo. See T-25.
5. **Model and budget (resolved).** Default `claude-sonnet-5-5`, Opus 5.5 optional per run. Hard limits per run: 2,000,000 input tokens, 200,000 output tokens, 40 web searches (worst case about $6.40 on Sonnet). Revisit after the first real run (T-23).
