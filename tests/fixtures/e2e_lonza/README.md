# Lonza end-to-end fixture (T-19)

**Synthetic test data, not facts about Lonza.** The pasted job ad is the Lonza test ad used since
T-05 (`tests/fixtures/job_ad/pasted_lonza.json`). Everything Claude Code would research and write
(evidence, signals, sites, narrative, table) is made up for the test: the URLs use `.example`
domains and the publishers are invented. Only the shape of the data matters.

`tests/test_end_to_end.py` runs every `bizintel` command of the skill on it, from `new-run` to
`render`, and checks that each step passed and is logged as done.

- `intent.json`, `job_ad.json`: what Claude Code writes in steps 1 and 2.
- `evidence.json`: items for `evidence add`, each with the plan task that found it.
- `signals.json`, `sites.json`, `narrative.json`, `table.json`: steps 6, 10, 11 and 12.
- Verdicts (steps 7 and 11) are written by the test: every `READ` item is `supported`.
