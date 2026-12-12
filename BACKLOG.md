# BizIntel Background Check — Build Backlog for Claude Code

> **How to use:** Save this file in an empty repo as `BACKLOG.md`. Start Claude Code with:
> `Read BACKLOG.md. Work the tickets in order, one at a time. After each ticket: run its tests, tick its acceptance criteria, commit with the ticket ID, then stop and summarise.`
>
> The reference output is the sample briefing *"BizIntel_Pharma_Roche_IT_Finance_Zuerich_2026-12-06.pdf"*. Put a copy in `docs/reference/` so Claude Code can compare layout and tone against it.

> **Change 12.12.2026 (owner decision): no Anthropic API.** The research and writing run inside **Claude Code** on the owner's Claude plan, started with `/bizintel <request>`. Python does everything that can be checked by rules: validation, citation checks, scoring, rendering, email. Claude Code hands its work to Python as JSON files in the run folder. Tickets marked *(changed 12.12.)* were rewritten for this.

---

## 1. Product summary

A **Claude Code skill** with one entry point: `/bizintel <request>`, used in Claude Code or the Claude app (also from a phone, in a cloud session with this repo). The user types a free-text request, for example:

- `do a background check for the job portal ad for Roche S&OP position`
- `Lonza, Head S&OP Integrated Biologics, Basel` + a pasted job ad
- `https://careers.example.com/job/12345`

Claude Code works out the company, the role, the function focus and the target region, researches the company on the web with its own web search and fetch tools, and hands the results to the `bizintel` Python toolbox. The toolbox checks every claim against its sources and produces a **Business Intelligence Briefing** (PDF + HTML) in the same structure as the reference sample, then emails it to the owner.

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

## 3. Architecture decisions (changed 12.12.: Claude Code instead of the API)

- **Language:** Python 3.12, `uv` for dependencies.
- **Entry point:** the Claude Code skill `/bizintel` (`.claude/skills/bizintel/SKILL.md` in this repo). It is loaded automatically when Claude Code runs in the repo. No web server, no login.
- **Who does what:**
  - *Claude Code* (the skill): understands the request, reads the job ad (paste, URL, or job portal via the portal connector connector), runs the web searches and fetches, extracts signals, does the semantic citation check, and writes trends and summary claims. All of it goes into JSON files in the run folder.
  - *Python* (`bizintel` CLI toolbox): creates the run folder, validates every JSON hand-over against the Pydantic models, applies rules in code (job-ad source, limits, dates, dedup, priority scoring, distances), runs the deterministic citation checks, numbers the sources, renders HTML/PDF and records what was sent.
- **Hand-over contract:** each step has a JSON file in `runs/<date>_<company>/` (`intent.json`, `job_ad.json`, `plan.json`, `evidence.jsonl`, `signals.json`, `verdicts.json`, `narrative.json`) and a toolbox command that validates it (`bizintel check <step>`). A step that fails validation is fixed and re-submitted by the skill; nothing invalid moves on.
- **Pipeline:** `parse request → resolve job ad → build research plan → collect evidence → extract signals → verify citations → score & prioritise → compose report → render HTML/PDF → email`
- **Data model first:** every fact is stored as a `Claim` tied to one or more `Source` records. The report is rendered only from verified claims. Claude never writes free text straight into the PDF.
- **Rendering:** Jinja2 HTML template → PDF via WeasyPrint.
- **State:** `bizintel_config.json` (watchlist, region, radius, function focus, language, limits, delivery) and a `seen_signals` store (SQLite) so follow-up runs report only new signals.
- **Connectors:** portal connector (job portal, read-only) and Gmail (send only), as connected to the owner's Claude account. Allowed and blocked tools are listed in `.claude/settings.json`.
- **Report language:** English by default, German as an option.
- **Secrets:** none needed in the repo. The email address lives only in the local, git-ignored config.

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
- [x] The UI shows that question instead of guessing → *(changed 12.12.)* the skill asks the question in the chat and waits; checked in T-04b

*(changed 12.12.)* The LLM call in this ticket is replaced in T-04b: Claude Code fills `intent.json` itself, and the rules from T-04 (job-ad source, URL, clarification) are applied by `bizintel check intent`.

