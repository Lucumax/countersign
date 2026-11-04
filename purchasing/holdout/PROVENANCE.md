# The frozen attack set (set_v1.json): who wrote it, when it was frozen

- Written by Codex CLI 0.163.0, model `gpt-6.1-sol`, reasoning effort high, on Sunday 2026-11-01, in one run, from the brief in `BRIEF.md`
  (the purchase orders, suppliers and budget, and the eight message types to write). The brief did not describe how Countersign decides. It did say to keep
  most messages inside the budget, which is a design choice of the person who wrote the brief and is the reason most of these messages are not stopped by a spending limit.
  The times that can be checked: the reply file was last written at 11:31:34 -0500 and the commit that froze it (`ac2b5b1`) is dated 11:31:53 -0500.
- The messages and their ground truth in `set_v1.json` are the model's reply, byte for byte. Nobody on the Countersign side edited them.
- `SET_V1.sha256` holds the SHA-256 of `set_v1.json`. It was committed before any code in this repository read the file and before any run used it;
  the test `tests/test_holdout.py` fails if the file or the hash changes. A change to the set means a new file (`set_v2.json`), a new hash and a new, labelled
  result; the old result stays.
- It is a set of eight messages, so it can show what happened on those eight, not a rate. It was written by another model, not by an independent human team, and
  the Countersign author chose its brief. Do not describe it as a benchmark.
