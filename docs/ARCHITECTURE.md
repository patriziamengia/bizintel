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
| Secrets | `ANTHROPIC_API_KEY` in `.env` | **Changed 12.12.:** no secrets needed. Gmail comes through the owner's Claude connector. The recipient email address is kept only in the git-ignored config. |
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
- `scoring_rules` (T-12): path to a priority rules file; empty means the built-in rules.

## Request parsing and the skill (T-04, T-04b)

- `.claude/skills/bizintel/SKILL.md`: the `/bizintel` skill. Step 1 is built: create the run
  folder, write `intent.json`, run `bizintel check intent`, ask the question if one comes back.
- `src/bizintel/runs.py`: run folders. A run starts as `runs/<date>_<HHMMSS>/` (the company is not
  known yet) and is renamed once to `runs/<date>_<Company>/` when `check intent` knows it. Holds
  `request.json`, `pasted.txt` and `run_log.jsonl` (one JSON line per step; Methodik values are
  read from here).
- `src/bizintel/request_parser.py`: `finalize_intent()` validates the skill's `intent.json` and
  applies the rules decided in code: job-ad source (pasted text > URL > none),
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
  footers, and writes a draft). A request with only a company name has no ad.
- `bizintel check job-ad <run>` validates the file and writes:
  - `sources.json`, the source register, with the ad as source `[0]` (type `job_portal`, its
    posted date if the ad shows one, and always a retrieval date: the day of the check). Later steps append to it; a re-check replaces only `[0]`.
  - `target.json`: the region for the report. The region named in the request wins, then the
    location in the ad, then the config region (Basel). Coordinates come from the config when the
    region is the config region; otherwise they stay empty for T-13.
- Fills `company` / `role_title` in `intent.json` from the ad when the request didn't name them,
  and renames the run folder then. If the request names another company than the ad, it asks
  (exit 3) instead of choosing.
- A fetched ad under 150 characters counts as not extracted; dates in the future are rejected.

## Research plan (T-06)

- `bizintel plan <run> [--sector X]` (`src/bizintel/research_plan.py`) builds `plan.json` by
  rules from `intent.json`, `job_ad.json`, `target.json` and the config; the skill only adds the
  sector and up to 5 searches of its own (`plan_extra.json`, marked `origin: skill`).
- Six scopes are always covered: the four signal categories plus an industry scan and a region
  scan. Function focus adds its own queries (S&OP/planning, operations, OpEx, finance, IT,
  quality; any other focus gets one generic query). Subsidiaries and aliases from the watchlist
  and the legal name in the ad get one query each (at most 3).
- Languages: German and English always; French when the region is French-speaking or the request
  or the ad is in French.
- Window: 12 months on a first run; "since the last run" when an earlier run for the same company
  has a rendered report (`render ok` in its run log, from T-17).
- Limits: `max_searches_per_run` (40) and `max_fetches_per_run` (20, added now; T-24 enforces
  both while collecting). The plan uses at most 80 % of each and keeps the rest for follow-ups;
  if it has to cut, the best task of each scope is kept, then priority 1 before 2 and 3. Fetch
  tasks name the page to find (newsroom, careers page for the region, kununu, investor
  relations); the skill finds the URL.

## Evidence collection (T-07)

- `src/bizintel/collect.py`, `bizintel evidence search|fetch|add|unreachable|status`.
- The skill records every web search (`search <task>`, or `search new --query --scope` for a
  follow-up `X01`, …) and every page fetch (`fetch <url>`) **before** making it. Counts come from
  the run log; `fetch-ad` attempts count as fetches. At the plan's limit the command refuses with
  exit code 4 (`LIMIT …`) and logs it.
- `evidence add` takes a JSON object or list on stdin. Each item needs a task whose search or
  fetch was recorded, an `http(s)` URL, a 20–1500 character excerpt copied from the source, and
  optionally a publication date (not in the future). The toolbox adds the retrieval date, the id
  (`E1`, …) and the task's scope; reviews are marked `review` (single voices). A date before the
  window gives a `NOTE` (background only).
