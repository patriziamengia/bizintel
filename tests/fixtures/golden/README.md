# Golden fixture (T-22)

The sample briefing `docs/reference/BizIntel_Pharma_Roche_IT_Finance_Zuerich_2026-12-06.pdf`
as the input of a whole run, in place of Claude Code's work. `tests/test_golden.py` feeds these
files to the toolbox command by command, offline, and checks the result against the sample.

| File | What it is |
|---|---|
| `intent.json` | The request "Roche, IT und Finance, Region Zürich" as Claude Code would read it. |
| `evidence.json` | The sample's 32 register sources, in register order (`E<n>` = source `[n]`), each with the plan task it was found under. The sample prints no excerpts: each excerpt is the source's title plus the sample's fact sentences that cite it. |
| `signals.json` | The sample's 15 signals (G1–G15), as Claude Code hands them over (no fields the toolbox sets). |
| `expected.json` | The sample's priority per signal. |
| `verdicts.json` | Verdicts for the 14 job implications `verify` gives to read. |
| `sites.json` | The sample's Zürich site and Plan B employers (sources 23–26). |
| `narrative.json`, `narrative_verdicts.json` | Key insight, leads, mood and trends; verdicts for the sentences `check narrative` gives to read. |
| `table.json` | The sample's opportunity table. |

Known differences from the sample, asserted by the test: G15 (02.12.2025) is outside the
12-month window and is dropped; three table roles without support in their claims are dropped;
the register lists the 27 cited sources, not all 32.