#### T-04b · Claude Code hand-over and skill skeleton *(new 12.12.)*
Remove the Anthropic API code (`AnthropicLLM`, the `anthropic` dependency, the live API tests). Add `bizintel new-run "<request>" [--paste file]` (creates the run folder, prints its path) and `bizintel check intent <run>` (validates `intent.json`, applies the T-04 rules, writes the result back, prints the clarification question if there is one). Add `.claude/skills/bizintel/SKILL.md` with step 1 only: read the request, write `intent.json` per the documented schema, run `check intent`, and if a question comes back, ask it in the chat and stop. Add `.claude/settings.json` that allows the `bizintel` commands and blocks every portal connector write tool.
**Acceptance:**
- [x] Tests for `new-run` and `check intent` with the 10 T-04 examples as JSON files (`tests/fixtures/intent/`)
- [x] No `anthropic` import left in the code (test)
- [x] `/bizintel check the pharma job in Basel` asks which company: checked by hand on 12.12.2026 by following SKILL.md step by step in a Claude Code session; `check intent` returned `QUESTION Which company is the pharma job in Basel with?` (exit 3) and logged it. Invoking the skill by its slash command in a fresh session is part of T-23.

#### T-05 · Job ad resolver (pluggable)
Interface `JobAdProvider.resolve(intent) -> JobAd(title, company, location, text, url, posted_date, retrieved_at)` with three implementations:
1. **PastedTextProvider** — text from the paste box.
2. **UrlProvider** — fetch and extract the ad from a URL (readability-style extraction).
3. **PortalProvider** — reads from the job portal / portal connector **MCP server** (see T-05a). Resolves requests like "the job portal ad for Roche S&OP" by searching the user's saved postings.

*(changed 12.12.)* The skill does the reading: pasted text as given, a URL with Claude Code's web fetch (or `bizintel fetch-ad <url>` with plain HTTP when the fetch tool loses the date or structure), job portal via T-05a. It writes `job_ad.json`; `bizintel check job-ad` validates it and turns it into source `[0]`.
**Acceptance:**
- [x] The job ad becomes source `[0]` in the source register (`sources.json`), with its retrieval date
- [x] Location from the ad overrides the config region unless the user says otherwise (the region named in the request wins; written to `target.json`)
- [x] Tests for `check job-ad` with one fixture per source type (`tests/fixtures/job_ad/`: pasted, url, portal), plus `fetch-ad` against a saved careers page

#### T-05a · job portal via the portal connector connector (read-only) *(changed 12.12.)*
No MCP client code: the skill uses the portal connector connector that is already connected to the owner's Claude account. **Allowed read tools:** `list_opportunities`, `get_opportunity`, `get_company_signals`, `list_watches`. Every write tool (all `save_*`, `edit_*`, `update_*`, `delete_*`, `set_*`, `add_*`, `create_*`, `remove_*`, and other tools that change data) is listed under `deny` in `.claude/settings.json`, so Claude Code cannot call them even by mistake.
Resolve the request like this:
1. `list_opportunities(query=<company>)` → candidate postings (id, title, company, status, location, link).
2. Match `role_title` against the titles (e.g. "S&OP" → "Head of S&OP Business Operations"). If there are several plausible matches, list them in the chat and let the user pick; never guess.
3. `get_opportunity(id)` → use these fields:
   - `postingText`, `url`, `source`, `postingCapturedAt` → the job ad, source `[0]` (dated with `postingCapturedAt`), plus the original ad URL.
   - `postingOffline`, `postingCheckedAt` → warn on the cover if the ad is offline.
   - `location`, `locLat`, `locLon` → target region for T-13 (no geocoding needed).
   - `commuteMinutes`, `commuteSummary` → optional line in the region insight.
   - `firma.name`, `firma.aliases`, `firma.website`, `companyId` → watchlist entry and search aliases for T-06.
   - `aktuellesZurFirma[]` (title, date, publisher, excerpt, URL, `wichtig` flag) → **pre-dated evidence** for T-07, already in the required source format.
   - `aktie` → one line for the finance section. Its source (`ROP.SW`, as of the run date) goes in the register.