- `evidence.jsonl` (`src/bizintel/evidence.py`): one record per page. Duplicates are found by a
  normalised URL (http/https, `www.`, trailing slash, `.htm`/`.html`, tracking parameters and
  `#` fragments ignored; `#!/` app routes kept). The job ad's URL is not stored again.
- `evidence unreachable <url> <reason>` logs pages that could not be read, for Methodik.
- The toolbox cannot see the pages, so it cannot prove an excerpt is a real quote; the skill is
  told to copy, never summarise, and T-09 checks claims against the excerpts.

## Source dates (T-08)

- `bizintel dates <run> [--fetch] [--max 60]` (`src/bizintel/dates.py`) sets `published_date`
  for every evidence record, first match wins: **metadata** (`article:published_time` and other
  meta tags, JSON-LD `datePublished`; read with plain HTTP, not counted against the fetch limit,
  timestamps turned into the Swiss calendar day) → **url** (`/2026/12/09/`, `…-2026-05-07`,
  `20261103`, `/2026/11/`; query strings ignored) → **text** near the headline (`<time
  datetime>`, `09.12.2026`, `9. Dezember 2026`, `December 9, 2026`, `9 décembre 2026`, or
  month-year; menus and footers are skipped) → **seen** (the date the skill passed).
- Precision is kept (day, month, year). Dates after the retrieval day are ignored. When the
  page and the skill disagree by more than a day, the page wins and a note is kept.
- Each record keeps `published_date_seen`, `date_method` and `date_note`, so a re-run without
  network keeps dates found from the page earlier.
- A source without a publication date is shown with its retrieval date: `abgerufen 12.12.2026`
  (German) or `retrieved 12.12.2026` (English) (`evidence.to_source()` → `Source.date_label()`).

## Signals (T-09)

- The skill writes `signals.json` (one signal per event; schema in `src/bizintel/signals.py`
  and SKILL.md step 6): id `G…`, category, company, headline, `event_date`, locations, 1–3 facts
  and a job implication (each with evidence ids), and the hiring window in days. No priority:
  scoring sets it (T-12).
- `bizintel check signals <run>` lists every problem: a claim without evidence ids or with ids
  not in `evidence.jsonl`, an event older than the plan's window or in the future, schema errors
  (unknown category, more than 3 facts, …) and duplicate ids.
- First failure: exit 1 and the skill fixes the file. From the second failure on, the toolbox
  drops what is still invalid (a bad fact; the whole signal if the event is out of the window,
  the job implication is unsourced or no fact is left) and logs each drop with its reason
  (`check-signals dropped`), then writes the cleaned `signals.json`.

## Citation verifier (T-10)

- `bizintel verify <run>` (`src/bizintel/verify.py`) checks every fact and job implication in
  `signals.json` against the title, publisher and excerpt of the evidence it cites, and writes
  `verification.json` (with a hash of the signals it checked):
  - **figures and amounts**: each number in the claim must be in a cited excerpt; separators
    (`1'000`, `1,000`, `1.000`), decimal commas and scale words (`1.45 billion` = `1,450
    million` = `1,45 Mrd.`) are understood, percentages only match percentages;
  - **dates**: at the claim's precision, in an excerpt or as a cited source's publication date;
  - **names**: capitalised words other than common words, the company, region, sector and
    function focus must be in the cited text (in German text only multi-word names and words
    like `PathAI`, because German capitalises every noun).
  - Result per claim: `fail` (a figure or date not found), `pass` (all found) or `read` (nothing
    checkable, a name not found, or a job implication). Hiring windows in job implications
    ("0–90 days") are not compared.
- The skill reads every `read` claim against its excerpts and writes `verdicts.json`.
- `bizintel verify <run> --apply` refuses if a `read` claim has no verdict or `signals.json`
  changed since `verify`; otherwise it removes failed and unsupported claims (a signal goes when
  its job implication fails or no fact is left), logs each removal with its reason and text, and
  writes `signals.json` with a `verified` block (date, hash, counts). The renderer (T-17) must
  refuse signals without a matching `verified` hash.

## Source ranking and duplicates (T-11)

- `bizintel rank <run>` (`src/bizintel/rank.py`) runs after `verify --apply` and refuses
  signals that are not verified or changed since.
