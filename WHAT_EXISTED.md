# What existed before the event, and what did not

Event build window: **2026-10-27 to 2026-11-04**. The working repository's first commit is dated 2026-10-27 (this public repository is a single-commit export of it; see `docs/BUILD_HISTORY.md`). Everything in this repository was written inside that window unless it is listed below.

## Pre-existing work by the author (disclosed; not featured; not shipped here)

| Item | What it is | Use in this repository |
|---|---|---|
| Approval-receipt library | An earlier MIT library by the author for HMAC-authenticated, hash-chained approval receipts. | **Not included, not vendored, not imported.** `countersign/ledger.py` is a new implementation written during the event from a written description of the behaviour (append-only JSON lines, body hash, previous hash, HMAC, HMAC-authenticated checkpoint, first-failure verify, file lock). The earlier code was not opened while writing it. The earlier library is prior art and is credited as such. It does not appear in the demo or the video. |
| gpu-cost-model | An earlier workbook and repository by the author estimating GPU cost and power. | **No code or data from it.** It does not appear in the demo or the video. |

## Pre-existing planning (not code)

Design notes and a build specification were written on October 23 to 27, 2026 (some before the event started). They are kept outside this repository. No code, data pipeline, test, interface or result existed before October 27.

## Third-party components

| Component | Licence | Use |
|---|---|---|
| `openai` Python package | Apache-2.0 | HTTP client for the Meta Model API's OpenAI-compatible endpoint (optional extra `model`) |
| `pytest` | MIT | tests (dev extra) |


## Method

LLM-assisted development I specified, directed and reviewed.
