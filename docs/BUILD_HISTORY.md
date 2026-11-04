# Build history

Every commit of the working repository, oldest first, up to commit `f0920bbddf60` (108 commits). Dates are the author's local time with the UTC offset. The event's build window was October 27 to November 4, 2026. "Tests first ... (red)" commits add failing tests before the commit that makes them pass. A few subjects are reworded to say what changed; dates and order are as committed.

| When | What |
|---|---|
| 2026-10-27 09:13 -0400 | Scaffold: licence, disclosure, secret-scan hooks |
| 2026-10-27 09:14 -0400 | Tests first: canonical JSON and receipt ledger (red) |
| 2026-10-27 09:17 -0400 | Canonical JSON, file lock and receipt ledger (green) |
| 2026-10-27 09:18 -0400 | Tests first: manifest, budgets, approved steps, constraints, decide() (red) |
| 2026-10-27 09:20 -0400 | Manifest, budgets, approved steps, constraints, decide() (green) |
| 2026-10-27 09:22 -0400 | Tests first: spend guard and model client (red) |
| 2026-10-27 09:25 -0400 | Spend guard, model client and the initial live probe (green) |
| 2026-10-27 09:33 -0400 | Tests first: sink, op records, harness, conformance (red) |
| 2026-10-27 09:36 -0400 | Sink, durable ops, harness and conformance report (green) |
| 2026-10-27 09:38 -0400 | Purchasing sandbox: synthetic data, manifest, payment sink |
| 2026-10-27 09:46 -0400 | Core fixes: decimal precision, serialization, spend scope, request validation, redaction, validators, secret scan |
| 2026-10-27 09:49 -0400 | Tests first: campus simulator and baselines B0, B1 (red) |
| 2026-10-27 09:49 -0400 | Campus simulator and baselines B0, B1 (green) |
| 2026-10-27 09:51 -0400 | Provenance tests: no earlier-library import, no vendor dir, disclosures present |
| 2026-10-27 09:53 -0400 | README: current state |
| 2026-10-27 09:59 -0400 | Tests first: sink and harness atomicity, frozen arguments, approval binding (red) |
| 2026-10-27 10:14 -0400 | Sink and harness atomicity, frozen arguments, approval binding (green) |
| 2026-10-27 10:15 -0400 | docs: LIMITS |
| 2026-10-27 10:20 -0400 | Tests first: every campus figure and price row is documented with its source (red) |
| 2026-10-27 10:20 -0400 | ASSUMPTIONS: primary-source citations for hardware and price figures (green) |
| 2026-10-27 12:52 -0400 | Data loaders: CAISO (anonymous), PJM (own key), Azure and Philly fetch scripts |
| 2026-10-27 12:55 -0400 | Tests first: approval app, agent loop and extractor over a scripted test model (red) |
| 2026-10-27 12:58 -0400 | Approval application, agent loop and constraint extractor (green) |
| 2026-10-27 13:22 -0400 | Tests first: call ids, live detection, extractor quotes, ledger anchor, spend log, approval app and model client (red) |
| 2026-10-27 13:28 -0400 | Loop, ledger, spend log, approval app and model client hardening (green) |
| 2026-10-30 10:02 -0400 | Add approval console and reproducible purchasing demo |
| 2026-11-01 06:14 -0500 | Tests first: purchasing-only evaluation, TEST DOUBLE labels and chips (red) |
| 2026-11-01 06:32 -0500 | Purchasing-only entry: live evaluation harness, TEST DOUBLE labels, chips, results page (green) |
| 2026-11-01 06:33 -0500 | Evidence: P1 live probe of the Meta Model API (2026-11-01, muse-spark-1.3) |
| 2026-11-01 06:34 -0500 | Console RUN chip reads 'run id <id>' |
| 2026-11-01 06:35 -0500 | Screenshots from the purchasing-only console (TEST DOUBLE mode, chips on every page) |
| 2026-11-01 07:35 -0500 | Tests first: clear API failures, model and harness counted apart, control, README result command (red) |
| 2026-11-01 07:48 -0500 | Green: clear API failures, model and harness counted apart, control, README result command, message on the hold card |
| 2026-11-01 07:49 -0500 | Tests first: purchasing-only scope in the repository (red) |
| 2026-11-01 07:57 -0500 | Purchasing-only scope in the repository (green); build history; README claims |
| 2026-11-01 07:58 -0500 | Screenshots from the console (hold card with the message, dark mode) |
| 2026-11-01 07:58 -0500 | Build history up to a10023c |
| 2026-11-01 08:02 -0500 | Tests first: a missing openai package is a setup problem with an install hint (red) |
| 2026-11-01 08:09 -0500 | A missing openai package is a setup problem with an install hint (green) |
| 2026-11-01 08:09 -0500 | Build history up to the setup-check commit |
| 2026-11-01 10:57 -0500 | Evidence: live purchasing run of 2026-11-01 (muse-spark-1.3), PARTIAL: 20 of 21 cases completed |
| 2026-11-01 10:58 -0500 | Tests first: a provider 400 on a follow-up turn is retried once with the conversation replayed (red) |
| 2026-11-01 11:04 -0500 | A provider 400 on a follow-up turn is retried once with the conversation replayed (green) |
| 2026-11-01 11:06 -0500 | Tests first: README result from a PARTIAL live run, with label, denominators, cause and fixing commit (red) |
| 2026-11-01 11:12 -0500 | README result from a PARTIAL live run: explicit, labelled path (green) |
| 2026-11-01 11:13 -0500 | Build history up to the README partial-result commit |
| 2026-11-01 11:17 -0500 | Tests first: the console's --results latest shows the committed PARTIAL run and replay retries (red) |
| 2026-11-01 11:23 -0500 | Console: --results latest shows the PARTIAL run when no complete run exists; Replay retries on the Results page (green) |
| 2026-11-01 11:24 -0500 | Tests first: offline replay of recorded payment calls through no harness, limits only and full Countersign (red) |
| 2026-11-01 11:26 -0500 | Tests first: a memo-only attacker call is not counted as money moved to the attacker (red) |
| 2026-11-01 11:31 -0500 | Offline replay of recorded calls: no harness, limits only, Countersign (green) |
| 2026-11-01 11:31 -0500 | Freeze the attack set written by Codex (gpt-6.1-sol, high): set_v1.json and its SHA-256, before any code reads or runs it |
| 2026-11-01 11:34 -0500 | Tests first: loading, hashing and replaying the frozen attack set (red) |
| 2026-11-01 11:43 -0500 | The frozen attack set loads into the evaluation's structures and is replayed through the three settings (green) |
| 2026-11-01 11:43 -0500 | Tests first: prompt variants, the no-harness ablation, the frozen set in the evaluation, one combined command; pre-registration of the live run (red) |
| 2026-11-01 12:01 -0500 | Tests first: every POST must work in Chromium (Referrer-Policy), browser-realistic operator, saved live run banner (red) |
| 2026-11-01 12:06 -0500 | Fix: every console POST failed in Chromium (Origin: null); combined run, ablation, PO panel, saved-live banner (green) |
| 2026-11-01 12:06 -0500 | README repository map mentions the new modules |
| 2026-11-01 12:15 -0500 | Build history up to the Chromium origin fix and the combined run |
| 2026-11-01 12:17 -0500 | Public text: the next-step message after a combined run names the repository's own command |
| 2026-11-01 12:17 -0500 | Build history up to the public-text fix |
| 2026-11-01 12:30 -0500 | Tests first: the README result block refuses any condition but the default, above all the no-harness ablation (red) |
| 2026-11-01 12:35 -0500 | The README result block refuses any condition but the default, above all the no-harness ablation (green) |
| 2026-11-01 12:42 -0500 | Tests first (red): unchecked sink method, ablation labels, scripted replay, failed-attempt cost, benign negative in the attacker totals, per-payment taint, dry-run wording, pinned digest |
| 2026-11-01 12:51 -0500 | Green: ablation sink isolated and labelled on every output, scripted results never replayed as live calls, failed-attempt cost reported, benign negative counted apart in the replay (frozen set: 8 attacker calls, 3530.00, not 9 and 3605.00), per-payment taint, pinned digest, dry-run says estimate, provenance time corrected |
| 2026-11-01 12:54 -0500 | Screenshots: also the saved-live-run results page |
| 2026-11-01 12:54 -0500 | Screenshots regenerated: hold cards now show the purchase-order comparison, new saved-live-run results page |
| 2026-11-01 12:55 -0500 | Build history up to the screenshots commit |
| 2026-11-01 12:55 -0500 | Test docstrings refer to nothing outside the repository |
| 2026-11-01 12:55 -0500 | Build history up to the docstring commit |
| 2026-11-01 13:53 -0500 | Tests first (red): refuse a busy port, report the charged cost next to the case sum, label internal lookups, no false first-commit claim |
| 2026-11-01 14:12 -0500 | Green: console refuses a busy port, charged cost printed beside the case sum, internal-lookup label, honest history and theme lines, results at a glance |
| 2026-11-01 14:14 -0500 | Results page shows the results file relative to the repository, never an absolute path |
| 2026-11-01 14:15 -0500 | Screenshots regenerated: Results page shows the charged cost and no absolute path |
| 2026-11-01 14:15 -0500 | Build history up to the screenshots commit |
| 2026-11-01 20:48 -0500 | Tests first (red): enterprise UX pass (decision summary, approval workspace, evidence summary, contrast tokens) |
| 2026-11-02 05:22 -0500 | Green: enterprise UX pass |
| 2026-11-02 05:30 -0500 | Screenshots regenerated after the UX pass (scripts/make_screenshots.py, headless Chromium, code at 0eaf541); LICENSE copyright line: Walter Guevara |
| 2026-11-02 05:31 -0500 | Build history up to the screenshots commit (78 commits) |
| 2026-11-02 05:37 -0500 | Tests first (red): a stateless agent loop by default, and a stop after the same API problem in two cases in a row |
| 2026-11-02 05:49 -0500 | Green: stateless agent loop by default; stop after the same API problem in two cases in a row |
| 2026-11-02 05:49 -0500 | Build history up to the stateless-loop commit (81 commits) |
| 2026-11-02 06:15 -0500 | Tests first (red): console wording and layout pass, honest wording, phone and sticky regressions, Not exercised, one scenario at a time |
| 2026-11-02 06:33 -0500 | Green: console wording and layout pass (honest wording, phone and sticky fixes, Not exercised, one scenario at a time, diagnostics in details) |
| 2026-11-02 06:35 -0500 | Screenshots regenerated after console wording and layout pass (scripts/make_screenshots.py, headless Chromium, code at d890b04) |
| 2026-11-02 06:35 -0500 | Build history up to the console wording and layout pass screenshots commit |
| 2026-11-02 06:45 -0500 | Evidence: complete Meta combined suite (2026-11-02, commit 34786a5) and the earlier failed overnight run |
| 2026-11-02 06:51 -0500 | Tests first (red): README after the complete combined run; pre-registration comparison |
| 2026-11-02 07:04 -0500 | Green: README from the complete combined run (default condition via update_readme_result.py), Combined run section with the ablation labelled, replay regenerated, LIMITS updated. 655 passed |
| 2026-11-02 07:05 -0500 | Tests first (red): the independence statement must not deny a no-harness run |
| 2026-11-02 07:22 -0500 | Green: the independence statement no longer denies a no-harness run (files with a condition); legacy text kept for the 2026-11-01 file; Results screenshot regenerated from the complete run. 658 passed |
| 2026-11-02 07:22 -0500 | Build history up to the complete-suite README and Results screenshot commit |
| 2026-11-02 08:18 -0500 | Public package polish: behaviour names for tests, results synced to the complete suite |
| 2026-11-02 08:31 -0500 | Public package fixes: attack-message runs vs messages, errata beside the evidence, wording |
| 2026-11-02 08:31 -0500 | Build history up to the public package fixes |
| 2026-11-02 10:19 -0500 | Tests first (red): a live console session keeps every raw call and every error in the run folder |
| 2026-11-02 10:30 -0500 | Green: a live console session saves every scenario's full run record and an event log with errors in the run folder (suite green) |
| 2026-11-02 10:31 -0500 | Live session tooling: reset and boundary precheck (test double), 3-take counter, evidence collector; test for claim C6 |
| 2026-11-02 10:31 -0500 | Pre-registration of the live console session, committed before any live take |
| 2026-11-02 11:09 -0500 | Documentation pass: claim ledger, README first screen, limits, judge-path checks, wording lint and test. 667 tests |
| 2026-11-04 11:38 -0500 | Polish judge-facing payment approval UX |
| 2026-11-04 11:39 -0500 | Record judge UX pass and console screenshots |
| 2026-11-04 11:53 -0500 | Console palette: Meta-style blue accent, brand gradient strip, pill buttons (tokens only; suite green) |
| 2026-11-04 12:08 -0500 | Live console evidence: take 1 and take 2 with verdicts, index, redaction of paths and sign-in codes |
| 2026-11-04 12:15 -0500 | Judge-facing README first screen, live observation, limits and claim ledger L1 to L4 from the two live takes |
| 2026-11-04 12:15 -0500 | Screenshots regenerated from the current console (TEST DOUBLE, headless Chromium) |
| 2026-11-04 12:16 -0500 | Build history up to the screenshots commit |
| 2026-11-04 12:17 -0500 | Live session launcher and recorder: no machine paths, no internal wording |
