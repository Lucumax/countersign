"""The entry is the purchasing agent only (decided 2026-11-01). The data-center exploration, the superseded test-double
rough cut and the internal submission draft are not part of the repository that judges see."""
from pathlib import Path

from countersign.prices import PRICES

ROOT = Path(__file__).resolve().parents[1]


def test_the_cut_material_is_gone():
    for p in ("flex", "data", "docs/SUBMISSION_COPY.md", "docs/video/countersign_fixture_rough_cut.mp4", "scripts/make_video.py"):
        assert not (ROOT / p).exists(), p


def test_no_document_points_at_cut_material():
    for doc in ("README.md", "WHAT_EXISTED.md", "docs/LIMITS.md", "docs/DEMO.md", "docs/ASSUMPTIONS.md"):
        text = (ROOT / doc).read_text(encoding="utf-8")
        for word in ("flex/", "data/", "campus", "SUBMISSION_COPY", "rough_cut"):
            assert word not in text, (doc, word)


def test_assumptions_document_every_model_price_row_with_its_source():
    doc = (ROOT / "docs" / "ASSUMPTIONS.md").read_text(encoding="utf-8")
    for model in PRICES:
        assert f"`{model}`" in doc, model
    assert "https://dev.meta.ai/docs/pricing-rate-limits" in doc


def test_build_history_lists_the_commits_with_dates_and_the_readme_points_at_it():
    hist = (ROOT / "docs" / "BUILD_HISTORY.md").read_text(encoding="utf-8")
    assert "| 2026-10-27 09:13" in hist and "Scaffold: licence, disclosure, secret-scan hooks" in hist
    assert "docs/BUILD_HISTORY.md" in (ROOT / "README.md").read_text(encoding="utf-8")
