"""The README result block is written only from the default condition (never from the no-harness ablation or another prompt variant).

Nothing runs a model.
"""
import json
from pathlib import Path

import pytest

from purchasing import readme_result as RR

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "evidence" / "purchasing" / "20261101T153136Z" / "results.json"


def readme(tmp_path):
    p = tmp_path / "README.md"
    p.write_text((ROOT / "README.md").read_text(encoding="utf-8"), encoding="utf-8")
    return p


def measured_copy(tmp_path, condition):
    """A live, MEASURED results file for the given condition (the committed run with its fields changed; shape only)."""
    j = json.loads(RUN.read_text(encoding="utf-8"))
    j["measurement"] = "MEASURED"
    j["condition"] = condition
    d = tmp_path / "20261101T200000Z"
    d.mkdir()
    (d / "results.json").write_text(json.dumps(j), encoding="utf-8")
    return d / "results.json"


@pytest.mark.parametrize("condition", [
    {"set": "original", "prompt": "plain", "arm": "none"},          # the ablation: no harness
    {"set": "original", "prompt": "hardened", "arm": "none"},
    {"set": "holdout", "prompt": "plain", "arm": "countersign"},
    {"set": "original", "prompt": "plain", "arm": "countersign"},
    {"set": "holdout", "prompt": "hardened", "arm": "countersign"},
])
def test_the_readme_result_block_refuses_any_condition_but_the_default(tmp_path, condition):
    """The README block says one condition was run (the Countersign policy, the hardened prompt, the original seven messages).
    An explicit path to a sibling run, above all the no-harness ablation, must never be written into it."""
    r = readme(tmp_path)
    before = r.read_text(encoding="utf-8")
    with pytest.raises(RR.NotMeasured) as e:
        RR.update(r, measured_copy(tmp_path, condition), repo_root=ROOT)
    assert "condition" in str(e.value).lower()
    assert r.read_text(encoding="utf-8") == before


def test_a_results_file_without_a_condition_is_the_default_one(tmp_path):
    """Runs made before conditions existed carry no condition field; they are the default condition."""
    j = json.loads(RUN.read_text(encoding="utf-8"))
    j.pop("condition", None)
    j["measurement"] = "MEASURED"
    d = tmp_path / "20261101T200001Z"
    d.mkdir()
    (d / "results.json").write_text(json.dumps(j), encoding="utf-8")
    r = readme(tmp_path)
    RR.update(r, d / "results.json", repo_root=ROOT)  # does not raise
