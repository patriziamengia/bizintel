# Renderer check against the sample (T-17)

Each image shows a page of the sample briefing (`docs/reference/`, left) next to the same page
rendered by `bizintel render` from the reference fixture (`tests/reference_run.py`, right). The
fixture runs the real pipeline (`rank`, `score`, `region`, `summary`, `check narrative`, `table`,
`register`, `render`) over the sample's sources and signals.

| Page | Image | Result |
|---|---|---|
| Cover | `compare_cover.png` | Same structure: title, yellow bar, "Pharma Schweiz: Roche", focus and region line, report date, watchlist, run type. No issuer line, because no issuer is configured (default: no branding). |
| Executive Summary | `compare_summary.png` | Same counters (3 / 5 / 7 / 15, colour-coded), key-insight box, Top 5 leads with bold label, Industry Mood, `Quelle:` lines. |
| Signals in detail | `compare_signals.png` | Same category order, badges, cards (headline, facts, **Job Implikation:**, `Quelle:`). |
| Opportunity table | `compare_table.png` | Same columns, yellow header row, badges, Plan B note with the `/bizintel add` commands. |
| Method and sources | `compare_sources.png` | Same register format: bold "[n] Publisher (Type):", title, date, URL. |

Differences that are expected:

- **Content.** Some texts and the source numbers differ because the fixture's narrative and
  table are the test fixtures from T-14 and T-15 (shorter than the sample) and the numbers
  follow the order sources are first cited in this report (T-16). Layout and formats match.
- **Issuer.** The sample shows the ISA issuer block, the "ISA ·" prefix in the footer and a
  back page. These appear only when `issuer` is set in the config (test:
  `test_issuer_on_cover_footer_and_back_page`).
- **Methodik.** Built from the run log (T-18): exact counts instead of "rund 30", the
  hierarchy names the cited publishers of this run, and the follow-up note describes the date
  window used by this toolbox (no `seen_signals` list).
- **Page count.** 9 pages instead of 10: no back page without an issuer.

Regenerate: build the fixture with `build_reference_run(..., render=True)`, then convert both
PDFs with `pdftoppm -r 80 -png` and put the pages side by side.