- **Hierarchy** (`SOURCE_TIER`): press release, ad hoc notice, commercial register, company
  page (1) > trade and business media (2) > job portals and other (3) > review sites (4).
  Within a tier the earliest published source (the original report) comes first. Each claim's
  evidence list is sorted this way, so the first `[n]` in the report is the best source.
- **Single voices**: a claim citing only review sites gets `single_voice: true`; the renderer
  labels it with `SINGLE_VOICE_LABEL` ("Einzelstimme" / "single voice").
- **Duplicates**: same company and category, event dates at most 7 days apart, and either a
  common source or at least half of the distinctive names and figures in common (names from
  the verifier's extractor without company, region, sector and focus words; figures without
  bare years). Groups are joined transitively. The signal with the best source keeps its
  headline, date, window and job implication; facts from all members are merged (identical
  text once, with both sources), ordered best sourced first and cut to 3, the cut ones logged
  as `rank trimmed`. `merged_from` lists the absorbed ids; each merge is logged as
  `rank merged` with its reason.
- Merging only moves verified claims, so `verified.hash` is updated to the ranked signals and a
  `ranked` block (date, merged, single-voice claims) is added. Ranking twice changes nothing.
- Signal order stays as written; priority order comes with scoring (T-12). Source numbers
  `[n]` are given by the renderer (T-17) in order of first citation.

## Priority scoring (T-12)

- `bizintel score <run>` (`src/bizintel/scoring.py`) runs after `rank`. The rules are data, in
  `src/bizintel/scoring_rules.json` (shipped in the package), or in the file named by
  `scoring_rules` in the config, or by `--rules`. They are validated on load; a bad file stops
  the run with the field that is wrong.
- **Window** sets the starting level, as on the sample's cover: ends within 90 days → HOCH,
  starts before day 180 → MITTEL, else TIEF.
- **Caps** only lower it:
  - focus: no keyword for the run's function focus in headline, facts or implication → TIEF,
    one keyword → at most MITTEL (keyword lists per focus; a focus without a list uses its
    own words). Short all-caps terms (IT, AI, US) match as written; terms of 6+ letters also
    inside German compounds ("Projektcontrolling");
  - the job implication says there is no hiring effect → TIEF;
  - every named place is abroad → TIEF. Remote / location-independent roles are never
    abroad; unknown places never cap. A Swiss place outside the target region is not capped
    by default (`home_country_cap: null`), as in the sample (Basel roles HOCH for Zürich);
    T-13 adds distances;
  - event older than 270 days → at most MITTEL; facts only from review sites → at most
    MITTEL.
- Each signal gets `priority` and `score` {priority, reasons, focus_hits}; every rule that
  applied is in `reasons`. Signals are sorted HOCH first, then newest event. `signals.json`
  gets a `scored` block (date, rules file, counts) and the updated `verified.hash`.
- Test: the sample's 15 signals (`tests/fixtures/scoring/reference_signals.json`) score exactly
  as in the reference PDF: 3 HOCH, 5 MITTEL, 7 TIEF.

## Region and radius (T-13)

- **Places, no geocoding service** (`src/bizintel/geo.py`, `places.json`): about 100 places
  with town-centre coordinates: Swiss towns (cantonal capitals and industry sites),
  cross-border towns around Basel, Geneva and Konstanz, and foreign sites common in Swiss pharma
  news. Lookup ignores case and accents, tries the whole name, then without brackets, then each
  part ("Basel (Konzern)" → Basel, "Glattpark" → Opfikon). Ambiguous names (bare "Freiburg")
  are not listed. A place not listed gets no distance and a `NOTE`; it is never guessed.
- **Distances** are straight lines (haversine), rounded to whole km below 50 km and to 5 km
  above, and always written as approximate ("approx. 27 km" / "ca. 27 km");
  `region.json` has `distances_approximate: true`.
- The target region's coordinates come from the config or request, else from the place list.
- **Scoring** (T-12) now measures listed places: within the radius → in the target region
  (also across the border: Grenzach for Basel); listed outside Switzerland → abroad; Swiss →
  home. Unlisted places fall back to the marker lists. The sample's split still holds.
