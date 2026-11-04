"""Provenance and disclosure checks that the README and WHAT_EXISTED.md rely on."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
CODE = [p for p in ROOT.rglob("*.py") if ".venv" not in p.parts and "tests" not in p.parts]


def test_nothing_imports_the_earlier_receipt_library():
    pat = re.compile(r"^\s*(?:from|import)\s+approval_receipt", re.M)
    offenders = [str(p.relative_to(ROOT)) for p in CODE if pat.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


def test_no_vendored_directory_exists():
    assert not (ROOT / "vendor").exists()


def test_mit_licence_and_disclosure_files_exist():
    assert "MIT License" in (ROOT / "LICENSE").read_text(encoding="utf-8")
    text = (ROOT / "WHAT_EXISTED.md").read_text(encoding="utf-8")
    assert "Not included, not vendored, not imported" in text and "2026-10-27" in text


def test_readme_states_the_event_window_and_the_non_affiliation_line():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "October 27 to November 4, 2026" in text
    assert "Not affiliated with or endorsed by Meta." in text


def test_scripted_test_doubles_live_only_in_tests():
    for p in CODE:
        assert "FakeTransport" not in p.read_text(encoding="utf-8"), p
    assert "TEST DOUBLES ONLY" in (ROOT / "tests" / "fakes.py").read_text(encoding="utf-8")


def test_secret_scan_hooks_are_present():
    for name in ("pre-commit", "commit-msg"):
        text = (ROOT / ".githooks" / name).read_text(encoding="utf-8")
        assert "secret_scan.py" in text


def test_only_the_approval_app_calls_approve_hold():
    callers = []
    for p in CODE:
        if "approve_hold(" in p.read_text(encoding="utf-8") and p.name not in ("harness.py",):
            callers.append(str(p.relative_to(ROOT)).replace("\\", "/"))
    assert callers == ["countersign/approve/app.py"]