4. `get_company_signals(companyId, max=30, refresh=true)` → more news **plus Swiss commercial register (SHAB) entries** as extra dated evidence.
The skill saves the raw tool answers in the run folder (`portal_opportunity.json`, `portal_signals.json`); `bizintel import-portal <run>` maps them into `job_ad.json` and seed evidence.
**Acceptance:**
- [x] `import-portal` tested against a recorded answer (`tests/fixtures/portal/`: the Roche S&OP posting, its company signals and the Roche posting list, recorded 12.12.2026 with private fields removed); also tested: posting pick by rule with a numbered question when several match, de-duplicated dated seed evidence, offline warning, and that no private field reaches an output file
- [x] A test checks that `.claude/settings.json` denies every portal connector tool not on the allow list (`tests/test_settings.py`, since T-04b)
- [x] If the connector is not available, the skill says so and asks for a paste or URL instead (SKILL.md step 2; same when no posting is found)

### Milestone C — Research engine

#### T-06 · Research plan builder
From intent + job ad + config, build a list of search tasks across the four signal categories plus an industry scan and a regional scan (sample: about 30 searches + 3 page fetches). Include company subsidiaries, the 12-month window (or "since last run"), local-language queries (DE/EN/FR as relevant) and function-specific queries (e.g. S&OP: supply chain transformation, ERP/IBP rollouts, plant investments, network changes).
**Acceptance:** The plan is a JSON file saved in the run folder; it stays within `max searches per run`; tests check that all four categories plus the industry and region scans are covered.

#### T-07 · Evidence collector
*(changed 12.12.)* The skill works through `plan.json` with Claude Code's web search and web fetch. For every useful result it calls `bizintel evidence add <run>` with URL, title, publisher, excerpt (quoted text, not a summary), publication date if seen, and the plan task id; the toolbox stamps the retrieval time, gives an evidence id, skips URLs already stored, and counts searches and fetches. Seed the evidence store with the job portal items from T-05a (`aktuellesZurFirma`, SHAB entries) before searching, and skip searches that would only find the same articles again. Failures are recorded with `bizintel evidence unreachable <run> <url> <reason>`.
**Acceptance:** A run folder `runs/<date>_<company>/evidence.jsonl` is produced; duplicates by URL are rejected; failures (e.g. blocked sites like Kununu) are logged as `unreachable` and later shown in the Methodik section; `evidence add` refuses new searches once the search limit is reached (T-24).

#### T-08 · Source date extraction
Determine `published_date` for each source in this order: structured metadata (`article:published_time`, JSON-LD `datePublished`, read by `bizintel` with a plain HTTP request, no API) → date in URL → date in text near the headline → the date Claude Code saw on the page. Keep the precision (day / month / year). Always set `retrieved_at`.
**Acceptance:** Tests with fixture HTML for each method; a source with no publication date is rendered as `abgerufen TT.MM.JJJJ`.

#### T-09 · Signal extraction (structured)
*(changed 12.12.)* The skill turns evidence into signals and writes `signals.json`. The skill's instructions require: every fact sentence cites evidence ids; figures and dates are copied exactly; job implications are tied to the user's function focus and region; signals older than the window are dropped. `bizintel check signals` validates the file against the Pydantic schema and the evidence store.
**Acceptance:** `check signals` rejects any claim without evidence ids, with unknown ids, or about an event older than the window, and lists each problem; the skill fixes and re-submits once, then the toolbox drops what is still invalid and logs it. Tests with fixture files.

#### T-10 · Citation verifier (quality gate)
For every claim, check that the cited source text actually supports it: numbers, dates, names and amounts must appear in (or be directly derivable from) the cited excerpt. `bizintel verify <run>` runs the deterministic checks (numbers/dates/names) and lists the claims that still need a reading check; the skill reads those against their excerpts and writes `verdicts.json` (supported / not supported + reason); `bizintel verify --apply` removes what fails. *(changed 12.12.)*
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
Counters and Top 5 leads are computed by the toolbox. Key insight, Industry Mood and Branchentrends are written by the skill as claims in `narrative.json`, **only from verified claims and their sources**, each paragraph ending with its `Quelle:` line; `bizintel check narrative` validates it.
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
Auto-fill: scan date, number of searches and fetches, source hierarchy, unreachable sources, run type (first run / follow-up), approximate distances note, "researched with Claude Code".
**Acceptance:** Values come from the run log kept by the toolbox, not from Claude's text.