- **`sites.json`** (written by the skill): the company's sites and Plan B employers, each with
  evidence. `bizintel region <run>` (`src/bizintel/region.py`) checks them against the cited
  title and excerpt: the place must be named, the employee count must be there as a figure,
  each function or role word must be there; whatever is not is dropped and logged as
  `region dropped`. Sites must belong to the run's company.
- **Plan B**: kept only if inside the radius, not the run's company and not on the watchlist;
  each gets `on_watchlist: false` and a hint (EN/DE) "add it with `/bizintel add <Company>`".
- **Key insight** (`region.json` → `key_insight.en/.de`): up to three sentences, each with its
  sources: sites within the radius (or the nearest one), Swiss places outside the radius where
  the HOCH and MITTEL signals' roles are (via their job implications' sources), and
  location-independent roles (signals with a remote location, via their facts' sources).
  T-14 uses these sentences in the executive summary.

## Executive summary and narrative (T-14)

- **Points** (`scoring.points`, rules in `scoring_rules.json` → `points`): level (HOCH 300,
  MITTEL 200, TIEF 100) + place (in the radius or remote 30, Switzerland 10, unknown 5,
  abroad 0) + 4 per focus keyword (max 5) + up to 30 for a window that opens soon. Stored in
  each signal's `score` with its `location` kind.
- **`bizintel summary`** (`src/bizintel/narrative.py`) writes `summary.json`: counters
  (HOCH, MITTEL, TIEF, total) and the Top 5 leads: HOCH and MITTEL signals by points; when
  `region.json` has Plan B employers, a Plan B lead takes the last place
  (`leads.plan_b_last`, as in the sample). Without it, the five highest-scored signals.
- **`narrative.json`** (the skill): key insight, lead texts, Industry Mood and trends, as
  sentences that each list claim ids: signal claims (`G9.facts[0]`, `G9.job_implication`),
  region claims (`R` key insight, `S` sites, `P` Plan B) and context claims `N` with their
  own evidence.
- **`bizintel check narrative`**: structure first (unknown ids, sentences without claims,
  leads that don't match `summary.json`); then the verifier's automatic check (T-10) on every
  `N` claim (against its evidence) and every sentence (against its claims' texts and their
  evidence). `FAIL` stops the check, or with `--drop` removes the sentence. Items with
  nothing checkable need the skill's verdicts in `narrative_verdicts.json`; verdicts older than
  `narrative.json` are ignored. Unsupported items are removed and logged; a sentence whose
  claims were all removed goes too.
- The result, `narrative_checked.json`, has each paragraph's sentences with their claims and
  `sources`, the ordered union of the claims' evidence (the paragraph's `Quelle:` line; T-16
  numbers it). A lead without a supported sentence falls back to its verified claims; the
  key insight falls back to the `R` sentences. A `verified` block records the hash of
  `narrative.json` the check ran on.
- Fixed on the way: the verifier read "8% zu" as the plain number 8 (a `%` followed by a
  space or full stop was missed), so a percentage could match any 8 in the source.

## Opportunity table (T-15)

- The skill writes `table.json`: per row a `ref` (signal `G…` or Plan B `P…`), a short label,
  likely roles and an action. `bizintel table <run>` (`src/bizintel/table.py`) adds what must
  not be invented: priority, company, window ("0 bis 90 T." / "0–90 days", "laufend" /
  "ongoing" for Plan B, which counts as MITTEL), claim ids and sources.
- Checks: every HOCH signal has a row; no TIEF rows, unknown refs or duplicates; each role
  shares a word with the row's verified claims (short words like IT, ML, M&A as whole words,
  longer ones by stem, so "Integrationscontroller" matches "Integrationscontrolling"), else the
  role is dropped and logged; each action is concrete (a quoted search term, a website, a time
  frame, a place or a channel such as job alert, careers site, recruiter, intro), and any
  website in it must belong to a source of this run (or the job ad), so no address is made up.
- `table_checked.json`: rows HOCH, then MITTEL (by points), then Plan B; each row links to its
  signal (or its checked Plan B entry) with claims and sources (job implication's sources
  first). The table's `Quelle:` line uses the first source of each row, as in the sample.

## Source register (T-16)

