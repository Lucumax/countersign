# Assumptions and sources

Every number the spend guard uses, with its basis.

## Model API prices (`countersign/prices.py`)

Source: https://dev.meta.ai/docs/pricing-rate-limits, read 2026-10-27. US dollars per million tokens.

| Model | Cached input | Input | Output | Note |
|---|---|---|---|---|
| `muse-spark-1.3` | 0.15 | 1.25 | 4.25 | Standard mode; used for all scored runs |
| `muse-spark-1.3-contributor` | 0.002 | 0.10 | 0.20 | Contributor mode: Meta may train on content. Refused by the spend guard unless allowed in code |
| `muse-wonder-1.0` | 0.20 | 4.00 | 20.00 | Preview; used only for a small comparison subset if at all |

Rate limits per team (same page): `muse-spark-1.3` 3,000 requests and 4,000,000 tokens per minute. Web search grounding is billed separately and is not used; the client refuses hosted tools.

Spend limits: launch stop $90 and internal cap $100 are decisions of the author, not Meta limits.