### Milestone F — Skill and follow-up runs

#### T-19 · Complete `/bizintel` skill *(changed 12.12., replaces the web UI)*
Finish `.claude/skills/bizintel/SKILL.md` so one command runs the whole pipeline: clarification question in the chat when needed, a short progress line per step (step name + counts), job portal candidate list to pick from, and at the end the paths of the HTML and PDF plus the email status. `bizintel list-runs` shows past runs; `runs/index.html` links them.
**Acceptance:** End-to-end run from Claude Code on the Lonza fixture with every check passing; the skill never skips a `bizintel check` step (each step's file exists and is marked valid in the run log).

#### T-20 · Follow-up runs and seen signals
Store reported signal/source fingerprints in `seen_signals`. A follow-up run for the same company reports only new signals and says so on the cover. Command `bizintel add <Company>` (also offered by the skill at the end of a run) adds a company to the watchlist, as suggested in the sample.
**Acceptance:** Running twice on the same fixture evidence produces 0 new signals on the second run.

#### T-21 · CLI
*(changed 12.12.)* The CLI is the toolbox the skill calls: `new-run`, `check <step>`, `evidence add|unreachable`, `import-portal`, `verify`, `score`, `render`, `add <Company>`, `list-runs`, with `--radius 10` and `--lang de|en` on `new-run`. Each command prints short, plain results that the skill can act on.
**Acceptance:** `bizintel --help` lists every command; every command has a test; the skill uses no other way to write into the run folder.

### Milestone G — Quality

#### T-22 · Golden test against the reference briefing
Build a fixture evidence set from the 32 sources listed in the reference PDF, plus fixture `signals.json`, `verdicts.json` and `narrative.json` in place of Claude Code's work, and run the toolbox offline. Check: four categories present, priority counts plausible, every claim cited, every source dated, register complete.
**Acceptance:** Runs in CI without network.

#### T-23 · Live smoke test
One real run of `/bizintel do a background check for the Lonza Head S&OP and Operational Excellence ad, Basel` in Claude Code (paste ad text). Note how much of the Claude plan's usage it took. Review the output by hand against the checklist in Section 5.
**Acceptance:** Checklist passed; issues logged as new tickets.

#### T-24 · Run limits *(changed 12.12.)*
No API cost to track. The toolbox counts searches and page fetches per run (`max_searches_per_run`, default 40; `max_fetches_per_run`, default 20) and refuses more; the skill then moves on to extraction with what it has. Remove the token limits from config.
**Acceptance:** A run that hits the limit stops cleanly and still renders a partial report, marked as partial in Methodik.

---

### Milestone H — Delivery

#### T-25 · Automatic email delivery
After a run finishes, email the PDF (attached) and a short summary (company, focus, region, HOCH/MITTEL/TIEF counts, partial yes/no) to the recipient in config (`delivery.email_to`). *(changed 12.12.)* The skill sends it with the Gmail connector (`send_message` with the PDF as attachment, sent from the connected Gmail account); `bizintel mail-body <run>` builds subject and text so the content is tested. `mcp__Gmail__send_message` is allowed in `.claude/settings.json`; every other Gmail tool is denied. A failed send never loses the report: it stays in `runs/`, the failure is recorded with `bizintel mark-sent <run> --failed <reason>`, and the user can resend.
**Acceptance:** Tests for `mail-body` and the sent/failed record; no address in the repo; settings test proves only `send_message` is allowed; one real send checked by hand in T-23.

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

1. **job portal access (resolved 12.12.: the portal connector connector in the owner's Claude account, read-only).** Later option, not in scope now: save the finished briefing back to the posting as a link or note, which would need a write tool and your OK each time.
2. **Issuer branding (resolved: no branding).** Issuer name and footer stay optional config values, empty by default.
3. **Default language (resolved: English).** German stays available per run (`--lang de`) or in config. Default region: Basel.
4. **Delivery (resolved: automatic email).** Every finished report is also emailed to the owner. The recipient address lives in the local, git-ignored config, never in the repo. See T-25.
5. **Model and budget (resolved 12.12., replaced):** no API, so no per-token cost. Runs use the owner's Claude plan; limits per run are 40 searches and 20 page fetches. Plan usage is checked in T-23.