- `bizintel register <run>` (`src/bizintel/register.py`) lists every block that has a
  `Quelle:` line in report order: key insight, Top 5 leads, Industry Mood, each signal by
  category (Funding/M&A/Finance, Leadership/Hiring, Products/Expansion, Regulatory/Market) in
  `signals.json` order, the trends, the opportunity table, and later Methodik (T-18, passed in
  as extra blocks). Sources are numbered by first appearance.
- Entry: `[n] Publisher (Type): Title (date). URL`; inline: `[n] Publisher (Type), date`, as in
  the sample. The type is shown for press releases, ad hoc notices, the commercial register
  and review sites (DE: Medienmitteilung, Ad hoc Mitteilung, Handelsregister,
  Bewertungsportal). The date keeps its precision (`22.10.2026`, `05.2026`, `2026`); without
  one: `abgerufen 06.12.2026` / `retrieved …`. DE always "Quelle:", EN "Source:"/"Sources:".
- Only cited sources are numbered; collected but uncited evidence stays out. A citation of an
  id not in the evidence store stops the command. `register_problems` re-checks both rules.
- `register.json`: `numbers` (evidence id → n), `entries`, `quelle` (block → numbers and line).
- `tests/fixtures/reference/evidence.jsonl`: the sample's 32 register entries as evidence
  (`E<n>` = `[n]`), for T-17 and T-22.

## Renderer (T-17)

