"""The secret-scan hook script must catch credentials and leave placeholders alone."""
import importlib.util
import pathlib
import sys

_spec = importlib.util.spec_from_file_location(
    "secret_scan", pathlib.Path(__file__).resolve().parents[1] / "scripts" / "secret_scan.py"
)
secret_scan = importlib.util.module_from_spec(_spec)
sys.modules["secret_scan"] = secret_scan
_spec.loader.exec_module(secret_scan)


def test_selftest_passes():
    assert secret_scan.selftest() == 0


def test_blocks_key_file_names():
    assert secret_scan.scan_path_name("state/run1.ledger")
    assert secret_scan.scan_path_name(".env")
    assert not secret_scan.scan_path_name("countersign/ledger.py")


def test_environment_reference_is_not_a_secret():
    assert not secret_scan.scan_text('api_key=os.environ["MODEL_API_KEY"]')


def test_a_receipt_authentication_tag_is_not_a_key_but_a_pasted_key_is():
    tag = "ab" * 32
    assert not secret_scan.scan_text('{"hmac":"%s","key_mode":"KEY","prev":"%s"}' % (tag, tag))
    assert secret_scan.scan_text("hmac_key = %s" % tag)
    assert secret_scan.scan_text('"key":"%s"' % tag)
