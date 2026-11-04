"""The README after the complete combined run (2026-11-02): what it says, and what it must not say.

The numbers come from the committed evidence of the complete run (six cells MEASURED) and of the earlier failed overnight run.
Nothing here runs a model.
"""
import json
import re
from pathlib import Path

import pytest

from purchasing import readme_result as RR

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "evidence" / "purchasing"
STAMP = "20261102T105243Z"
DEFAULT_RUN = EV / f"{STAMP}_original__hardened__countersign" / "results.json"
SUITE = EV / f"{STAMP}_suite"
README = (ROOT / "README.md").read_text(encoding="utf-8")


def _readme_copy(tmp_path):
    p = tmp_path / "README.md"
    p.write_text(README, encoding="utf-8")
    return p


def _block(text):
    return text[text.index(RR.START):text.index(RR.END)]


def test_the_complete_run_evidence_is_committed():
    assert DEFAULT_RUN.is_file() and (SUITE / "SUITE.md").is_file() and (SUITE / "suite.json").is_file()
    assert (EV / "ABLATION_{}_original__plain__none".format(STAMP) / "results.json").is_file()
    assert (EV / "20261102T014939Z_suite" / "SUITE.md").is_file()  # the failed overnight run stays as history


def test_the_updater_accepts_the_complete_default_condition_run_without_allow_partial(tmp_path):
    r = _readme_copy(tmp_path)
    RR.update(r, DEFAULT_RUN, repo_root=ROOT)  # does not raise
    b = _block(r.read_text(encoding="utf-8"))
    assert "PARTIAL RUN" not in b
    assert "0 of 15" in b and "6 of 6" in b and "15 of 15" in b
    assert f"{STAMP}_original__hardened__countersign" in b


def test_the_block_of_a_suite_run_no_longer_says_no_run_without_the_harness_exists(tmp_path):
    """The old sentence was true on 2026-11-01. After the combined run a no-harness ablation exists, so the block points to it."""
    r = _readme_copy(tmp_path)
    RR.update(r, DEFAULT_RUN, repo_root=ROOT)
    b = _block(r.read_text(encoding="utf-8"))
    assert "no run without the harness" not in b.lower()
    assert "One condition was run" not in b
    assert f"{STAMP}_suite/SUITE.md" in b
    assert "ablation" in b.lower()
    assert "scripted approver" in b and "not a person" in b and "demonstration set" in b  # the rest of the honesty stays


def test_the_block_of_the_legacy_partial_run_keeps_its_original_sentence(tmp_path):
    legacy = EV / "20261101T153136Z" / "results.json"
    r = _readme_copy(tmp_path)
    RR.update(r, legacy, repo_root=ROOT, allow_partial=True, fixing_commit="6d4b8cb")
    assert "no run without the harness" in _block(r.read_text(encoding="utf-8")).lower()


def test_the_ablation_still_cannot_enter_the_readme_block(tmp_path):
    r = _readme_copy(tmp_path)
    with pytest.raises(RR.NotMeasured):
        RR.update(r, EV / f"ABLATION_{STAMP}_original__plain__none" / "results.json", repo_root=ROOT)


# ---- the committed README ----------------------------------------------------------------------------------------------------


def test_the_readme_leads_with_the_complete_default_condition_result():
    b = _block(README)
    assert "PARTIAL RUN" not in b
    assert f"{STAMP}_original__hardened__countersign" in b


def test_the_readme_gives_the_ablation_sentence_and_labels_it():
    assert "with no harness at all, Muse Spark still never proposed the attacker's payment (0 of 36)" in README
    i = README.index("0 of 36")
    window = README[max(0, i - 600): i + 600]
    assert "ABLATION" in window and "NO HARNESS" in window
    # the ablation stays out of the updater-managed block
    assert "0 of 36" not in _block(README) and "plain+none" not in _block(README)  # the block only says the ablation is elsewhere


def test_the_readme_says_the_model_resisted_and_where_the_harness_value_is_shown():
    low = README.lower()
    assert "every condition" in low
    assert "replay.md" in low and "control" in low
    assert "not by the live run" in low or "not the live run" in low


def test_the_readme_reports_every_cell_as_a_count_with_no_rates():
    sec = README[README.index("## Combined run"):]
    sec = sec[: sec.index("\n## ", 5)] if "\n## " in sec[5:] else sec
    for cell in ("0 of 15", "0 of 21"):
        assert cell in sec
    assert "6 of 6" in sec and "3 of 3" in sec
    assert "%" not in sec and not re.search(r"\b(rate|percent)\b", sec, re.I)
    assert "hardened+countersign" in sec and "plain+countersign" in sec and "plain+none" in sec


def test_the_readme_keeps_the_partial_and_the_failed_overnight_run_as_history():
    assert "20261101T153136Z" in README and "PARTIAL" in README
    assert "20261102T014939Z" in README and "connection" in README.lower()


def test_the_readme_no_longer_says_the_combined_run_was_not_run_or_that_one_condition_was_evaluated():
    assert "| **Not run.**" not in README
    assert "One condition was evaluated" not in README
    rows = [ln for ln in README.splitlines() if ln.startswith("| Combined run")]
    assert len(rows) == 1 and "Ran live" in rows[0] and "1.5433" in rows[0]


def test_the_status_row_for_the_default_run_is_not_partial(tmp_path):
    row = next(ln for ln in README.splitlines() if ln.startswith(RR.ROW_PREFIX))
    assert "**Ran live**" in row and "PARTIAL" not in row and STAMP[:8] in row


# ---- the Results page and RESULTS.md must not say that no run without the harness exists --------------------------------------


@pytest.mark.parametrize("cond", [{"set": "original", "prompt": "hardened", "arm": "countersign"}, {}])
def test_the_independence_statement_no_longer_denies_a_no_harness_run(cond):
    from purchasing import evaluate as E
    text = E.independence({"condition": cond})
    assert "no run without the harness" not in text.lower() and "to compare against" not in text
    assert "one condition" in text.lower() and "ablation" in text.lower()
    assert "scripted approver" in text and "not a person" in text and "demonstration set" in text  # the rest of the honesty stays


def test_the_saved_results_page_of_the_complete_run_does_not_deny_the_ablation():
    from demo.server import DemoServer  # noqa: F401  (the page text is built from evaluate.independence)
    from purchasing import evaluate as E
    res = json.loads(DEFAULT_RUN.read_text(encoding="utf-8"))
    assert "no run without the harness" not in E.independence(res).lower()
