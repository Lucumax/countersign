"""One FileLock object shared by many threads must still exclude them all."""
import threading

from countersign.filelock import FileLock


def test_shared_instance_is_a_mutex_between_threads(tmp_path):
    lock = FileLock(tmp_path / "x.lock", timeout=30)
    inside = {"n": 0, "max": 0, "total": 0}

    def work():
        for _ in range(60):
            with lock:
                inside["n"] += 1
                inside["max"] = max(inside["max"], inside["n"])
                inside["total"] += 1
                inside["n"] -= 1

    ts = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert inside["max"] == 1 and inside["total"] == 480


def test_separate_instances_exclude_each_other(tmp_path):
    a, b = FileLock(tmp_path / "y.lock", timeout=0.2), FileLock(tmp_path / "y.lock", timeout=0.2)
    with a:
        import pytest
        from countersign.filelock import LockTimeout

        with pytest.raises(LockTimeout):
            b.acquire()
    with b:
        pass