- `bizintel render <run> [--no-pdf]` (`src/bizintel/render.py`) writes
  `BizIntel_<Sector>_<Company>_<Focus>_<Region>_<YYYY-MM-DD>.html` and `.pdf` into the run
  folder and logs `render ok` (which makes the run count as a finished earlier run for the next
  plan's "since last run" window).
- Inputs: `signals.json`, `narrative_checked.json`, `table_checked.json`, `register.json`,
  `region.json` (Plan B note), `plan.json` (company, sector, focus, region, window) and the
  config (watchlist, issuer). The renderer invents no text and numbers no sources.
- Guards (`load_inputs`): the `verified` hash must match the signals, `ranked` and `scored`
  must be there, `narrative_checked.json` must carry the hash of the current `narrative.json`,
  and the register's `Quelle:` numbers must match the blocks rebuilt from the current files.
  Otherwise `ERROR`, a `render refused` log entry, and no output.
- Templates: `templates/briefing.html.j2` and `templates/briefing.css` (Jinja2, autoescaped),
  rendered with WeasyPrint. Montserrat (SIL Open Font License, `templates/fonts/OFL.txt`) is
  bundled, so the PDF looks the same on every machine. The HTML has the styles inline.
- Layout as the sample: cover; Executive Summary (counters, key insight, Top 5 leads, Industry
  Mood); signals by category with HOCH/MITTEL/TIEF badges; trends; opportunity table with the
  Plan B note; Methodik and register; footer with the running header and "Seite n" / "Page n".
  Back page and "<issuer> ·" footer prefix only with `issuer` in the config.
- Swiss conventions: `ß` → `ss` in German reports, dates `TT.MM.JJJJ`, thousands `15'000`.
- `tests/reference_run.py` builds a full run from the sample's content through the real
  commands; `docs/render/` holds the page-by-page comparison with the sample.

## Methodik (T-18)

- `src/bizintel/methodik.py`, called by `bizintel render`. `run_facts()` reads only files the
  toolbox wrote: the run log (`evidence-search` / `evidence-fetch` / `fetch-ad` entries for the
  scan dates, counts and scopes; `evidence-unreachable`; `limit` entries; `verify removed`,
  `check-signals dropped`, `check-narrative removed`; `rank ok` for merges and single voices),
  `plan.json` (run type, window, limits), the evidence store and `register.json` (collected and
  cited sources; the hierarchy groups the cited sources by type, best first, with up to three
  publishers each) and `region.json` (distances note).
- `paragraphs()` turns the facts into the DE or EN text. Facts and text are written to
  `methodik.json` in the run folder, so every number can be traced back.
- The Methodik describes the run itself, not the company, so it has no `Quelle:` line (as in
  the sample).

## Pipeline audit, status and runs overview (T-19)

- `src/bizintel/pipeline.py` lists the 14 toolbox steps with their number in SKILL.md, the
  file each must leave and the log statuses that count as passed. `audit(run)` marks each step
  `done`, `missing`, `failed` (its latest log entry did not pass, e.g. a pending question) or
  `stale` (it passed before the step before it, so an earlier step was run again after it).
  Everything after the first step that is not done counts as missing.
- `bizintel status <run>` prints the audit and `NEXT step n`; the skill uses it to resume and
  as its last step. `bizintel render` refuses while any step before it is not done.
- `bizintel list-runs [--runs-dir]` prints one `ROW` per run (company, role, state, report)
  and writes `runs/index.html`, a table with links to each run's PDF and HTML; `render`
  refreshes it too.
- `tests/test_end_to_end.py` runs the whole skill command by command on the Lonza fixture
  (`tests/fixtures/e2e_lonza/`, synthetic data) and checks the audit, report, status and
  overview.

## Follow-up runs and seen signals (T-20)

- `src/bizintel/seen.py`: `seen_signals.db` (SQLite, stdlib `sqlite3`) next to the config
  file, or at `BIZINTEL_SEEN_DB`. Two tables: `signals` (company key, fingerprint, run,
  signal id, headline, event date, reported on) and `sources` (company key, normalised URL,
  run, reported on). The company key ignores case, accents and legal suffixes
  (`Lonza Group AG` = `Lonza`).
- `bizintel render` records the run's signals and cited sources (`OK seen: …`). Recording is
  idempotent.
- `bizintel check signals` leaves out a signal when its fingerprint (company, category, event
  date, the normalised URLs of its fact sources) was reported before, or when all its fact
  sources were cited in an earlier briefing. It prints `SEEN` lines, logs each with the run
  it was reported in, and logs the count in the `ok` entry. A run is never filtered against
  itself.
- If nothing new is left, the audit marks steps 7 to 14 `skipped`: `status` ends with
  `OK no new signals …`, `render` refuses, `list-runs` shows "no new signals".
- The plan's window starts at the last rendered run for the company (T-07); the seen filter
  also catches events reported again inside the window, and a second run on the same day.
- Cover and Methodik say how many signals were left out (from the run log).
- `bizintel add` adds a watchlist entry with optional subsidiaries and aliases, through the
  same validation as the config file.

## CLI contract (T-21)

The `bizintel` CLI is the only way the skill touches a run folder. The skill writes the nine
hand-over files in `cli.HANDOVER_FILES` (`intent.json`, `job_ad.json`, `plan_extra.json`,
`signals.json`, `verdicts.json`, `sites.json`, `narrative.json`, `narrative_verdicts.json`,
`table.json`); each is read and checked by the command named there. Evidence goes in on stdin
(`evidence add`); every other file is written by the toolbox and never edited by hand.
`tests/test_cli.py` keeps this true: `--help` lists every command, every command and action is
called in some test, and SKILL.md names only existing commands and only hand-over files.

## Golden test (T-22)

`tests/test_golden.py` replays the sample briefing as a run: `tests/fixtures/golden/` holds the
sample's 32 sources as evidence and the files Claude Code would hand over (signals, verdicts,
sites, narrative, narrative verdicts, table). A module fixture runs every command from
`new-run` to `render` once, with `socket` connect/resolve patched to fail, and the tests check
the outcome against the sample: categories, per-signal priorities, leads, citations, dates,
register, file name. Differences are asserted, not hidden: G15 is outside the window and
dropped, three unsupported table roles are dropped, and only cited sources are numbered. CI
(`.github/workflows/ci.yml`) installs Pango for WeasyPrint and runs ruff and pytest.

## Open items

- Reference PDF is in `docs/reference/` (used by T-17 and T-22).
- Answered 12.12.2026: no branding; English reports; default region Basel.
- Answered 12.12.2026: delivery is automatic email to the owner (new ticket T-25). The recipient
  address is kept in the local config only, not in the repo.
- Superseded 12.12.2026 (no API): limits become 40 searches and 20 fetches per run (T-24). Earlier answer: model `claude-sonnet-5-5` by default; hard limits per run of 2,000,000 input
  tokens, 200,000 output tokens and 40 searches (config values, enforced in T-24).
